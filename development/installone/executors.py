"""One remote boundary: run/readiness/reconcile. No AI or user command strings."""
import base64
import gzip
import json
import os
from pathlib import Path
import re
import socket
import subprocess
from .settings import ASSETS
from .models import MOCK_PACKAGES, ProgramInput, WINGET_MSI_RELEASES, launch_info


VERIFICATION_MESSAGES = {
    'version_mismatch': '요청 버전과 설치 목록에서 조회한 버전이 다릅니다. 표기 차이인지 다른 버전인지는 아직 확인되지 않았습니다.',
    'inventory_missing': '설치 요청 후 설치 목록에서 해당 패키지를 찾지 못했습니다.',
    'inventory_ambiguous': '설치 목록에 같은 패키지가 여러 개 있어 하나의 설치로 확인할 수 없습니다.',
    'scope_unverified': '설치 목록 버전은 확인했지만 요청한 사용자 범위에 설치됐는지 확인하지 못했습니다. 잘못된 범위에 설치됐다는 뜻은 아닙니다.',
    'shortcut_failed': '설치는 확인했지만 시작 메뉴 바로가기를 준비하지 못했습니다. 기존 바로가기와 설치 경로를 확인하세요.',
    'launch_failed': '설치는 확인했지만 시작 메뉴·명령 실행 경로를 준비하지 못했습니다. 같은 프로그램을 다시 요청해 기존 설치의 실행 준비를 진행하세요. 계속 실패하면 바로가기·설치 위치·환경 변수 권한을 확인하세요.',
}

CONNECTION_MESSAGES = {
    'connection_timeout': 'SSH 연결 시간이 초과됐습니다. 대상 주소·22번 포트·방화벽 허용 주소를 확인하세요. 전원 상태는 단정할 수 없습니다.',
    'connection_refused': '대상에서 SSH 연결을 거부했습니다. SSH 서비스와 22번 포트 수신 상태를 확인하세요.',
    'connection_closed': 'SSH 연결이 도중에 끊겼습니다. 대상 PC의 OpenSSH 로그와 보안 정책을 확인하세요.',
    'network_unreachable': '대상 주소로 가는 네트워크 경로를 찾지 못했습니다. IP·네트워크 연결을 확인하세요.',
    'response_timeout': 'SSH 명령의 응답 대기 시간을 초과했습니다. 대상 PC의 서비스·처리 상태를 확인하세요.',
    'ssh_start_failed': '관리 PC에서 SSH 실행 파일을 시작하지 못했습니다. OpenSSH 클라이언트 설치·실행 권한을 확인하세요.',
}

PACKAGE_MANAGER_MESSAGES = {
    'package_manager_timeout': 'PC 연결은 확인했지만 WinGet 프로그램 조회가 응답하지 않았습니다. Python과 다른 설치 경로입니다. 대상 PC에서 WinGet 실행 환경을 확인하세요.',
    'package_manager_error': 'WinGet이 요청한 프로그램·버전 또는 설치 목록을 조회하지 못했습니다. 대상 PC의 WinGet 실행 환경과 프로그램 버전을 확인하세요.',
}

REVIEW_MESSAGES = {
    'installer_running': '대상 PC에서 설치 작업이 아직 실행 중입니다. 설치 창이 끝난 뒤 다시 확인하세요. 같은 버튼을 연속해서 누를 필요는 없습니다.',
    'reboot_required': '대상 PC의 재부팅이 필요합니다. 작업을 저장하고 대상 PC를 재부팅한 뒤 설치 상태를 다시 확인하세요.',
    'marker_unverified': '이전 설치의 종료 기록을 확인할 수 없습니다. 대상 PC에서 설치가 진행 중인지 확인하고, 작업을 저장해 재부팅한 뒤 다시 확인하세요. 재확인 버튼만 반복해서 눌러서는 해제되지 않습니다.',
    'recheck_required': '종료된 설치의 결과를 확인해야 합니다. 해당 작업의 설치 상태 다시 확인을 눌러 주세요.',
}


