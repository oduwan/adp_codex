"""Current Product accounting, real M1/M2 and controlled stopped runtime."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend((str(ROOT / 'tests'), str(ROOT / 'tests_m7')))
from adp.errors import ADPError
from adp.guard_types import Outcome
from adp.personal_product import PersonalProduct
from adp.personal_product_review import ProductCoordinator
from adp.personal_storage import PersonalBlocked
from adp.schema import encode
from personal_product_fixtures import ProductFixture
from test_config import run
from personal_ci_diagnostic import stage1_operations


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

    @contextmanager
    def close_pr_during_accounting(self, entry, worker):
        prefix = self.http.target.api + '/pulls'
        identity = self.product.record()['pull']
        pull, = [item for item in self.http.pulls if str(item['id']) == identity['id']]
        source = self.product.target.owner + ':' + self.product.target.branch
        request = self.http.request
        execute = self.product._execute_selected
        roles = self.c.workers.role_usage()
        requests = len(self.requests)
        observations = []
        observing = False

        def execute_selected(operation, selected, *args, **kwargs):
            nonlocal observing
            self.assertEqual((operation, selected), ('REVIEW', entry))
            observing = True
            try:
                return execute(operation, selected, *args, **kwargs)
            finally:
                observing = False

        def observe(method, path, body, **kwargs):
            response = request(method, path, body, **kwargs)
            if not observing or method != 'GET':
                return response
            if path == prefix + '/' + str(identity['number']):
                item = json.loads(response.body)
                self.assertEqual((response.status, item), (200, pull))
                self.assertEqual((item['node_id'], item['state'], item['head']['sha']),
                    (identity['node_id'], 'open', entry['view']['revision']))
                observations.append('open')
                pull['state'] = 'closed'
            elif observations == ['open']:
                route = urlsplit(path)
                if route.path != prefix or parse_qs(route.query).get('head') != [source]:
                    return response
                self.assertEqual((response.status, json.loads(response.body)), (200, [pull]))
                self.assertEqual(pull['state'], 'closed')
                observations.append('closed')
            else:
                return response
            self.assertEqual(self.product.record()['execution'][-1], entry)
            self.assertEqual(self.c.worker(worker['request']['id']), worker)
            self.assertEqual((len(self.requests), self.c.workers.role_usage()), (requests, roles))
            return response

        try:
            with patch.object(self.product, '_execute_selected', side_effect=execute_selected), \
                    patch.object(self.http, 'request', side_effect=observe):
                yield
        finally:
            pull['state'] = 'open'
        self.assertEqual(observations, ['open', 'closed'])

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
        from adp.personal_runner import AdvanceSelection
        with patch.object(self.c, '_advance_proposal', side_effect=ADPError('Controlled later permission refusal')):
            with self.assertRaises(ADPError) as refused:
                self.c.advance(AdvanceSelection(('REVIEW',), stop_after='REVIEW'), reviewed='old-approval', authorized=True)
        known = refused.exception.known_result['product_review']
        self.assertEqual((known['verdict']['outcome'], known['projection'], known['window']), ('PASS', 'COMPLETE', 'EXPIRED'))
        self.assertEqual((len(self.requests), self.http.effects, self.c.memory.inspect()), (requests, effects, before))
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
        self.assertEqual(released['product_review']['retained_worker']['verdict']['outcome'], 'PASS')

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

    @stage1_operations
    def test_current_reassessment_active_projection_restart_and_historical_retention(self):
        # Minimal supported CI-off preparation, not a reconstruction of the
        # legacy compound REQUIRED-CI/history prefix. No acceptance is seeded.
        self.ready_product()
        old_proposal, result = self.review()
        old = self.c.worker(self.product.record()['review'])
        old_path = self.c.workers.directory / (old['request']['id'] + '.json')
        old_bytes = old_path.read_bytes()
        old_source = self.c.revision()
        self.assertEqual((result['verdict']['outcome'], old['phase']), ('UNKNOWN', 'ACCOUNTED'))
        self.assertEqual(self.product.record()['execution'][-1]['phase'], 'COMPLETE')
        self.assertEqual(result['receipt'], old['observation']['receipt'])
        accepted = self.c.memory.inspect()['tasks'][old['assignment']['task_key']]['assignments'][old['assignment']['assignment_id']]
        self.assertEqual((accepted['status'], accepted['result']), ('accepted', self.c.workers.result(old)))
        self.assertIsNone(self.product.correction_feedback())
        self.product_outcome = Outcome.PASS
        selected = self.product.execution_preview('REVIEW', reassess_review=old['request']['id'])
        options = dict(reviewed=selected['approval'], authorized=True, reassess_review=old['request']['id'])
        with patch.object(self.c.workers, 'finish', side_effect=OSError('Controlled original stopped-before-accounting')):
            with self.assertRaisesRegex(OSError, 'stopped-before-accounting'):
                self.product.execute('REVIEW', **options)
        entry = self.product.record()['execution'][-1]
        new = self.c.worker(entry['reservation']['request_id'])
        self.assertEqual(new['phase'], 'STOPPED')
        self.assertEqual(new['request']['revision'], old_source)
        self.assertEqual(new['context']['reassessment']['request_id'], old['request']['id'])
        self.assertEqual(new['context']['reassessment']['receipt'], old['observation']['receipt'])
        self.assertNotEqual(new['observation']['context_id'], old['observation']['context_id'])
        before = self.c.memory.inspect(); requests = len(self.requests); effects = deepcopy(self.http.effects)
        pending = before['tasks'][new['assignment']['task_key']]['assignments'][new['assignment']['assignment_id']]
        item = self.c.guard._snapshot(self.c.task_id, new['requirement'])[2]
        self.assertEqual(pending['status'], 'pending')
        self.assertEqual(item['active']['id'], new['permit']['token'])
        self.assertEqual(item['active']['context'], new['guard_context'])
        retained = self.product.execute('REVIEW', reviewed=old_proposal['approval'], authorized=True)
        self.assertEqual(retained['execution'], 'NOT_REPEATED')
        self.assertEqual((retained['observation']['verdict']['outcome'], retained['observation']['accounting'],
            retained['observation']['execution_completion']), ('UNKNOWN', 'ACCOUNTED', 'COMPLETE'))
        self.assertEqual(retained['observation']['progress_guard'], 'FORENSIC_REQUIRED')
        self.assertEqual(retained['observation']['blockers'][0]['subreason'], 'ACTIVE_RESERVATION')
        self.assertEqual((self.c.memory.inspect(), len(self.requests), self.http.effects), (before, requests, effects))
        save = PersonalProduct.save
        def interrupt(flow, row):
            candidate = row['execution'][-1]
            if candidate['approval'] == selected['approval'] and candidate['phase'] == 'COMPLETE':
                raise OSError('Controlled after-accounting before atomic projection')
            return save(flow, row)
        with self.close_pr_during_accounting(entry, new):
            with patch.object(PersonalProduct, 'save', interrupt), self.assertRaisesRegex(OSError, 'atomic projection'):
                self.product.execute('REVIEW', **options)
        new = self.c.worker(new['request']['id'])
        entry = self.product.record()['execution'][-1]
        self.assertEqual((new['phase'], entry['phase'], entry['result']), ('ACCOUNTED', 'PREPARED', None))
        self.assertEqual(self.product.record()['review'], old['request']['id'])
        item = self.c.guard._snapshot(self.c.task_id, new['requirement'])[2]
        self.assertIsNone(item['active'])
        self.assertEqual(item['last']['observation']['evidence'], [new['observation']['receipt']])
        self.assertEqual(item['last']['context'], new['guard_context'])
        before = self.c.memory.inspect(); private = self.product.path.read_bytes()
        status = self.c.status()['product_review']
        self.assertEqual((status['projection'], status['verdict']['outcome']), ('INCOMPLETE', 'PASS'))
        self.assertEqual((self.c.memory.inspect(), self.product.path.read_bytes()), (before, private))
        self.c = ProductCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        self.product = self.reconnect_product()
        result = self.product.execute('REVIEW', **options)  # Actual cold original-operation restart.
        entry = self.product.record()['execution'][-1]
        self.assertEqual((result['status'], entry['phase'], self.product.record()['review']),
            ('PRODUCT_REVIEWED', 'COMPLETE', new['request']['id']))
        self.assertEqual((result['verdict'], result['receipt']), (new['observation']['result'], new['observation']['receipt']))
        self.assertEqual(entry['reservation'], self.product.review_binding(new))
        self.assertEqual(entry['view']['reassessment']['request_id'], old['request']['id'])
        self.assertEqual((self.c.memory.inspect(), len(self.requests), self.http.effects), (before, requests, effects))
        self.assertEqual(old_path.read_bytes(), old_bytes)
        self.assertEqual(self.product.verify_review()['request']['id'], new['request']['id'])
        repeated = self.product.execute('REVIEW', **options)
        self.assertEqual(repeated['execution'], 'NOT_REPEATED')
        self.assertEqual(repeated['observation']['verdict'], new['observation']['result'])
        default = self.product.execution_preview('REVIEW')
        self.assertEqual(self.product.execute('REVIEW', reviewed=default['approval'], authorized=True)['status'], 'PRODUCT_REVIEWED')
        self.assertEqual((self.c.memory.inspect(), len(self.requests), self.http.effects), (before, requests, effects))
        execution = self.product.record()['execution']
        self.assertNotIn(default['approval'], [entry['approval'] for entry in execution])
        self.assertEqual((execution[-1]['phase'], execution[-1]['approval'], execution[-1]['reservation']),
            ('COMPLETE', selected['approval'], self.product.review_binding(new)))
        self.assertEqual(old_path.read_bytes(), old_bytes)
        run(self.personal.feature, 'commit', '--allow-empty', '-m', 'Controlled later source')
        later = run(self.personal.feature, 'rev-parse', 'HEAD')
        self.c.memory.set_revision(self.c.task_id, later)
        row = self.c.record(); row['revision'] = later; self.c.save(row)
        row = self.product.record(); row['review'] = None; self.product.save(row)
        before = self.c.memory.inspect(); private = self.product.path.read_bytes()
        # A prospective default answer has no retained execution to observe after a source change.
        with self.assertRaises(PersonalBlocked) as blocked:
            self.product.execute('REVIEW', reviewed=default['approval'], authorized=True)
        self.assertEqual(blocked.exception.reason, 'LOCAL_SOURCE_OR_REVIEW_CHANGED')
        self.assertEqual((self.c.memory.inspect(), self.product.path.read_bytes(), len(self.requests), self.http.effects),
            (before, private, requests, effects))
        historical = self.product.execute('REVIEW', **options)
        self.assertEqual(historical['execution'], 'NOT_REPEATED')
        self.assertEqual(historical['observation']['verdict'], new['observation']['result'])
        self.assertEqual(historical['observation']['receipt'], new['observation']['receipt'])
        self.assertIn({'code': 'SOURCE_CHANGED'}, historical['observation']['blockers'])
        self.assertEqual(historical['observation']['permission_to_continue'], 'NOT_GRANTED_BY_RESULT')
        status = self.product.review_status()
        self.assertEqual((status['source_relation'], status['projection']), ('HISTORICAL', 'HISTORICAL'))
        with self.assertRaises(ADPError): self.product.verify_review()
        self.assertEqual((self.c.memory.inspect(), self.product.path.read_bytes(), len(self.requests), self.http.effects),
            (before, private, requests, effects))
        self.assertEqual(old_path.read_bytes(), old_bytes)
        print('ACTUAL_CURRENT_REASSESSMENT', json.dumps({'old': old['request']['id'], 'new': new['request']['id'],
            'source': old_source, 'historical_source': later, 'requests': requests, 'old_verdict': old['observation']['result'],
            'new_verdict': new['observation']['result'], 'retained': historical}, sort_keys=True), flush=True)

    def test_submitted_review_with_native_stop_accounts_while_pr_inventory_changes(self):
        self.product_outcome = Outcome.PASS
        self.ready_product()
        proposal = self.product.execution_preview('REVIEW')
        options = dict(reviewed=proposal['approval'], authorized=True)
        save_worker = self.c.workers.save

        def interrupt(worker):
            if worker['purpose'] == 'product' and worker['phase'] == 'STOPPED':
                raise OSError('Controlled original native stop before Worker save')
            return save_worker(worker)

        with patch.object(self.c.workers, 'save', side_effect=interrupt):
            with self.assertRaisesRegex(OSError, 'native stop before Worker save'):
                self.product.execute('REVIEW', **options)
        entry = self.product.record()['execution'][-1]
        worker = self.c.worker(entry['reservation']['request_id'])
        identifier = worker['request']['id']
        self.assertEqual((entry['phase'], worker['phase'], worker['observation']), ('PREPARED', 'SUBMITTED', None))
        observed = self.runtime.observe(identifier)
        self.assertTrue(observed.stopped)
        self.assertEqual(observed.result.outcome, Outcome.PASS)
        stop = self.runtime.directory / (identifier + '.stop.json')
        stop_bytes = stop.read_bytes()
        requests, effects = len(self.requests), deepcopy(self.http.effects)
        roles = self.c.workers.role_usage()
        prefix = self.product.record()['execution'][:-1]

        self.c = ProductCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        self.product = self.reconnect_product()
        with self.close_pr_during_accounting(entry, worker):
            result = self.product.execute('REVIEW', **options)
        final = self.product.record()
        self.assertEqual((result['status'], result['accounting'], result['receipt']),
            ('PRODUCT_REVIEWED', 'ACCOUNTED', observed.receipt))
        self.assertEqual((final['review'], final['execution'][:-1]), (identifier, prefix))
        self.assertEqual((final['execution'][-1]['phase'], final['execution'][-1]['reservation']),
            ('COMPLETE', entry['reservation']))
        accounted = self.c.worker(identifier)
        self.assertEqual((accounted['phase'], accounted['request'], accounted['permit'], accounted['assignment']),
            ('ACCOUNTED', worker['request'], worker['permit'], worker['assignment']))
        self.assertEqual(stop.read_bytes(), stop_bytes)
        before = self.c.memory.inspect()
        repeated = self.product.execute('REVIEW', **options)
        self.assertEqual(repeated['execution'], 'NOT_REPEATED')
        self.assertEqual((self.c.memory.inspect(), len(self.requests), self.c.workers.role_usage(), self.http.effects),
            (before, requests, roles, effects))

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
