"""SSH boundary tests: every subprocess is injected; no VM or installer is contacted."""
import base64
import gzip
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid
from installone.executors import SSHExecutor, REVIEW_MESSAGES
from installone.models import Device, profile_data
from installone.settings import Settings


class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        (root / 'key').touch(); (root / 'known_hosts').touch()
        settings = Settings(executor='ssh', env_path=root / '.env')
        settings.credentials = lambda: {'lab': {'user': 'installone', 'identity_file': str(root / 'key'), 'known_hosts': str(root / 'known_hosts')}}
        self.device = Device(seat=1, device_uuid=str(uuid.uuid4()), host='192.168.50.11', approved_test_vm=True).model_dump()
        self.profile = profile_data()
        self.runner = Mock()
        self.executor = SSHExecutor(settings, runner=self.runner)
        self.emit = Mock()

    def payload(self, status='verified', **changes):
        result = dict(status=status, device_uuid=self.device['device_uuid'], version='3.14.7', example='42',
                      pip='26.2.1', scope=self.profile['scope'], student_verified=False, launch_ready=True)
        result.update(changes)
        return result

    def test_ssh_host_check_and_compressed_stdin_payload(self):
        self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(self.payload()), '')
        result = self.executor.call(self.device, self.profile, 'probe')
        self.assertEqual(result['status'], 'verified')
        args, kwargs = self.runner.call_args
        self.assertNotIn('stdin', kwargs)
        self.assertIn('StrictHostKeyChecking=yes', args[0])
        command = args[0][-1]
        self.assertLess(len(command), 8000)
        wrapper = command.split('-Command "', 1)[1][:-1]
        self.assertIn('[Console]::In.ReadLine()', wrapper)
        compressed = kwargs['input']
        self.assertTrue(compressed.endswith('\n'))
        script = gzip.decompress(base64.b64decode(compressed)).decode()
        config64 = re.search(r"FromBase64String\('([^']+)'\)", script)[1]
        config = json.loads(base64.b64decode(config64))
        self.assertEqual(config['action'], 'probe')
        self.assertEqual(config['device_uuid'], self.device['device_uuid'])
        self.assertIn('Global\\InstallONE.Python', script)
        self.assertIn('install-python.active.json', script)

    @unittest.skipUnless(shutil.which('powershell'), 'Windows PowerShell is required')
    def test_script_transport_runs_before_stdin_is_closed(self):
        self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(self.payload()), '')
        self.executor.call(self.device, self.profile, 'probe')
        command = self.runner.call_args.args[0][-1]
        wrapper = command.split('-Command "', 1)[1][:-1]
        payload = base64.b64encode(gzip.compress(b"[Console]::Out.WriteLine('frame-complete')")).decode() + '\n'
        with subprocess.Popen(['powershell', '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', wrapper],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
            try:
                process.stdin.write(payload)
                process.stdin.flush()
                process.wait(timeout=5)
                self.assertEqual(process.returncode, 0, process.stderr.read())
                self.assertEqual(process.stdout.read().strip(), 'frame-complete')
            finally:
                if process.poll() is None:
                    process.kill()
                process.stdin.close()

    def test_winget_timeout_identifies_package_checks_only_after_transport(self):
        profile = dict(engine='winget', package_id='Git.Git', version='2.56.1', scope='machine')
        for action, stderr, expected in [('readiness', b'INSTALLONE_WINGET_CHECK\r\n', 'package_manager_timeout'),
                                         ('probe', 'INSTALLONE_WINGET_CHECK\n', 'package_manager_timeout'),
                                         ('readiness', b'', 'response_timeout'),
                                         ('install', b'INSTALLONE_WINGET_CHECK\n', 'response_timeout')]:
            with self.subTest(action=action, stderr=stderr):
                self.runner.side_effect = subprocess.TimeoutExpired('ssh',45,stderr=stderr)
                self.assertEqual(self.executor.call(self.device,profile,action)['reason'], expected)

    def test_response_requires_uuid_version_example_pip_scope(self):
        for changes in ({'device_uuid': str(uuid.uuid4())}, {'version': '3.12.10'}, {'example': '0'},
                        {'pip': ''}, {'scope': 'remote_user'}, {'student_verified': True}):
            self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(self.payload(**changes)), '')
            self.assertNotEqual(self.executor.call(self.device, self.profile, 'probe')['status'], 'verified')

    def test_recheck_preserves_actionable_busy_reason_and_rejects_remote_message(self):
        for reason, message in REVIEW_MESSAGES.items():
            with self.subTest(reason=reason):
                self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(
                    self.payload(status='busy', reason=reason, message='untrusted remote text')), '')
                result = self.executor.reconcile(self.device, self.profile, self.emit)
                self.assertEqual(result['status'], 'needs_review')
                self.assertEqual(result['reason'], reason)
                self.assertIn(message, result['message'])
                self.assertNotIn('untrusted', result['message'])
        self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(
            self.payload(status='busy', reason='arbitrary remote text')), '')
        self.assertNotIn('reason', self.executor.call(self.device, self.profile, 'probe'))

    def test_menu_and_path_are_required_for_install_success_but_probe_can_report_repair(self):
        for value in (False, None, 'true', 1):
            self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(self.payload(launch_ready=value)), '')
            self.assertEqual(self.executor.call(self.device, self.profile, 'probe')['status'], 'verified')
            self.assertEqual(self.executor.call(self.device, self.profile, 'install')['reason'], 'launch_failed')
        self.executor.call = Mock(side_effect=[{'status':'ready'}, self.payload(launch_ready=False), self.payload('reused')])
        self.assertEqual(self.executor.run(self.device, self.profile, self.emit)['status'], 'reused')
        self.assertEqual([c.args[2] for c in self.executor.call.call_args_list], ['readiness', 'probe', 'install'])
        self.executor.call = Mock(return_value=self.payload(launch_ready=False))
        self.assertEqual(self.executor.reconcile(self.device, self.profile, self.emit)['reason'], 'launch_failed')
        self.assertEqual([c.args[2] for c in self.executor.call.call_args_list], ['probe'])

    def test_connection_failure_explains_transport_without_exposing_stderr(self):
        cases = [('Connection timed out', 'connection_timeout'), ('Connection refused', 'connection_refused'),
                 ('Connection reset by peer', 'connection_closed'), ('Connection closed', 'connection_closed'),
                 ('No route to host', 'network_unreachable'), ('Network is unreachable', 'network_unreachable')]
        for stderr, reason in cases:
            with self.subTest(reason=reason, stderr=stderr):
                self.runner.return_value = subprocess.CompletedProcess([], 255, '', stderr + '\nprivate-fixture-path')
                result = self.executor.readiness(self.device, self.profile)
                self.assertEqual(result['status'], 'connection_failed')
                self.assertEqual(result['reason'], reason)
                self.assertNotIn('미확인', result['message'])
                self.assertNotIn('private-fixture-path', json.dumps(result))
                self.assertEqual(self.executor.call(self.device, self.profile, 'install')['status'], 'unknown')

    def test_local_ssh_launch_and_response_timeout_are_distinct(self):
        for error, reason in ((FileNotFoundError('private-fixture-path'), 'ssh_start_failed'),
                              (subprocess.TimeoutExpired('ssh', 45), 'response_timeout')):
            with self.subTest(reason=reason):
                self.runner.side_effect = error
                result = self.executor.readiness(self.device, self.profile)
                self.assertEqual(result['status'], 'unknown')
                self.assertEqual(result['reason'], reason)
                self.assertNotIn('private-fixture-path', json.dumps(result))

    def test_timeout_and_invalid_output_never_succeed(self):
        self.runner.side_effect = subprocess.TimeoutExpired('ssh', 45)
        self.assertEqual(self.executor.call(self.device, self.profile, 'probe')['status'], 'unknown')
        self.runner.side_effect = None
        self.runner.return_value = subprocess.CompletedProcess([], 0, 'not JSON', '')
        self.assertEqual(self.executor.call(self.device, self.profile, 'probe')['status'], 'unknown')

    def test_remote_failure_does_not_forward_untrusted_fields_or_messages(self):
        payload = self.payload('install_failed', message='private remote stderr', reason='scope_unverified', api_key='fixture-secret')
        self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(payload), '')
        result = self.executor.call(self.device, self.profile, 'install')
        self.assertEqual(result['status'], 'install_failed')
        for key in ('message', 'reason', 'api_key'):
            self.assertNotIn(key, result)

    def test_nonzero_installer_exit_code_cannot_be_success(self):
        for code in (3010, 1603, 1641, True, '0'):
            with self.subTest(code=code):
                self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(self.payload('installed', installer_exit_code=code)), '')
                self.assertEqual(self.executor.call(self.device, self.profile, 'install')['status'], 'verification_failed')

    def test_unapproved_target_never_calls_ssh(self):
        self.device['approved_test_vm'] = False
        self.assertEqual(self.executor.call(self.device, self.profile, 'probe')['status'], 'configuration_error')
        self.runner.assert_not_called()

    def test_changed_settings_block_queued_remote_step(self):
        self.executor.expected_configuration = 'old-settings'
        self.assertEqual(self.executor.call(self.device, self.profile, 'install')['status'], 'configuration_error')
        self.runner.assert_not_called()

    def test_target_credentials_still_block_after_unrelated_credentials_are_ignored(self):
        credentials = self.executor.settings.credentials()
        self.executor.settings.credentials = lambda: credentials
        self.device['id'] = 'pc1'
        self.executor.expected_configuration = {'pc1': self.executor.settings.fingerprint('lab')}
        credentials['pc2'] = {**credentials['lab'], 'user':'other'}
        self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(self.payload()), '')
        self.assertEqual(self.executor.reconcile(self.device, self.profile, self.emit)['status'], 'verified_after_review')
        self.runner.reset_mock()
        credentials['lab']['user'] = 'changed'
        result = self.executor.reconcile(self.device, self.profile, self.emit)
        self.assertEqual(result['status'], 'needs_review')
        self.assertEqual(result['reason'], 'configuration_error')
        self.runner.assert_not_called()

    def test_legacy_saved_configuration_still_checks_its_original_fingerprint(self):
        self.executor.expected_configuration = self.executor.settings.fingerprint()
        self.runner.return_value = subprocess.CompletedProcess([], 0, json.dumps(self.payload()), '')
        self.assertEqual(self.executor.reconcile(self.device, self.profile, self.emit)['status'], 'verified_after_review')
        self.runner.reset_mock()
        Path(self.executor.settings.credentials()['lab']['known_hosts']).write_text('changed')
        result = self.executor.reconcile(self.device, self.profile, self.emit)
        self.assertEqual(result['reason'], 'configuration_error')
        self.runner.assert_not_called()

    def test_existing_install_is_reused_without_install(self):
        self.executor.call = Mock(side_effect=[{'status':'ready'}, self.payload()])
        self.assertEqual(self.executor.run(self.device, self.profile, self.emit)['status'], 'reused')
        self.assertEqual([c.args[2] for c in self.executor.call.call_args_list], ['readiness', 'probe'])

    def test_new_install_requires_missing_and_verification(self):
        self.executor.call = Mock(side_effect=[{'status':'ready'}, {'status':'missing'}, self.payload('installed')])
        self.assertEqual(self.executor.run(self.device, self.profile, self.emit)['status'], 'installed')
        self.assertEqual(self.executor.call.call_args.kwargs['timeout'], 900)

    def test_unknown_preflight_never_installs(self):
        self.executor.call = Mock(side_effect=[{'status':'ready'}, {'status':'unknown'}])
        self.assertEqual(self.executor.run(self.device, self.profile, self.emit)['status'], 'connection_failed')
        self.assertEqual(self.executor.call.call_count, 2)

    def test_preinstall_timeout_releases_local_work_but_remote_busy_stays_blocked(self):
        for stage in ('readiness', 'probe'):
            for status, reason in [('unknown', 'response_timeout'), ('busy', 'busy')]:
                with self.subTest(stage=stage, status=status):
                    replies = ([{'status': 'ready'}] if stage == 'probe' else []) + [{'status': status, 'reason': reason}]
                    self.executor.call = Mock(side_effect=replies)
                    result = self.executor.run(self.device, self.profile, self.emit)
                    self.assertEqual(result['status'], 'needs_review' if status == 'busy' else 'connection_failed')
                    self.assertEqual(result['reason'], reason)
                    self.assertNotIn('install', [c.args[2] for c in self.executor.call.call_args_list])
                    self.assertIn('설치 명령은 보내지 않았습니다', result['message'])

    def test_requery_keeps_timeout_reason_and_install_uncertainty(self):
        self.executor.call = Mock(return_value={'status': 'unknown', 'reason': 'response_timeout'})
        result = self.executor.reconcile(self.device, self.profile, self.emit)
        self.assertEqual(result['status'], 'needs_review')
        self.assertEqual(result['reason'], 'response_timeout')

    def test_install_response_loss_rechecks_without_reinstall(self):
        self.executor.call = Mock(side_effect=[{'status':'ready'}, {'status':'missing'}, {'status':'unknown'}, {'status':'busy'}])
        self.assertEqual(self.executor.run(self.device, self.profile, self.emit)['status'], 'needs_review')
        self.assertEqual([c.args[2] for c in self.executor.call.call_args_list], ['readiness', 'probe', 'install', 'probe'])

    def test_recovery_reports_unknown_action_not_new_install(self):
        self.executor.call = Mock(return_value=self.payload())
        self.assertEqual(self.executor.reconcile(self.device, self.profile, self.emit)['status'], 'verified_after_review')

    def test_ssh_disconnect_after_install_is_unknown(self):
        self.runner.return_value = subprocess.CompletedProcess([], 255, '', 'Connection reset')
        self.assertEqual(self.executor.call(self.device, self.profile, 'install')['status'], 'unknown')
        self.assertEqual(self.executor.call(self.device, self.profile, 'readiness')['status'], 'connection_failed')


if __name__ == '__main__':
    unittest.main()
