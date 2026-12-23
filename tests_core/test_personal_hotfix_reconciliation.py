"""H4 correction: factual expiry, settled replay and current manual policy via CLI."""
from copy import deepcopy
import json
import time
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.execution_ports import UnconfirmedValidation
from adp.network_http import Response
from adp.personal_product import PersonalProduct
from adp.personal_report import PersonalReport
from adp.runtime_limits import clock_domain, clock_elapsed, current_budget
from test_general_effect_corrections import nonlaunch
import test_personal_hotfix_effects as effects
from test_personal_hotfix_lifecycle import LifecycleCLI


class ReconciliationCLI(LifecycleCLI):
    def effect_owner(self, operation):
        product = self.reopen()
        owner = PersonalReport(self.f.c, transport=self.f.http) if operation == 'REPORT' else product
        intent = owner.report_record() if operation == 'REPORT' else owner.record()['intents'][-1]
        return owner, intent

    def effect_options(self, operation):
        return {'PR': ('--authorize-pr', '--title', self.title, '--body', self.body),
            'MERGE': ('--authorize-merge', '--delegate-merge', '--accept-head-atomic-base-observed'),
            'REPORT': ('--authorize-report',)}[operation]

    def effect_preview(self, operation):
        verb = {'PR': 'pr-preview', 'MERGE': 'merge-preview', 'REPORT': 'report-preview'}[operation]
        options = {'PR': ('--title', self.title, '--body', self.body),
            'MERGE': ('--delegate-merge',), 'REPORT': ()}[operation]
        return self.ok(verb, *options, status=operation + '_PROPOSED')

    def expire(self, intent):
        self.f.now = max(self.f.now + 10000, intent['view']['expires_at'] + 1,
            self.f.personal.plan['window']['expires_at'] + 1)
        self.reopen()


