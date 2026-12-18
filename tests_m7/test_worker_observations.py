"""Issue79 owning facts and containment; synthetic stopped bytes, no Codex launch."""
from contextvars import copy_context
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from adp.codex_runtime import CodexExecRuntime
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_containment import admin_seal, source_seal
from adp.execution_memory import invocation_lock
from adp.execution_types import RuntimeObservation, RuntimeStatus
from adp.guard_types import data
from adp.personal_storage import create_private
from adp.schema import encode
from adp.storage import atomic
from test_config import run


class WorkerObservationTests(unittest.TestCase):
    def fixture(self, *, ignored=False):
        from test_personal_execution import PersonalExecutionTests
        f = PersonalExecutionTests(methodName="runTest"); f.setUp(); self.addCleanup(f.doCleanups)
        if ignored:
            with (f.a / ".git" / "info" / "exclude").open("a") as file:file.write("\nignored-artifact\n")
        f.enroll(); f.c.initialize_run()
        # Retain the synthetic model verdict, but parse actual protected files
        # through the production runtime observer (never spawn a Codex worker).
        dispatch = f.dispatch
        f.runtime.observe = CodexExecRuntime.observe.__get__(f.runtime, CodexExecRuntime)
        def stopped(request):
            observed = dispatch(request)
            create_private(f.runtime.directory)
            record = {"host": f.runtime.host, "request_digest": digest(request), "status": "COMPLETED",
                "pid": 987654321, "start_time": None, "context": observed.context_id,
                "result": data(observed.result), "elapsed": 1, "samples": 1, "payload_bytes": 100, "stopped": True}
            f.runtime._save(request.id, record)
            atomic(f.runtime.directory / (request.id + ".stop.json"), encode({"request_digest": digest(request),
                "pid": 987654321, "status": "EXITED", "stopped": True, "cli_exit": 0}, 2048))
            return f.runtime.observe(request.id)
        f.runtime.dispatch.side_effect = stopped
        return f

    def stopped(self):
        f = self.fixture()
        with invocation_lock(f.c.memory.control, memory=f.c.memory):
            row = f.c.workers.execute("original", f.c.context("original"), f.a)
        self.assertEqual(row["phase"], "ACCOUNTED")
        return f, row

    def test_same_owner_reuses_history_but_reopen_reads_actual_receipts(self):
        import adp.personal_workers as workers
        f, row = self.stopped()
        before, requests = f.c.memory.inspect(), len(f.requests)
        with invocation_lock(f.c.memory.control, memory=f.c.memory):
            f.c.workers.actual(row, approval=True, accounted=True)
            with (patch.object(f.runtime, "_read", wraps=f.runtime._read) as raw,
                  patch.object(f.runtime, "_stop_receipt", wraps=f.runtime._stop_receipt) as stop,
                  patch.object(workers, "prompt", wraps=workers.prompt) as prompts,
                  patch.object(workers, "read_private", wraps=workers.read_private) as records):
                for _ in range(5):
                    current = f.c.worker(row["request"]["id"])
                    self.assertEqual(f.c.workers.actual(current, approval=True, accounted=True).request_id, row["request"]["id"])
                    f.c.workers.fence()
                self.assertEqual((raw.call_count, stop.call_count, prompts.call_count, records.call_count), (0, 0, 0, 0))
            returned = f.c.worker(row["request"]["id"]); returned["context"]["purpose"] = "changed caller copy"
            self.assertEqual(f.c.worker(row["request"]["id"]), row)
        with invocation_lock(f.c.memory.control, memory=f.c.memory), patch.object(f.runtime, "_read", wraps=f.runtime._read) as raw:
            f.c.workers.actual(row, approval=True, accounted=True)
            self.assertGreater(raw.call_count, 0)
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(len(f.requests), requests)

    def test_changed_missing_replaced_and_new_worker_files_poison_only_owning_reuse(self):
        f, row = self.stopped()
        path = f.c.workers.directory / (row["request"]["id"] + ".json")
        original = path.read_bytes(); before = f.c.memory.inspect()
        for kind in ("content", "missing", "replacement", "new_record", "permissions"):
            with self.subTest(kind=kind):
                extra = f.c.workers.directory / ("f" * 64 + ".json")
                with invocation_lock(f.c.memory.control, memory=f.c.memory):
                    self.assertEqual(f.c.worker(row["request"]["id"]), row)
                    if kind == "content":
                        changed = json.loads(original); changed["context"]["purpose"] = "forged"
                        path.write_text(json.dumps(changed))
                    elif kind == "missing":path.unlink()
                    elif kind == "replacement":
                        extra.write_bytes(original); extra.chmod(0o600); os.replace(extra, path)
                    elif kind == "new_record":extra.write_bytes(original); extra.chmod(0o600)
                    else:path.chmod(0o644)
                    with self.assertRaises((ADPError, OSError)):
                        f.c.worker(row["request"]["id"])
                    if extra.exists():extra.unlink()
                    path.write_bytes(original); path.chmod(0o600)
                    with self.assertRaisesRegex(ADPError, "qualification invalidated"):
                        f.c.workers.records()
                self.assertEqual(f.c.worker(row["request"]["id"]), row)  # Cold, no old witness.
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(len(f.requests), 1)

    def test_changed_runtime_or_stop_receipt_cannot_reuse_confirmed_stop(self):
        f, row = self.stopped()
        paths = (f.runtime._path(row["request"]["id"]), f.runtime.directory / (row["request"]["id"] + ".stop.json"))
        originals = [p.read_bytes() for p in paths]; before = f.c.memory.inspect()
        for index, kind in ((0, "changed"), (0, "replacement"), (1, "missing"), (1, "unconfirmed"), (1, "permissions")):
            with self.subTest(index=index, kind=kind):
                target = paths[index]
                with invocation_lock(f.c.memory.control, memory=f.c.memory):
                    f.c.workers.actual(row, approval=True, accounted=True)
                    if kind == "missing":target.unlink()
                    elif kind == "replacement":
                        extra = target.with_suffix(".replacement"); extra.write_bytes(originals[index]); extra.chmod(0o600)
                        os.replace(extra, target)
                    elif kind == "permissions":target.chmod(0o644)
                    else:
                        value = json.loads(originals[index]); value["stopped"] = False
                        target.write_text(json.dumps(value))
                    with self.assertRaises((ADPError, OSError)):
                        f.c.workers.actual(row, approval=True, accounted=True)
                    target.write_bytes(originals[index]); target.chmod(0o600)
                    with self.assertRaisesRegex(ADPError, "qualification invalidated"):
                        f.c.workers.actual(row)
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(len(f.requests), 1)

    def test_early_missing_identity_and_malformed_request_refusals_poison_reuse(self):
        f, row = self.stopped()
        before = f.c.memory.inspect()
        for kind in ("missing_id", "wrong_id_type", "malformed_request"):
            with self.subTest(kind=kind), invocation_lock(f.c.memory.control, memory=f.c.memory):
                f.c.workers.actual(row, approval=True, accounted=True)
                with self.assertRaises(ADPError):
                    if kind == "missing_id":f.c.workers.record("f" * 64)
                    elif kind == "wrong_id_type":f.c.workers.record(None)
                    else:
                        changed = deepcopy(row); changed["request"]["seconds"] = False
                        f.c.workers.actual(changed)
                with self.assertRaisesRegex(ADPError, "qualification invalidated"):
                    f.c.workers.actual(row)
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(len(f.requests), 1)

    def test_cold_and_foreign_transaction_readers_cannot_reset_or_poison_owner(self):
        from concurrent.futures import ThreadPoolExecutor
        f, row = self.stopped()
        before = f.c.memory.inspect()
        def foreign(*, transaction=False, bad=False):
            def read():
                if bad:return f.c.workers.record(None)
                return f.c.workers.records()
            if not transaction:return read()
            with f.c.memory.transaction():
                f.c.memory.observation()  # A genuine different, qualified M1 view.
                return read()
        with ThreadPoolExecutor(max_workers=1) as pool:
            closed = f.c.workers._facts
            self.assertTrue(closed["view"]["invalid"])
            self.assertEqual(pool.submit(foreign, transaction=True).result(timeout=5), [row])
            self.assertIs(f.c.workers._facts, closed)
            # A new reader still sees the same original files and accounting;
            # transaction-only reads cannot claim even an initially empty slot.
            from adp.personal_workers import PersonalWorkers
            f.c.workers = PersonalWorkers(f.c)
            self.assertEqual(pool.submit(foreign, transaction=True).result(timeout=5), [row])
            self.assertIsNone(f.c.workers._facts)
        with invocation_lock(f.c.memory.control, memory=f.c.memory), ThreadPoolExecutor(max_workers=1) as pool:
            f.c.workers.actual(row, approval=True, accounted=True)
            owner = f.c.workers._facts
            for transaction in (False, True):
                self.assertEqual(pool.submit(foreign, transaction=transaction).result(timeout=5), [row])
                self.assertIs(f.c.workers._facts, owner)
                with self.assertRaises(ADPError):
                    pool.submit(foreign, transaction=transaction, bad=True).result(timeout=5)
                self.assertIs(f.c.workers._facts, owner)
                self.assertFalse(owner["invalid"])
                f.c.workers.actual(row, approval=True, accounted=True)
            malformed = deepcopy(row); malformed["request"]["seconds"] = False
            with self.assertRaises(ADPError):f.c.workers.actual(malformed)
            self.assertTrue(owner["invalid"])
            for transaction in (False, True):
                self.assertEqual(pool.submit(foreign, transaction=transaction).result(timeout=5), [row])
                with self.assertRaises(ADPError):
                    pool.submit(foreign, transaction=transaction, bad=True).result(timeout=5)
                self.assertIs(f.c.workers._facts, owner)
                with self.assertRaisesRegex(ADPError, "qualification invalidated"):
                    f.c.workers.actual(row, approval=True, accounted=True)
        with invocation_lock(f.c.memory.control, memory=f.c.memory), patch.object(f.runtime, "_read", wraps=f.runtime._read) as raw:
            f.c.workers.actual(row, approval=True, accounted=True)
            self.assertGreater(raw.call_count, 0)
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(len(f.requests), 1)

    def test_cold_unknown_stop_and_foreign_context_are_not_accepted(self):
        f, row = self.stopped()
        raw = f.runtime._path(row["request"]["id"]); stop = f.runtime.directory / (row["request"]["id"] + ".stop.json")
        raw_bytes, stop_bytes = raw.read_bytes(), stop.read_bytes()
        before = f.c.memory.inspect()
        for kind in ("unknown", "foreign_context", "foreign_request", "stop_binding", "nonzero_exit", "boolean_exit", "unknown_stop_status", "null_pid", "missing_stop"):
            with self.subTest(kind=kind):
                value = json.loads(raw_bytes); receipt = json.loads(stop_bytes)
                if kind == "unknown":receipt["stopped"] = False
                elif kind == "foreign_context":value["context"] = "foreign-independent-context"
                elif kind == "foreign_request":value["request_digest"] = "0" * 64
                elif kind == "stop_binding":receipt["pid"] += 1
                elif kind == "nonzero_exit":receipt["cli_exit"] = 1
                elif kind == "boolean_exit":receipt["cli_exit"] = False
                elif kind == "unknown_stop_status":receipt["status"] = "UNKNOWN"
                elif kind == "null_pid":value["pid"] = None
                raw.write_text(json.dumps(value)); stop.write_text(json.dumps(receipt))
                if kind == "missing_stop":stop.unlink()
                with invocation_lock(f.c.memory.control, memory=f.c.memory), self.assertRaises(ADPError):
                    f.c.workers.actual(row, approval=True, accounted=True)
                raw.write_bytes(raw_bytes); stop.write_bytes(stop_bytes); stop.chmod(0o600)
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(len(f.requests), 1)

    def test_source_epoch_transition_and_owner_release_cannot_keep_old_subject(self):
        f, row = self.stopped()
        with invocation_lock(f.c.memory.control, memory=f.c.memory):
            f.c.workers.actual(row, approval=True, accounted=True)
            previous = f.c.workers._facts
            f.c.memory.set_revision(f.c.task_id, "f" * 40)
            with patch.object(f.runtime, "_read", wraps=f.runtime._read) as raw:
                # Scope review is historical, not code approval of the new SHA.
                f.c.workers.actual(row, approval=True, accounted=True)
                self.assertGreater(raw.call_count, 0)
            self.assertIsNot(f.c.workers._facts, previous)
            f.c.memory.handoff()
            with self.assertRaises(ADPError):f.c.workers.actual(row, accounted=True)
        self.assertEqual(len(f.requests), 1)

    def test_failed_requested_approval_does_not_publish_a_runtime_witness(self):
        from dataclasses import replace
        from adp.guard_types import Outcome
        f = self.fixture()
        dispatch = f.runtime.dispatch.side_effect
        def rejected(request):
            observed = dispatch(request)
            raw = f.runtime._read(request.id)
            raw["result"] = data(replace(observed.result, outcome=Outcome.FAIL, approved=False, criteria=(), summary="Actual synthetic scope rejection"))
            f.runtime._save(request.id, raw)
            return f.runtime.observe(request.id)
        f.runtime.dispatch.side_effect = rejected
        with invocation_lock(f.c.memory.control, memory=f.c.memory):
            row = f.c.workers.execute("original", f.c.context("original"), f.a)
        before = f.c.memory.inspect()
        with invocation_lock(f.c.memory.control, memory=f.c.memory):
            with self.assertRaisesRegex(ADPError, "did not approve this purpose"):
                f.c.workers.actual(row, approval=True, accounted=True)
            self.assertTrue(f.c.workers._facts["invalid"])
            self.assertNotIn(row["request"]["id"], f.c.workers._facts["runtime"])
            self.assertEqual(f.c.workers.records(_observation_only=True), [row])
        self.assertEqual(f.c.memory.inspect(), before)
        with invocation_lock(f.c.memory.control, memory=f.c.memory):
            with self.assertRaises(ADPError):f.c.workers.actual(row, approval=True, accounted=True)
            f.c.memory.set_revision(f.c.task_id, "f" * 40)
            with self.assertRaisesRegex(ADPError, "qualification invalidated"):
                f.c.workers.records()

    def test_lookup_cannot_renew_an_expired_permit_or_remove_terminal_accounting(self):
        from adp.guard_types import DecisionKind, Observation, Outcome
        f, row = self.stopped()
        with invocation_lock(f.c.memory.control, memory=f.c.memory):
            f.c.workers.actual(row, approval=True, accounted=True)
            permit = f.c.reserve("same-original-finite-operation")
            requirement = permit.decision.baseline.requirement_id
            _, _, item = f.c.guard._snapshot(f.c.task_id, requirement)
            deadline = item["active"]["deadline"]
            self.assertEqual(f.c.reserve("same-original-finite-operation").token, permit.token)
            f.now = deadline + 1
            self.assertLess(f.now, f.personal.plan["window"]["expires_at"])
            before = f.c.memory.inspect()
            # Retrieval remains observational; its token is not a new ALLOW.
            self.assertEqual(f.c.reserve("same-original-finite-operation").token, permit.token)
            with self.assertRaises(ADPError) as stopped:
                f.c.allowed(requirement)
            self.assertEqual(stopped.exception.subreason, "EXPIRED_RESERVATION")
            self.assertEqual(f.c.memory.inspect(), before)
            f.c.guard.observe(f.c.task_id, requirement, permit,
                Observation(Outcome.UNKNOWN, ("synthetic:actual-overdue-accounting",), tuple(item["unresolved"]), risk="containment"))
            self.assertEqual(f.c.guard.inspect(f.c.task_id, requirement).kind, DecisionKind.STOP_UNSAFE)
            terminal = f.c.memory.inspect()
            with self.assertRaises(ADPError) as stopped:
                f.c.allowed(requirement)
            self.assertEqual(stopped.exception.subreason, "STOP_UNSAFE")
            self.assertEqual(f.c.memory.inspect(), terminal)
        self.assertEqual(len(f.requests), 1)

    def test_current_assignment_inventory_fence_and_cleanup_survive_poison(self):
        from unittest.mock import Mock
        f = self.fixture()
        with invocation_lock(f.c.memory.control, memory=f.c.memory):
            with patch.object(f.runtime, "dispatch", side_effect=KeyboardInterrupt("Interrupted original submission")), self.assertRaises(KeyboardInterrupt):
                f.c.workers.execute("original", f.c.context("original"), f.a)
            rows = f.c.workers.records(_observation_only=True)
            self.assertEqual(len(rows), 1); row = rows[0]
            self.assertEqual(row["phase"], "SUBMITTED")
            before = f.c.memory.inspect()
            running = RuntimeObservation(row["request"]["id"], f.runtime.host, RuntimeStatus.RUNNING, None,
                None, "runtime:synthetic-current-process", 0, digest(row["request"]), 0, 0, False)
            f.runtime.observe = Mock(return_value=running)
            f.runtime.cancel = Mock(return_value=RuntimeObservation(row["request"]["id"], f.runtime.host,
                RuntimeStatus.CANCELLED, None, None, "runtime:synthetic-confirmed-stop", 0, digest(row["request"]), 0, 0, True))
            # New invocation is required for forward work, even if the original
            # read-only cleanup can observe/cancel its simulated running port.
            with self.assertRaisesRegex(ADPError, "qualification invalidated"):
                f.c.workers.fence()
            f.c.stop_workers()
            f.runtime.cancel.assert_called_once_with(row["request"]["id"])
            with self.assertRaisesRegex(ADPError, "qualification invalidated"):
                f.c.workers.records()
            self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(f.requests, [])

    def test_copied_closed_view_and_orphan_assignment_cannot_reuse_inventory(self):
        f, row = self.stopped()
        with invocation_lock(f.c.memory.control, memory=f.c.memory):
            f.c.worker(row["request"]["id"]); context = copy_context()
            f.c.memory.assign(f.c.task_id, "worker:" + "f" * 64)
            with self.assertRaisesRegex(ADPError, "unmapped M1 assignment"):
                f.c.workers.fence()
        with self.assertRaises(ADPError):context.run(f.c.workers.records)
        self.assertEqual(len(f.requests), 1)

    def test_readonly_worker_contamination_is_terminal_for_each_filesystem_kind(self):
        self.contamination(("tracked", "untracked", "ignored", "symlink"))

    def test_worker_index_ref_and_configuration_changes_are_terminal(self):
        self.contamination(("configuration", "index", "ref"))

    def contamination(self, kinds):
        from adp.guard_types import DecisionKind
        for kind in kinds:
            with self.subTest(kind=kind):
                f = self.fixture(ignored=True)
                dispatch = f.runtime.dispatch.side_effect
                def contaminated(request):
                    observed = dispatch(request)
                    if kind == "tracked":(f.a / "product").write_text("unapproved tracked mutation\n")
                    elif kind == "untracked":(f.a / "untracked-artifact").write_text("left behind\n")
                    elif kind == "ignored":(f.a / "ignored-artifact").write_text("ignored but contained\n")
                    elif kind == "symlink":(f.a / "symlink-artifact").symlink_to("product")
                    elif kind == "configuration":run(f.a, "config", "core.hooksPath", "/unused-hooks")
                    elif kind == "index":run(f.a, "rm", "--cached", "--", "product")
                    else:run(f.a, "update-ref", "refs/heads/unauthorized", "HEAD")
                    return observed
                f.runtime.dispatch.side_effect = contaminated
                with invocation_lock(f.c.memory.control, memory=f.c.memory), self.assertRaises(ADPError) as refused:
                    f.c.workers.execute("original", f.c.context("original"), f.a)
                self.assertEqual(refused.exception.reason, "WORKER_CONTAMINATION")
                row = f.c.workers.records(_observation_only=True)[0]
                self.assertEqual(f.c.guard.inspect(f.c.task_id, row["requirement"]).kind, DecisionKind.STOP_UNSAFE)
                self.assertEqual(row["phase"], "SUBMITTED")
                self.assertEqual(len(f.requests), 1)

    def test_developer_outside_admitted_paths_cannot_reach_stage_or_review(self):
        from adp.guard_types import DecisionKind
        f = self.fixture()
        dispatch = f.runtime.dispatch.side_effect
        def contaminated(request):
            observed = dispatch(request)
            if json.loads(request.prompt.split("\n", 1)[1])["purpose"] == "develop":
                (Path(request.workspace) / "outside-admitted-paths").write_text("not in the original ticket\n")
            return observed
        f.runtime.dispatch.side_effect = contaminated
        _, token = f.c.invocation()
        with self.assertRaises(ADPError) as refused:
            f.c.run(reviewed=token, authorized=True)
        self.assertEqual(refused.exception.reason, "WORKER_CONTAMINATION")
        rows = f.c.workers.records()
        self.assertEqual([r["purpose"] for r in rows].count("develop"), 1)
        developer = next(r for r in rows if r["purpose"] == "develop")
        self.assertEqual(f.c.guard.inspect(f.c.task_id, developer["requirement"]).kind, DecisionKind.STOP_UNSAFE)
        self.assertEqual(len(f.requests), 2)
        self.assertFalse(any(a["operation"] in ("STAGE", "COMMIT") for a in f.c.record()["actions"].values()))


