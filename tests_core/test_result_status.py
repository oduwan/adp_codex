"""Read-only result views use actual runtime/M1 facts, never future permission."""
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

from adp.guard_types import Outcome
from adp.execution_types import RuntimeStatus
from adp.personal_result import controller_result
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import PersonalBlocked
from adp.schema import encode
from adp.storage import atomic
from personal_fixtures import PersonalFixture
from test_config import snapshot
import test_result_projection as projection


class ResultStatusTests(PersonalFixture):
    enroll = projection.ResultProjectionTests.enroll
    dispatch = projection.ResultProjectionTests.dispatch
    interrupted = projection.ResultProjectionTests.interrupted

    def test_controller_distinguishes_bound_active_worker_from_mismatched_runtime(self):
        """A current submitted Worker can be active; a foreign runtime receipt leaves stop unknown."""
        self.purpose, self.outcome = 'develop', Outcome.PASS
        self.enroll()
        dispatch = self.runtime.dispatch
        observed = []
        def capture(request, **kwargs):
            completed = dispatch(request, **kwargs)
            if not observed:
                running = replace(completed, status=RuntimeStatus.RUNNING, result=None, stopped=False)
                for actual in (running, replace(running, request_digest='f' * 64)):
                    self.observed[request.id] = actual
                    result = self.c.status()
                    observed.append(controller_result({"status": "OBSERVED", "result": result,
                        "approval": None, "blockers": []}, 0, 0, 0, 0))
                self.observed[request.id] = completed
            return completed
        with patch.object(self.runtime, 'dispatch', side_effect=capture):
            _, approved = self.c.invocation()
            self.assertEqual(self.c.run(reviewed=approved, authorized=True)['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual((observed[0]['foreground'], observed[0]['next_step']), ('WORKER_ACTIVE', 'WAIT_FOR_SAME_INVOCATION'))
        self.assertEqual((observed[1]['foreground'], observed[1]['stop']), ('UNKNOWN', 'UNKNOWN'))

    def test_pending_expired_and_changed_contract_preserve_actual_result_without_writes(self):
        worker = self.interrupted()
        identifier = worker['request']['id']
        before, canonical, requests = snapshot(self.base), self.c.memory.inspect(), len(self.requests)
        cold = PersonalCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        for controller in (self.c, cold):
            for _ in range(2):
                result = controller.status()
                actual = next(w for w in result['workers'] if w['request_id'] == identifier)
                self.assertEqual((actual['verdict']['outcome'], actual['accounting'], actual['projection']),
                    ('PASS', 'ACCOUNTED', 'PENDING'))
                self.assertEqual(result['permission']['next_action'], 'RECONCILE_ORIGINAL_RESULT')
                self.assertEqual(actual['permission_to_continue'], 'NOT_GRANTED_BY_RESULT')
        self.assertEqual(snapshot(self.base), before)
        self.c.worker_accounted(worker)
        _, token = self.c.invocation()
        stop_error = PersonalBlocked('WORKER_STOP_UNCONFIRMED', 'Controlled original stop observation failure')
        with patch.object(self.c, '_run', return_value={'status':'STOPPED'}), patch.object(self.c, 'stop_workers', side_effect=stop_error):
            with self.assertRaises(PersonalBlocked) as refused:
                self.c.run(reviewed=token, authorized=True)
        self.assertIs(refused.exception, stop_error)
        retained = next(w for w in refused.exception.known_result['workers'] if w['request_id'] == identifier)
        self.assertEqual((retained['verdict']['outcome'], retained['accounting']), ('PASS', 'ACCOUNTED'))
        self.transport.api.responses[self.prefix + '/issues/1'].body['body'] += ' Changed acceptance at the same SHA.'
        with self.assertRaises(PersonalBlocked): self.c.fresh(_reconcile=True)
        self.now = self.personal.plan['window']['expires_at'] + 1
        before = snapshot(self.base)
        result = self.c.status()
        actual = next(w for w in result['workers'] if w['request_id'] == identifier)
        self.assertEqual((result['status'], actual['verdict']['outcome'], actual['projection']),
            ('WINDOW_EXPIRED', 'PASS', 'HISTORICAL'))
        self.assertEqual(actual['applicability']['contract'], 'DIFFERENT_LAST_OBSERVED_REQUIREMENTS')
        self.assertIn('WORK_CONTRACT_CHANGED', result['permission']['native_blockers'])
        self.assertEqual(result['permission']['next_action'], 'REASSESS_CURRENT_REQUIREMENTS')
        self.assertEqual(result['permission']['status'], 'NOT_GRANTED_BY_STATUS')
        summary = controller_result({"status": "OBSERVED", "result": result,
            "approval": None, "blockers": []}, 0, 0, 0, 0)
        self.assertEqual((summary['status'], summary['blocker'], summary['next_step']),
            ('WINDOW_EXPIRED', 'WINDOW_EXPIRED', 'REASSESS_CURRENT_REQUIREMENTS'))
        self.assertIsNone(summary['action'])
        self.assertEqual(snapshot(self.base), before)
        self.assertEqual((self.c.memory.inspect(), len(self.requests)), (canonical, requests))

    def test_retained_v6_role_context_reconstructs_after_template_change(self):
        self.purpose, self.outcome = 'develop', Outcome.PASS
        self.enroll()
        build = self.c.context
        def legacy(purpose, **kwargs):
            kwargs.setdefault('_worker', {'purpose':purpose, 'context':{'prompt_version':6}})
            return build(purpose, **kwargs)
        with patch.object(self.c, 'context', side_effect=legacy):
            _, token = self.c.invocation()
            result = self.c.run(reviewed=token, authorized=True)
        self.assertEqual(result['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        self.c.original_approval()
        self.c.verify_local_review()
        self.assertTrue(all(w['context']['prompt_version'] == 6 and 'contract_policy' not in w['context']
            for w in self.c.workers.records()))
        self.assertEqual(len(self.requests), 4)
        before = snapshot(self.base)
        self.c.status()
        self.assertEqual(snapshot(self.base), before)

    def test_conflicting_retained_runtime_and_delivery_facts_never_claim_accounted_verdict(self):
        worker = self.interrupted()
        identifier = worker['request']['id']
        path = self.c.workers.directory / (identifier + '.json')
        damaged = deepcopy(worker)
        damaged['observation']['result'].update(outcome='FAIL', summary='Controlled retained-record corruption')
        atomic(path, encode(damaged))
        before, canonical, requests = snapshot(self.base), self.c.memory.inspect(), len(self.requests)
        cold = PersonalCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        result = cold.status()
        actual = next(w for w in result['workers'] if w['request_id'] == identifier)
        self.assertIsNone(actual['verdict'])
        self.assertEqual((actual['retained_outcome'], actual['observed_outcome'], actual['delivery_outcome']), ('FAIL', 'PASS', 'PASS'))
        self.assertEqual((actual['evidence_status'], actual['accounting'], actual['projection']),
            ('RUNTIME_RECORD_CONFLICT', 'UNSETTLED', 'PENDING_RECORD_RECONCILIATION'))
        self.assertEqual(result['permission']['next_action'], 'RECONCILE_ORIGINAL_RESULT')
        self.assertEqual(snapshot(self.base), before)
        self.assertEqual((self.c.memory.inspect(), len(self.requests)), (canonical, requests))