class FactualEffectTests(ReconciliationCLI, unittest.TestCase):
    def test_closed_clock_original_pr_projection_readback_is_charged_and_exhaustion_refuses_reads(self):
        from adp.execution_memory import invocation_lock
        self.create_pr(); f = self.f; owner, intent = self.effect_owner('PR')
        original = deepcopy(owner.journal.effect_row(intent['action']))
        workers = deepcopy(f.c.workers.records()); mutations = deepcopy(f.http.effects)
        def lose_projection():
            # Only the disposable derived private projection is lost. Authentic
            # canonical presence, native owner/response/stop and C facts remain.
            product = self.reopen(); row = product.record(); row['pull'] = None
            next(i for i in row['intents'] if i['action'] == intent['action'])['observation'] = None
            product.save(row)
        lose_projection(); before = deepcopy(self.clock()); self.assertIsNone(before['open'])
        self.expire(intent); at = [time.monotonic() + 20000]; reads = []; request = f.http.request
        def measured(method, path, body, **kw):
            self.assertEqual(method, 'GET'); self.assertIsNotNone(self.clock()['open'])
            self.assertIsNotNone(current_budget()); self.assertLessEqual(kw['seconds'], 10)
            reads.append((path, self.clock()['open']['id']))
            result = request(method, path, body, **kw); at[0] += 2
            return result
        with patch('time.monotonic', side_effect=lambda: at[0]), patch.object(f.http, 'request', measured):
            self.ok('pr-create', '--reviewed', intent['approval'], '--reconcile-only',
                '--authorize-memory-write', status='PR_PRESENT')
        self.assertTrue(reads); self.assertIsNone(self.clock()['open'])
        self.assertEqual(self.clock()['charged_ms'], before['charged_ms'] + 2000 * len(reads))
        self.assertEqual(self.clock()['last']['id'], reads[0][1])
        self.assertEqual(self.reopen().journal.effect_row(intent['action']), original)
        lose_projection()
        with patch('time.monotonic', side_effect=lambda: at[0]), invocation_lock(f.c.memory.control, memory=f.c.memory):
            f.c.prepare_task_clock(); clock = self.clock()
            at[0] = (clock['open']['started_ms'] + clock['allowance_ms'] - clock['charged_ms'] + 1000) / 1000
            f.c.close_task_clock()
        closed = deepcopy(self.clock())
        with patch.object(f.http, 'request', side_effect=AssertionError('Exhaustion cannot admit a fresh read')):
            result, code = self.command('pr-create', '--reviewed', intent['approval'],
                '--reconcile-only', '--authorize-memory-write')
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        self.assertEqual(self.clock(), closed); self.assertEqual(f.c.workers.records(), workers)
        self.assertEqual(f.http.effects, mutations)
        self.assertEqual(self.reopen().journal.effect_row(intent['action']), original)

    def test_expired_unadmitted_and_physical_merge_report_settle_then_continue(self):
        self.reviewed(); f = self.f; f.all_pulls[0]['draft'] = False
        workers = deepcopy(f.c.workers.records()); source = f.c.revision()
        proof = PersonalProduct.attempt_proof
        for operation, verb in (('MERGE', 'merge'), ('REPORT', 'report')):
            with self.subTest(operation=operation):
                if operation == 'REPORT':
                    p = self.ok('completion-preview', status='COMPLETION_PROPOSED')
                    self.ok('complete', '--reviewed', p['approval'], '--authorize-memory-write',
                        '--confirm-project-acceptance', status='ACCEPTED_COMPLETION')
                p = self.effect_preview(operation)
                for boundary in ('logical-stage', 'dispatch-clock'):
                    def refused(owner, purpose, subject, payload):
                        if purpose == boundary:
                            raise ADPError('Controlled authentic admission/preparation refusal')
                        return proof(owner, purpose, subject, payload)
                    with patch.object(PersonalProduct, 'attempt_proof', refused):
                        result, code = self.command(verb, '--reviewed', p['approval'],
                            *self.effect_options(operation), *self.effect)
                    self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                    owner, intent = self.effect_owner(operation)
                    before = deepcopy(owner.journal.effect_row(intent['action']))
                    self.assertIsNotNone(f.c.record()['coordination'])
                    self.assertEqual(before['effect']['permit'] is None, boundary == 'logical-stage')
                    self.expire(intent)  # Both windows expire BEFORE the first reconciliation.
                    with patch.object(f.http, 'request', side_effect=AssertionError('Factual settlement needs no HTTP')):
                        result, code = self.command(verb, '--reviewed', intent['approval'],
                            '--reconcile-only', '--authorize-memory-write')
                    status = 'NETWORK_UNADMITTED' if boundary == 'logical-stage' else 'NETWORK_ATTEMPT_STOPPED'
                    self.assertEqual((code, result['status']), (4, status), (result, self.rejections[-3:]))
                    owner, current = self.effect_owner(operation)
                    self.assertIsNone(f.c.record()['coordination']); self.assertIsNone(self.clock()['open'])
                    after = owner.journal.effect_row(intent['action'])
                    self.assertEqual(after['effect']['permit'], before['effect']['permit'])
                    self.assertEqual(after['effect']['logical_step'], before['effect']['logical_step'])
                    if boundary == 'logical-stage':
                        self.assertEqual(after, before)
                    else:
                        self.assertTrue(owner.journal.retired_effect(intent['action'], owner.guard))
                        original = deepcopy(after)
                    self.assertEqual(f.c.workers.records(), workers); self.assertEqual(f.c.revision(), source)
                    effects = deepcopy(f.http.effects)
                    resumed = self.current_authority(
                        status={'MERGE': 'WAITING_HUMAN_APPROVAL', 'REPORT': 'REPORT_PROPOSED'}[operation])
                    p = self.effect_preview(operation)
                    if operation == 'REPORT':
                        self.assertEqual((resumed['approval'], p['approval']), (intent['approval'], intent['approval']))
                        self.assertEqual(owner.journal.effect_row(intent['action']), after)
                        self.assertEqual(f.http.effects, effects)
                self.ok(verb, '--reviewed', p['approval'], *self.effect_options(operation), *self.effect,
                    status='MERGED_DELEGATED_VERIFIED' if operation == 'MERGE' else 'REPORTED')
                owner, successor = self.effect_owner(operation)
                item = owner.guard._snapshot(f.c.task_id, successor['requirement'])[2]
                self.assertEqual(item['last']['settlement']['lineage']['ordinal'], 2)
                self.assertEqual(owner.journal.effect_row(intent['action']), original)
                self.assertEqual(f.c.workers.records(), workers); self.assertIsNone(self.clock()['open'])
        self.assertEqual(sum(m == 'PUT' for m, _, _ in f.http.effects), 1)
        self.assertEqual((len(f.all_pulls), len(f.all_comments)), (1, 1))

    def test_submitted_negative_effects_reconcile_cold_without_http_or_new_admission(self):
        f = self.f
        for operation, verb in (('PR', 'pr-create'), ('MERGE', 'merge'), ('REPORT', 'report')):
            with self.subTest(operation=operation):
                if operation == 'MERGE':
                    self.current_authority()
                    p = self.ok('ci-preview', status='ADVANCE_PROPOSED')
                    self.ok('check-ci', '--reviewed', p['approval'], '--authorize-execution', status='NOT_REQUIRED')
                    p = self.ok('product-preview', '--for-operation', 'review', status='ADVANCE_PROPOSED')
                    self.ok('product-resume', '--for-operation', 'review', '--reviewed', p['approval'],
                        '--authorize-execution', status='PRODUCT_REVIEWED')
                    self.reopen(); f.all_pulls[0]['draft'] = False
                if operation == 'REPORT':
                    p = self.ok('completion-preview', status='COMPLETION_PROPOSED')
                    self.ok('complete', '--reviewed', p['approval'], '--authorize-memory-write',
                        '--confirm-project-acceptance', status='ACCEPTED_COMPLETION')
                p = self.effect_preview(operation); request = f.http.request
                def stopped(method, path, body, **kw):
                    if (operation == 'PR' and method == 'POST' and path.endswith('/pulls')
                        or operation == 'MERGE' and method == 'PUT'
                        or operation == 'REPORT' and method == 'POST' and path.endswith('/comments')):
                        nonlaunch()  # Native transport records a confirmed final-request nonlaunch.
                    return request(method, path, body, **kw)
                with patch.object(f.http, 'request', stopped):
                    result, code = self.command(verb, '--reviewed', p['approval'],
                        *self.effect_options(operation), *self.effect)
                self.assertEqual(code, 4, result)
                owner, intent = self.effect_owner(operation)
                before = deepcopy(owner.journal.effect_row(intent['action']))
                self.assertEqual(before['status'], 'SUBMITTED')
                self.assertTrue(owner.journal.retired_effect(intent['action'], owner.guard))
                workers = deepcopy(f.c.workers.records()); effects = deepcopy(f.http.effects)
                self.expire(intent)
                with patch.object(f.http, 'request', side_effect=AssertionError('Retained negative result needs no HTTP')):
                    for repeat in range(2):
                        self.reopen()
                        result, code = self.command(verb, '--reviewed', p['approval'],
                            '--reconcile-only', '--authorize-memory-write')
                        self.assertEqual((code, result['status']), (4, 'NETWORK_ATTEMPT_STOPPED'),
                            (result, self.rejections[-3:]))
                        self.assertIsNone(self.clock()['open'])
                        if repeat == 0: closed = deepcopy(self.clock())
                        else: self.assertEqual(self.clock(), closed)
                owner, _ = self.effect_owner(operation)
                self.assertEqual(owner.journal.effect_row(intent['action']), before)
                self.assertEqual(f.c.workers.records(), workers); self.assertEqual(f.http.effects, effects)
                self.current_authority(status={'PR': 'LOCAL_DRAFT_CODE_REVIEWED',
                    'MERGE': 'WAITING_HUMAN_APPROVAL', 'REPORT': 'REPORT_PROPOSED'}[operation])
                p = self.effect_preview(operation)
                self.ok(verb, '--reviewed', p['approval'], *self.effect_options(operation), *self.effect,
                    status={'PR': 'PR_PRESENT', 'MERGE': 'MERGED_DELEGATED_VERIFIED', 'REPORT': 'REPORTED'}[operation])
        self.assertEqual((len(f.all_pulls), len(f.all_comments)), (1, 1))
        self.assertEqual(sum(m == 'PUT' for m, _, _ in f.http.effects), 1)

    def test_unresolved_original_readback_keeps_timing_and_unknown_stop_fence(self):
        f = self.f; p = self.effect_preview('PR')
        with patch.object(PersonalProduct, 'retain_observation', side_effect=OSError('Lost original native observation')):
            result, code = self.command('pr-create', '--reviewed', p['approval'], *self.effect_options('PR'), *self.effect)
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        owner, intent = self.effect_owner('PR'); original = deepcopy(owner.journal.effect_row(intent['action']))
        self.assertEqual(original['status'], 'SUBMITTED')
        self.assertEqual(owner.journal.effect_prior(intent['action'], owner.guard)['effect'], 'UNKNOWN')
        before = deepcopy(self.clock()); self.assertIsNotNone(before['open'])
        workers = deepcopy(f.c.workers.records()); effects = deepcopy(f.http.effects)
        self.expire(intent); at = [time.monotonic()]; reads = []
        def unknown(method, path, body, **kw):
            self.assertEqual(method, 'GET'); self.assertEqual(self.clock()['open']['id'], before['open']['id'])
            self.assertIsNotNone(current_budget()); self.assertLessEqual(kw['seconds'], 10)
            reads.append(path); at[0] += 2
            raise UnconfirmedValidation('fixture:original-product-readback', str(f.personal.directory))
        with patch('time.monotonic', side_effect=lambda: at[0]), patch.object(f.http, 'request', unknown):
            result, code = self.command('pr-create', '--reviewed', p['approval'],
                '--reconcile-only', '--authorize-memory-write')
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result); self.assertEqual(len(reads), 1)
        self.reopen(); after = deepcopy(self.clock())
        self.assertEqual(after['open']['id'], before['open']['id'])
        self.assertGreaterEqual(clock_elapsed(after['open'], clock_domain(), int(at[0] * 1000)), 2000)
        self.assertTrue(list(f.c.memory.control.glob('network-stop-*.json')))
        with patch.object(f.http, 'request', side_effect=AssertionError('Unconfirmed stop forbids another read')):
            result, code = self.command('pr-create', '--reviewed', p['approval'],
                '--reconcile-only', '--authorize-memory-write')
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        self.assertEqual(self.clock(), after); self.assertEqual(f.c.workers.records(), workers)
        self.assertEqual(f.http.effects, effects); self.assertEqual(len(f.all_pulls), 1)


