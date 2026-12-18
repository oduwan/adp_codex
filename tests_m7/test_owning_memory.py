"""Actual M1 locks/refs/transactions; disposable repositories, no Worker."""
from copy import deepcopy
from contextvars import copy_context
import json
import os
import unittest
import threading
from types import SimpleNamespace
from unittest.mock import patch

from adp.errors import ADPError
from adp.execution_memory import ExecutionJournal, QueuedMemory, _InvocationLease, invocation_lock
from adp.memory import Memory
from adp.schema import key
from adp.storage import locked, lock_held
from test_config import run, snapshot
from test_memory import MemoryFixture


class OwningMemoryTests(MemoryFixture):
    def setUp(self):
        super().setUp()
        self.initialize()
        self.memory.add_task("original", self.sha)

    def test_pure_reads_share_one_decoded_subject_and_no_mutable_return(self):
        m = self.memory
        actual = m._read_ref
        with patch.object(m, "_read_ref", wraps=actual) as reads:
            with invocation_lock(m.control, memory=m):
                first = m.observation()
                for _ in range(5):self.assertEqual(m.observation(), first)
                first["state"]["generation"] = 999
                self.assertEqual(m.observation()["state"]["generation"], 1)
                self.assertEqual(reads.call_count, 1)
            with invocation_lock(m.control, memory=m):
                self.assertEqual(reads.call_count, 2)
        self.assertIsNone(m._view.get())

    def test_transaction_advances_exact_confirmed_source_epoch_and_guard_state(self):
        m = self.memory
        with invocation_lock(m.control, memory=m):
            first = m.observation()
            m.upgrade_guard(authorized=True)
            upgraded = m.observation()
            self.assertEqual(upgraded["state"]["revision"], first["state"]["revision"] + 1)
            epoch = upgraded["state"]["progress_guard"]["task_epochs"][key("original")]
            m.set_revision("original", "f" * 40)
            now = m.observation()
            self.assertEqual(now["tasks"][key("original")]["iteration"], 2)
            self.assertEqual(now["tasks"][key("original")]["source_revision"], "f" * 40)
            self.assertEqual(now["state"]["progress_guard"]["task_epochs"][key("original")], epoch)
            self.assertEqual(now, m.inspect())
        self.assertEqual(now, Memory(self.config()).inspect())

    def test_supplied_stale_or_foreign_observation_cannot_authorize_a_write(self):
        m = self.memory
        for changed in ("generation", "checkpoint", "repository", "task"):
            with self.subTest(changed=changed), invocation_lock(m.control, memory=m):
                observed = m.observation(); old = deepcopy(observed)
                if changed == "generation":observed["state"]["generation"] += 1
                elif changed == "checkpoint":observed["local_head"] = "f" * 40
                elif changed == "repository":observed["state"]["repository_id"] = "foreign"
                else:observed["tasks"][key("original")]["iteration"] += 1
                with self.assertRaisesRegex(ADPError, "stale or foreign"):m.observation(_observed=observed)
                with self.assertRaisesRegex(ADPError, "invalidated"):m.assign("original", "worker")
                self.assertEqual(m.inspect(), old)

    def test_only_actual_current_process_lease_and_canonical_lock_can_bind_view(self):
        m = self.memory
        for fake in (SimpleNamespace(active=True), _InvocationLease(m.control / "conductor-invocation.lock")):
            with self.assertRaises(ADPError), m.owning(fake):pass
        with invocation_lock(m.control) as lease:
            with m.owning(lease):
                pid = lease.pid
                lease.pid = -1
                with self.assertRaises(ADPError):m.observation()
                lease.pid = pid
        with self.assertRaises(ADPError), m.owning(lease):pass
        with self.assertRaises(ADPError), m.owning(None):pass

    def test_read_only_frame_cannot_create_a_transaction_lock_or_checkpoint(self):
        from adp.personal_read_frame import _READ_ONLY
        from dataclasses import replace
        m = Memory(replace(self.config(), branch="observation-only", storage=self.base / "readonly-memory"))
        self.assertFalse(m.control.exists())
        token = _READ_ONLY.set(True)
        try:
            with self.assertRaises(ADPError), m.transaction():pass
            with self.assertRaises(ADPError):m._checkpoint("a" * 40, {}, {})
            self.assertFalse(m.control.exists())
        finally:_READ_ONLY.reset(token)

    def test_expected_old_checkpoint_and_foreign_transition_refuse_without_overwrite(self):
        m = self.memory
        with invocation_lock(m.control, memory=m):
            with m.transaction():
                head, state, tasks = m._start()
                with self.assertRaisesRegex(ADPError, "expected-old"):
                    m._checkpoint("f" * 40, state, tasks)
            with self.assertRaisesRegex(ADPError, "invalidated"):m.observation()
        with invocation_lock(m.control, memory=m):
            self.other.initialize(authorized=True)
            owner = m.observation()["state"]["owner"]["id"]
            self.other.claim("new-owner", takeover=True, confirmed_stopped_owner=owner)
            before = run(self.remote, "rev-parse", "refs/heads/" + m.branch)
            with self.assertRaisesRegex(ADPError, "checkpoint changed"):m.observation()
            with self.assertRaises(ADPError):m.set_revision("original", "e" * 40)
            self.assertEqual(run(self.remote, "rev-parse", "refs/heads/" + m.branch), before)

    def test_current_owner_pending_dirty_and_physical_hidden_change_refuse(self):
        m = self.memory
        for fault in ("owner", "pending", "dirty", "hidden"):
            with self.subTest(fault=fault):
                credential = (m.control / "owner.json").read_bytes()
                raw = (m.path / "state.json").read_bytes()
                with invocation_lock(m.control, memory=m):
                    if fault == "owner":(m.control / "owner.json").unlink()
                    elif fault == "pending":(m.control / "pending.json").write_text("{}");
                    else:
                        changed = json.loads(raw); changed["revision"] += 1
                        if fault == "hidden":run(m.path, "update-index", "--assume-unchanged", "state.json")
                        (m.path / "state.json").write_text(json.dumps(changed))
                    fault_state = snapshot(m.path)
                    with self.assertRaises(ADPError):m.set_revision("original", "f" * 40)
                    self.assertEqual(snapshot(m.path), fault_state)
                if fault == "owner":(m.control / "owner.json").write_bytes(credential)
                elif fault == "pending":(m.control / "pending.json").unlink()
                else:
                    (m.path / "state.json").write_bytes(raw)
                    run(m.path, "update-index", "--no-assume-unchanged", "state.json")
                self.assertEqual((m.path / "state.json").read_bytes(), raw)

    def test_lost_checkpoint_reply_poison_then_reopen_observes_once(self):
        m = self.memory; finish = m._finish
        start = m.inspect()["state"]["revision"]
        def lost(*args, **kwargs):
            finish(*args, **kwargs)
            raise OSError("Synthetic lost confirmed checkpoint reply")
        with invocation_lock(m.control, memory=m):
            with patch.object(m, "_finish", side_effect=lost), self.assertRaises(OSError):
                m.set_revision("original", "f" * 40)
            with self.assertRaisesRegex(ADPError, "invalidated"):m.assign("original", "worker")
        with invocation_lock(m.control, memory=m):
            observed = m.observation()
            self.assertEqual(observed["state"]["revision"], start + 1)
            self.assertEqual(observed["tasks"][key("original")]["source_revision"], "f" * 40)
            self.assertEqual(m.set_revision("original", "f" * 40), observed)

    def test_interrupted_checkpoint_is_not_busy_or_cached_and_recovers_original(self):
        m = self.memory
        with invocation_lock(m.control, memory=m):
            with patch.object(m, "_finish", side_effect=InterruptedError("Synthetic pending prefix")), self.assertRaises(InterruptedError):
                m.set_revision("original", "f" * 40)
            with self.assertRaises(ADPError):m.observation()
        pending = (m.control / "pending.json").read_bytes()
        self.assertEqual(m.inspect()["health"], "RECOVERY_REQUIRED")
        self.assertEqual((m.control / "pending.json").read_bytes(), pending)
        restored = Memory(self.config()).recover()
        self.assertEqual(restored["tasks"][key("original")]["source_revision"], "f" * 40)
        self.assertEqual(restored["health"], "SYNCED")

    def test_exact_purpose_fences_observe_actual_pending_prefixes_not_the_view(self):
        m = self.memory
        purpose = {"policy": "ACCOUNTING_EXPIRY_CONTINUATION", "stage": "guard", "subject": "d" * 64}
        for interrupted in (False, True):
            with self.subTest(interrupted=interrupted):
                before = m.inspect()
                expected = deepcopy(before["state"]);expected["revision"] += 1
                visits = []
                def fence():
                    observed = m.inspect(recovery=True)
                    pending = m._recovery_document(protected=True)
                    self.assertEqual(observed["state"]["owner"], before["state"]["owner"])
                    self.assertTrue(observed["local_owner"])
                    self.assertEqual(observed["state"]["generation"], before["state"]["generation"])
                    if pending is not None:
                        self.assertEqual(pending["base"], before["local_head"])
                        self.assertEqual(pending["policy_fence"], purpose)
                        self.assertEqual(pending["state"], expected)
                        self.assertEqual(pending["tasks"], before["tasks"])
                        self.assertEqual(observed["health"], "RECOVERY_REQUIRED")
                        self.assertIn(observed["state"], (before["state"], expected))
                    visits.append((pending is not None, observed["local_head"]))
                    if interrupted and pending is not None:raise InterruptedError("Exact owned pending fence")
                with invocation_lock(m.control, memory=m):
                    if interrupted:
                        with self.assertRaises(InterruptedError), m.transaction():
                            head, state, tasks = m._start()
                            m._checkpoint(head, state, tasks, _purpose=purpose, _fence=fence)
                        with self.assertRaises(ADPError):m.observation()
                    else:
                        with m.transaction():
                            head, state, tasks = m._start()
                            m._checkpoint(head, state, tasks, _purpose=purpose, _fence=fence)
                        self.assertEqual(m.observation()["state"], expected)
                        self.assertEqual(m.observation(), m.inspect())
                self.assertTrue(any(pending for pending, _ in visits))
                if not interrupted:
                    self.assertEqual(len({head for pending, head in visits if pending}), 2)
                if interrupted:
                    actual_journal = (m.control / "pending.json").read_bytes()
                    self.assertEqual(m.inspect(recovery=True)["health"], "RECOVERY_REQUIRED")
                    self.assertEqual((m.control / "pending.json").read_bytes(), actual_journal)
                    def recovering():
                        # A separate explicit fixture recovery validates the
                        # exact original purpose; it issues no external grant.
                        self.assertEqual(m._recovery_document(protected=True)["policy_fence"], purpose)
                    with self.assertRaises(ADPError):
                        m.recover(_purpose={**purpose, "subject": "e" * 64}, _fence=recovering, before_effects=recovering)
                    self.assertEqual((m.control / "pending.json").read_bytes(), actual_journal)
                    recovered = m.recover(_purpose=purpose, _fence=recovering, before_effects=recovering)
                    self.assertEqual(recovered["state"], expected)

    def test_actual_writer_overlap_is_bounded_read_only_then_coherent(self):
        m = self.memory
        entered, release = threading.Event(), threading.Event()
        failures = []
        actual = m._write_files
        def paused(*args, **kwargs):
            entered.set()
            if not release.wait(10):raise AssertionError("Test writer was not released")
            return actual(*args, **kwargs)
        def writer():
            try:m.set_revision("original", "f" * 40)
            except BaseException as exc:failures.append(exc)
        with patch.object(m, "_write_files", side_effect=paused):
            thread = threading.Thread(target=writer);thread.start()
            try:
                self.assertTrue(entered.wait(10))
                before = snapshot(self.base)
                for reader in (m, Memory(self.config()), QueuedMemory(m)):
                    result = reader.inspect()
                    self.assertEqual(result["health"], "OBSERVATION_UNAVAILABLE")
                    self.assertEqual(result["foreground"], "UNKNOWN")
                    self.assertNotIn("state", result)
                self.assertEqual(snapshot(self.base), before)
            finally:
                release.set();thread.join(10)
            self.assertFalse(thread.is_alive());self.assertEqual(failures, [])
        self.assertEqual(m.inspect()["tasks"][key("original")]["source_revision"], "f" * 40)

    def test_no_writer_corruption_and_unsafe_lock_are_not_busy(self):
        m = self.memory
        path = m.path / "unexpected"
        path.write_text("not a canonical file")
        with self.assertRaises(ADPError):m.inspect()
        path.unlink()
        lock = m.control / "lock"; lock.unlink();os.mkfifo(lock)
        with self.assertRaisesRegex(ADPError, "regular file"):m.inspect()
        lock.unlink();lock.symlink_to(self.a / "product")
        with self.assertRaises((ADPError, OSError)):m.inspect()

    def test_copied_context_cannot_reuse_a_released_lock_or_closed_view(self):
        m = self.memory
        with locked(m.control):
            copied_lock = copy_context()
            with m.transaction():
                m._start()
                copied_view = copy_context()
            with self.assertRaisesRegex(ADPError, "invalidated"):copied_view.run(m.observation)
        self.assertFalse(copied_lock.run(lock_held, m.control))
        entered, release = threading.Event(), threading.Event()
        def writer():
            with locked(m.control):
                entered.set();release.wait(10)
        thread = threading.Thread(target=writer);thread.start()
        try:
            self.assertTrue(entered.wait(10))
            self.assertEqual(copied_lock.run(m.inspect)["health"], "OBSERVATION_UNAVAILABLE")
        finally:
            release.set();thread.join(10)
        self.assertFalse(thread.is_alive())

    def test_standalone_transaction_and_release_keep_one_original_state_store(self):
        m = self.memory
        with patch.object(m, "_read_ref", wraps=m._read_ref) as reads:
            with m.transaction():
                m._start()
                with patch.object(m, "_view_boundary", wraps=m._view_boundary) as boundary:
                    first = m.observation()
                    for _ in range(4):self.assertEqual(m.observation(), first)
                    boundary.assert_not_called()
            self.assertEqual(reads.call_count, 1)
        with invocation_lock(m.control, memory=m):
            m.handoff()
            with self.assertRaises(ADPError):m.assign("original", "worker")
        self.assertFalse(m.inspect()["local_owner"])


