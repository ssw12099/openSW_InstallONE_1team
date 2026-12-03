"""Deterministic demonstration outcomes; no network or installation involved."""
import unittest
import copy
from installone.ai import mock_result
from installone.executors import MockExecutor
from installone.models import profile_data


class MockTests(unittest.TestCase):
    def support(self, question, job):
        return mock_result([{'role':'user', 'content':question}], {'job':job}).question

    def support_job(self):
        return {'mode':'mock', 'profile':{'id':'python-lab','version':'3.14.7','scope':'machine'}, 'results':[
            {'seat':1,'status':'mock_installed'}, {'seat':2,'status':'mock_reused'},
            {'seat':3,'status':'connection_failed'},
            {'seat':4,'status':'not_installed','timeline':[{'stage':'verification_failed'},{'stage':'reconcile'},{'stage':'not_installed'}]}],
            'recent_jobs':[], 'later_results':[]}

    def test_support_buttons_have_distinct_purposes_and_respect_completed_recheck(self):
        job = self.support_job()
        original = copy.deepcopy(job)
        answers = [self.support(q, job) for q in (
            '현재 결과와 실패 원인을 분석하고 다음에 할 일 한 가지만 알려줘.',
            '안 된 PC를 해결하려면 지금 무엇부터 확인해야 해?',
            '최근 작업과 비교해서 비슷한 증상이라도 원인이 다른 경우를 구분해줘.',
            'FAQ 초안을 작성해줘.')]
        self.assertEqual(len(set(answers)), 4)
        self.assertIn('3번 PC: 연결 실패', answers[0])
        self.assertIn('기록만으로 알 수 없습니다', answers[0])
        self.assertIn('4번은 이미 재확인했고', answers[1])
        self.assertIn('3번의 ‘다시 확인’', answers[1])
        self.assertNotIn('4번의 작업 결과에서', answers[1])
        self.assertIn('비교할 이전 작업 기록이 없습니다', answers[2])
        for section in ('증상:', '확인된 근거:', '가능한 원인:', '확인 순서:', '해결 확인 기준:'):
            self.assertIn(section, answers[3])
        self.assertEqual(job, original)

    def test_latest_compatible_recovery_changes_advice_and_comparison_uses_history(self):
        job = self.support_job()
        job['results'] = [{'seat':4,'status':'not_installed','registered_target_matches':True}]
        job['recent_jobs'] = [{'profile':job['profile'], 'results':[{'seat':4,'status':'verification_failed'}]}]
        comparison = self.support('최근 작업과 비교해줘', job)
        self.assertIn('4번: 설치 검증 실패 → 재확인 결과 설치 없음', comparison)
        later = {'seat':4,'status':'mock_reused','same_profile':True,'same_connection':True}
        job['later_results'] = [later]
        self.assertIn('추가 조치가 필요한 실패가 없습니다', self.support('지금 무엇부터 해야 해?', job))
        self.assertNotIn('새 설치 계획', self.support('지금 무엇부터 해야 해?', job))
        for flag in ('same_profile', 'same_connection'):
            job['later_results'] = [{**later, flag:False}]
            self.assertIn('새 설치 계획', self.support('지금 무엇부터 해야 해?', job))

    def test_support_covers_pending_work_and_does_not_invent_failures_or_comparisons(self):
        job = self.support_job()
        job['results'] = [{'seat':1,'status':'running'}]
        self.assertIn('기다려 주세요', self.support('지금 무엇부터 해야 해?', job))
        job['results'][0]['status'] = 'mock_installed'
        self.assertIn('조치가 필요한 설치 실패가 없습니다', self.support('FAQ 초안 작성', job))
        job['recent_jobs'] = [{'profile':{**job['profile'],'version':'3.12.10'},'results':[]}]
        self.assertIn('같은 조건으로 비교하기 어렵습니다', self.support('최근 작업 비교', job))
        job['mode'] = 'ssh'
        self.assertIn('실제 HaiGPT 모드', self.support('원인을 분석해줘', job))

    def test_default_scenarios_stop_at_their_actual_stage(self):
        executor = MockExecutor()
        outcomes = []
        for seat in range(1, 5):
            events = []
            result = executor.run({'seat': seat}, profile_data(), lambda stage, message: events.append(stage))
            outcomes.append(result['status'])
            if seat in (2, 3):
                self.assertNotIn('install', events)
            if seat == 3:
                self.assertEqual(events, ['connection'])
                self.assertEqual(executor.readiness({'seat': seat}, profile_data())['status'], 'connection_failed')
            if seat in (3, 4):
                self.assertFalse({'version', 'example', 'pip', 'launch_ready'} & result.keys())
        self.assertEqual(outcomes, ['mock_installed', 'mock_reused', 'connection_failed', 'verification_failed'])

    def test_explicit_fixtures_do_not_inherit_the_demo_failures(self):
        executor = MockExecutor({})
        for seat in range(1, 5):
            self.assertEqual(executor.run({'seat': seat}, profile_data(), lambda *args: None)['status'], 'mock_installed')