class ManualNoCIPolicyTests(ReconciliationCLI, unittest.TestCase):
    class Fixture(effects.consumers.TrackHistoryConsumers):
        def setUp(self):
            super().setUp()
            self.transport.api.responses[self.prefix + '/branches/trunk'].body['protected'] = True
    fixture_type = Fixture

    def test_ci_off_manual_acceptance_retains_material_policy_without_worker_repeat(self):
        f = self.f
        classic = {'required_status_checks': {'strict': False, 'contexts': [], 'checks': []}}
        request = f.http.request
        def protected(method, path, body, **kw):
            if method == 'GET' and path == f.prefix + '/branches/trunk/protection':
                raw = json.dumps(classic).encode(); f.http.last_response = (200, raw, ())
                return Response(200, raw)
            return request(method, path, body, **kw)
        self.enterContext(patch.object(f.http, 'request', protected))
        self.reviewed(); workers = deepcopy(f.c.workers.records()); self.manual_merge(); self.reopen()
        self.ok('product-status', status='MERGED_EXTERNALLY_VERIFIED')
        accepted = self.ok('completion-preview', status='COMPLETION_PROPOSED')
        classic['required_status_checks']['strict'] = True
        self.reopen(); f.product.original()
        result, code = self.command('product-status')
        self.assertEqual((code, result['status']), (4, 'EXTERNAL_MERGE_OBSERVED_UNQUALIFIED'), result)
        result, code = self.command('complete', '--reviewed', accepted['approval'], '--authorize-memory-write',
            '--confirm-project-acceptance')
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        classic['required_status_checks']['strict'] = False
        self.ok('complete', '--reviewed', accepted['approval'], '--authorize-memory-write',
            '--confirm-project-acceptance', status='ACCEPTED_COMPLETION')
        self.assertEqual(f.c.workers.records(), workers)
        self.assertFalse(any(m == 'PUT' for m, _, _ in f.http.effects))


