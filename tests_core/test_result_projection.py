"""One original stopped/accounted result; actual M1/M2, synthetic Worker runtime."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import json
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend((str(ROOT / 'tests'), str(ROOT / 'tests_m7')))
import test_personal_execution as existing
from personal_fixtures import PersonalFixture
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.guard_types import Outcome
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import PersonalBlocked
from adp.schema import key
from adp.storage import atomic


class Interrupted(Exception):
    pass


class ResultProjectionTests(PersonalFixture):
    enroll = existing.PersonalExecutionTests.enroll

    def dispatch(self, request):
        observed = existing.PersonalExecutionTests.dispatch(self, request)
        purpose = json.loads(request.prompt.split('\n', 1)[1])['purpose']
        if purpose == self.purpose:
            result = replace(observed.result, outcome=self.outcome,
                approved=self.purpose == 'code' and self.outcome == Outcome.PASS,
                criteria=(('foreign',) if getattr(self, 'foreign_code', False) else ('code',)) if self.purpose == 'code' and self.outcome == Outcome.PASS else ())
            observed = replace(observed, result=result)
            self.observed[request.id] = observed
        return observed

    def interrupted(self, purpose='develop', outcome=Outcome.PASS, *, after=False):
        self.purpose, self.outcome = purpose, outcome
        self.enroll()
        original = self.c.worker_accounted
        captured = []
        def stop(worker):
            if worker['purpose'] == purpose:
                captured.append(deepcopy(worker))
                if after:
                    original(worker)
                raise Interrupted('Original accounted result; controlled projection interruption')
            return original(worker)
        _, reviewed = self.c.invocation()
        with patch.object(self.c, 'worker_accounted', side_effect=stop), self.assertRaises(Interrupted):
            self.c.run(reviewed=reviewed, authorized=True)
        self.assertEqual(len(captured), 1)
        worker = captured[0]
        self.assertEqual(worker['phase'], 'ACCOUNTED')
        self.assertTrue(worker['observation']['stopped'])
        return worker

    def project_once(self, purpose, outcome):
        worker = self.interrupted(purpose, outcome)
        canonical, requests = self.c.memory.inspect(), len(self.requests)
        with patch('adp.personal_runner.atomic', wraps=atomic) as writes:
            self.c.worker_accounted(worker)
            self.assertEqual(writes.call_count, 1)
            self.c.worker_accounted(worker)
            self.assertEqual(writes.call_count, 1)
        row = self.c.record()
        expected = 'STAGE' if purpose == 'develop' and outcome == Outcome.PASS else 'CHECKS' if outcome == Outcome.PASS else 'DEVELOP'
        self.assertEqual(row['phase'], expected)
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(len(self.requests), requests)
        self.assertEqual(len(row['feedback']), 0 if outcome == Outcome.PASS else 1)
        cold = PersonalCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        with patch('adp.personal_runner.atomic', wraps=atomic) as writes:
            cold.worker_accounted(worker)
            cold.status(); cold.status()
            self.assertEqual(writes.call_count, 0)
        self.assertEqual(cold.record(), row)
        self.assertEqual(self.c.memory.inspect(), canonical)
        return worker

    def test_developer_pass_projects_once_and_cold_read_never_rewinds(self):
        self.project_once('develop', Outcome.PASS)

    def test_developer_fail_feedback_once(self):
        self.project_once('develop', Outcome.FAIL)

    def test_developer_unknown_feedback_once(self):
        self.project_once('develop', Outcome.UNKNOWN)

    def test_notrun_retains_raw_receipt_unknown_delivery_and_original_limits(self):
        worker = self.project_once('develop', Outcome.NOTRUN)
        task = self.c.memory.inspect()['tasks'][key(self.c.task_id)]
        assignment = task['assignments'][worker['assignment']['assignment_id']]
        self.assertEqual(assignment['result']['outcome'], Outcome.UNKNOWN)
        self.assertEqual(worker['observation']['result']['outcome'], Outcome.NOTRUN)
        self.assertFalse(worker['observation']['result']['approved'])
        item = self.c.guard._snapshot(self.c.task_id, worker['requirement'])[2]
        self.assertEqual(item['last']['observation']['outcome'], Outcome.NOTRUN)
        self.assertIsNone(item['last']['observation']['progress'])
        self.assertEqual(item['last']['observation']['evidence'], [worker['observation']['receipt']])

    def test_code_pass_projects_once(self):
        self.project_once('code', Outcome.PASS)

    def test_code_rejection_projects_feedback_once(self):
        self.project_once('code', Outcome.FAIL)

    def test_expiry_after_accounting_preserves_projection_without_next_permission(self):
        worker = self.interrupted()
        canonical, requests = self.c.memory.inspect(), len(self.requests)
        self.now = self.personal.plan['window']['expires_at'] + 1
        self.c.worker_accounted(worker)
        self.assertEqual(self.c.record()['phase'], 'STAGE')
        current = self.c.status()
        self.assertEqual(current['status'], 'WINDOW_EXPIRED')
        actual = next(r for r in current['workers'] if r['request_id'] == worker['request']['id'])
        self.assertEqual((actual['verdict']['outcome'], actual['accounting'], actual['projection']), ('PASS', 'ACCOUNTED', 'RECORDED'))
        self.assertEqual(actual['permission_to_continue'], 'NOT_GRANTED_BY_RESULT')
        with self.assertRaises(ADPError):
            self.c.invocation()
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(len(self.requests), requests)

    def test_after_projection_return_interruption_replays_no_save(self):
        worker = self.interrupted(after=True)
        row, state = self.c.record(), self.c.memory.inspect()
        with patch('adp.personal_runner.atomic', wraps=atomic) as writes:
            self.c.worker_accounted(worker)
            self.assertEqual(writes.call_count, 0)
        self.assertEqual(self.c.record(), row)
        self.assertEqual(self.c.memory.inspect(), state)

    def test_original_accounting_precedes_changed_current_contract_reassessment(self):
        worker = self.interrupted()
        state, requests = self.c.memory.inspect(), len(self.requests)
        original = self.transport.api.responses[self.prefix + '/issues/1'].body
        original['body'] += ' Relevant changed acceptance.'
        with self.assertRaises(PersonalBlocked) as changed:
            self.c._run()
        self.assertEqual(changed.exception.reason, 'CONTRACT_JUDGMENT_BUDGET_EXHAUSTED')
        self.assertEqual(self.c.record()['developer'], worker['request']['id'])
        self.assertEqual(self.c.record()['contract'], worker['context']['original'])
        self.assertEqual(self.c.memory.inspect(), state)
        self.assertEqual(len(self.requests), requests)

    def test_wrong_witness_assignment_context_stop_and_source_refuse_projection(self):
        worker = self.interrupted()
        row, state = self.c.record(), self.c.memory.inspect()
        for field in ('contract', 'assignment', 'context', 'stop', 'predecessor'):
            wrong = deepcopy(worker)
            if field == 'contract': wrong['context']['original']['body'] += ' wrong'
            elif field == 'assignment': wrong['assignment']['assignment_id'] = 'another'
            elif field == 'context': wrong['observation']['context_id'] = 'another'
            elif field == 'stop': wrong['observation']['stopped'] = False
            else: wrong['context']['development_attempt']['predecessor'] = 'another'
            with self.subTest(field=field), self.assertRaises(ADPError):
                self.c.worker_accounted(wrong)
            self.assertEqual(self.c.record(), row)
        cold = PersonalCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        with patch.object(self.runtime, 'observe', return_value=replace(self.observed[worker['request']['id']], stopped=False)), self.assertRaises(ADPError):
            cold.worker_accounted(worker)
        self.assertEqual(self.c.record(), row)
        product = self.personal.feature / 'product'
        content = product.read_text()
        product.write_text(content + ' wrong source')
        with self.assertRaises(ADPError):
            self.c.worker_accounted(worker)
        self.assertEqual(self.c.record(), row)
        self.assertEqual(self.c.memory.inspect(), state)
        product.write_text(content)
        # Visit another actual source identity in canonical history, then the
        # same SHA again: its newer iteration must not adopt the old result.
        import subprocess
        original_sha = worker['request']['revision']
        tree = subprocess.check_output(['git', '-C', str(self.personal.feature), 'rev-parse', original_sha + '^{tree}'], text=True).strip()
        other = subprocess.check_output(['git', '-C', str(self.personal.feature), 'commit-tree', tree, '-p', original_sha, '-m', 'Controlled other source identity'], text=True).strip()
        self.c.memory.set_revision(self.c.task_id, other)
        self.c.memory.set_revision(self.c.task_id, original_sha)
        later_iteration = self.c.memory.inspect()
        with self.assertRaises(ADPError):
            self.c.worker_accounted(worker)
        self.assertEqual(self.c.record(), row)
        self.assertEqual(self.c.memory.inspect(), later_iteration)
        self.c.memory.handoff()
        self.c.memory.claim('controlled-new-generation')
        next_owner = self.c.memory.inspect()
        self.assertGreater(next_owner['state']['generation'], worker['request']['generation'])
        with self.assertRaises(ADPError):
            self.c.worker_accounted(worker)
        self.assertEqual(self.c.record(), row)
        self.assertEqual(self.c.memory.inspect(), next_owner)

    def test_exact_code_purpose_is_required_on_actual_accounted_result(self):
        self.foreign_code = True
        worker = self.interrupted('code', Outcome.PASS)
        state, row = self.c.memory.inspect(), self.c.record()
        with self.assertRaises(PersonalBlocked) as refusal:
            self.c.worker_accounted(worker)
        self.assertEqual(refusal.exception.subreason, 'REVIEW_PURPOSE_MISMATCH')
        self.assertEqual(self.c.record(), row)
        self.assertEqual(self.c.memory.inspect(), state)
