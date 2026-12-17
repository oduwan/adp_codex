"""H5 measured production CLI controls; disposable native children, no model/GitHub."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.network_git import GitHubTarget
from adp.personal_cli import DIAGNOSTIC_RECORD_LIMIT, _retain_measurements
from adp.personal_publication import PersonalPublication
from adp.discovery_types import Identity
from adp.runtime_limits import (RuntimeSettings, causal_details, causal_require, capture_measurements,
    operation_scope)
from adp.discovery_schema import typed
from personal_track_fixtures import TrackTransport
from test_personal_hotfix_lifecycle import LifecycleCLI
import test_lifecycle_consumers as consumers


class DiagnosticRetentionTests(unittest.TestCase):
    def test_product_stop_uncertainty_keeps_the_original_causal_refusal(self):
        from adp.personal_product import PersonalProduct
        from adp.personal_storage import PersonalBlocked
        from adp.runtime_limits import BudgetRefusal
        product = PersonalProduct.__new__(PersonalProduct)
        product.record = lambda: {'correction': {}}
        cause = BudgetRefusal('OPERATION_TIME_EXHAUSTED', 'fixture refusal')
        stop = PersonalBlocked('WORKER_STOP_UNCONFIRMED', 'fixture stop uncertainty')
        with patch.object(product, 'correct', side_effect=cause), \
                patch.object(product, 'c', SimpleNamespace(stop_workers=lambda: self.raise_error(stop)), create=True):
            with self.assertRaises(PersonalBlocked) as caught:
                product._execute_selected('CORRECT', {}, '')
        self.assertEqual(caught.exception.reason, 'WORKER_STOP_UNCONFIRMED')
        self.assertIs(caught.exception.__cause__, cause)
        self.assertEqual(causal_details(caught.exception)['reason'], 'OPERATION_TIME_EXHAUSTED')

    @staticmethod
    def raise_error(error):
        raise error

    def test_compact_totals_survive_request_detail_truncation(self):
        from adp.runtime_limits import reached, request_observation
        names = ('personal.advance_preview', 'product.proposed', 'product.intent',
                 'product.execution_preview', 'network', 'personal.worker_admission')
        with TemporaryDirectory() as root, capture_measurements() as capture:
            state = Path(root)
            for name in names:
                with operation_scope(RuntimeSettings(), name=name) as budget:
                    for _ in range(32):
                        with request_observation('GET', '/repos/fixture/project/issues/1'):
                            deadline = budget.request_deadline()
                            budget.transport_calls += 1
                            for _ in range(12):
                                reached('transport.entered', deadline=deadline)
            result = _retain_measurements(SimpleNamespace(state=state), capture, 1, command='advance')
            document = json.loads((state/'runtime-diagnostics.json').read_bytes())
            self.assertTrue(result['truncated'])
            self.assertGreater(document['operations_dropped'], 0)
            self.assertEqual(document['operation_summaries_dropped'], 0)
            self.assertEqual([r['name'] for r in document['operation_summaries']], list(names))
            self.assertTrue(all(r['transport_calls'] == r['request_attempts'] == 32
                                for r in document['operation_summaries']))
            self.assertNotIn('/repos/fixture/project', json.dumps(document))

    def test_budget_and_guard_labels_identify_their_actual_boundary(self):
        from adp.guard import GuardRefusal
        from adp.guard_types import Decision, DecisionKind
        from adp.runtime_limits import BudgetRefusal, current_budget
        # A genuine operation Budget rejection, not a phase inferred from events.
        with capture_measurements() as capture, self.assertRaises(BudgetRefusal):
            with operation_scope(RuntimeSettings(), name='publication.publish'):
                current_budget().end = 0
                current_budget().check()
        self.assertEqual(capture['rows'][-1]['terminal_cause']['phase'], 'BUDGET')
        self.assertEqual(capture['rows'][-1]['terminal_cause']['causal_clock'], 'OPERATION_MONOTONIC')
        for reason in ('REQUEST_COUNT_EXHAUSTED', 'ATTEMPT_LIMIT_EXHAUSTED', 'RESOURCE_LIMIT_EXHAUSTED', 'UNKNOWN'):
            self.assertEqual(causal_details(BudgetRefusal(reason, 'PRIVATE_SECRET'))['causal_clock'], 'NONE')
        error = GuardRefusal(Decision(DecisionKind.STOP_UNSAFE, 'PRIVATE_SECRET', None))
        self.assertEqual(causal_details(error)['phase'], 'ADMISSION')
        self.assertEqual(causal_details(error)['reason'], 'PROGRESS_GUARD_STOPPED')
        self.assertNotIn('PRIVATE_SECRET', json.dumps(causal_details(error)))

    def test_guard_accounting_refusals_keep_their_own_phase_and_original_decision(self):
        from adp.guard import GuardRefusal, ProgressGuard
        from adp.guard_types import Decision, DecisionKind, Observation, Outcome
        # Unit control of the actual rejecting accounting branches. The closed
        # unsafe item/decision is supplied; no canonical transition is permitted.
        decision = Decision(DecisionKind.STOP_UNSAFE, 'PRIVATE_SECRET', None)
        guard = ProgressGuard.__new__(ProgressGuard)
        guard._decision = lambda *a: decision
        guard._change = lambda task, identifier, transition: transition({}, {}, {'mode': 'unsafe'})
        for call in (lambda: guard._abandon_transition({}, {}, {'mode': 'unsafe'}, 'original', 'receipt'),
                     lambda: guard.observe('task', 'original', None, Observation(Outcome.UNKNOWN, ('receipt',), ('unknown',)))):
            with self.assertRaises(GuardRefusal) as caught: call()
            self.assertIs(caught.exception.decision, decision)
            self.assertEqual(causal_details(caught.exception)['phase'], 'ACCOUNTING')

    def test_bounded_digest_tail_protects_previous_latest_and_status_is_nonwriting(self):
        with TemporaryDirectory() as directory:
            personal = SimpleNamespace(state=Path(directory)); personal.state.chmod(0o700)
            archive = personal.state / 'runtime-diagnostics'
            receipts = []
            for i in range(DIAGNOSTIC_RECORD_LIMIT + 3):
                # Actual scope/capture/retention owner; distinct elapsed observations.
                with capture_measurements() as capture, operation_scope(RuntimeSettings(), name='publication.publish'):
                    pass
                receipt = _retain_measurements(personal, capture, i, command='publish')
                self.assertEqual(receipt['status'], 'RETAINED'); receipts.append(receipt['sha256'])
                for sha in receipts[-2:]:
                    raw = (archive / (sha + '.json')).read_bytes()
                    self.assertEqual(hashlib.sha256(raw).hexdigest(), sha)
                self.assertLessEqual(len(list(archive.iterdir())), DIAGNOSTIC_RECORD_LIMIT)
            self.assertEqual(len(list(archive.iterdir())), DIAGNOSTIC_RECORD_LIMIT)
            self.assertFalse((archive / (receipts[0] + '.json')).exists())
            before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in archive.iterdir()}
            latest = (personal.state / 'runtime-diagnostics.json').read_bytes()
            result = _retain_measurements(personal, capture, 100, command='status')
            self.assertEqual(result['status'], 'OBSERVED_NOT_PERSISTED')
            self.assertEqual({p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in archive.iterdir()}, before)
            self.assertEqual((personal.state / 'runtime-diagnostics.json').read_bytes(), latest)
            self.assertEqual(archive.stat().st_mode & 0o777, 0o700)
            self.assertTrue(all(p.stat().st_mode & 0o777 == 0o600 for p in archive.iterdir()))

    def test_existing_latest_is_preserved_and_failed_archive_write_does_not_replace_it(self):
        from adp.storage import atomic
        with TemporaryDirectory() as directory:
            personal = SimpleNamespace(state=Path(directory)); personal.state.chmod(0o700)
            latest = personal.state / 'runtime-diagnostics.json'
            original = b'{"schema_version":1,"operations":[]}\n'
            atomic(latest, original)
            sha = hashlib.sha256(original).hexdigest()
            with capture_measurements() as capture:
                pass
            with patch('adp.storage.atomic', side_effect=OSError('PRIVATE_SECRET')):
                refused = _retain_measurements(personal, capture, 1, command='publish')
            self.assertEqual(refused, {'status': 'UNAVAILABLE', 'reason': 'DIAGNOSTIC_RETENTION_FAILED'})
            self.assertEqual(latest.read_bytes(), original)
            result = _retain_measurements(personal, capture, 1, command='publish')
            self.assertEqual(result['status'], 'RETAINED')
            self.assertEqual((personal.state / 'runtime-diagnostics' / (sha + '.json')).read_bytes(), original)

    def test_labelled_plain_error_is_not_a_nonlaunch_proof(self):
        from test_personal_network import PersonalNetworkTests
        from adp.network_git import GitHubCAS, NetworkUncertain
        f = PersonalNetworkTests(); f.setUp(); self.addCleanup(f.doCleanups)
        errors = []
        def denied():
            try:
                causal_require(False, 'PRIVATE_SECRET', phase='PROOF')
            except ADPError as error:
                self.assertIs(type(error), ADPError)
                self.assertFalse(hasattr(error, 'transport_stopped'))
                errors.append(error); raise
        f.http.authorize_write = denied
        service = GitHubCAS(f.target, f.http)
        with self.assertRaises(NetworkUncertain):
            service.request('POST', f.target.api + '/git/blobs', {'encoding': 'base64', 'content': 'YQ=='})
        self.assertEqual(len(errors), 1)
        self.assertEqual(causal_details(errors[0])['phase'], 'PROOF')
        self.assertTrue(service.unconfirmed_contexts())
        f.exchange.assert_not_called()


class PersonalHotfixDiagnosticsTests(LifecycleCLI, unittest.TestCase):
    class Fixture(consumers.TrackHistoryConsumers):
        def local_and_publish(self):
            p = self.personal.plan
            target = GitHubTarget(self.rid, p['repository']['node_id'], 17,
                *self.name.split('/'), p['feature']['branch'])
            self.http = TrackTransport(self, self.store, target)
            self.http_by_identity[typed(Identity, self.personal.intent['original']['identity'])] = self.http
    fixture_type = Fixture

    def prepare(self):
        p = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
        self.ok('run', '--reviewed', p['approval'], '--authorize-execution', status='LOCAL_DRAFT_CODE_REVIEWED')
        self.reopen()
        p = self.ok('publication-preview', status='PUBLICATION_PROPOSED')
        return p['approval']

    def failure(self, approval, *, unknown=False):
        original = PersonalPublication.attempt_proof
        def fail(owner, purpose, subject, payload):
            if purpose == 'dispatch-clock':
                if unknown:
                    raise ADPError('PRIVATE_SECRET_UNKNOWN_EXCEPTION')
                # Exercise the actual consent predicate, not exception-text classification.
                self.f.now = owner.window(owner.record())['expires_at']
            return original(owner, purpose, subject, payload)
        with patch.object(PersonalPublication, 'attempt_proof', fail):
            report, code = self.command('publish', '--reviewed', approval, '--authorize-publication',
                '--assume-administrative-quiescence', '--confirm-project-publication-rules')
        self.assertEqual((code, report['status']), (4, 'BLOCKED'), (report, self.rejections[-3:]))
        self.assertNotIn('PRIVATE_SECRET', json.dumps(report))
        return report

    def settle(self, approval):
        f = self.f
        with patch.object(f.http, 'request', side_effect=AssertionError('Settled replay must remain zero HTTP')), \
                patch.object(f.runtime, 'dispatch', side_effect=AssertionError('No replacement Worker')):
            report, code = self.command('publish', '--reviewed', approval, '--reconcile-only', '--authorize-memory-write')
        self.assertEqual((code, report['status']), (4, 'NETWORK_ATTEMPT_STOPPED'), (report, self.rejections[-3:]))
        result = report['result']
        self.assertEqual(result['factual_settlement'], 'RECORDED')
        self.assertIs(result['operation_succeeded'], False)
        self.assertEqual(tuple(result['facts'][k] for k in ('dispatch', 'stop', 'effect', 'outcome')),
            ('NOT_DISPATCHED', 'NOT_STARTED', 'NONE', 'NOTRUN'))
        return report

    def test_known_proof_expiry_then_cold_zero_http_settlement_keeps_both_digests_and_status(self):
        approval = self.prepare(); f = self.f
        workers = deepcopy(f.c.workers.records()); source = f.c.revision()
        failed = self.failure(approval)
        cause = failed['blockers'][0]['cause']
        self.assertEqual((cause['reason'], cause['phase'], cause['causal_clock']), ('CONSENT_EXPIRED', 'PROOF', 'CONSENT_UTC'))
        self.assertEqual(failed['blockers'][0]['code'], 'CONSENT_EXPIRED')
        self.assertEqual(failed['runtime_diagnostics']['last_operation']['terminal_cause'], cause)
        self.reopen(); settled = self.settle(approval)
        archive = f.personal.state / 'runtime-diagnostics'
        digests = [r['runtime_diagnostics']['sha256'] for r in (failed, settled)]
        self.assertEqual(len(set(digests)), 2)
        originals = {}
        for sha, outcome in zip(digests, ('ERROR', 'RETURNED')):
            path = archive / (sha + '.json'); raw = path.read_bytes(); originals[path.name] = raw
            self.assertEqual(hashlib.sha256(raw).hexdigest(), sha)
            body = json.loads(raw)
            self.assertEqual(body['command'], 'publish')
            self.assertEqual(body['operations'][-1]['outcome'], outcome)
        self.assertEqual(json.loads(originals[digests[0] + '.json'])['operations'][-1]['terminal_cause'], cause)
        self.assertIsNone(self.clock()['open'])
        before = deepcopy(self.clock()); self.reopen(); self.settle(approval)
        self.assertEqual(self.clock(), before)
        latest = (f.personal.state / 'runtime-diagnostics.json').read_bytes()
        for verb in ('status', 'publication-status'):
            report, _ = self.command(verb)
            self.assertEqual(report['runtime_diagnostics']['status'], 'OBSERVED_NOT_PERSISTED')
            self.assertEqual((f.personal.state / 'runtime-diagnostics.json').read_bytes(), latest)
            for name, raw in originals.items(): self.assertEqual((archive / name).read_bytes(), raw)
        self.assertEqual(f.c.workers.records(), workers); self.assertEqual(f.c.revision(), source)
        pub = PersonalPublication(f.c, transport=f.http); row = pub.record()
        item = pub.guard._snapshot(f.c.task_id, row['requirement'])[2]
        self.assertEqual(item['last']['settlement']['lineage']['ordinal'], 1)
        self.assertEqual(f.http.effects, [])

    def test_unknown_failure_and_diagnostic_write_failure_do_not_change_settlement_or_admit_work(self):
        from adp.storage import atomic
        approval = self.prepare(); f = self.f; workers = deepcopy(f.c.workers.records())
        def sink_failure(path, raw, **kw):
            if path.name == 'runtime-diagnostics.json' or path.parent.name == 'runtime-diagnostics':
                raise OSError('PRIVATE_DIAGNOSTIC_SINK')
            return atomic(path, raw, **kw)
        with patch('adp.storage.atomic', sink_failure):
            failed = self.failure(approval, unknown=True)
            self.assertEqual(failed['blockers'][0]['subreason'], 'UNKNOWN')
            self.assertNotIn('cause', failed['blockers'][0])
            self.assertEqual(failed['runtime_diagnostics']['status'], 'UNAVAILABLE')
            self.reopen(); settled = self.settle(approval)
            self.assertEqual(settled['runtime_diagnostics']['status'], 'UNAVAILABLE')
        self.reopen(); settled = self.settle(approval)
        self.assertEqual(settled['runtime_diagnostics']['status'], 'RETAINED')
        self.assertEqual(f.c.workers.records(), workers)
        pub = PersonalPublication(f.c, transport=f.http); row = pub.record()
        item = pub.guard._snapshot(f.c.task_id, row['requirement'])[2]
        self.assertEqual(item['last']['settlement']['lineage']['ordinal'], 1)
        self.assertIsNone(item['active']); self.assertIsNone(self.clock()['open']); self.assertEqual(f.http.effects, [])