class ManualPolicyTests(ReconciliationCLI, unittest.TestCase):
    class Fixture(effects.RequiredLifecycleTests.fixture_type):
        def setUp(self):
            super().setUp()
            self.transport.api.responses[self.prefix + '/branches/trunk'].body['protected'] = True
    fixture_type = Fixture
    reviewed_required = effects.RequiredLifecycleTests.reviewed_required

    def test_fresh_pass_manual_merge_refuses_changed_classic_checks_and_origins(self):
        f = self.f
        classic = {'required_status_checks': {'strict': True, 'contexts': ['unit'],
            'checks': [{'context': 'unit', 'app_id': 9}]}}
        request = f.http.request
        def protected(method, path, body, **kw):
            if method == 'GET' and path == f.prefix + '/branches/trunk/protection':
                raw = json.dumps(classic).encode(); f.http.last_response = (200, raw, ())
                return Response(200, raw)
            return request(method, path, body, **kw)
        self.enterContext(patch.object(f.http, 'request', protected))
        self.reviewed_required(); workers = deepcopy(f.c.workers.records())
        latest = deepcopy(f.product.qualified()); self.assertEqual(latest['status'], 'PASS')
        self.manual_merge(); self.reopen()
        self.ok('product-status', status='MERGED_EXTERNALLY_VERIFIED')
        accepted = self.ok('completion-preview', status='COMPLETION_PROPOSED')
        before = deepcopy(classic)
        for changed in ({'context': 'new-native-check', 'app_id': 9}, {'context': 'unit', 'app_id': 99}):
            with self.subTest(changed=changed):
                classic['required_status_checks']['checks'] = [changed]
                classic['required_status_checks']['contexts'] = [changed['context']]
                self.reopen(); f.product.original()  # Enrollment rules digest does not catch this drift.
                self.assertEqual(f.product.qualified(), latest); f.product.verify_review(_latest=latest)
                result, code = self.command('product-status')
                self.assertEqual((code, result['status']), (4, 'EXTERNAL_MERGE_OBSERVED_UNQUALIFIED'), result)
                result, code = self.command('completion-preview')
                self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                result, code = self.command('complete', '--reviewed', accepted['approval'], '--authorize-memory-write',
                    '--confirm-project-acceptance')
                self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                self.assertEqual(f.c.workers.records(), workers)
        classic.clear(); classic.update(before); self.reopen()
        self.ok('complete', '--reviewed', accepted['approval'], '--authorize-memory-write',
            '--confirm-project-acceptance', status='ACCEPTED_COMPLETION')
        self.assertEqual(f.c.workers.records(), workers); self.assertFalse(any(m == 'PUT' for m, _, _ in f.http.effects))