class WorkerContainmentObservationTests(unittest.TestCase):
    def test_readonly_seal_equivalence_covers_untracked_ignored_and_symlinks(self):
        from test_config import GitFixture
        f = GitFixture(methodName="runTest"); f.setUp(); self.addCleanup(f.doCleanups)
        root = f.a
        (root / "outside").write_text("tracked original\n")
        (root / ".gitignore").write_text("ignored\n")
        run(root, "add", "--", "outside", ".gitignore"); run(root, "commit", "-m", "Seed original containment inputs")
        initial = source_seal(root)
        self.assertEqual(initial, source_seal(root, ()))
        mutations = (lambda: (root / "outside").write_text("changed tracked\n"),
            lambda: (root / "untracked").write_text("unexpected\n"),
            lambda: (root / "ignored").write_text("ignored artifact\n"),
            lambda: (root / "link").symlink_to("outside"))
        for mutate in mutations:
            before = source_seal(root)
            mutate(); self.assertNotEqual(source_seal(root), before)
            self.assertEqual(source_seal(root), source_seal(root, ()))
        before = source_seal(root)
        (root / "scratch").mkdir(); (root / "scratch" / "cache").write_text("must be removed\n")
        self.assertNotEqual(source_seal(root), before)
        outside = source_seal(root, ("product",)); full = source_seal(root)
        (root / "product").write_text("admitted development\n")
        self.assertNotEqual(source_seal(root), full)
        self.assertEqual(source_seal(root, ("product",)), outside)

    def test_worktree_bounds_and_special_entries_are_not_relaxed(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for n in range(192):(root / str(n)).write_bytes(b"a" * 32768)
            self.assertEqual(source_seal(root), source_seal(root, ()))
            with (root / "too-large").open("wb") as f:f.truncate(32 * 1024 * 1024 + 1)
            with self.assertRaisesRegex(ADPError, "containment bounds"):source_seal(root)
            (root / "too-large").unlink()
            os.mkfifo(root / "pipe")
            with self.assertRaisesRegex(ADPError, "Unsupported worker filesystem entry"):source_seal(root)
            (root / "pipe").unlink()
            for n in range(192, 4097):(root / str(n)).touch()
            with self.assertRaisesRegex(ADPError, "containment bounds"):source_seal(root)

    def test_actual_admin_observation_keeps_topology_config_index_and_ref_checks(self):
        from test_personal_execution import PersonalExecutionTests
        from adp.personal_history_product_git import administration as batched
        from adp.personal_git import administration as original
        f = PersonalExecutionTests(methodName="runTest"); f.setUp(); self.addCleanup(f.doCleanups)
        run(f.a, "checkout", "-b", "work/issue-1"); f.enroll()
        self.assertEqual(original(f.a), batched(f.a))
        row = {"feature_administration": original(f.a)}
        with patch("adp.personal_runner.administration", wraps=batched) as observed:
            f.c.check_administration(row)
            self.assertEqual(observed.call_count, 1)
        changed = deepcopy(row); changed["feature_administration"]["root"]["inode"] += 1
        with self.assertRaisesRegex(ADPError, "Feature Git administration changed"):f.c.check_administration(changed)
        old = admin_seal(f.a)
        (f.a / "staged").write_text("new staged data\n"); run(f.a, "add", "--", "staged")
        self.assertNotEqual(admin_seal(f.a), old)
        indexed = admin_seal(f.a)
        run(f.a, "update-ref", "refs/heads/new-ref", "HEAD"); self.assertNotEqual(admin_seal(f.a), indexed)
        run(f.a, "config", "filter.unsafe.clean", "false")
        with self.assertRaisesRegex(ADPError, "UNSUPPORTED_GIT_FILTER"):admin_seal(f.a)

    def test_actual_batched_paths_detect_core_worktree_and_linked_commondir_changes(self):
        from test_personal_execution import PersonalExecutionTests
        f = PersonalExecutionTests(methodName="runTest"); f.setUp(); self.addCleanup(f.doCleanups)
        linked = f.base / "existing-linked-feature"
        run(f.a, "worktree", "add", "-b", "work/issue-1", str(linked))
        f.a = linked; f.enroll()
        row = {"feature_administration": f.personal.plan["administration"]}
        f.c.check_administration(row)
        original_admin = admin_seal(linked)
        elsewhere = f.base / "unexpected-worktree"; elsewhere.mkdir()
        run(linked, "config", "core.worktree", str(elsewhere))
        # Linked Git may ignore common core.worktree for its physical topology;
        # configuration bytes belong to the separate pre/post Worker admin seal.
        self.assertNotEqual(admin_seal(linked), original_admin)
        run(linked, "config", "--unset", "core.worktree")
        directory = Path(run(linked, "rev-parse", "--absolute-git-dir"))
        common = directory / "commondir"; original = common.read_bytes()
        foreign = f.base / "foreign-common.git"; foreign.mkdir()
        run(foreign, "init", "--bare", "--initial-branch=trunk")
        common.write_text(str(foreign) + "\n")
        with self.assertRaises(ADPError):f.c.check_administration(row)
        common.write_bytes(original)
        f.c.check_administration(row)
