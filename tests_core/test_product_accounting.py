"""Current Product accounting, real M1/M2 and controlled stopped runtime."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend((str(ROOT / 'tests'), str(ROOT / 'tests_m7')))
from adp.errors import ADPError
from adp.guard_types import Outcome
from adp.personal_product import PersonalProduct
from adp.personal_product_review import ProductCoordinator
from adp.schema import encode
from personal_product_fixtures import ProductFixture
from test_config import run


class ProductAccountingTests(ProductFixture):
    def setUp(self):
        super().setUp()
        self.choices = replace(self.choices, github_ci=False, seconds=3600)
        self.product_outcome = Outcome.UNKNOWN

    def dispatch(self, request):
        observed = super().dispatch(request)
        if json.loads(request.prompt.split('\n', 1)[1])['purpose'] == 'product':
            approved = self.product_outcome == Outcome.PASS
            observed = replace(observed, result=replace(observed.result, outcome=self.product_outcome,
                approved=approved, criteria=('product',) if approved else (), summary='Controlled actual Product verdict'))
            self.observed[request.id] = observed
        return observed

    def ready_product(self):
        self.product_ready()
        self.create_pr()
        self.assertEqual(self.product.qualified()['status'], 'NOT_REQUIRED')

    def review(self, predecessor=None):
        options = {'reassess_review': predecessor} if predecessor is not None else {}
        proposal = self.product.execution_preview('REVIEW', **options)
        result = self.product.execute('REVIEW', reviewed=proposal['approval'], authorized=True, **options)
        return proposal, result

    def terminal(self, outcome):
        self.ready_product()
        for expected in (1, 2):
            predecessor = self.product.record()['review']
            _, result = self.review(predecessor)
            self.assertEqual((result['status'], result['verdict']['outcome']), ('UNKNOWN', 'UNKNOWN'))
            self.assertIsNone(self.product.correction_feedback(), 'UNKNOWN alone cannot dispatch another Developer')
            worker = self.c.worker(self.product.record()['review'])
            item = self.c.guard._snapshot(self.c.task_id, worker['requirement'])[2]
            self.assertEqual(item['counters']['stalls'], expected)
        self.product_outcome = outcome
        predecessor = self.product.record()['review']
        proposal, result = self.review(predecessor)
        worker = self.c.worker(self.product.record()['review'])
        item = self.c.guard._snapshot(self.c.task_id, worker['requirement'])[2]
        entry = self.product.record()['execution'][-1]
        self.assertEqual((worker['phase'], entry['phase'], item['counters']['stalls']), ('ACCOUNTED', 'COMPLETE', 3))
        self.assertEqual((result['verdict']['outcome'], result['accounting'], result['stopped']), (outcome, 'ACCOUNTED', True))
        self.assertEqual(result['status'], 'PERSONAL_FORENSIC_RECOVERY_UNSUPPORTED')
        self.assertEqual(result['progress_guard'], 'FORENSIC_REQUIRED')
        self.assertEqual(result['receipt'], worker['observation']['receipt'])
        self.assertEqual(result['request_id'], worker['request']['id'])
        self.assertEqual(entry['result']['verdict'], worker['observation']['result'])
        before = self.c.memory.inspect(); requests = len(self.requests); effects = deepcopy(self.http.effects)
        repeated = self.product.execute('REVIEW', reviewed=proposal['approval'], authorized=True, reassess_review=predecessor)
        self.assertEqual(repeated['execution'], 'NOT_REPEATED')
        self.assertEqual(repeated['observation']['verdict'], result['verdict'])
        self.assertEqual(repeated['observation']['progress_guard'], 'FORENSIC_REQUIRED')
        with self.assertRaises(ADPError): self.product.proposed('MERGE', method='merge', delegate=True)
        with self.assertRaises(ADPError): self.product.execution_preview('REVIEW', reassess_review=worker['request']['id'])
        self.now = self.personal.plan['window']['expires_at'] + 1
        status = self.c.status()['product_review']
        self.assertEqual((status['verdict']['outcome'], status['projection'], status['window']), (outcome, 'COMPLETE', 'EXPIRED'))
        self.assertEqual(self.c.memory.inspect(), before)
        self.assertEqual((len(self.requests), self.http.effects), (requests, effects))
        print('ACTUAL_TERMINAL_PRODUCT', json.dumps(result, sort_keys=True), flush=True)

    def test_unknown_at_third_stall_completes_exact_reassessment_and_keeps_stop(self):
        self.terminal(Outcome.UNKNOWN)

    def test_fail_at_terminal_threshold_retains_actual_verdict_and_receipt(self):
        self.terminal(Outcome.FAIL)

    def test_accounted_before_projection_restart_refusals_and_ordinary_pass(self):
        self.product_outcome = Outcome.PASS
        self.ready_product()
        proposal = self.product.execution_preview('REVIEW')
        save = PersonalProduct.save
        def interrupt(flow, row):
            if row['execution'] and row['execution'][-1]['phase'] == 'COMPLETE':
                raise OSError('Controlled interruption before atomic Product projection')
            return save(flow, row)
        with patch.object(PersonalProduct, 'save', interrupt), self.assertRaisesRegex(OSError, 'atomic Product projection'):
            self.product.execute('REVIEW', reviewed=proposal['approval'], authorized=True)
        worker = next(w for w in self.c.workers.records() if w['purpose'] == 'product')
        self.assertEqual(worker['phase'], 'ACCOUNTED')
        self.assertIsNone(self.product.record()['review'])
        self.assertEqual(self.product.record()['execution'][-1]['phase'], 'PREPARED')
        before = self.c.memory.inspect(); requests = len(self.requests); effects = deepcopy(self.http.effects)
        status = self.c.status()['product_review']
        self.assertEqual((status['projection'], status['verdict']['outcome']), ('INCOMPLETE', 'PASS'))
        self.assertEqual(self.c.memory.inspect(), before)
        worker_path = self.c.workers.directory / (worker['request']['id'] + '.json')
        original_worker = worker_path.read_bytes(); original_product = self.product.path.read_bytes()
        changes = {
            'receipt': lambda w: w['observation'].update(receipt='runtime:wrong'),
            'generation': lambda w: w['request'].update(generation=w['request']['generation'] + 1),
            'context': lambda w: w.update(guard_context={'wrong': 'context'}),
            'predecessor': lambda w: w['context'].update(reassessment={'request_id': 'f' * 64}),
            'assignment': lambda w: w['assignment'].update(assignment_id='wrong-assignment'),
            'stop': lambda w: w['observation'].update(stopped=False),
        }
        for name, change in changes.items():
            with self.subTest(mismatch=name):
                altered = deepcopy(worker); change(altered); worker_path.write_bytes(encode(altered, 131072))
                with self.assertRaises(ADPError):
                    self.product.execute('REVIEW', reviewed=proposal['approval'], authorized=True)
                self.assertEqual(self.product.path.read_bytes(), original_product)
                worker_path.write_bytes(original_worker)
        for name in ('execution', 'newer_pointer'):
            altered = self.product.record()
            if name == 'execution': altered['execution'][-1]['reservation']['request_digest'] = 'f' * 64
            else: altered['review'] = 'f' * 64
            self.product.path.write_bytes(encode(altered, 131072))
            with self.subTest(mismatch=name), self.assertRaises(ADPError):
                self.product.execute('REVIEW', reviewed=proposal['approval'], authorized=True)
            self.product.path.write_bytes(original_product)
        self.c = ProductCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        self.product = self.reconnect_product()  # Actual supported restart, no new enrollment.
        result = self.product.execute('REVIEW', reviewed=proposal['approval'], authorized=True)
        self.assertEqual((result['status'], result['verdict']['outcome'], result['accounting']), ('PRODUCT_REVIEWED', 'PASS', 'ACCOUNTED'))
        self.assertEqual(self.product.record()['review'], worker['request']['id'])
        self.assertEqual(self.product.record()['execution'][-1]['phase'], 'COMPLETE')
        self.assertEqual(self.c.memory.inspect(), before)
        self.assertEqual((len(self.requests), self.http.effects), (requests, effects))
        self.product.verify_review()  # Ordinary current approval still authenticates.
        self.now = self.personal.plan['window']['expires_at'] + 1
        repeated = self.product.execute('REVIEW', reviewed=proposal['approval'], authorized=True)
        self.assertEqual(repeated['execution'], 'NOT_REPEATED')
        self.assertEqual(repeated['observation']['verdict']['outcome'], 'PASS')
        self.assertIn({'code': 'WINDOW_EXPIRED'}, repeated['observation']['blockers'])
        self.assertEqual(self.c.memory.inspect(), before)
        self.now = 1000
        # A canonical writer after the base status closed cannot produce a
        # mixed-checkpoint Product append. No extra lifecycle is reconstructed.
        actual_status = self.product.review_status
        def concurrent_writer():
            result = actual_status()
            self.c.memory.add_task('status-probe', self.c.revision())
            return result
        with patch.object(self.product, 'review_status', concurrent_writer):
            self.assertEqual(self.c.status()['status'], 'OBSERVATION_UNAVAILABLE')
        # Read retained evidence after an actual source transition; this models
        # only historical readability, not an authorized correction or approval.
        run(self.personal.feature, 'commit', '--allow-empty', '-m', 'Controlled later source')
        later = run(self.personal.feature, 'rev-parse', 'HEAD')
        self.c.memory.set_revision(self.c.task_id, later)
        row = self.c.record(); row['revision'] = later; self.c.save(row)
        row = self.product.record(); row['review'] = None; self.product.save(row)
        historical = self.c.status()['product_review']
        self.assertEqual((historical['verdict']['outcome'], historical['source_relation'], historical['projection']),
            ('PASS', 'HISTORICAL', 'HISTORICAL'))
        self.c.memory.handoff()
        released = self.c.status()
        self.assertEqual(released['status'], 'OWNER_NOT_ACTIVE')
        self.assertEqual(released['product_review']['reason'], 'OWNER_NOT_ACTIVE')

    def test_notrun_retains_worker_verdict_m1_unknown_and_actual_m2_notrun(self):
        self.product_outcome = Outcome.NOTRUN
        self.ready_product()
        proposal, result = self.review()
        worker = self.c.worker(self.product.record()['review'])
        current = self.c.memory.inspect()
        task = current['tasks'][worker['assignment']['task_key']]
        assignment = task['assignments'][worker['assignment']['assignment_id']]
        guard = self.c.guard._snapshot(self.c.task_id, worker['requirement'])[2]
        self.assertEqual((result['status'], result['verdict']['outcome'], result['accounting']), ('UNKNOWN', 'NOTRUN', 'ACCOUNTED'))
        self.assertEqual(assignment['result']['outcome'], 'UNKNOWN')
        self.assertEqual(guard['last']['observation']['outcome'], 'NOTRUN')
        self.assertEqual(self.product.record()['execution'][-1]['phase'], 'COMPLETE')
        self.assertIsNone(self.product.correction_feedback())
        self.assertEqual(self.product.execute('REVIEW', reviewed=proposal['approval'], authorized=True)['execution'], 'NOT_REPEATED')
        self.assertEqual(self.c.memory.inspect(), current)

    def test_expired_unaccounted_stopped_work_is_not_completed_by_observation(self):
        self.ready_product()
        proposal = self.product.execution_preview('REVIEW')
        with patch.object(self.c.workers, 'finish', side_effect=OSError('Controlled pre-accounting stop')):
            with self.assertRaisesRegex(OSError, 'pre-accounting'):
                self.product.execute('REVIEW', reviewed=proposal['approval'], authorized=True)
        self.now = self.personal.plan['window']['expires_at'] + 1
        before = self.c.memory.inspect(); raw = self.product.path.read_bytes(); requests = len(self.requests)
        with self.assertRaises(ADPError):
            self.product.execute('REVIEW', reviewed=proposal['approval'], authorized=True)
        self.assertEqual(self.c.status()['product_review']['status'], 'UNACCOUNTED')
        self.assertEqual(self.product.path.read_bytes(), raw)
        self.assertEqual((self.c.memory.inspect(), len(self.requests)), (before, requests))


if __name__ == '__main__':
    unittest.main()
