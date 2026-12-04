"""Current D2 core: real local Git/locks/files; no pilot or external transport."""
from __future__ import annotations

import copy
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from unittest.mock import patch

from adp.errors import ADPError, AuthorityError, Conflict
from adp.execution_memory import ExecutionJournal, invocation_lock
from adp.guard import GuardRefusal, ProgressGuard
from adp.guard_types import Action, ActionKind, Attestation, DecisionKind, Observation, Outcome, Requirement
from adp.memory import Memory
from adp.schema import bundle, encode, key
from adp.storage import atomic, locked

AUTHOR = ("Fixture", "fixture@example.com")
REF = "refs/heads/adp/current"
RID = "fixture:current-core"
REV = "a" * 40


def files(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


class Authority:
    """Explicit synthetic independent authority; real Guard performs validation."""
    def __init__(self): self.accepted = set()
    def attest(self, subject, purpose):
        proof = Attestation("independent-fixture", "fixture:" + purpose, subject)
        self.accepted.add((proof, purpose)); return proof
    def verify(self, evidence, *, purpose, subject):
        return evidence.subject == subject and (evidence, purpose) in self.accepted


class CanonicalMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="adp-d2-core-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.m = self.reopen()

    def reopen(self):
        return Memory(self.root / "namespace", RID, ref=REF, author=AUTHOR)

    def owned(self):
        self.m.initialize(authorized=True)
        self.m.claim("fixture-owner")
        return self.m

    def envelope(self):
        self.m.add_task("original", REV)
        return {"schema_version": 1, **self.m.assign("original", "synthetic-worker"),
                "result": {"outcome": "PASS", "summary": "Synthetic bounded result", "evidence": ["fixture:local"]}}

    def interrupt(self, stage, operation="add"):
        """Stop an actual child between actual native steps; always wait/reap.

        Fault injection only pauses native execution; no authority or CAS result
        is supplied by the fixture. This does not emulate power failure.
        """
        marker = self.root / "ready"
        marker.unlink(missing_ok=True)
        script = r'''
import os, sys, time
from pathlib import Path
from adp.memory import Memory
m=Memory(Path(sys.argv[1]), "fixture:current-core", ref="refs/heads/adp/current", author=("Fixture","fixture@example.com"))
real=m._write_git
stage=sys.argv[3]
def pause():
 Path(sys.argv[2]).write_text("ready")
 while True: time.sleep(1)
def call(*a, **kw):
 if "update-ref" in a and stage == "before": pause()
 out=real(*a, **kw)
 if "update-ref" in a and stage == "after": pause()
 return out
m._write_git=call
if stage == "orphan":
 original=m._finish
 def finish(*a, **kw): raise AssertionError("not reached")
 original_candidate=m._candidate
 def candidate(*a, **kw):
  result=original_candidate(*a, **kw); pause(); return result
 m._candidate=candidate
operation=sys.argv[4]
if operation == "initialize":m.initialize(authorized=True)
elif operation == "claim":m.claim("interrupted-owner")
elif operation == "accept":m.accept(sys.argv[5])
else:m.add_task("interrupted", "a"*40)
'''
        args = [sys.executable, "-c", script, str(self.m.directory), str(marker), stage, operation]
        if operation == "accept": args.append(self.delivery_id)
        with open(self.root / "child.log", "wb") as output:
            p = subprocess.Popen(args, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                deadline = time.monotonic() + 30
                while not marker.exists():
                    if p.poll() is not None: self.fail((self.root / "child.log").read_text())
                    if time.monotonic() >= deadline: self.fail("Child did not reach native boundary")
                    time.sleep(.01)
                os.killpg(p.pid, signal.SIGTERM)
                self.assertEqual(p.wait(timeout=10), -signal.SIGTERM)
            finally:
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGKILL); p.wait(timeout=10)
        self.assertIsNotNone(p.returncode)

    def test_initialization_is_one_bare_store_current_schema_and_explicit(self):
        before = files(self.root)
        self.assertEqual(self.m.inspect()["health"], "UNINITIALIZED")
        with self.assertRaises(AuthorityError): self.m.initialize()
        self.assertEqual(files(self.root), before)
        observed = self.m.initialize(authorized=True)
        self.assertEqual(observed["state"], self.m._initial_state())
        self.assertEqual(observed["tasks"], {})
        self.assertEqual(self.m._commit(observed["checkpoint"])[1], [])
        self.assertEqual(self.m._write_git("rev-parse", "--is-bare-repository").strip(), b"true")
        self.assertEqual(set(p.name for p in self.m.directory.iterdir()), {"coordination.git", "control", "inbox"})
        self.assertFalse((self.m.store / "index").exists())
        self.assertFalse((self.m.directory / "state.json").exists())
        self.assertEqual(self.m.initialize(authorized=True)["checkpoint"], observed["checkpoint"])
        with self.assertRaises(ADPError): self.m.initialize(authorized=True, initial_only=True)
        self.assertEqual(self.m._write_git("ls-tree", "--name-only", observed["checkpoint"]).splitlines(), [b"state.json"])

    def test_exact_parent_revision_and_unchanged_task_blob_reuse(self):
        self.owned(); self.m.add_task("first", REV)
        with invocation_lock(self.m.control, memory=self.m):
            before = self.m.observation(); metadata = {}
            self.m._read_ref(before["checkpoint"], _metadata=metadata)
            with patch.object(self.m, "_write_git", wraps=self.m._write_git) as calls:
                after = self.m.add_task("second", REV)
            written = [c for c in calls.call_args_list if "hash-object" in c.args]
            self.assertEqual(len(written), 2)  # state + new task; unchanged first blob reused
            after_meta = {}; self.m._read_ref(after["checkpoint"], _metadata=after_meta)
            name = "tasks/" + key("first") + ".json"
            self.assertEqual(metadata["blobs"][name], after_meta["blobs"][name])
            self.assertEqual(after_meta["parents"], [before["checkpoint"]])
            self.assertEqual(after["state"]["revision"], before["state"]["revision"] + 1)
            self.assertEqual(self.m.observation(), after)

    def test_native_expected_old_race_refuses_and_preserves_pending(self):
        self.owned(); original = self.m.inspect()["checkpoint"]
        real = self.m._write_git; competitor = None
        def race(*args, **kw):
            nonlocal competitor
            if "update-ref" in args and competitor is None:
                state, tasks = self.m._read_ref(original)
                state["revision"] += 1
                competitor = self.m._candidate(original, state, tasks, {}, {})[0]
                real("update-ref", "--no-deref", self.m.ref, competitor, original)
            return real(*args, **kw)
        with patch.object(self.m, "_write_git", side_effect=race):
            with self.assertRaisesRegex(Conflict, "CAS failed"): self.m.add_task("raced", REV)
        pending = self.m._recovery_document()
        self.assertNotEqual(pending["candidate"], competitor)
        self.assertEqual(self.m._head(), competitor)
        with self.assertRaisesRegex(ADPError, "conflicts"): self.m.recover()
        self.assertEqual(self.m._recovery_document(), pending)

    def test_stale_start_and_symbolic_or_foreign_ref_are_refused(self):
        self.owned(); old = self.m.inspect(); self.m.add_task("current", REV)
        with self.m.transaction():
            with self.assertRaisesRegex(ADPError, "expected-old"): self.m._checkpoint(old["checkpoint"], old["state"], old["tasks"])
        actual = self.m._head()
        self.m._write_git("symbolic-ref", self.m.ref, "refs/heads/missing")
        with self.assertRaisesRegex(ADPError, "symbolic"): self.m.inspect()
        (self.m.store / self.m.ref).write_text(actual + "\n")
        self.m._write_git("update-ref", "refs/heads/foreign", actual)
        with self.assertRaisesRegex(ADPError, "Ambiguous"): self.m.inspect()

    def test_before_cas_process_interruption_recovers_exact_candidate_once(self):
        self.owned(); before = self.m.inspect()
        self.interrupt("before")
        m = self.reopen(); pending = m._recovery_document()
        self.assertEqual(set(pending), {"base", "candidate", "purpose"})
        self.assertEqual(m._head(), before["checkpoint"])
        self.assertEqual(m.inspect()["health"], "RECOVERY_REQUIRED")
        with patch.object(m, "_write_git", wraps=m._write_git) as calls:
            actual = m.recover(expected_checkpoint=before["checkpoint"])
            m.recover()
        self.assertEqual(sum("update-ref" in c.args for c in calls.call_args_list), 1)
        self.assertEqual(actual["checkpoint"], pending["candidate"])
        self.assertIn(key("interrupted"), actual["tasks"])
        self.assertEqual(m._commit(actual["checkpoint"])[1], [before["checkpoint"]])

    def test_after_cas_process_interruption_cleans_without_second_cas(self):
        self.owned(); self.interrupt("after")
        m = self.reopen(); pending = m._recovery_document()
        self.assertEqual(m._head(), pending["candidate"])
        with patch.object(m, "_write_git", wraps=m._write_git) as calls:
            after = m.recover(expected_checkpoint=pending["candidate"])
        self.assertFalse(any("update-ref" in c.args for c in calls.call_args_list))
        self.assertEqual(after["health"], "SYNCED")
        self.assertFalse((m.control / "pending.json").exists())

    def test_pristine_preintent_orphans_and_pending_initialization(self):
        self.interrupt("orphan", "initialize")
        self.assertFalse((self.m.control / "pending.json").exists())
        self.assertEqual(self.reopen().inspect()["health"], "UNINITIALIZED")
        self.m.initialize(authorized=True)
        self.assertEqual(self.m.inspect()["state"]["revision"], 1)
        # A different fresh namespace interrupted with a durable intent is never replaced.
        self.m = Memory(self.root / "second", RID, ref=REF, author=AUTHOR)
        self.interrupt("before", "initialize")
        pending = self.m._recovery_document()
        with self.assertRaisesRegex(ADPError, "Recover"): self.m.initialize(authorized=True)
        self.assertEqual(self.m.recover()["checkpoint"], pending["candidate"])

    def test_interrupted_claim_retains_exact_owner_secret_and_generation(self):
        self.m.initialize(authorized=True); self.interrupt("before", "claim")
        pending = self.m._recovery_document(); secret = (self.m.control / "owner.json").read_bytes()
        result = self.reopen().recover()
        self.assertEqual(result["checkpoint"], pending["candidate"])
        self.assertEqual(result["state"]["generation"], 1)
        self.assertTrue(result["local_owner"])
        self.assertEqual((self.m.control / "owner.json").read_bytes(), secret)

    def test_recovery_rejects_missing_candidate_owner_or_changed_review(self):
        self.owned(); self.interrupt("before")
        pending = self.m._recovery_document(); owner = self.m.control / "owner.json"; saved = owner.read_bytes()
        owner.unlink()
        with self.assertRaisesRegex(ADPError, "owner credential"): self.m.recover()
        atomic(owner, saved)
        with self.assertRaisesRegex(ADPError, "checkpoint changed"): self.m.recover(expected_checkpoint="f" * 40)
        obj = self.m.store / "objects" / pending["candidate"][:2] / pending["candidate"][2:]
        obj.unlink()
        with self.assertRaisesRegex(ADPError, "Missing, malformed"): self.m.recover()
        self.assertEqual(self.m._recovery_document(), pending)

    def test_authority_callback_owner_drift_refuses_at_actual_commit_and_close(self):
        for boundary in (3, 4):
            with self.subTest(boundary=boundary):
                self.m = Memory(self.root / ("owner-boundary-" + str(boundary)), RID, ref=REF, author=AUTHOR)
                self.owned(); self.m.add_task("original", REV)
                before = self.m.inspect(); owner = self.m.control / "owner.json"; secret = owner.read_bytes()
                count = []
                def fence():
                    count.append(len(count) + 1)
                    if len(count) == boundary: owner.unlink()
                with self.m.transaction():
                    head, state, tasks = self.m._start()
                    tasks[key("original")]["blockers"].append("fixture:current-owner-required")
                    with self.assertRaisesRegex(ADPError, "owner credential changed at " + ("commit" if boundary == 3 else "closing") + " fence"):
                        self.m._checkpoint(head, state, tasks, _fence=fence,
                            _purpose={"policy": "ACCOUNTING_EXPIRY_CONTINUATION", "stage": "guard", "subject": "f" * 64})
                    with self.assertRaisesRegex(ADPError, "invalidated"): self.m.observation()
                pending = self.m._recovery_document()
                self.assertEqual(self.m._head(), before["checkpoint"] if boundary == 3 else pending["candidate"])
                self.assertEqual(pending["base"], before["checkpoint"])
                self.assertEqual(self.m._read_ref(before["checkpoint"])[1], before["tasks"])
                self.assertEqual(self.m._read_ref(pending["candidate"])[1][key("original")]["blockers"], ["fixture:current-owner-required"])
                # No Guard reservation, assignment/Worker or external-effect record was created.
                proposed, tasks = self.m._read_ref(pending["candidate"])
                self.assertEqual(proposed["assignment_sequence"], before["state"]["assignment_sequence"])
                self.assertEqual(proposed["execution"], before["state"]["execution"])
                self.assertEqual(proposed["progress_guard"], before["state"]["progress_guard"])
                atomic(owner, secret)
                recovered = self.m.recover(_purpose=pending["purpose"], _fence=lambda: None, before_effects=lambda: None)
                self.assertEqual(recovered["checkpoint"], pending["candidate"])

    def test_exact_purpose_recovery_requires_original_fence(self):
        self.owned(); purpose = {"policy": "ACCOUNTING_EXPIRY_CONTINUATION", "stage": "guard", "subject": "f" * 64}
        calls = []
        def fence(): calls.append("live")
        real = self.m._write_git
        def fail(*a, **kw):
            if "update-ref" in a: raise ADPError("controlled interruption")
            return real(*a, **kw)
        with self.m.transaction(), patch.object(self.m, "_write_git", side_effect=fail):
            head, state, tasks = self.m._start()
            with self.assertRaisesRegex(ADPError, "controlled interruption"):
                self.m._checkpoint(head, state, tasks, _fence=fence, _purpose=purpose)
        pending = self.m._recovery_document(); before = files(self.m.directory)
        for kw in ({}, {"_purpose": purpose}, {"_purpose": {**purpose, "stage": "result"}, "_fence": fence, "before_effects": fence}):
            with self.assertRaisesRegex(ADPError, "purpose|approved"): self.m.recover(**kw)
        self.assertEqual(files(self.m.directory), before)
        after = self.m.recover(_purpose=purpose, _fence=fence, before_effects=fence)
        self.assertEqual(after["checkpoint"], pending["candidate"])
        self.assertGreaterEqual(len(calls), 5)

    def test_read_only_observation_and_actual_writer_exclusion(self):
        self.owned(); before = files(self.m.directory)
        for _ in range(3): self.assertEqual(self.m.inspect()["health"], "SYNCED")
        self.assertEqual(files(self.m.directory), before)
        script = '''import sys,time\nfrom pathlib import Path\nfrom adp.storage import locked\nwith locked(Path(sys.argv[1])):\n print("locked",flush=True)\n time.sleep(20)\n'''
        p = subprocess.Popen([sys.executable, "-c", script, str(self.m.control)], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(p.stdout.readline().strip(), "locked")
            observed = self.m.inspect()
            self.assertEqual(observed["health"], "OBSERVATION_UNAVAILABLE")
            self.assertEqual(observed["foreground"], "UNKNOWN")
            self.assertEqual(files(self.m.directory), before)
        finally:
            p.terminate()
            try: p.wait(timeout=5)
            except subprocess.TimeoutExpired: p.kill(); p.wait(timeout=5)
            p.stdout.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda name: self.m.add_task(name, REV), ("one", "two")))
        after = self.m.inspect()
        self.assertEqual(after["state"]["revision"], 4)
        self.assertEqual(set(after["tasks"]), {key("one"), key("two")})

    def test_owning_view_reuse_advance_and_stale_or_released_invalidation(self):
        self.owned(); self.m.add_task("original", REV)
        with patch.object(self.m, "_read_ref", wraps=self.m._read_ref) as reads:
            with invocation_lock(self.m.control, memory=self.m):
                for _ in range(4): self.m.observation()
                self.assertEqual(reads.call_count, 1)
                before = self.m.observation()
                self.m.set_revision("original", "b" * 40)
                after = self.m.observation()
                self.assertEqual(after["tasks"][key("original")]["iteration"], 2)
                self.assertNotEqual(after["checkpoint"], before["checkpoint"])
                inherited = copy_context()
            with self.assertRaisesRegex(ADPError, "invalidated"): inherited.run(self.m.observation)
        with invocation_lock(self.m.control, memory=self.m):
            self.reopen().add_task("outside", REV)
            with self.assertRaisesRegex(ADPError, "checkpoint changed"): self.m.observation()
            with self.assertRaisesRegex(ADPError, "invalidated"): self.m.assign("original", "worker")
        with invocation_lock(self.m.control, memory=self.m):
            self.assertIn(key("outside"), self.m.observation()["tasks"])

    def test_owner_generation_and_stale_duplicate_immutable_delivery(self):
        self.owned(); envelope = self.envelope(); checkpoint = self.m._head()
        for field, bad in (("generation", 0), ("source_revision", "b" * 40), ("worker", "foreign")):
            wrong = {**envelope, field: bad}
            with self.assertRaises(ADPError): self.m.deliver(wrong)
        path = self.m.deliver(envelope); original = path.read_bytes()
        self.assertEqual(self.m._head(), checkpoint)
        with self.assertRaisesRegex(Conflict, "Duplicate"): self.m.deliver(envelope)
        self.assertEqual(path.read_bytes(), original)
        self.m.accept(envelope["assignment_id"])
        with self.assertRaises(Conflict): self.m.deliver(envelope)
        self.m.handoff(); self.assertFalse(self.m.inspect()["local_owner"])
        self.m.claim("successor")
        self.assertEqual(self.m.inspect()["state"]["generation"], 2)
        self.assertEqual(self.m.inspect()["tasks"][key("original")]["assignments"][envelope["assignment_id"]]["result"], envelope["result"])

    def test_accept_interruption_keeps_delivery_and_exact_accounting_cleanup(self):
        self.owned(); envelope = self.envelope(); path = self.m.deliver(envelope); original = path.read_bytes()
        self.delivery_id = envelope["assignment_id"]
        self.interrupt("after", "accept")
        self.assertEqual(path.read_bytes(), original)
        self.m.recover()
        job = self.m.inspect()["tasks"][key("original")]["assignments"][self.delivery_id]
        self.assertEqual(job["status"], "accepted")
        self.assertEqual(job["result"], envelope["result"])
        self.m.cleanup_inbox(); self.assertFalse(path.exists())
        after = self.m.inspect(); self.m.cleanup_inbox()
        self.assertEqual(self.m.inspect(), after)

    def test_cold_malformed_tree_old_schema_and_object_redirection_refuse(self):
        self.owned(); before = self.m.inspect()
        state = copy.deepcopy(before["state"]); state["schema_version"] = 2
        with self.assertRaisesRegex(ADPError, "Unsupported canonical"): bundle(state, {}, RID)
        bad_blob = self.m._write_git("hash-object", "-w", "--stdin", input=b"not JSON").decode().strip()
        tree = self.m._write_git("mktree", input=f"100644 blob {bad_blob}\tstate.json\n".encode()).decode().strip()
        wrong = self.m._write_git("commit-tree", tree, "-p", before["checkpoint"], "-m", "malformed fixture").decode().strip()
        self.m._write_git("update-ref", self.m.ref, wrong, before["checkpoint"])
        with self.assertRaisesRegex(ADPError, "Malformed bounded JSON"): self.reopen().inspect()
        self.m._write_git("update-ref", self.m.ref, before["checkpoint"], wrong)
        path = self.m.store / "objects/info/alternates"; path.write_text(str(self.root) + "\n")
        with self.assertRaisesRegex(ADPError, "single store"): self.reopen().inspect()

    def test_pristine_store_cannot_redirect_initialization_or_mutate_foreign_store(self):
        foreign = self.root / "foreign.git"
        subprocess.run(["git", "init", "--bare", str(foreign)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.m.store.mkdir(mode=0o700, parents=True)
        self.m.directory.chmod(0o700)
        for name in ("commondir", "objects/info/alternates"):
            with self.subTest(name=name):
                path = self.m.store / name; path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                path.write_text(str(foreign) + "\n")
                before = files(self.root)
                with self.assertRaisesRegex(ADPError, "single store"): self.m.initialize(authorized=True)
                with self.assertRaisesRegex(ADPError, "single store"): self.reopen()
                self.assertEqual(files(self.root), before)
                self.assertFalse(self.m.control.exists())
                path.unlink()

    def test_promised_objects_refuse_before_any_canonical_object_read(self):
        self.owned()
        self.m._write_git("config", "remote.unavailable.promisor", "true")
        before = files(self.m.directory)
        with patch.object(self.m, "_write_git", wraps=self.m._write_git) as calls:
            with self.assertRaisesRegex(ADPError, "promised or partial-clone"): self.m.inspect()
        self.assertFalse(any("cat-file" in c.args for c in calls.call_args_list))
        self.assertEqual(files(self.m.directory), before)
        # A refs-empty interrupted initialization cannot sidestep that check.
        self.m._write_git("update-ref", "-d", self.m.ref)
        (self.m.control / "owner.json").unlink()
        before = files(self.m.directory)
        with self.assertRaisesRegex(ADPError, "promised or partial-clone"): self.m.initialize(authorized=True)
        self.assertEqual(files(self.m.directory), before)

    def test_effective_inherited_promisor_refuses_reads_and_initial_objects(self):
        self.owned()
        config = self.root / "xdg/git/config"
        config.parent.mkdir(parents=True)
        config.write_text('[remote "unavailable-d2-fixture"]\n promisor = true\n')
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config.parent.parent)}):
            before = files(self.m.directory)
            with patch.object(self.m, "_write_git", wraps=self.m._write_git) as calls:
                with self.assertRaisesRegex(ADPError, "promised or partial-clone"): self.m.inspect()
            self.assertFalse(any("cat-file" in c.args for c in calls.call_args_list))
            self.assertEqual(files(self.m.directory), before)
            fresh = Memory(self.root / "inherited-fresh", RID, ref=REF, author=AUTHOR)
            with patch.object(fresh, "_write_git", wraps=fresh._write_git) as calls:
                with self.assertRaisesRegex(ADPError, "promised or partial-clone"): fresh.initialize(authorized=True)
            self.assertFalse(any(c.args[0] in ("cat-file", "hash-object", "mktree", "commit-tree", "update-ref") for c in calls.call_args_list))
            self.assertFalse((fresh.control / "pending.json").exists())
            self.assertIsNone(fresh._head())
        # Genuine pristine retry remains possible once the unsupported condition ends.
        self.assertEqual(fresh.initialize(authorized=True)["state"]["revision"], 1)

    def test_legacy_namespace_rejected_without_creating_new_controls(self):
        self.m.directory.mkdir(mode=0o700)
        (self.m.directory / "state.json").write_bytes(b'{}')
        before = files(self.m.directory)
        with self.assertRaisesRegex(ADPError, "Unsupported existing"): self.m.initialize(authorized=True)
        self.assertEqual(files(self.m.directory), before)
        self.assertFalse(self.m.control.exists())
        self.m.directory.chmod(0o777)
        with self.assertRaisesRegex(ADPError, "owned protected"): self.reopen()
        self.m.directory.chmod(0o700)

    def test_guard_current_schema_reservation_deadline_and_terminal_survive_reopen(self):
        self.owned(); self.m.add_task("original", REV)
        now = [100]; authority = Authority(); guard = ProgressGuard(self.m, authority=authority, clock=lambda: now[0])
        spec = Requirement("contract:current", "gate:independent", ("criterion",))
        subject = guard.admission_subject("original", spec)
        with self.assertRaises(ADPError): guard.register("original", spec, Attestation("wrong", "fixture:fake", subject))
        identifier = guard.register("original", spec, authority.attest(subject, "admission"))
        permit = guard.begin("original", identifier, Action("fixture-actor", ActionKind.CHECK, "bounded check"))
        before = self.m.inspect()
        self.assertEqual(guard.inspect("original", identifier).kind, DecisionKind.FORENSIC_REQUIRED)
        self.assertEqual(self.m.inspect(), before)
        now[0] = before["state"]["progress_guard"]["requirements"][identifier]["active"]["deadline"] + 1
        decision = guard.observe("original", identifier, permit, Observation(Outcome.UNKNOWN, ("fixture:overdue",), spec.acceptance, risk="containment"))
        self.assertEqual(decision.kind, DecisionKind.STOP_UNSAFE)
        reopened = ProgressGuard(self.reopen(), authority=authority, clock=lambda: now[0])
        self.assertEqual(reopened.inspect("original", identifier).kind, DecisionKind.STOP_UNSAFE)
        with self.assertRaises(GuardRefusal): reopened.begin("original", identifier, Action("fixture-actor", ActionKind.CHECK, "no retry"))
        self.assertEqual(ExecutionJournal(self.m).inspect()["state"]["execution"]["schema_version"], 3)

    def test_utf8_explicit_ref_and_actual_cli_read_only_contract(self):
        import contextlib, io, json
        from adp.cli import main
        utf = Memory(self.root / "unicode", RID, ref="refs/heads/adp/координація", author=AUTHOR)
        utf.initialize(authorized=True)
        self.assertEqual(utf.inspect()["health"], "SYNCED")
        product = self.root / "product"; product.mkdir()
        def native(*a):
            return subprocess.run(["git", "-C", str(product), *a], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        native("init"); native("config", "user.name", AUTHOR[0]); native("config", "user.email", AUTHOR[1])
        native("remote", "add", "origin", str(self.root / "product-remote.git"))
        selectors = ["--repo", str(product), "--storage", str(self.m.directory), "--memory-ref", REF, "--repository-id", RID]
        before = files(self.root)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["init", *selectors, "--dry-run"]), 0)
        self.assertEqual(files(self.root), before)
        self.assertEqual(json.loads(out.getvalue())["mode"], "READ_ONLY")
        self.assertEqual(json.loads(out.getvalue())["memory"]["health"], "UNINITIALIZED")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["init", *selectors, "--apply", "--authorize-memory-write"]), 0)
            self.assertEqual(main(["claim", *selectors, "--owner", "cli-owner"]), 0)
        before = files(self.root)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["status", *selectors]), 0)
        self.assertEqual(files(self.root), before)
        observed = json.loads(out.getvalue())
        self.assertIn("checkpoint", observed)
        self.assertNotIn("remote_head", observed)
        self.assertNotIn("local_head", observed)
        from adp.cli import parser
        commands = parser()._subparsers._group_actions[0].choices
        self.assertNotIn("guard-upgrade", commands)
        self.assertNotIn("execution-upgrade", commands)

    def test_git234_capability_and_durability_order_are_actual(self):
        events = []; real_sync = self.m._sync_objects; real_ref = self.m._sync_ref; real_git = self.m._write_git
        import adp.memory as module
        actual_atomic = module.atomic
        def objects(ids): real_sync(ids); events.append("objects-durable")
        def intent(path, raw, **kw): actual_atomic(path, raw, **kw); events.append("pending-durable")
        def native(*a, **kw):
            result = real_git(*a, **kw)
            if "update-ref" in a: events.append("CAS")
            return result
        def ref(): real_ref(); events.append("ref-durable")
        with patch.object(self.m, "_sync_objects", side_effect=objects), patch.object(self.m, "_sync_ref", side_effect=ref), patch.object(self.m, "_write_git", side_effect=native), patch.object(module, "atomic", side_effect=intent):
            self.m.initialize(authorized=True)
        self.assertEqual(events, ["objects-durable", "pending-durable", "CAS", "ref-durable"])
        self.assertEqual(self.m._write_git("config", "--get", "core.fsyncObjectFiles").strip(), b"true")
        self.assertEqual(self.m._write_git("config", "--get", "gc.auto").strip(), b"0")
        self.assertFalse((self.m.control / "pending.json").exists())
        # File and directory fsync above succeeded on the actual test filesystem.
        # No assertion here claims a simulated process stop proves power-loss durability.
