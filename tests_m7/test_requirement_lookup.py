"""Exact admitted lookup, actual personal authority and disposable canonical Git."""
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.execution_memory import invocation_lock
from adp.guard import ProgressGuard, GuardRefusal
from adp.guard_types import Action, ActionKind, Attestation, DecisionKind, Observation, Outcome, Requirement
from adp.schema import key
from test_config import snapshot


class RequirementLookupTests(unittest.TestCase):
    def setUp(self):
        from test_personal_execution import PersonalExecutionTests
        self.f = PersonalExecutionTests(methodName="runTest")
        self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.f.enroll(); self.f.c.initialize_run()
        self.c, self.m = self.f.c, self.f.c.memory
        self.scope = invocation_lock(self.m.control, memory=self.m)
        self.scope.__enter__(); self.addCleanup(self.scope.__exit__, None, None, None)

    def admit(self, purpose="develop"):
        return self.c.requirement(purpose, _admit=True)

    @contextmanager
    def reads(self):
        with ExitStack() as stack:
            calls = {}
            for obj, name in ((self.c.authority, "_proof"), (self.c.authority, "verify"),
                    (self.c.guard, "admission_subject"), (self.c.guard, "register"),
                    (self.m, "transaction"), (self.m, "_start"), (self.m, "_checkpoint")):
                calls[name] = stack.enter_context(patch.object(obj, name, wraps=getattr(obj, name)))
            yield calls

    def unchanged(self, before, calls):
        self.assertEqual(self.m.observation(), before)
        self.assertEqual({name: call.call_count for name, call in calls.items()}, {name: 0 for name in calls})

    def test_first_admission_then_exact_reads_have_no_admission_or_transaction(self):
        before = self.m.observation()
        with self.reads() as calls:
            identifier = self.admit()
        self.assertEqual(calls["_proof"].call_count, 1)
        self.assertEqual(calls["register"].call_count, 1)
        self.assertEqual(calls["verify"].call_count, 1)
        self.assertEqual(calls["_checkpoint"].call_count, 1)
        current = self.m.observation()
        self.assertEqual(current["state"]["revision"], before["state"]["revision"] + 1)
        files = snapshot(self.f.base)
        with self.reads() as calls:
            for _ in range(3):
                self.assertEqual(self.c.requirement("develop"), identifier)
                self.assertEqual(self.c.review_requirement(_observation_only=True), identifier)
                self.assertEqual(self.c.review_requirement(), identifier)
            self.unchanged(current, calls)
        self.assertEqual(snapshot(self.f.base), files)
        self.assertEqual(self.f.requests, [])
        # Public/signed registration does not inherit the lookup fast path's
        # lack of evidence: an existing identity still cannot self-admit.
        subject = self.c.guard.admission_subject(self.c.task_id, self.c.specification("develop"))
        with self.assertRaisesRegex(ADPError, "authority refused"):
            self.c.guard.register(self.c.task_id, self.c.specification("develop"),
                Attestation("self", "personal:" + "0" * 64, subject))
        self.assertEqual(self.m.observation(), current)

    def test_missing_read_never_admits_and_bad_real_admission_authority_refuses(self):
        before = self.m.observation()
        with self.reads() as calls:
            for query in (lambda: self.c.requirement("develop"), self.c.review_requirement):
                with self.assertRaisesRegex(ADPError, "requirement is missing"):
                    query()
            self.unchanged(before, calls)
        spec = self.c.specification("develop")
        subject = self.c.guard.admission_subject(self.c.task_id, spec)
        with self.assertRaisesRegex(ADPError, "authority refused"):
            self.c.guard.register(self.c.task_id, spec, Attestation("self", "personal:" + "0" * 64, subject))
        self.assertEqual(self.m.observation(), before)
        self.assertEqual(self.f.requests, [])

    def test_legacy_identity_remains_readable_without_forward_reservation_or_review(self):
        from adp.personal_product_review import ProductCoordinator
        from adp.personal_storage import LIMIT, PersonalBlocked
        from adp.schema import encode
        from adp.storage import atomic
        identifier = self.admit()
        row = self.c.record(); row["schema_version"] = 1
        atomic(self.c.path, encode(row, LIMIT))  # Disclosed legacy fixture, not a live migration.
        before, files = self.m.observation(), snapshot(self.f.base)
        with self.reads() as calls:
            self.assertEqual(self.c.requirement("develop"), identifier)
            self.assertEqual(self.c.review_requirement(_observation_only=True), identifier)
            for forward in (lambda: self.c.reserve("legacy-control"), self.c.review_requirement,
                            lambda: ProductCoordinator.resume_product_review(self.c, {})):
                with self.assertRaises(PersonalBlocked) as caught:
                    forward()
                self.assertEqual((caught.exception.reason, caught.exception.subreason),
                                 ("LEGACY_DEVELOPMENT_OBSERVATION_ONLY", "LEGACY_PROTOCOL"))
            self.unchanged(before, calls)
        self.assertEqual(snapshot(self.f.base), files)
        self.assertEqual(self.f.requests, [])

    def test_all_changed_spec_fields_and_incorrect_limit_types_refuse_read(self):
        self.admit()
        spec = self.c.specification("develop")
        before = self.m.observation()
        variants = (replace(spec, contract="foreign"), replace(spec, gate="different"),
            replace(spec, acceptance=("new-criterion",)), replace(spec, dependencies=("new-dependency",)),
            replace(spec, limits=replace(spec.limits, failures=1)),
            replace(spec, limits=replace(spec.limits, failures=True)))
        with self.reads() as calls:
            for changed in variants:
                with self.subTest(spec=changed), patch.object(self.c, "specification", return_value=changed), self.assertRaises(ADPError):
                    self.c.requirement("develop")
            self.unchanged(before, calls)

    def test_active_and_expired_permit_are_observed_without_replacement_or_renewal(self):
        identifier = self.admit()
        permit = self.c.guard.begin(self.c.task_id, identifier, Action("author", ActionKind.CHECK, "same-attempt", "one result", seconds=3))
        for expired in (False, True):
            if expired:self.f.now += 4
            before = self.m.observation()
            with self.reads() as calls:
                self.assertEqual(self.c.requirement("develop"), identifier)
                self.assertEqual(self.c.guard.inspect(self.c.task_id, identifier).kind, DecisionKind.FORENSIC_REQUIRED)
                with self.assertRaises(GuardRefusal):
                    self.c.guard.begin(self.c.task_id, identifier, Action("replacement", ActionKind.CHECK, "new-name", "no"))
                self.assertEqual(calls["_proof"].call_count, 0)
                self.assertEqual(calls["register"].call_count, 0)
            self.assertEqual(self.m.observation(), before)
            self.assertEqual(before["state"]["progress_guard"]["requirements"][identifier]["active"]["id"], permit.token)

    def test_forensic_and_seeded_terminal_dispositions_are_not_allow_or_reset(self):
        identifier = self.admit()
        for index in range(3):
            permit = self.c.guard.begin(self.c.task_id, identifier, Action("author", ActionKind.CHECK, "failure-" + str(index), "one result"))
            self.c.guard.observe(self.c.task_id, identifier, permit, Observation(Outcome.FAIL, ("fixture:failed",), (self.c.personal.plan["criterion"],)))
        self.assertEqual(self.c.guard.inspect(self.c.task_id, identifier).kind, DecisionKind.FORENSIC_REQUIRED)
        # Terminal fixtures use the real canonical transition, not a fabricated
        # ALLOW/evidence authority or a claim of genuine forensic execution.
        for disposition in (DecisionKind.FORENSIC_REQUIRED, DecisionKind.OPERATOR_DECISION_REQUIRED, DecisionKind.STOP_UNSAFE):
            if disposition != DecisionKind.FORENSIC_REQUIRED:
                self.c.guard._change(self.c.task_id, identifier,
                    lambda state, task, item: self.c.guard._terminal(item, "Seeded terminal fixture", unsafe=disposition == DecisionKind.STOP_UNSAFE))
            before = self.m.observation()
            with self.reads() as calls:
                self.assertEqual(self.c.requirement("develop"), identifier)
                self.assertEqual(self.c.guard.inspect(self.c.task_id, identifier).kind, disposition)
                self.unchanged(before, calls)

    def test_current_source_iteration_and_epoch_do_not_reuse_old_permit(self):
        identifier = self.admit()
        permit = self.c.guard.begin(self.c.task_id, identifier, Action("author", ActionKind.CHECK, "old-source", "one result"))
        self.m.set_revision(self.c.task_id, "b" * 40)
        before = self.m.observation()
        self.assertEqual(self.c.requirement("develop"), identifier)
        state, task, item = self.c.guard._snapshot(self.c.task_id, identifier)
        with self.assertRaisesRegex(ADPError, "context|baseline|incarnation|changed"):
            self.c.guard._active(state, task, item, permit.token)
        self.assertEqual(self.m.observation(), before)
        # Seed a distinct canonical incarnation through the actual writer.
        # Lookup cannot turn that old permit into authority for the new epoch.
        with self.m.transaction():
            head, state, tasks = self.m._start()
            state["progress_guard"]["task_epochs"][key(self.c.task_id)] += 1
            self.m._checkpoint(head, state, tasks)
        before = self.m.observation()
        with self.reads() as calls:
            self.assertEqual(self.c.requirement("develop"), identifier)
            state, task, item = self.c.guard._snapshot(self.c.task_id, identifier)
            self.assertNotEqual(state["progress_guard"]["task_epochs"][task["key"]],
                                permit.decision.baseline.task_epoch)
            with self.assertRaises(ADPError):self.c.guard._active(state, task, item, permit.token)
            self.unchanged(before, calls)

    def test_foreign_task_and_changed_generation_refuse_without_new_admission(self):
        self.admit()
        before = self.m.observation()
        with self.reads() as calls, patch.object(self.c, "task_id", "foreign-task"), self.assertRaises(ADPError):
            self.c.requirement("develop")
        self.unchanged(before, calls)
        row = self.c.record(); row["generation"] += 1
        # A stale coordinator journal, not a canonical owner rewrite.
        from adp.schema import encode
        from adp.storage import atomic
        from adp.personal_storage import LIMIT
        atomic(self.c.path, encode(row, LIMIT))
        with self.assertRaisesRegex(ADPError, "owning requirement"):
            self.c.requirement("develop")
        self.assertEqual(self.m.observation(), before)

    def test_released_owner_cannot_reuse_an_existing_requirement_view(self):
        self.admit()
        self.m.handoff()
        with self.assertRaises(ADPError):self.c.requirement("develop")
        before = snapshot(self.f.base)
        result = self.c.status()
        self.assertEqual(result["status"], "OWNER_NOT_ACTIVE")
        self.assertFalse(result["local_owner"])
        self.assertEqual(result["product_acceptance"], "NOT_ACCEPTED")
        self.assertEqual(snapshot(self.f.base), before)
        self.assertEqual(self.f.requests, [])

    def test_missing_known_coordination_baseline_is_not_repaired_even_at_first_entry(self):
        permit = self.c.reserve("fixture-operation")
        identifier = permit.decision.baseline.requirement_id
        with self.m.transaction():
            head, state, tasks = self.m._start()
            del state["progress_guard"]["requirements"][identifier]
            self.m._checkpoint(head, state, tasks)
        before = self.m.observation(); files = snapshot(self.f.base)
        with self.reads() as calls:
            for query in (lambda: self.c.requirement("develop", _admit=True), lambda: self.c.reserve("fixture-operation")):
                with self.assertRaisesRegex(ADPError, "requirement is missing"):query()
            self.unchanged(before, calls)
        self.assertEqual(snapshot(self.f.base), files)
        self.assertEqual(self.c.record()["coordination"]["permit"]["token"], permit.token)
        self.assertEqual(self.f.requests, [])

    def test_real_worker_admission_and_known_worker_missing_baseline_refuse_reset(self):
        worker = self.c.workers.execute("original", self.c.context("original"), self.f.a)
        self.assertEqual(worker["phase"], "ACCOUNTED")
        self.assertEqual(len(self.f.requests), 1)
        identifier = worker["requirement"]
        with self.m.transaction():
            head, state, tasks = self.m._start()
            del state["progress_guard"]["requirements"][identifier]
            self.m._checkpoint(head, state, tasks)
        before = self.m.observation()
        with self.reads() as calls, self.assertRaisesRegex(ADPError, "requirement is missing"):
            self.c.requirement("original", _admit=True)
        self.unchanged(before, calls)
        path = self.c.workers.directory / (worker["request"]["id"] + ".json")
        missing = self.f.base / "retained-worker-record"
        path.rename(missing)
        try:
            with self.reads() as calls, self.assertRaisesRegex(ADPError, "requirement is missing"):
                self.c.requirement("original", _admit=True)
            self.unchanged(before, calls)  # Canonical assignment still proves prior work.
        finally:
            missing.rename(path)
        self.assertEqual(len(self.f.requests), 1)

    def test_new_task_binding_keeps_independent_proof_and_counters(self):
        from test_guard import SyntheticAuthority
        authority = SyntheticAuthority()
        guard = ProgressGuard(self.m, authority=authority, clock=self.c.clock)
        spec = Requirement("shared-contract", "shared-gate", ("criterion",))
        proof = authority.attest(guard.admission_subject(self.c.task_id, spec), "admission")
        identifier = guard.register(self.c.task_id, spec, proof)
        permit = guard.begin(self.c.task_id, identifier, Action("author", ActionKind.CHECK, "first-failed", "one result"))
        guard.observe(self.c.task_id, identifier, permit, Observation(Outcome.FAIL, ("fixture:failure",), ("criterion",)))
        self.m.add_task("second-task", self.c.revision())
        before = self.m.observation(); task = before["tasks"][key("second-task")]
        self.assertIsNone(guard._registered(before["state"], task, spec))
        with self.assertRaises(ADPError):guard.register("second-task", spec, proof)
        self.assertEqual(self.m.observation(), before)
        second = authority.attest(guard.admission_subject("second-task", spec), "admission")
        self.assertEqual(guard.register("second-task", spec, second), identifier)
        after = self.m.observation()
        old = before["state"]["progress_guard"]["requirements"][identifier]
        current = after["state"]["progress_guard"]["requirements"][identifier]
        self.assertEqual(current["counters"], old["counters"])
        self.assertEqual(current["last"], old["last"])
        self.assertEqual(current["sequence"], old["sequence"] + 1)
        self.assertEqual(after["state"]["revision"], before["state"]["revision"] + 1)

    def test_expired_personal_window_can_read_identity_but_cannot_reserve_or_dispatch(self):
        identifier = self.admit()
        self.f.now = self.c.personal.plan["window"]["expires_at"]
        before = self.m.observation(); files = snapshot(self.f.base)
        self.assertEqual(self.c.requirement("develop"), identifier)
        for operation in (lambda: self.c.reserve("expired"),
                lambda: self.c.workers.execute("develop", self.c.context("develop"), self.f.a)):
            with self.assertRaisesRegex(ADPError, "expired"):operation()
        self.assertEqual(self.m.observation(), before)
        self.assertEqual(snapshot(self.f.base), files)
        self.assertEqual(self.f.requests, [])


