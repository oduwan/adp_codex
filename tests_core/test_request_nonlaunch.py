"""Typed current-request facts; generic and nested uncertainty stay fenced."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.network_git import GitHubCAS, NetworkUncertain
from adp.runtime_limits import AuthorizationPredicate, BudgetRefusal, causal_details
import test_publication_write_fence as fixtures


class RequestNonlaunchTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.PublicationWriteFenceTests('runTest')
        self.f.setUp();self.addCleanup(self.f.doCleanups)

    def test_completed_false_callback_proves_only_this_request_nonlaunch(self):
        f = self.f
        with f.service.bounded() as budget:
            f.seed(budget)
            f.blob(b'acknowledged predecessor')
            f.transport.authorize_write = lambda: False
            with self.assertRaises(NetworkUncertain) as refused:f.blob(b'not launched')
            self.assertEqual((budget.calls, budget.transport_calls), (2, 2))
        self.assertEqual(len(f.http_calls), 1)
        self.assertFalse(f.service.unconfirmed_contexts())
        self.assertEqual(f.snapshot['state']['execution']['actions'][f.identifier]['status'], 'SUBMITTED')
        self.assertEqual(f.snapshot['state']['progress_guard']['requirements'][f.requirement]['active']['id'], f.token)
        self.assertEqual(causal_details(refused.exception)['invariant'], 'CALLBACK_DENIED')

    def test_typed_pure_write_predicate_has_safe_labels_and_no_launch(self):
        f = self.f
        with f.service.bounded() as budget:
            f.seed(budget)
            f.snapshot['checkpoint'] = 'f' * 40
            with self.assertRaises(NetworkUncertain) as refused:f.blob()
        self.assertEqual(f.http_calls, [])
        self.assertFalse(f.service.unconfirmed_contexts())
        details = causal_details(refused.exception)
        self.assertEqual((details['invariant'], details['phase'], details['causal_clock']),
            ('CANONICAL_SUBJECT', 'WRITE_AUTHORIZATION', 'NONE'))
        self.assertNotIn(str(f.control), json.dumps(details))

    def test_arbitrary_authorization_error_does_not_acquire_nonlaunch_proof(self):
        f = self.f
        def broken():raise ADPError('PRIVATE_SECRET')
        f.transport.authorize_write = broken
        with f.service.bounded() as budget:
            f.seed(budget)
            with self.assertRaises(NetworkUncertain) as refused:f.blob()
        self.assertEqual(f.http_calls, [])
        self.assertTrue(f.service.unconfirmed_contexts())
        self.assertNotIn('PRIVATE_SECRET', json.dumps(causal_details(refused.exception)))

    def test_swallowed_nested_unknown_cannot_clear_parent_boundary_on_false(self):
        f = self.f
        def missing(*args, **kwargs):raise OSError('PRIVATE_SECRET')
        inner = GitHubCAS(f.target, SimpleNamespace(bind_repository=lambda *a: None, request=missing))
        control = f.control / 'inner';control.mkdir(mode=0o700);inner.bind_control(control)
        def callback():
            try:inner.request('GET', '/user')
            except NetworkUncertain:pass
            return False
        f.transport.authorize_write = callback
        with f.service.bounded() as budget:
            f.seed(budget)
            with self.assertRaises(NetworkUncertain):f.blob()
        self.assertTrue(inner.unconfirmed_contexts())
        self.assertTrue(f.service.unconfirmed_contexts())
        self.assertEqual(f.http_calls, [])

    def test_old_typed_predicate_cannot_be_rebound_as_current_nonlaunch(self):
        f = self.f
        saved = []
        def first():
            saved.append(AuthorizationPredicate('PRIVATE_SECRET', 'PRIVATE_INTENT'))
            return False
        f.transport.authorize_write = first
        with f.service.bounded() as budget:
            f.seed(budget)
            with self.assertRaises(NetworkUncertain):f.blob()
            self.assertFalse(f.service.unconfirmed_contexts())
            def replay():raise saved[0]
            f.transport.authorize_write = replay
            with self.assertRaises(NetworkUncertain):f.blob()
        self.assertTrue(f.service.unconfirmed_contexts())
        self.assertEqual(f.http_calls, [])

    def nested_owner_failure(self, kind):
        from adp.network_http import Response
        f = self.f
        def transport(*args, **kwargs):
            if kind == 'budget':raise BudgetRefusal('REQUEST_DEADLINE_EXHAUSTED', 'PRIVATE_SECRET')
            return Response(200, b'{}')
        inner = GitHubCAS(f.target, SimpleNamespace(bind_repository=lambda *a: None, request=transport))
        control = f.control / 'inner';control.mkdir(mode=0o700);inner.bind_control(control)
        original_unlink = type(control).unlink
        def unlink(path, *args, **kwargs):
            if path == inner._hazard_path():raise OSError('PRIVATE_SECRET')
            return original_unlink(path, *args, **kwargs)
        def callback():
            try:
                if kind == 'durable-stop':
                    with patch.object(type(control), 'unlink', unlink):inner.request('GET', '/user')
                else:
                    inner.request('GET', '/user')
            except ADPError:pass
            return False
        f.transport.authorize_write = callback
        with f.service.bounded() as budget:
            f.seed(budget)
            with self.assertRaises(NetworkUncertain):f.blob()
        self.assertTrue(inner.unconfirmed_contexts())
        self.assertTrue(f.service.unconfirmed_contexts())
        self.assertEqual(f.http_calls, [])

    def test_caught_nested_unconfirmed_budget_refusal_retains_parent_fence(self):
        self.nested_owner_failure('budget')

    def test_caught_nested_failed_durable_stop_clearing_retains_parent_fence(self):
        self.nested_owner_failure('durable-stop')

    def test_diagnostic_labels_are_closed_and_never_grant_a_control_flag(self):
        raw = (('reason', 'AUTHORIZATION_UNVERIFIED'), ('invariant', 'PRIVATE_SECRET'),
            ('phase', 'PRIVATE_SECRET'), ('causal_clock', 'PRIVATE_SECRET'))
        details = causal_details(raw)
        self.assertEqual(details['reason'], 'AUTHORIZATION_UNVERIFIED')
        self.assertFalse({'invariant', 'phase', 'causal_clock', 'transport_stopped'} & details.keys())