class ConcurrentPersonalStatusTests(unittest.TestCase):
    def test_signed_status_does_not_wait_on_the_internal_mutation_mutex(self):
        from execution_fixtures import ExecutionFixture
        f = ExecutionFixture(methodName="runTest");f.setUp();self.addCleanup(f.doCleanups)
        entered, release = threading.Event(), threading.Event()
        failures = []
        write_files = f.memory._write_files
        def paused(*args, **kwargs):
            entered.set()
            if not release.wait(10):raise AssertionError("Signed writer not released")
            return write_files(*args, **kwargs)
        def write():
            try:f.memory.add_task("signed-status-overlap")
            except BaseException as error:failures.append(error)
        with patch.object(f.memory, "_write_files", side_effect=paused):
            thread = threading.Thread(target=write);thread.start()
            try:
                self.assertTrue(entered.wait(10))
                before = snapshot(f.base)
                result = f.conductor.status()
                self.assertEqual(result["status"], "OBSERVATION_UNAVAILABLE")
                self.assertEqual(result["foreground"], "UNKNOWN")
                self.assertEqual(snapshot(f.base), before)
            finally:
                release.set();thread.join(10)
            self.assertFalse(thread.is_alive());self.assertEqual(failures, [])
        result = f.conductor.status()
        self.assertEqual(result["observation_scope"], "COHERENT_COMMITTED_M1_NOT_REMOTE_READINESS")
        self.assertEqual(result["memory_checkpoint"], f.memory.inspect()["local_head"])

    def test_actual_personal_and_codex_status_during_atomic_writer_never_mutate(self):
        from test_status_dispatch import StatusDispatchTests, STATUS_COMMANDS
        from adp.personal_runner import PersonalCoordinator
        from adp import storage
        f = StatusDispatchTests(methodName="runTest"); f.setUp();self.addCleanup(f.doCleanups)
        c = PersonalCoordinator(f.personal, f.transport, None, clock=lambda:f.now)
        entered, release = threading.Event(), threading.Event()
        failures = []
        replace = storage.os.replace
        def paused(old, new):
            if new == c.memory.path / "state.json":
                entered.set()
                if not release.wait(10):raise AssertionError("Writer not released")
            return replace(old, new)
        def write():
            try:c.memory.add_task("controlled-status-overlap", run(f.a, "rev-parse", "HEAD"))
            except BaseException as error:failures.append(error)
        with patch("adp.storage.os.replace", side_effect=paused):
            thread = threading.Thread(target=write);thread.start()
            try:
                self.assertTrue(entered.wait(10))
                before = snapshot(f.base);diagnostic = f.diagnostic.read_bytes()
                for family in ("personal", "codex"):
                    for action in STATUS_COMMANDS:
                        with self.subTest(family=family, action=action):
                            report, _ = f.invoke(family, action)
                            self.assertNotEqual(report["status"], "RUNNING")
                            self.assertNotIn(report["status"], ("READY", "ACCEPTED", "REPORTED"))
                            self.assertEqual(f.diagnostic.read_bytes(), diagnostic)
                            self.assertEqual(snapshot(f.base), before)
            finally:
                release.set();thread.join(10)
            self.assertFalse(thread.is_alive());self.assertEqual(failures, [])
        self.assertEqual(c.memory.inspect()["health"], "SYNCED")