class MockExecutor:
    def __init__(self, scenarios=None):
        self.scenarios = {2: 'mock_reused', 3: 'connection_failed', 4: 'verification_failed'} if scenarios is None else scenarios

    def readiness(self, device, profile):
        if self.scenarios.get(device['seat']) == 'connection_failed':
            return {'status': 'connection_failed', 'message': '체험 예시: PC가 응답하지 않아 연결하지 못했습니다.'}
        return {'status': 'mock_ready', 'message': '모의 준비 상태. 실제 연결·인증·권한·다운로드 미검증.'}

    def search(self, device, query, exact=False):
        # shortcut: 체험 검색 데이터. 실제 검색은 대상 PC의 Microsoft WinGet 카탈로그를 사용한다.
        return [dict(name=n, package_id=i, versions=[v]) for n, i, v in MOCK_PACKAGES
                if (query == i if exact else query.lower() in (n + ' ' + i).lower())]

    def run(self, device, profile, emit):
        status = self.scenarios.get(device['seat'], 'mock_installed')
        emit('connection', '체험: PC 연결 확인')
        if status == 'connection_failed':
            return {'status': status, 'reason': 'connection_failed', 'message': '체험 예시: PC가 응답하지 않아 설치를 시작하지 못했습니다. PC 연결 화면에서 상태를 확인하세요.'}
        emit('preflight', '체험: 기존 프로그램 확인')
        if status != 'mock_reused':
            emit('install', '체험: 프로그램 설치')
        if status in ('mock_installed', 'mock_reused', 'verification_failed'):
            emit('verification', '체험: 설치 결과 확인')
        if status not in ('mock_installed', 'mock_reused'):
            reason, message = {
                'verification_failed': ('launch_failed', '체험 예시: 프로그램은 설치됐지만 바로가기를 만들지 못했습니다. 설치 상태 다시 확인을 눌러 후속 과정을 체험하세요.'),
                'install_failed': ('install_failed', '체험 예시: 설치를 마치지 못했습니다.'),
                'needs_review': ('busy', '체험 예시: 응답이 끊겨 설치가 끝났는지 다시 확인해야 합니다.'),
            }.get(status, (status, '체험 예시: 상태 확인이 필요합니다.'))
            return {'status': status, 'reason': reason, 'message': message}
        return {'status': status, 'version': profile['version'], 'example': '42' if profile.get('engine') != 'winget' else '', 'pip': 'mock' if profile.get('engine') != 'winget' else '',
                'verification': profile.get('verification', 'python_runtime'),
                'student_verified': False, 'message': '체험 예시: 새로 설치했습니다.' if status == 'mock_installed' else '체험 예시: 이미 설치된 프로그램을 그대로 사용합니다.'}

    def reconcile(self, device, profile, emit):
        emit('reconcile', '모의 상태 재조회')
        return {'status': 'not_installed', 'message': '체험 예시: 다시 확인했지만 사용할 수 있는 설치를 찾지 못했습니다. 새 설치 계획을 만들 수 있습니다. 실제 PC는 조회하지 않았습니다.'}


