"""Closed local source observations, real Git/M1/M2; synthetic stopped Reviewer."""
from copy import deepcopy
from contextlib import contextmanager, ExitStack
from dataclasses import replace
import threading
import unittest
from unittest.mock import patch

import test_local_policy_observation as fixtures
from adp.errors import ADPError
from adp.execution_ports import GitExecutionPort, index_digest
from adp.execution_memory import invocation_lock
from adp.guard_types import data
from adp.personal_product_review import ProductAuthority
from adp.personal_storage import read_private
from adp.policy import PolicyProvider
from adp.policy_types import Effect, Operation, Request, SourceKind
from adp.schema import encode
from adp.storage import atomic
from test_config import run, snapshot


class LocalPolicySourceTests(unittest.TestCase):
    def subject(self):
        return fixtures.LocalPolicyObservationTests(methodName="runTest").subject()

    def request(self):
        return Request(Operation.STAGE, paths=("product",))

    @contextmanager
    def restart_subject(self):
        from test_personal_execution import PersonalExecutionTests
        f = PersonalExecutionTests(methodName="runTest"); f.setUp()
        try:
            run(f.a, "checkout", "-b", "work/issue-1"); f.enroll(); f.c.initialize_run()
            with ExitStack() as scopes:
                def reopen():
                    scopes.close()
                    scopes.enter_context(invocation_lock(f.c.memory.control, memory=f.c.memory))
                scopes.enter_context(invocation_lock(f.c.memory.control, memory=f.c.memory))
                original = f.c.workers.execute("original", f.c.context("original"), f.a)
                row = f.c.record(); row.update(original_review=original["request"]["id"], phase="DEVELOP"); f.c.save(row)
                f.c.fresh()
                yield f, f.c.reserve("local-source-restart"), reopen
        finally:
            f.doCleanups()

    def test_each_actual_source_stage_qualifies_original_once_and_default_verify_stays_fresh(self):
        with self.subject() as (f, permit):
            before = f.c.memory.observation()
            with patch.object(f.c, "original_approval", wraps=f.c.original_approval) as original:
                provider, plan = f.c.provider(f.a, permit, self.request())
                self.assertEqual(original.call_count, 1)
                # A separate public plan is a new actual observation, not a remembered ALLOW.
                self.assertEqual(provider.plan(plan.task, plan.request), plan)
                self.assertEqual(original.call_count, 2)
                source = provider.sources[0]
                self.assertTrue(f.c.authority.verify(source.evidence, purpose="policy/" + source.kind.lower(),
                    subject=provider.source_subject(source, provider.adapter.inspect())))
                self.assertEqual(original.call_count, 3)
            self.assertEqual(f.c.memory.observation(), before)
            self.assertEqual(len(f.requests), 1)

    def test_operation_consumes_real_live_subject_and_keeps_post_callback_checkpoint_fence(self):
        with self.subject() as (f, permit):
            provider, plan = f.c.provider(f.a, permit, self.request())
            with patch.object(f.c, "live", wraps=f.c.live) as live:
                authorization = f.c.authority.authorize(plan)
            self.assertEqual(live.call_count, 1)
            self.assertTrue(f.c.authority.verify(authorization.evidence, purpose="policy/operation",
                subject=provider.authorization_subject(plan)))
            supplied = deepcopy(f.c.live())
            supplied["state"]["generation"] += 1
            evidence = snapshot(f.c.authority.directory)
            with self.assertRaisesRegex(ADPError, "stale or foreign"):
                f.c._validate_operation(plan, supplied)
            self.assertEqual(snapshot(f.c.authority.directory), evidence)
        # The forged observation correctly poisoned its view. A separate actual
        # owning lifetime is needed to reach the independent-callback control.
        with self.subject() as (f, permit):
            provider, plan = f.c.provider(f.a, permit, self.request())
            evidence = snapshot(f.c.authority.directory)
            actual = f.c.original_approval
            changed = []
            def approval():
                result = actual()
                fixtures.LocalPolicyObservationTests().change(f, permit, "iteration")
                changed.append(True)
                return result
            with patch.object(f.c, "original_approval", approval), self.assertRaisesRegex(ADPError, "stale or foreign"):
                f.c.authority.authorize(plan)
            self.assertEqual(changed, [True])
            self.assertEqual(snapshot(f.c.authority.directory), evidence)
            self.assertEqual(len(f.requests), 1)

    def test_arbitrary_foreign_closed_and_foreign_thread_verifiers_cannot_borrow_authority(self):
        with self.subject() as (f, permit):
            actual = PolicyProvider.inspect_repository
            captured, thread_errors, foreign_checks = [], [], []
            def inspection(provider, *, _snapshot=None, _verify=None):
                if _verify is not None:
                    source = provider.sources[0]
                    subject = provider.source_subject(source, _snapshot)
                    captured.append((provider, _snapshot, _verify, source, subject))
                    foreign = PolicyProvider(provider.adapter, sources=provider.sources, authority=provider.authority)
                    with self.assertRaisesRegex(ADPError, "local personal source batch"):
                        foreign._verified(source.evidence, source.kind.lower(), subject, _verify=_verify)
                    foreign_checks.append(True)
                    def other_thread():
                        try: _verify(source.evidence, purpose="policy/" + source.kind.lower(), subject=subject)
                        except ADPError: thread_errors.append(True)
                    thread = threading.Thread(target=other_thread)
                    thread.start(); thread.join(timeout=5)
                    self.assertFalse(thread.is_alive())
                return actual(provider, _snapshot=_snapshot, _verify=_verify)
            with patch.object(PolicyProvider, "inspect_repository", inspection):
                provider, plan = f.c.provider(f.a, permit, self.request())
            self.assertEqual((len(captured), len(thread_errors), len(foreign_checks)), (1, 1, 1))
            evidence = snapshot(f.personal.state)
            with self.assertRaisesRegex(ADPError, "local personal source batch"):
                provider.plan(plan.task, plan.request, _verify=lambda *a, **kw: True)
            _, _, closed, source, subject = captured[0]
            with self.assertRaisesRegex(ADPError, "active exact source stage"):
                closed(source.evidence, purpose="policy/" + source.kind.lower(), subject=subject)
            self.assertEqual(snapshot(f.personal.state), evidence)
            self.assertEqual(len(f.requests), 1)

    def test_source_stage_detects_real_checkpoint_change_after_safety_callback_without_new_attempt(self):
        with self.subject() as (f, permit):
            actual = PolicyProvider._safety
            changed = []
            def safety(provider, task):
                result = actual(provider, task)
                fixtures.LocalPolicyObservationTests().change(f, permit, "epoch")
                changed.append(True)
                return result
            with patch.object(PolicyProvider, "_safety", safety), \
                    patch.object(f.c.guard, "begin", wraps=f.c.guard.begin) as begin, \
                    self.assertRaisesRegex(ADPError, "owning lifetime changed"):
                f.c.provider(f.a, permit, self.request())
            self.assertEqual(changed, [True]); begin.assert_not_called()
            self.assertEqual(len(f.requests), 1)
            self.assertEqual(f.c.record()["actions"], {})

        with self.restart_subject() as (f, permit, reopen):
            before = f.c.memory.observation()
            old_view = f.c.memory._owning_view()
            actual = PolicyProvider._safety
            changed = []
            def safety(provider, task):
                result = actual(provider, task)
                reopen()  # Actual release and new invocation; no canonical write.
                self.assertIsNot(f.c.memory._owning_view(), old_view)
                self.assertEqual(f.c.memory.observation(), before)
                changed.append(True)
                return result
            with patch.object(PolicyProvider, "_safety", safety), \
                    patch.object(f.c.guard, "begin", wraps=f.c.guard.begin) as begin, \
                    self.assertRaisesRegex(ADPError, "owning lifetime changed"):
                f.c.provider(f.a, permit, self.request())
            self.assertEqual(changed, [True]); begin.assert_not_called()
            self.assertEqual(f.c.memory.observation(), before)
            self.assertEqual(len(f.requests), 1)

    def test_closing_source_stage_detects_changed_original_receipt_or_pointer(self):
        for kind in ("receipt", "pointer", "runtime"):
            with self.subTest(kind=kind), self.subject() as (f, permit):
                actual = PolicyProvider._safety
                changed = []
                def safety(provider, task):
                    result = actual(provider, task)
                    row = f.c.record()
                    if kind == "pointer":
                        row["original_review"] = "f" * 64
                        f.c.save(row)
                    elif kind == "runtime":
                        f.c.runtime.host = "fixture:changed-runtime-observer"
                    else:
                        original = f.c.worker(row["original_review"])
                        path = f.c.workers.directory / (original["request"]["id"] + ".json")
                        stored = read_private(path)
                        stored["observation"]["receipt"] = "runtime:changed"
                        atomic(path, encode(stored))
                    changed.append(True)
                    return result
                with patch.object(PolicyProvider, "_safety", safety), self.assertRaises(ADPError):
                    f.c.provider(f.a, permit, self.request())
                self.assertEqual(changed, [True])
                self.assertEqual(len(f.requests), 1)

    def test_missing_or_changed_source_proof_remains_unverified_and_cannot_submit(self):
        for changed in (False, True):
            with self.subTest(changed=changed), self.subject() as (f, permit):
                provider, plan = f.c.provider(f.a, permit, self.request())
                auth = f.c.authority.authorize(plan)
                evidence = provider.sources[0].evidence
                path = f.c.authority.directory / (evidence.reference.removeprefix("personal:") + ".json")
                if changed:
                    stored = read_private(path); stored["payload"]["digest"] = "0" * 64
                    atomic(path, encode(stored))
                else: path.unlink()
                current = provider.plan(plan.task, plan.request)
                self.assertNotEqual(current.policy_effect, Effect.ALLOW)
                action = {"operation": plan.request.operation, "revision": plan.task.revision,
                    "source_ref": plan.task.source_ref, "target": plan.target_ref,
                    "expected_target": plan.expected_target, "payload": data(plan.payload),
                    "status": "PREPARED", "observation": None}
                port = GitExecutionPort(provider.adapter.config)
                before = index_digest(f.a), snapshot(f.personal.state), f.c.memory.observation()
                with patch.object(port, "_git", wraps=port._git) as native, \
                        self.assertRaisesRegex(ADPError, "Fresh exact-operation M3 authorization"):
                    port.submit(action, provider, plan, auth)
                native.assert_not_called()
                self.assertEqual((index_digest(f.a), snapshot(f.personal.state), f.c.memory.observation()), before)
                self.assertEqual(f.c.record()["actions"], {})
                self.assertEqual(len(f.requests), 1)

    def test_skipped_source_claims_do_not_acquire_an_unrelated_original_judgment(self):
        for kind in ("untrusted", "stale"):
            with self.subTest(kind=kind), self.subject() as (f, permit):
                provider, plan = f.c.provider(f.a, permit, self.request())
                source = provider.sources[0]
                source = (replace(source, kind=SourceKind.UNTRUSTED, evidence=None) if kind == "untrusted"
                          else replace(source, observed_at=f.now - 2, expires_at=f.now - 1))
                provider.sources = (source,)
                with patch.object(f.c, "original_approval", wraps=f.c.original_approval) as original:
                    inspection = provider.inspect_repository()
                original.assert_not_called()
                self.assertEqual(inspection.sources, ())
                self.assertEqual(len(f.requests), 1)

    def test_product_authority_retains_its_existing_default_verification_path(self):
        with self.subject() as (f, permit):
            f.c.authority = ProductAuthority(f.c)
            with patch.object(f.c.authority, "_sources", side_effect=AssertionError("No Product batch borrowing")), \
                    patch.object(f.c.authority, "verify", wraps=f.c.authority.verify) as verify:
                provider, plan = f.c.provider(f.a, permit, self.request())
                self.assertEqual(plan.policy_effect, Effect.ALLOW)
                self.assertTrue(verify.called)
                self.assertEqual(provider.decide(plan, f.c.authority.authorize(plan)).effect, Effect.ALLOW)
            self.assertEqual(len(f.requests), 1)