class OwningLineageTests(MemoryFixture):
    def test_seeded_canonical_episode_keeps_terminal_parent_and_monotonic_consumption(self):
        """M1 seeded lineage, not an archival preview/authority qualification."""
        from adp.accounting_policy import CAPS, child_id, consume_request, install
        from adp.discovery_schema import digest
        from adp.guard import ProgressGuard
        from adp.guard_schema import requirement_id
        from adp.guard_types import Action, ActionKind, Requirement
        from test_guard import SyntheticAuthority
        m = self.memory;self.initialize()
        parent, episode, criterion = "personal:original-disposable", "e" * 64, "c" * 64
        m.add_task(parent, self.sha);m.upgrade_guard(authorized=True);ExecutionJournal(m).upgrade(authorized=True)
        clock = [100]
        authority = SyntheticAuthority()
        guard = ProgressGuard(m, authority=authority, clock=lambda:clock[0])
        spec = Requirement(parent, "product", ("original-ticket:" + criterion,))
        identifier = guard.register(parent, spec, authority.attest(guard.admission_subject(parent, spec), "admission"))
        assignment = m.assign(parent, "synthetic-stopped-original")
        guard.begin(parent, identifier, Action("synthetic-stopped-original", ActionKind.CHECK,
            "exact original synthetic reservation", "One original observation", seconds=1))
        initial = m.inspect()["local_head"]
        clock[0] += 2
        guard.abandon(parent, identifier, evidence_reference="fixture:original-stopped-NOTRUN")
        terminal = m.inspect()["local_head"]
        m.deliver({"schema_version": 1, **assignment, "result": {"outcome": "UNKNOWN",
            "summary": "Synthetic stopped NOTRUN; not accepted implementation", "evidence": ["fixture:original-NOTRUN"]}})
        m.accept(assignment["assignment_id"])
        before = m.inspect();old = before["state"]["progress_guard"]["requirements"][identifier]
        child = child_id(parent, episode)
        previous_used = {name: 0 for name in CAPS}
        previous_used.update(scope_reviewers=1, developers=1)
        relation = {"schema_version": 1, "policy": "ACCOUNTING_EXPIRY_CONTINUATION", "episode": episode,
            "repository_id": m.config.identity, "issue_id": "opaque-original-1", "issue_revision": criterion,
            "parent_id": parent, "child_id": child, "parent_task": key(parent), "child_task": key(child),
            "parent_requirement": identifier, "child_requirement": requirement_id(child, "product"),
            "checkpoints": {"initial": initial, "guard": terminal, "result": before["local_head"]},
            "parent_guard": digest(old), "parent_task_digest": digest(before["tasks"][key(parent)]),
            **{name: "d" * 64 for name in ("archive", "blueprint", "plan", "grant", "host")},
            "generation": before["state"]["generation"], "window": {"issued_at": 102, "expires_at": 162},
            "allocations": {"previous": dict(CAPS), "previous_used": previous_used,
                "current": {**CAPS, "forensic_reviewers": 0}},
            "usage": {"requests": {}, "observations": 0, "checks": 0, "check_ids": [], "seconds": 0, "samples": 0, "payload_bytes": 0}}
        with invocation_lock(m.control, memory=m):
            with m.transaction():
                head, state, tasks = m._start()
                install(state, tasks, relation)
                m._checkpoint(head, state, tasks)
            with m.transaction():
                head, state, tasks = m._start()
                consume_request(state, key(child), "b" * 64, "original")
                m._checkpoint(head, state, tasks)
            current = m.observation()
            self.assertEqual(current["state"]["progress_guard"]["requirements"][identifier], old)
            self.assertEqual(current["tasks"][key(parent)], before["tasks"][key(parent)])
            self.assertEqual(current["state"]["generation"], before["state"]["generation"])
            # This seeded canonical relation is not external H3 authority.
            with self.assertRaises(ADPError):
                guard.begin(child, relation["child_requirement"], Action("synthetic", ActionKind.CHECK,
                    "No external episode qualification", "No Worker permitted", seconds=1))
            self.assertEqual(m.observation(), current)
            with m.transaction():
                head, state, tasks = m._start()
                state["progress_guard"]["accounting_continuation"]["usage"]["requests"].clear()
                with self.assertRaisesRegex(ADPError, "append-only"):m._checkpoint(head, state, tasks)
            with self.assertRaisesRegex(ADPError, "invalidated"):m.observation()
        with invocation_lock(m.control, memory=m):
            self.assertEqual(m.observation(), current)
            with m.transaction():
                head, state, tasks = m._start()
                state["progress_guard"]["requirements"][identifier]["counters"]["stalls"] = 0
                with self.assertRaises(ADPError):m._checkpoint(head, state, tasks)
        self.assertEqual(m.inspect(), current)