class ExternalRequirementLookupTests(unittest.TestCase):
    """Real admission/authority; only stopped review prerequisites/HTTP are seeded."""

    def delete(self, memory, identifier):
        with memory.transaction():
            head, state, tasks = memory._start()
            del state["progress_guard"]["requirements"][identifier]
            memory._checkpoint(head, state, tasks)

    def publish(self, port, proposal):
        return port.publish(reviewed=proposal["approval"], authorized=True,
            assume_quiescence=True, confirm_project_rules=True)

    @contextmanager
    def no_readmission(self, port):
        with patch.object(port.guard, "register", wraps=port.guard.register) as registration, \
             patch.object(port.guard, "admission_subject", wraps=port.guard.admission_subject) as subject, \
             patch.object(port, "proof", wraps=port.proof) as proof:
            yield
        self.assertEqual(registration.call_count, 0)
        self.assertEqual(subject.call_count, 0)
        self.assertFalse(any(call.args[0] == "admission" for call in proof.call_args_list))

    def test_publication_register_crash_prefix_reuses_gate_and_missing_known_refuses(self):
        from test_publication_work import PublicationWorkTests
        fixture = PublicationWorkTests(methodName="runTest"); self.addCleanup(fixture.doCleanups)
        f, p, http = fixture.stage(1)
        proposal = p.preview()
        actual = p.save
        def interrupted(row):
            if row["requirement"] is not None:
                raise KeyboardInterrupt("After actual registration, before original pointer save")
            return actual(row)
        with patch.object(p, "save", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            self.publish(p, proposal)
        row = p.record()
        self.assertIsNone(row["requirement"]); self.assertIsNone(row["reservation"])
        with self.no_readmission(p), patch.object(p, "provider", side_effect=KeyboardInterrupt("Before native effect")), \
             self.assertRaises(KeyboardInterrupt):
            self.publish(p, proposal)
        original = p.record(); self.assertIsNotNone(original["requirement"])
        self.assertIsNotNone(original["reservation"]["permit"])
        before = p.c.memory.inspect()
        with self.no_readmission(p), patch.object(p, "provider", side_effect=KeyboardInterrupt("Same original reservation")), \
             self.assertRaises(KeyboardInterrupt):
            self.publish(p, proposal)
        self.assertEqual(p.c.memory.inspect(), before)
        self.assertEqual(p.record()["reservation"], original["reservation"])
        self.delete(p.c.memory, original["requirement"])
        before = p.c.memory.inspect()
        with self.no_readmission(p), self.assertRaisesRegex(ADPError, "publication requirement is missing"):
            self.publish(p, proposal)
        self.assertEqual(p.c.memory.inspect(), before)
        self.assertEqual(http.server.mutations, [])

    def product(self):
        from test_product_work import ProductWorkTests
        from personal_product_fixtures import accepted_native_fixture
        from adp.personal_product_review import ProductAuthority
        f = ProductWorkTests(methodName="runTest"); f.setUp(); self.addCleanup(f.doCleanups)
        p = f.seeded(); accepted_native_fixture(f, p, 1)
        # Restore actual product proof construction/verification. Review data
        # remain explicitly seeded; admission authority is never mocked.
        authority = ProductAuthority(f.c)
        f.c.authority = f.c.guard.authority = p.guard.authority = p.forge.authority = authority
        del p.__dict__["proof"]
        return f, p

    def pr(self, p, proposal):
        return p.intent("PR", reviewed=proposal["approval"], authorized=True, authorize_memory=True,
            assume_quiescence=True, confirm_rules=True, title="Original task", body="Refs #1")

    def test_pr_register_crash_prefix_reuses_gate_and_missing_known_refuses(self):
        f, p = self.product()
        proposal = p.proposed("PR", title="Original task", body="Refs #1")
        actual = p.save_intent
        def interrupted(row):
            if row["requirement"] is not None:
                raise KeyboardInterrupt("After actual PR admission before pointer save")
            return actual(row)
        with patch.object(p, "save_intent", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            self.pr(p, proposal)
        self.assertIsNone(p.record()["intents"][0]["requirement"])
        with self.no_readmission(p), patch.object(p, "provider", side_effect=KeyboardInterrupt("Before PR preparation")), \
             self.assertRaises(KeyboardInterrupt):
            self.pr(p, proposal)
        original = p.record()["intents"][0]
        self.assertIsNotNone(original["requirement"])
        self.assertIsNotNone(original["reservation"])
        self.delete(p.c.memory, original["requirement"])
        before = p.c.memory.inspect()
        with self.no_readmission(p), self.assertRaisesRegex(ADPError, "missing|admitted"):
            self.pr(p, proposal)
        self.assertEqual(p.c.memory.inspect(), before)
        self.assertEqual(f.http.pulls, [])

    def test_ci_reuses_original_gate_permit_and_refuses_known_missing_admission(self):
        f, p = self.product()
        self.pr(p, p.proposed("PR", title="Original task", body="Refs #1"))
        proposal = p.execution_preview("CI", confirm_no_checks=True)
        reserve = p.reserve_ci
        def interrupted(entry):
            reserve(entry)
            raise KeyboardInterrupt("After actual CI reservation, before native read")
        with patch.object(p, "reserve_ci", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            p.execute("CI", reviewed=proposal["approval"], authorized=True, confirm_no_checks=True)
        entry = p.record()["execution"][0]
        original = deepcopy(entry["reservation"])
        before = p.c.memory.inspect(); effects = deepcopy(f.http.effects)
        with invocation_lock(p.c.memory.control, memory=p.c.memory), self.no_readmission(p):
            self.assertEqual(reserve(entry).token, original["permit"]["token"])
        self.assertEqual(p.c.memory.inspect(), before)
        self.assertEqual(entry["reservation"], original)
        from adp.personal_storage import LIMIT, PersonalBlocked
        from adp.schema import encode
        from adp.storage import atomic
        run = p.c.record(); run["schema_version"] = 1
        atomic(p.c.path, encode(run, LIMIT))
        files = snapshot(f.base)
        with invocation_lock(p.c.memory.control, memory=p.c.memory), self.no_readmission(p), \
             self.assertRaises(PersonalBlocked) as caught:
            reserve(entry)
        self.assertEqual(caught.exception.reason, "LEGACY_DEVELOPMENT_OBSERVATION_ONLY")
        self.assertEqual(p.c.memory.inspect(), before)
        self.assertEqual(entry["reservation"], original)
        self.assertEqual(snapshot(f.base), files)
        self.assertEqual(f.http.effects, effects)
        run["schema_version"] = 2
        atomic(p.c.path, encode(run, LIMIT))
        self.delete(p.c.memory, original["requirement"])
        before = p.c.memory.inspect()
        with invocation_lock(p.c.memory.control, memory=p.c.memory), self.no_readmission(p), \
             self.assertRaisesRegex(ADPError, "CI requirement is missing"):
            reserve(entry)
        self.assertEqual(p.c.memory.inspect(), before)
        self.assertEqual(f.http.effects, effects)
