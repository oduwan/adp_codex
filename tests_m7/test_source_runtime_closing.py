"""Actual closed source stages; protected synthetic receipts, no Codex launch."""
from contextlib import contextmanager, ExitStack
from dataclasses import replace
import hashlib
import json
import time
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.execution_ports import GitExecutionPort
from adp.guard_types import data
from adp.personal_storage import read_private
from adp.policy import PolicyProvider
from adp.policy_types import Effect, Operation, Request
from adp.schema import encode
from adp.storage import atomic
import adp.personal_workers as workers
import adp.personal_storage as storage
import adp.runtime_limits as limits
from test_config import snapshot


class SourceRuntimeClosingTests(unittest.TestCase):
    @contextmanager
    def subject(self, *, native=True):
        from test_local_policy_documents import LocalPolicyDocumentTests
        with LocalPolicyDocumentTests(methodName="runTest").subject(native=native) as (f, permit):
            yield f, f.c.reserve("f4-source-close") if permit is None else permit

    def exercise(self, change=None, *, evict=False, native=True):
        with self.subject(native=native) as (f, permit):
            original = f.c.worker(f.c.record()["original_review"])
            request = original["request"]["id"]
            before = f.c.memory.observation()
            source = snapshot(f.a)
            old_proofs = snapshot(f.c.authority.directory)
            state = {"closing": False}
            counts, closing = {}, {}
            retained, mutation = [], []
            elapsed = {}
            actual_safety = PolicyProvider._safety
            def safety(provider, task):
                result = actual_safety(provider, task)
                self.assertFalse(state["closing"])
                scope = f.c.workers._scope()
                self.assertIsNotNone(scope)
                self.assertEqual(request in scope["runtime"], native)
                retained.append(snapshot(f.c.authority.directory))
                if evict:
                    scope["runtime"].pop(request, None)  # Loss of a witness grants no authority.
                if change is not None:
                    if change == "custom-result":
                        f.observed[request] = replace(f.observed[request], context_id="synthetic:changed-original-context")
                    else:
                        path = f.runtime.directory / (request + (".stop.json" if "stop" in change else ".json"))
                        raw = path.read_bytes()
                        if change.startswith("missing"):
                            path.unlink()
                        elif change.startswith("substituted"):
                            atomic(path, raw)  # Same bytes, different protected file identity.
                        elif change.startswith("malformed"):
                            atomic(path, b"{malformed")
                        else:
                            row = read_private(path)
                            if "unconfirmed" in change: row["stopped"] = False
                            elif "stop" in change: row["cli_exit"] = 1
                            else: row["context"] = "synthetic:changed-original-context"
                            atomic(path, encode(row))
                    mutation.append(change)
                state["closing"] = True
                return result
            def forward(original_function, name):
                def call(*args, **kwargs):
                    counts[name] = counts.get(name, 0) + 1
                    if state["closing"]: closing[name] = closing.get(name, 0) + 1
                    return original_function(*args, **kwargs)
                return call
            @contextmanager
            def span(name, **kwargs):
                if name == "git.native":
                    counts[name] = counts.get(name, 0) + 1
                    if state["closing"]: closing[name] = closing.get(name, 0) + 1
                with original_span(name, **kwargs): yield
            original_span = limits.work_span
            result, failure = None, None
            start, cpu = time.perf_counter(), time.process_time()
            with ExitStack() as patches:
                for obj, name, label in ((f.c, "original_approval", "original_approval"),
                        (f.c.workers, "actual", "actual"), (f.c.workers, "_runtime", "_runtime"),
                        (f.runtime, "_read", "receipt_read"), (f.runtime, "_stop_receipt", "stop_read"),
                        (workers, "evidence_identity", "worker_file_identity"),
                        (storage, "evidence_identity", "runtime_file_identity")):
                    patches.enter_context(patch.object(obj, name, forward(getattr(obj, name), label)))
                patches.enter_context(patch.object(limits, "work_span", span))
                patches.enter_context(patch.object(PolicyProvider, "_safety", safety))
                begin = patches.enter_context(patch.object(f.c.guard, "begin", wraps=f.c.guard.begin))
                submit = patches.enter_context(patch.object(GitExecutionPort, "submit", wraps=GitExecutionPort.submit))
                try:
                    provider, result = f.c.provider(f.a, permit, Request(Operation.STAGE, paths=("product",)))
                except (ADPError, OSError) as error:
                    failure = error
                elapsed = {"wall_seconds": time.perf_counter() - start, "cpu_seconds": time.process_time() - cpu}
                begin.assert_not_called(); submit.assert_not_called()
            self.assertTrue(state["closing"])
            self.assertEqual(len(f.requests), 1)
            self.assertEqual(f.c.memory.observation(), before)
            self.assertEqual(snapshot(f.a), source)
            after_proofs = snapshot(f.c.authority.directory)
            self.assertTrue(all(after_proofs.get(k) == v for k, v in old_proofs.items()))
            self.assertTrue(all(after_proofs.get(k) == v for k, v in retained[0].items()))
            self.assertGreater(len(retained[0]), len(old_proofs))
            safe_reason = (str(failure) if type(failure) is ADPError else
                "PROTECTED_EVIDENCE_UNAVAILABLE" if isinstance(failure, OSError) else None)
            print("F4_CLOSE", json.dumps({"change": change, "evicted": evict, "native": native,
                "completed": result is not None, "result_effect": result.policy_effect if result else None,
                "failure_type": type(failure).__name__ if failure else None, "predicate": safe_reason,
                "counts": counts, "closing_counts": closing, "worker_dispatches_after_original": len(f.requests)-1,
                "new_reservations_in_stage": begin.call_count, "git_effect_submissions": submit.call_count,
                "immutable_proof_count_before_close": len(retained[0]), "proofs_preserved": True,
                **elapsed}, sort_keys=True), flush=True)
            if change is None:
                if failure is not None: raise failure
                self.assertEqual(result.policy_effect, Effect.ALLOW)
                self.assertEqual(counts["original_approval"], 1)
                self.assertEqual(closing.get("_runtime", 0), 1)
                self.assertEqual(closing.get("actual", 0), int(evict or not native))
                if native and not evict:
                    self.assertEqual(closing.get("receipt_read", 0), 0)
                    self.assertEqual(closing.get("stop_read", 0), 0)
                    self.assertEqual(closing.get("runtime_file_identity", 0), 0)
                else:
                    self.assertEqual(closing["actual"], 1)
            else:
                self.assertIsNotNone(failure, "Source stage completed after actual runtime evidence drift")
                self.assertIsNone(result)
                if change == "cold-unconfirmed-stop" or change == "custom-result":
                    self.assertEqual(safe_reason, "Actual stopped worker/owner/request provenance differs")
                elif not change.startswith("missing"):
                    self.assertEqual(safe_reason, "Stopped runtime evidence changed within the owning operation")
                with self.assertRaisesRegex(ADPError, "qualification invalidated"):
                    f.c.workers.records()

    def test_unchanged_witness_closes_without_runtime_history_replay(self):
        self.exercise()

    def test_changed_runtime_receipt_refuses_at_source_close(self):
        self.exercise("changed-runtime")

    def test_changed_stop_receipt_refuses_at_source_close(self):
        self.exercise("changed-stop")

    def test_missing_runtime_and_stop_receipts_refuse(self):
        for kind in ("missing-runtime", "missing-stop"):
            with self.subTest(kind=kind): self.exercise(kind)

    def test_substituted_runtime_and_stop_receipts_refuse(self):
        for kind in ("substituted-runtime", "substituted-stop"):
            with self.subTest(kind=kind): self.exercise(kind)

    def test_malformed_runtime_and_stop_receipts_refuse(self):
        for kind in ("malformed-runtime", "malformed-stop"):
            with self.subTest(kind=kind): self.exercise(kind)

    def test_absent_witness_authenticates_actual_original_again(self):
        self.exercise(evict=True)

    def test_absent_witness_cannot_accept_unconfirmed_stop(self):
        self.exercise("cold-unconfirmed-stop", evict=True)

    def test_custom_original_observer_retains_actual_authentication(self):
        self.exercise(native=False)

    def test_custom_observer_cannot_substitute_qualified_original(self):
        self.exercise("custom-result", native=False)

    def test_successful_runtime_lookup_must_match_the_qualified_observation(self):
        with self.subject() as (f, permit):
            before = f.c.memory.observation()
            original = f.c.worker(f.c.record()["original_review"])
            actual_safety = PolicyProvider._safety
            reached, proofs = [], []
            def safety(provider, task):
                result = actual_safety(provider, task)
                scope = f.c.workers._scope()
                witness = scope["runtime"][original["request"]["id"]]
                witness["observed"] = replace(witness["observed"], context_id="synthetic:foreign-witness-context")
                proofs.append(snapshot(f.c.authority.directory))
                reached.append(True)
                return result
            with patch.object(PolicyProvider, "_safety", safety), \
                    patch.object(f.runtime, "_read", wraps=f.runtime._read) as read, \
                    patch.object(f.runtime, "_stop_receipt", wraps=f.runtime._stop_receipt) as stop, \
                    patch.object(f.c.guard, "begin", wraps=f.c.guard.begin) as begin, \
                    patch.object(GitExecutionPort, "submit", wraps=GitExecutionPort.submit) as submit, \
                    self.assertRaisesRegex(ADPError, "Original stopped runtime evidence changed during source qualification"):
                f.c.provider(f.a, permit, Request(Operation.STAGE, paths=("product",)))
            self.assertEqual(reached, [True])
            read.assert_not_called(); stop.assert_not_called()
            begin.assert_not_called(); submit.assert_not_called()
            self.assertEqual(f.c.memory.observation(), before)
            self.assertEqual(len(f.requests), 1)
            self.assertEqual(snapshot(f.c.authority.directory), proofs[0])
            with self.assertRaisesRegex(ADPError, "qualification invalidated"):
                f.c.workers.records()