class SSHExecutor:
    def __init__(self, settings, runner=None, expected_configuration=None):
        self.settings, self.runner = settings, runner or subprocess.run
        self.expected_configuration = expected_configuration

    def call(self, device, profile, action, timeout=45):
        if self.expected_configuration is not None:
            expected = self.expected_configuration
            if isinstance(expected, dict):
                expected = expected.get(device.get('id'))
                current = self.settings.fingerprint(device['credential_id'])
            else:
                # Existing saved jobs retain their original whole-settings safety check.
                current = self.settings.fingerprint()
            if not expected or current != expected:
                return {'status': 'configuration_error'}
        if not device['approved_test_vm']:
            return {'status': 'configuration_error'}
        try:
            addresses = {'127.0.0.1', '0.0.0.0'} | {item[4][0] for item in socket.getaddrinfo(socket.gethostname(), None)}
            if device['host'] in addresses:
                return {'status': 'configuration_error'}
            credential = self.settings.credentials()[device['credential_id']]
            ssh_fields = {'user', 'identity_file', 'known_hosts'}
            if not isinstance(credential, dict) or set(credential) - {'monitor_public_key'} != ssh_fields:
                raise ValueError()
            if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}', credential['user']):
                raise ValueError()
            for name in ('identity_file', 'known_hosts'):
                if not Path(credential[name]).is_absolute() or not Path(credential[name]).is_file():
                    raise ValueError()
        except (ValueError, KeyError, TypeError, OSError):
            return {'status': 'configuration_error'}
        is_winget = profile.get('engine') == 'winget'
        keys = ('version', 'scope', 'package_id', 'query') if is_winget else ('version', 'scope', 'target', 'source')
        config = {key: profile[key] for key in keys if key in profile}
        release = WINGET_MSI_RELEASES.get(f"{profile.get('package_id')}@{profile.get('version')}") if is_winget else None
        if release and release['scope'] != profile['scope']:
            release = None
        if release:
            config['msi_release'] = release
        config.update(device_uuid=device['device_uuid'], action=action)
        encoded_config = base64.b64encode(json.dumps(config).encode()).decode()
        script = "$config = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + encoded_config + "')) | ConvertFrom-Json\n"
        script += (ASSETS / 'scripts/launch_tools.ps1').read_text(encoding='utf-8-sig') + '\n'
        script += (ASSETS / 'scripts' / ('winget_task.ps1' if is_winget else 'python_task.ps1')).read_text(encoding='utf-8-sig')
        # A newline frames the payload without waiting for SSH to close its input pipe.
        compressed = base64.b64encode(gzip.compress(script.encode(), mtime=0)).decode()
        wrapper = "$m=[IO.MemoryStream]::new([Convert]::FromBase64String([Console]::In.ReadLine()));$g=[IO.Compression.GzipStream]::new($m,[IO.Compression.CompressionMode]::Decompress);$r=[IO.StreamReader]::new($g);& ([scriptblock]::Create($r.ReadToEnd()))"
        command = 'powershell.exe -NoLogo -NoProfile -NonInteractive -Command "' + wrapper + '"'
        args = ['ssh', '-F', 'NUL' if os.name == 'nt' else '/dev/null', '-T',
                '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=yes',
                '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=2',
                '-o', f'UserKnownHostsFile={credential["known_hosts"]}', '-i', credential['identity_file'],
                '-p', str(device['port']), f'{credential["user"]}@{device["host"]}', command]
        try:
            completed = self.runner(args, input=compressed + '\n', capture_output=True, timeout=timeout,
                                    text=True, encoding='utf-8', errors='replace',
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if completed.returncode == 255:
                if action == 'install':
                    return {'status': 'unknown'}
                error = completed.stderr.lower()
                kind = 'authentication_failed' if 'permission denied' in error else ('host_key_failed' if 'host key' in error else 'connection_failed')
                if kind == 'connection_failed':
                    # Show fixed explanations, never untrusted banners, paths or raw stderr.
                    for text, reason in (('timed out', 'connection_timeout'), ('connection refused', 'connection_refused'),
                                         ('connection reset', 'connection_closed'), ('connection closed', 'connection_closed'),
                                         ('no route to host', 'network_unreachable'), ('network is unreachable', 'network_unreachable')):
                        if text in error:
                            return {'status': kind, 'reason': reason}
                return {'status': kind}
            if completed.returncode != 0 or len(completed.stdout) > 20000:
                return {'status': 'unknown'}
            value = json.loads(completed.stdout.strip())
            if not isinstance(value, dict) or value.get('device_uuid') != device['device_uuid']:
                return {'status': 'identity_mismatch'}
            if action == 'search' and is_winget and value.get('status') == 'found':
                items = value.get('packages')
                if not isinstance(items, list) or len(items) > 20:
                    return {'status': 'unknown'}
                for item in items:
                    if not isinstance(item, dict) or set(item) != {'name', 'package_id', 'versions'} or not isinstance(item['versions'], list) or not 1 <= len(item['versions']) <= 20:
                        return {'status': 'unknown'}
                    for version in item['versions']:
                        ProgramInput(name=item['name'], package_id=item['package_id'], version=version, scope='machine')
                return value
            allowed = {'ready', 'missing', 'invalid', 'busy', 'verified', 'installed', 'reused',
                       'identity_mismatch', 'unsupported_os', 'permission_failed', 'verification_failed', 'install_failed', 'package_manager_missing', 'reboot_required', 'unknown'}
            if value.get('status') not in allowed:
                return {'status': 'unknown'}
            if value['status'] in ('verified', 'installed', 'reused'):
                if launch_info(profile) and action == 'install' and value.get('launch_ready') is not True:
                    return {'status': 'verification_failed', 'reason': 'launch_failed', 'message': VERIFICATION_MESSAGES['launch_failed']}
                exit_code = value.get('installer_exit_code')
                if exit_code is not None and (type(exit_code) is not int or exit_code != 0):
                    return {'status': 'verification_failed'}
                if is_winget:
                    versions = (profile['version'], release['version']) if release else (profile['version'],)
                    if (value.get('version') not in versions or value.get('package_id') != profile['package_id']
                            or value.get('verification') != 'package_inventory' or value.get('scope') != profile['scope']
                            or value.get('student_verified') is not False):
                        return {'status': 'verification_failed'}
                    if value.get('scope_verified') is not True:
                        value.update(status='verification_failed', reason='scope_unverified', scope_verified=False)
                    elif release and value.get('product_code') != release['product_code']:
                        return {'status': 'verification_failed'}
                elif (value.get('version') != profile['version'] or value.get('example') != '42'
                        or not isinstance(value.get('pip'), str) or not re.fullmatch(r'\d+(?:\.\d+){1,3}', value['pip'])
                        or value.get('scope') != profile['scope'] or value.get('student_verified') is not False):
                    return {'status': 'verification_failed'}
            result = {key: value[key] for key in ('status', 'device_uuid', 'package_id', 'version', 'example', 'pip', 'scope',
                    'verification', 'scope_verified', 'student_verified', 'installer_exit_code') if key in value}
            if is_winget and value['status'] == 'unknown' and value.get('reason') == 'package_manager_error':
                result.update(reason='package_manager_error', message=PACKAGE_MANAGER_MESSAGES['package_manager_error'])
            if value['status'] == 'busy' and value.get('reason') in REVIEW_MESSAGES:
                result.update(reason=value['reason'], message=REVIEW_MESSAGES[value['reason']])
            if type(value.get('launch_ready')) is bool:
                result['launch_ready'] = value['launch_ready']
            if not is_winget and value['status'] == 'verification_failed' and value.get('reason') == 'launch_failed':
                result.update(reason='launch_failed', message=VERIFICATION_MESSAGES['launch_failed'])
            if release and value['status'] in ('verified', 'installed', 'reused'):
                result.update(expected_version=profile['version'], version_mapping_verified=True)
            if is_winget and value['status'] in ('invalid', 'verification_failed'):
                version = value.get('version', '')
                if not isinstance(version, str) or (version and not re.fullmatch(r'[0-9][0-9A-Za-z._+-]{0,63}', version)):
                    return {'status': 'unknown'}
                reason = value.get('reason')
                if isinstance(reason, str) and reason in VERIFICATION_MESSAGES:
                    if (value.get('package_id') != profile['package_id'] or value.get('scope') != profile['scope']
                            or value.get('verification') != 'package_inventory'):
                        return {'status': 'verification_failed'}
                    result.update(reason=reason, expected_version=profile['version'], message=VERIFICATION_MESSAGES[reason])
                    if reason == 'version_mismatch':
                        result['message'] += f" 요청: {profile['version']} / 조회: {version or '미확인'}."
            return result
        except subprocess.TimeoutExpired as error:
            stderr = error.stderr or b''
            if isinstance(stderr, bytes):
                stderr = stderr.decode('utf-8', errors='replace')
            if is_winget and action != 'install' and 'INSTALLONE_WINGET_CHECK' in stderr.splitlines():
                return {'status': 'unknown', 'reason': 'package_manager_timeout'}
            return {'status': 'unknown', 'reason': 'response_timeout'}
        except OSError:
            return {'status': 'unknown', 'reason': 'ssh_start_failed'}
        except (ValueError, TypeError):
            return {'status': 'unknown'}

    def search(self, device, query, exact=False):
        profile = {'engine': 'winget', 'package_id' if exact else 'query': query, 'scope': 'remote_user'}
        result = self.call(device, profile, 'search', timeout=90)
        if result['status'] != 'found':
            message = PACKAGE_MANAGER_MESSAGES.get(result.get('reason')) or CONNECTION_MESSAGES.get(result.get('reason')) or {
                'package_manager_missing': '대상 PC에서 WinGet 실행 파일을 찾지 못했습니다. PC 준비 도구로 연결 준비를 다시 확인하세요.',
                'authentication_failed': '대상 PC의 SSH 계정·인증 키를 확인하세요.',
                'host_key_failed': '대상 PC의 SSH 호스트 키를 확인하고 연결 정보를 다시 등록하세요.',
                'identity_mismatch': '등록한 PC와 연결된 PC의 장치 정보가 다릅니다. 연결 정보를 확인하세요.',
                'connection_failed': '대상 PC의 주소·네트워크·SSH 서비스를 확인하세요.',
                'configuration_error': '검색에 사용할 PC의 연결 설정을 다시 확인하세요.',
            }.get(result['status'], '검색 결과를 확인하지 못했습니다. 대상 PC의 인터넷 연결과 WinGet 실행 상태를 확인하세요.')
            raise ValueError('프로그램 검색을 마치지 못했습니다. ' + message)
        return result['packages']

    def readiness(self, device, profile):
        value = self.call(device, profile, 'readiness')
        labels = {'ready': '연결·키 인증·장치 UUID·OS·설치 범위 권한 확인. 다운로드와 학생 계정 미검증.',
                  'authentication_failed': 'SSH 키 인증 실패. 계정·공개키 등록을 확인하세요.',
                  'host_key_failed': '호스트 키 불일치 또는 미등록. 관리자가 VM 지문을 직접 확인하세요.',
                  'identity_mismatch': '등록 UUID와 실제 장치가 다릅니다. 설치하지 않습니다.',
                  'permission_failed': '선택한 설치 범위에 필요한 권한이 없습니다.',
                  'configuration_error': '승인 대상·로컬 자격 증명·호스트 주소 설정을 확인하세요.',
                  'package_manager_missing': 'PC 준비 도구에서 프로그램 설치 기능(WinGet)을 준비하세요.',
                  'busy': '진행 중이거나 이전 실행 표시가 남아 있습니다. 관리자 확인 필요.'}
        message = REVIEW_MESSAGES.get(value.get('reason')) or PACKAGE_MANAGER_MESSAGES.get(value.get('reason')) or CONNECTION_MESSAGES.get(value.get('reason')) or labels.get(value['status'], '연결/준비 상태 미확인. 네트워크·서비스·정책을 점검하세요. 전원 상태는 단정할 수 없습니다.')
        if value['status'] == 'ready':
            message += ' 요청한 WinGet 프로그램·버전 조회 확인.' if profile.get('engine') == 'winget' else ' 다른 프로그램의 설치 준비는 설치 시작 시 추가로 점검합니다.'
        return {**value, 'message': message}

    def run(self, device, profile, emit):
        if profile.get('dependencies'):
            return self.bundle(device, profile, emit)
        emit('connection', 'SSH 인증·장치 식별·권한 확인 (최대 45초)')
        ready = self.readiness(device, profile)
        if ready['status'] != 'ready':
            return {'status': 'needs_review' if ready['status'] == 'busy' else 'connection_failed',
                    'reason': ready.get('reason', ready['status']),
                    'message': ready['message'] + ' 이번 작업의 설치 명령은 보내지 않았습니다.'}
        checks = '패키지 ID·설치 목록 버전' if profile.get('engine') == 'winget' else '버전·예제 42·pip'
        if launch_info(profile):
            checks += '·시작 메뉴·PATH'
        emit('preflight', '기존 ' + checks + ' 확인 (최대 45초)')
        probe = self.call(device, profile, 'probe')
        needs_launch = bool(launch_info(profile)) and probe.get('launch_ready') is not True
        if probe['status'] == 'verified' and not needs_launch:
            return {**probe, 'status': 'reused', 'message': '기존 설치 재사용. ' + checks + ' 확인. 학생 계정 사용은 별도 확인.'}
        if probe['status'] in ('invalid', 'verification_failed'):
            return {**probe, 'status': 'verification_failed', 'message': probe.get('message', '기존 전용 경로 검증 실패. 덮어쓰지 않았습니다.')}
        if probe['status'] != 'missing' and not (probe['status'] == 'verified' and needs_launch):
            return {'status': 'needs_review' if probe['status'] == 'busy' else 'connection_failed',
                    'reason': probe.get('reason', probe['status']),
                    'message': (REVIEW_MESSAGES.get(probe.get('reason')) or PACKAGE_MANAGER_MESSAGES.get(probe.get('reason')) or CONNECTION_MESSAGES.get(probe.get('reason')) or '기존 설치 상태를 확인하지 못했습니다.') + ' 이번 작업의 설치 명령은 보내지 않았습니다.'}
        emit('install', '기존 설치의 시작 메뉴·명령 실행 경로 준비' if probe['status'] == 'verified' else '등록한 출처에서 다운로드·설치 요청 (최대 900초, 세부 진행률 미수집)')
        result = self.call(device, profile, 'install', timeout=900)
        emit('verification', checks + ' 결과 확인')
        if result['status'] == 'reboot_required':
            return {**result, 'status': 'needs_review', 'reason': 'reboot_required', 'message': '설치기가 재부팅 필요를 보고했습니다. 자동 재부팅하지 않습니다. 관리자 확인과 재부팅 후 검증 전에는 설치 성공으로 집계하지 않습니다.'}
        if result['status'] in ('installed', 'reused'):
            return {**result, 'message': checks + ' 확인 완료. 학생 계정 사용은 별도 확인.'}
        if result['status'] in ('install_failed', 'verification_failed'):
            return {**result, 'message': result.get('message', '설치 또는 검증 실패. VM 상태를 확인하세요.')}
        emit('reconcile', '응답 불명. 설치를 재전송하지 않고 상태만 별도 조회')
        return self.reconcile(device, profile, emit)

    def reconcile(self, device, profile, emit):
        if profile.get('dependencies'):
            return self.bundle(device, profile, emit, review=True)
        result = self.call(device, profile, 'probe')
        if result['status'] == 'verified' and launch_info(profile) and result.get('launch_ready') is not True:
            return {**result, 'status': 'verification_failed', 'reason': 'launch_failed', 'message': VERIFICATION_MESSAGES['launch_failed']}
        if result['status'] == 'verified':
            return {**result, 'status': 'verified_after_review', 'message': '별도 조회에서 검증 완료. 신규/재사용 구분은 미확정.'}
        if result['status'] == 'missing':
            return {'status': 'not_installed', 'message': '전용 설치 없음·진행 표시 없음 확인. 새 계획 확인 후 재시도 가능.'}
        if result['status'] in ('invalid', 'verification_failed'):
            return {**result, 'status': 'verification_failed', 'message': result.get('message', '진행 표시 없음, 기존 설치 검증 실패. 관리자 점검 필요.')}
        return {'status': 'needs_review', 'reason': result.get('reason', result['status']),
                'message': (REVIEW_MESSAGES.get(result.get('reason')) or PACKAGE_MANAGER_MESSAGES.get(result.get('reason')) or CONNECTION_MESSAGES.get(result.get('reason')) or '설치 진행 여부를 확인하지 못했습니다. 대상 PC의 연결과 설치 진행 상태를 확인해 주세요.') + ' 확인 전까지 다른 프로그램 설치도 보류됩니다.'}

    def bundle(self, device, profile, emit, review=False):
        main = {k: v for k, v in profile.items() if k != 'dependencies'}
        components = []
        success = {'installed', 'reused', 'verified_after_review'}
        for part in [*profile['dependencies'], main]:
            def report(stage, message):
                emit(stage, part['name'] + ': ' + message)
            result = self.reconcile(device, part, report) if review else self.run(device, part, report)
            components.append({**result, 'name': part['name'], 'package_id': part['package_id']})
            if not review and result['status'] not in success:
                return {'status': result['status'], 'reason': result.get('reason', result['status']),
                        'components': components, 'message': part['name'] + ': ' + result['message']}
        # Reconciliation checks every component before releasing the device lock.
        failed = [c for c in components if c['status'] not in success]
        if failed:
            result = next((c for c in failed if c['status'] == 'needs_review'), failed[0])
            return {'status': result['status'], 'reason': result.get('reason', result['status']),
                    'components': components, 'message': result['name'] + ': ' + result['message']}
        status = ('verified_after_review' if review or any(c['status'] == 'verified_after_review' for c in components)
                  else 'installed' if any(c['status'] == 'installed' for c in components) else 'reused')
        return dict(status=status, version=profile['version'], package_id=profile['package_id'],
                    verification='package_inventory', scope=profile['scope'], scope_verified=True,
                    student_verified=False, components=components, launch_ready=components[-1].get('launch_ready') is True,
                    message='JDK 21과 Eclipse의 설치 목록·버전·범위, Eclipse 시작 메뉴·PATH 확인. IDE 실행과 프로젝트 JDK 선택은 별도 확인.')
