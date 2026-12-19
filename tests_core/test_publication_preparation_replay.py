"""H1 preparation/replay through the real CLI and disposable native fixtures.

Controlled participants/HTTP only: no genuine model or live target qualification.
"""
from contextlib import nullcontext
from copy import deepcopy
import time
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.execution_memory import invocation_lock
from adp.execution_ports import UnconfirmedValidation
from adp.personal_publication import PersonalPublication
from adp.runtime_limits import BudgetRefusal, current_budget
from adp.schema import key
import test_publication_clock as fixtures
import test_network_recovery as network


class PublicationPreparationReplayTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.PublicationClockTests('runTest')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def preparation_exhaustion(self, parent_seconds=None):
        f = self.f; pub = f.ready()
        clock = f.clock()
        at = [(clock['open']['started_ms'] + clock['allowance_ms'] - clock['charged_ms'] - 5000) / 1000]
        with patch('time.monotonic', side_effect=lambda: at[0]):
            with invocation_lock(f.c.memory.control, memory=f.c.memory):f.c.close_task_clock()
            original = deepcopy(f.clock()); workers = deepcopy(f.c.workers.records())
            actions = deepcopy(f.c.memory.observation()['state']['execution']['actions'])
            remaining = original['allowance_ms'] - original['charged_ms']
            self.assertTrue(0 < remaining <= 5001)
            self.assertLess(remaining / 1000, pub.service.limits.operation_timeout_seconds)
            approval = pub.preview()['approval']
            request = f.http.request; reads = []
            def slow(method, path, body, **kwargs):
                budget = current_budget()
                reads.append(dict(seconds=kwargs['seconds'], budget=budget, end=budget.end,
                    interval=f.clock()['open']['id']))
                if len(reads) > 1:raise ADPError('Controlled cutoff: a second preparation request was admitted')
                result = request(method, path, body, **kwargs)
                at[0] += 6  # A stopped response overruns the small task remainder.
                return result
            entered = int(at[0] * 1000)
            parent = pub.service.bounded(name='controlled.outer', seconds=parent_seconds) if parent_seconds else nullcontext()
            try:
                with parent as budget, patch.object(f.http, 'request', slow):
                    report, code = f.invoke(approval)
                    if parent_seconds:self.assertIs(reads[0]['budget'], budget)
            except BudgetRefusal:
                self.assertIsNotNone(parent_seconds)  # The same parent stays exhausted on return.
            self.assertEqual((code, report['status']), (4, 'BLOCKED'), report)
            self.assertEqual(len(reads), 1, reads)
            self.assertLessEqual(reads[0]['seconds'], min(remaining / 1000, parent_seconds or remaining / 1000) + .001)
            self.assertLessEqual(reads[0]['end'], entered / 1000 + min(remaining / 1000, parent_seconds or remaining / 1000) + .001)
            f.reopen(); closed = f.clock()
            self.assertIsNone(closed['open'])
            self.assertEqual(closed['last']['id'], reads[0]['interval'])
            self.assertEqual(closed['charged_ms'], original['charged_ms'] + int(at[0] * 1000) - entered)
            self.assertGreater(closed['charged_ms'], closed['allowance_ms'])
            self.assertEqual(closed['allowance_ms'], original['allowance_ms'])
            self.assertEqual(f.c.memory.observation()['state']['execution']['actions'], actions)
            self.assertFalse(f.http.server.mutations)
            self.assertEqual(f.c.workers.records(), workers)

    def test_preparation_requests_are_bounded_by_closed_task_remainder(self):
        self.preparation_exhaustion()

    def test_preparation_preserves_the_existing_shorter_parent_budget(self):
        self.preparation_exhaustion(parent_seconds=3)

    def test_closed_success_replays_without_http_after_consent_and_task_exhaustion(self):
        f = self.f; pub = f.ready(); approval = pub.preview()['approval']
        published, code = f.invoke(approval)
        self.assertEqual((code, published['status']), (0, 'PUBLISHED_UNACCEPTED'), published)
        f.reopen(); closed = deepcopy(f.clock())
        self.assertIsNone(closed['open'])
        action = deepcopy(pub.journal.effect_row(pub.record()['action_id']))
        workers = deepcopy(f.c.workers.records()); mutations = deepcopy(f.http.server.mutations)
        with patch.object(f.http, 'request', side_effect=AssertionError('Settled replay must not launch HTTP')) as http:
            result, code = f.invoke(approval, reconcile=True)
        self.assertEqual((code, result['result']), (0, published['result']), result)
        http.assert_not_called(); f.reopen()
        self.assertEqual(f.clock(), closed)
        at = [time.monotonic() + 1]
        with patch('time.monotonic', side_effect=lambda: at[0]):
            # Spend remaining time through the existing clock, without changing
            # its allowance or touching role/attempt accounting.
            with invocation_lock(f.c.memory.control, memory=f.c.memory):
                f.c.open_task_clock()
                active = f.clock()
                at[0] = (active['open']['started_ms'] + active['allowance_ms'] - active['charged_ms'] + 1000) / 1000
                f.c.close_task_clock()
            exhausted = deepcopy(f.clock()); f.now += 10000; f.reopen()
            self.assertGreaterEqual(exhausted['charged_ms'], exhausted['allowance_ms'])
            with patch.object(f.http, 'request', side_effect=AssertionError('Expired factual replay must not launch HTTP')) as http:
                result, code = f.invoke(approval, reconcile=True)
            self.assertEqual((code, result['result']), (0, published['result']), result)
            http.assert_not_called(); f.reopen()
            self.assertEqual(f.clock(), exhausted)
        self.assertEqual(pub.journal.effect_row(pub.record()['action_id']), action)
        self.assertEqual(f.c.workers.records(), workers)
        self.assertEqual(f.http.server.mutations, mutations)

    def test_closed_submitted_negative_replays_without_http(self):
        f = self.f; pub = f.ready(); approval = pub.preview()['approval']; request = f.http.request
        def nonlaunch(method, path, body, **kwargs):
            if method == 'POST' and '/git/' in path:
                self.assertTrue(f.http.authorize_write()); network.NetworkRecoveryTests.nonlaunch()
            return request(method, path, body, **kwargs)
        with patch.object(f.http, 'request', nonlaunch):result, code = f.invoke(approval)
        self.assertEqual((code, result['status']), (4, 'NETWORK_ATTEMPT_STOPPED'), result)
        settled = dict(result['result'])
        cause, effect = settled.pop('cause'), settled.pop('effect_evidence')
        self.assertEqual((cause['reason'], cause['stop_disposition'], cause['method'], cause['route_category']),
            ('AUTHORIZATION_UNVERIFIED', 'CONFIRMED', 'POST', 'GIT_OBJECT'))
        self.assertEqual((effect['acknowledged_objects'], effect['attempt_stop'], effect['ref_effect'], effect['accounting']),
            (0, 'STOPPED', 'ABSENT', 'FACTS_RECORDED'))
        f.reopen(); clock = deepcopy(f.clock()); action = deepcopy(pub.journal.effect_row(pub.record()['action_id']))
        self.assertIsNone(clock['open']); self.assertEqual(action['status'], 'SUBMITTED')
        f.now += 10000
        with patch.object(f.http, 'request', side_effect=AssertionError('Settled negative must not launch HTTP')) as http:
            replay, code = f.invoke(approval, reconcile=True)
        self.assertEqual((code, replay['result']), (4, settled), replay)
        http.assert_not_called(); f.reopen()
        self.assertEqual(f.clock(), clock)
        self.assertEqual(pub.journal.effect_row(pub.record()['action_id']), action)
        self.assertFalse(f.http.server.mutations)

    def unresolved_publication(self):
        f = self.f; pub = f.ready(); approval = pub.preview()['approval']
        with patch.object(PersonalPublication, 'retain_observation', side_effect=OSError('Controlled lost qualified observation')):
            report, code = f.invoke(approval)
        self.assertEqual((code, report['status']), (4, 'BLOCKED'), report)
        pub = f.reopen(); action = pub.journal.effect_row(pub.record()['action_id'])
        self.assertEqual(action['status'], 'SUBMITTED')
        self.assertEqual(pub.journal.effect_prior(pub.record()['action_id'], pub.guard)['effect'], 'UNKNOWN')
        clock = deepcopy(f.clock()); self.assertIsNotNone(clock['open'])
        at = [(clock['open']['started_ms'] + clock['allowance_ms'] - clock['charged_ms'] + 1000) / 1000]
        f.now += 10000
        return pub, approval, clock, at

    def test_unsettled_readback_charges_original_interval_after_expiry_and_exhaustion(self):
        pub, approval, clock, at = self.unresolved_publication(); f = self.f
        workers = deepcopy(f.c.workers.records()); request = f.http.request; reads = []
        def read(*args, **kwargs):
            reads.append(kwargs['seconds']); result = request(*args, **kwargs); at[0] += 2
            return result
        with patch('time.monotonic', side_effect=lambda: at[0]), patch.object(f.http, 'request', read):
            result, code = f.invoke(approval, reconcile=True)
            f.reopen(); charged = f.clock()
        self.assertEqual((code, result['status']), (0, 'PUBLISHED_UNACCEPTED'), result)
        self.assertTrue(reads)
        self.assertIsNone(charged['open']); self.assertEqual(charged['last']['id'], clock['open']['id'])
        self.assertEqual(charged['charged_ms'], clock['charged_ms'] + int(at[0] * 1000) - clock['open']['started_ms'])
        self.assertGreater(charged['charged_ms'], charged['allowance_ms'])
        self.assertEqual(f.c.workers.records(), workers)
        self.assertEqual(sum(kind == 'ref' for kind, _ in f.http.server.mutations), 1)

    def test_unsettled_readback_unknown_stop_keeps_original_interval_and_transport_fence(self):
        pub, approval, clock, at = self.unresolved_publication(); f = self.f
        with patch('time.monotonic', side_effect=lambda: at[0]):
            with patch.object(f.http, 'request', side_effect=UnconfirmedValidation('fixture:unknown-readback', str(f.directory))) as http:
                result, code = f.invoke(approval, reconcile=True)
            self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
            http.assert_called_once(); f.reopen()
            markers = {str(p):p.read_bytes() for p in f.c.memory.control.glob('network-stop-*.json')}
            self.assertTrue(markers)
            self.assertEqual(f.clock()['open']['id'], clock['open']['id'])
            with patch.object(f.http, 'request', side_effect=AssertionError('Unknown stop forbids another read')) as http:
                result, code = f.invoke(approval, reconcile=True)
            self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
            http.assert_not_called(); f.reopen()
            self.assertEqual({str(p):p.read_bytes() for p in f.c.memory.control.glob('network-stop-*.json')}, markers)
            self.assertEqual(f.clock()['open']['id'], clock['open']['id'])
        _, _, item = pub.guard._snapshot(f.c.task_id, pub.record()['requirement'])
        self.assertEqual(item['active']['lineage']['ordinal'], 1)
        self.assertEqual(sum(kind == 'ref' for kind, _ in f.http.server.mutations), 1)
