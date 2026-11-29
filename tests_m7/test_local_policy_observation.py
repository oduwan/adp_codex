"""Real local M3/M1/M2 and Git; synthetic independent stopped scope receipt."""
from contextlib import ExitStack, contextmanager
from contextvars import Context
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch

from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_memory import invocation_lock
from adp.execution_ports import GitExecutionPort, index_digest
from adp.guard_types import Observation, Outcome, data
from adp.personal_runner import LocalPolicyAdapter
from adp.personal_storage import INTENT, read_private
from adp.policy import PolicyProvider
from adp.policy_adapters import GitPolicyAdapter
from adp.config import Config
import adp.personal_runner as runner
from adp.policy_types import Authorization, Effect, Operation, Request
from adp.schema import encode, key
from adp.storage import atomic
from test_config import run, snapshot


class LocalPolicyObservationTests(unittest.TestCase):
    @contextmanager
    def subject(self, *, reserve=True):
        from test_personal_execution import PersonalExecutionTests
        f = PersonalExecutionTests(methodName="runTest"); f.setUp()
        try:
            run(f.a, "checkout", "-b", "work/issue-1")
            f.enroll(); f.c.initialize_run()
            with invocation_lock(f.c.memory.control, memory=f.c.memory):
                worker = f.c.workers.execute("original", f.c.context("original"), f.a)
                row = f.c.record(); row.update(original_review=worker["request"]["id"], phase="DEVELOP"); f.c.save(row)
                f.c.fresh()  # Actual complete post-semantic admission.
                permit = f.c.reserve("local-policy-control") if reserve else None
                yield f, permit
        finally:
            f.doCleanups()

    def stage_request(self):
        return Request(Operation.STAGE, paths=("product",))

    @contextmanager
    def counted(self):
        calls = {"inspections": [], "plans": [], "decisions": [], "validations": []}
        with ExitStack() as stack:
            for cls, name, label in ((GitPolicyAdapter, "_inspect", "inspections"),
                    (PolicyProvider, "plan", "plans"), (PolicyProvider, "decide", "decisions")):
                actual = getattr(cls, name)
                def forward(*args, _actual=actual, _label=label, **kw):
                    result = _actual(*args, **kw); calls[_label].append(result); return result
                stack.enter_context(patch.object(cls, name, forward))
            yield calls

    def test_factory_consumes_one_actual_snapshot_and_preserves_public_reinspection(self):
        with self.subject() as (f, permit):
            (f.a / "product").write_text("exact admitted local candidate\n")
            before = f.c.memory.observation()
            with self.counted() as calls:
                provider, plan = f.c.provider(f.a, permit, self.stage_request())
                self.assertEqual(len(calls["inspections"]), 1)
                snapshot_ = calls["inspections"][0]
                self.assertEqual(plan.snapshot_digest, digest(snapshot_))
                self.assertEqual((plan.task.source_ref, plan.task.revision), (snapshot_.source_ref, snapshot_.revision))
                # Pure projection of the already observed typed operands.
                self.assertEqual(provider.plan(plan.task, plan.request, _snapshot=snapshot_), plan)
                self.assertEqual(len(calls["inspections"]), 1)
                auth = f.c.authority.authorize(plan)
                self.assertEqual(provider.decide(plan, auth).effect, Effect.ALLOW)
                self.assertEqual(len(calls["inspections"]), 2)
            self.assertEqual(f.c.memory.observation(), before)
            self.assertEqual(len(f.requests), 1)

    def test_stage_uses_two_observations_and_one_real_late_port_fence(self):
        with self.subject() as (f, permit):
            (f.a / "product").write_text("exact admitted local candidate\n")
            before = f.c.memory.observation()
            actual_submit = GitExecutionPort.submit
            seen = []
            def submit(port, action, provider, plan, auth):
                seen.append((deepcopy(action), plan, auth))
                self.assertEqual(len(calls["inspections"]), 1)
                return actual_submit(port, action, provider, plan, auth)
            with self.counted() as calls, patch.object(GitExecutionPort, "submit", submit), \
                    patch.object(Config, "discover", wraps=Config.discover) as config, \
                    patch.object(runner, "governance", wraps=runner.governance) as governance:
                result = f.c.effect("stage-control", f.a, permit, self.stage_request())
            self.assertEqual((config.call_count, governance.call_count), (2, 2))  # Entry + independent late fence.
            self.assertEqual(result.status, "PRESENT")
            self.assertEqual((len(calls["inspections"]), len(calls["plans"]), len(calls["decisions"])), (2, 2, 1))
            self.assertEqual(len(seen), 1)
            self.assertEqual(calls["decisions"][0].effect, Effect.ALLOW)
            self.assertEqual(calls["decisions"][0].plan, seen[0][1])
            self.assertEqual(run(f.a, "diff", "--cached", "--name-only"), "product")
            self.assertEqual(f.c.record()["actions"]["stage-control"]["status"], "OBSERVED")
            self.assertEqual(f.c.memory.observation(), before)
            self.assertEqual(len(f.requests), 1)
            with patch.object(GitExecutionPort, "submit", wraps=actual_submit) as retry, \
                    patch.object(Config, "discover", wraps=Config.discover) as config, \
                    patch.object(runner, "governance", wraps=runner.governance) as governance, \
                    patch.object(f.c.guard, "begin", wraps=f.c.guard.begin) as begin:
                recovered = f.c.effect("stage-control", f.a, permit, self.stage_request())
            self.assertEqual(recovered.status, "PRESENT")
            self.assertEqual((config.call_count, governance.call_count), (2, 1))  # Recovery stays fully fresh.
            retry.assert_not_called(); begin.assert_not_called()
            self.assertEqual(f.c.memory.observation(), before)

    def test_operation_issuance_validates_once_and_changed_operands_cannot_write_proof(self):
        with self.subject() as (f, permit):
            provider, plan = f.c.provider(f.a, permit, self.stage_request())
            with patch.object(f.c, "_validate_operation", wraps=f.c._validate_operation) as validate:
                auth = f.c.authority.authorize(plan)
            self.assertEqual(validate.call_count, 1)
            self.assertTrue(f.c.authority.verify(auth.evidence, purpose="policy/operation",
                subject=provider.authorization_subject(plan)))
            before = snapshot(f.personal.state)
            for changed in (replace(plan, task=replace(plan.task, repository_id="foreign")),
                    replace(plan, request=replace(plan.request, paths=("unadmitted",))),
                    replace(plan, task=replace(plan.task, generation=plan.task.generation + 1))):
                with self.subTest(changed=changed.task.repository_id), self.assertRaises(ADPError):
                    f.c.authority.authorize(changed)
                self.assertEqual(snapshot(f.personal.state), before)

    def change(self, f, permit, kind):
        c, m = f.c, f.c.memory
        if kind == "worktree": (f.a / "product").write_text("changed after exact plan\n")
        elif kind == "index": run(f.a, "add", "product")
        elif kind == "head": run(f.a, "commit", "--allow-empty", "-m", "changed exact source")
        elif kind == "ref": run(f.a, "checkout", "-b", "foreign")
        elif kind == "author": run(f.a, "config", "user.name", "Different Author")
        elif kind == "administration":
            Path(run(f.a, "rev-parse", "--absolute-git-dir")).chmod(0o750)
        elif kind == "governance": (f.a / "AGENTS.md").write_text("New unadmitted governance\n")
        elif kind == "owner": m.handoff()
        elif kind == "generation":
            before = m.observation()["state"]["progress_guard"]
            m.handoff()  # Correctly invalidates the original owning view.
            changed = f.personal.memory().claim("replacement-fixture-owner")
            self.assertGreater(changed["state"]["generation"], permit.decision.baseline.generation)
            self.assertEqual(changed["state"]["progress_guard"], before)
        elif kind == "source": m.set_revision(c.task_id, "b" * 40)
        elif kind in ("epoch", "iteration"):
            with m.transaction():
                head, state, tasks = m._start()
                if kind == "epoch": state["progress_guard"]["task_epochs"][key(c.task_id)] += 1
                else: tasks[key(c.task_id)]["iteration"] += 1
                m._checkpoint(head, state, tasks)
        elif kind == "permit":
            c.guard.observe(c.task_id, permit.decision.baseline.requirement_id, permit,
                Observation(Outcome.FAIL, ("fixture:recorded-real-guard-failure",), (c.personal.plan["criterion"],)))
        elif kind == "expiry":
            _, _, item = c.guard._snapshot(c.task_id, permit.decision.baseline.requirement_id)
            f.now = item["active"]["deadline"] + 1
            self.assertLess(f.now, c.personal.plan["window"]["expires_at"])
        elif kind == "consent":
            intent = read_private(f.personal.directory / INTENT)
            intent["approval"] = "changed-consent"
            atomic(f.personal.directory / INTENT, encode(intent))
        else: raise AssertionError("Unknown controlled change")

    def late_changes(self, kinds):
        for kind in kinds:
            with self.subTest(kind=kind), self.subject() as (f, permit):
                (f.a / "product").write_text("admitted candidate before plan\n")
                actual = GitExecutionPort.submit
                attempts, after_change = [], []
                def submit(port, action, provider, plan, auth):
                    attempts.append(plan)
                    self.change(f, permit, kind)
                    after_change.append((run(f.a, "rev-parse", "HEAD"), index_digest(f.a), len(f.requests)))
                    return actual(port, action, provider, plan, auth)
                with patch.object(GitExecutionPort, "submit", submit), self.assertRaises(ADPError):
                    f.c.effect("late-control", f.a, permit, self.stage_request())
                self.assertEqual(len(attempts), 1)
                self.assertEqual((run(f.a, "rev-parse", "HEAD"), index_digest(f.a), len(f.requests)), after_change[0])
                self.assertEqual(f.c.record()["actions"]["late-control"]["status"], "PREPARED")

    def test_late_source_and_ref_changes_refuse(self):
        self.late_changes(("head", "ref"))

    def test_late_index_and_worktree_changes_refuse(self):
        self.late_changes(("index", "worktree"))

    def test_late_author_administration_and_governance_changes_refuse(self):
        self.late_changes(("author", "administration", "governance"))

    def test_late_owner_generation_and_source_changes_refuse(self):
        self.late_changes(("owner", "generation", "source"))

    def test_late_epoch_and_iteration_changes_refuse(self):
        self.late_changes(("epoch", "iteration"))

    def test_late_permit_expiry_and_consent_changes_refuse(self):
        self.late_changes(("permit", "expiry", "consent"))

    def test_current_safety_is_reobserved_after_proof_before_private_intent(self):
        with self.subject() as (f, permit):
            (f.a / "product").write_text("admitted candidate\n")
            actual = f.c.authority.authorize
            completed, safety_entries = [], []
            safety = PolicyProvider._safety
            def authorize(plan):
                result = actual(plan)
                self.change(f, permit, "permit")
                completed.append("permit")
                return result
            def current(provider, task):
                safety_entries.append(tuple(completed))
                return safety(provider, task)
            with patch.object(f.c.authority, "authorize", authorize), \
                    patch.object(PolicyProvider, "_safety", current), \
                    patch.object(GitExecutionPort, "submit", wraps=GitExecutionPort.submit) as submit, self.assertRaises(ADPError):
                f.c.effect("revoked-before-intent", f.a, permit, self.stage_request())
            self.assertEqual(completed, ["permit"])
            self.assertEqual(safety_entries[-1], ("permit",))
            submit.assert_not_called()
            self.assertNotIn("revoked-before-intent", f.c.record()["actions"])
            self.assertEqual(run(f.a, "diff", "--cached", "--name-only"), "")

    def test_foreign_plan_action_or_evidence_cannot_reach_real_git(self):
        with self.subject() as (f, permit):
            (f.a / "product").write_text("admitted candidate\n")
            provider, plan = f.c.provider(f.a, permit, self.stage_request())
            auth = f.c.authority.authorize(plan)
            action = {"operation": plan.request.operation, "revision": plan.task.revision,
                "source_ref": plan.task.source_ref, "target": plan.target_ref,
                "expected_target": plan.expected_target, "payload": data(plan.payload)}
            port = GitExecutionPort(provider.adapter.config)
            for proposed, changed, evidence in (({**action, "target": "refs/heads/foreign"}, plan, auth),
                    (action, replace(plan, payload=replace(plan.payload, paths=("unadmitted",))), auth),
                    (action, plan, Authorization(replace(auth.evidence, reviewer="worker:self")))):
                with self.subTest(action=proposed["target"]), self.assertRaises(ADPError):
                    port.submit(proposed, provider, changed, evidence)
            self.assertEqual(run(f.a, "diff", "--cached", "--name-only"), "")
            self.assertEqual(len(f.requests), 1)

    def test_missing_or_changed_private_authority_is_not_qualified_by_plan_identity(self):
        with self.subject() as (f, permit):
            provider, plan = f.c.provider(f.a, permit, self.stage_request())
            auth = f.c.authority.authorize(plan)
            path = f.c.authority.directory / (auth.evidence.reference.removeprefix("personal:") + ".json")
            raw = path.read_bytes(); path.unlink()
            self.assertFalse(f.c.authority.verify(auth.evidence, purpose="policy/operation", subject=provider.authorization_subject(plan)))
            atomic(path, raw)
            body = read_private(path); body["principal"] = "worker:self"; atomic(path, encode(body))
            self.assertFalse(f.c.authority.verify(auth.evidence, purpose="policy/operation", subject=provider.authorization_subject(plan)))
            self.assertEqual(len(f.requests), 1)

    def worker_changes(self, kinds):
        for kind in kinds:
            with self.subTest(kind=kind), self.subject(reserve=False) as (f, _):
                authorize = f.c.authority.authorize
                proofs, completed, late_entries = [], [], []
                decide = PolicyProvider.decide
                def changed(plan):
                    result = authorize(plan); proofs.append(plan)
                    if kind == "index":
                        (f.a / "product").write_text("external staged change before launch\n")
                    self.change(f, None, kind)
                    completed.append(kind)
                    return result
                def late(provider, plan, auth):
                    late_entries.append(tuple(completed))
                    return decide(provider, plan, auth)
                f.runtime.dispatch.reset_mock()
                with patch.object(f.c.authority, "authorize", changed), \
                        patch.object(PolicyProvider, "decide", late), self.assertRaises(ADPError):
                    f.c.workers.execute("develop", f.c.context("develop"), f.a)
                self.assertEqual(len(proofs), 1)
                self.assertEqual(completed, [kind])
                self.assertEqual(late_entries, [(kind,)])
                f.runtime.dispatch.assert_not_called()
                self.assertEqual(len(f.requests), 1)
                # Failure deliberately poisons owning qualification. Observe
                # bookkeeping cold without restoring any forward authority.
                before = snapshot(f.personal.state)
                pending = [row for row in f.c.workers.records(_observation_only=True) if row["purpose"] == "develop"]
                self.assertEqual(snapshot(f.personal.state), before)
                self.assertEqual(len(pending), 1)
                self.assertEqual(pending[0]["phase"], "PREPARED")

    def test_worker_keeps_late_worktree_and_index_inspection(self):
        self.worker_changes(("worktree", "index"))

    def test_worker_keeps_late_author_and_owner_inspection(self):
        self.worker_changes(("author", "owner"))

    @contextmanager
    def native_subject(self):
        from test_local_discovery import LocalDiscoveryTests
        fixture = LocalDiscoveryTests(methodName="runTest")
        try:
            f, native, permit = fixture.validation()
            with invocation_lock(f.c.memory.control, memory=f.c.memory):
                yield f, native, permit
        finally:
            fixture.doCleanups()

    def test_native_check_has_fresh_entry_and_closing_plans_without_adjacent_replay(self):
        with self.native_subject() as (f, native, permit), self.counted() as calls:
            with patch.object(native, "get", wraps=native.get) as transport:
                result = f.c.observe_checks(permit)
            self.assertEqual((result["status"], result["qualified"]), ("PASS", True))
            self.assertEqual((len(calls["inspections"]), len(calls["plans"]), len(calls["decisions"])), (3, 3, 0))
            self.assertEqual(transport.call_count, 8)
            self.assertEqual(len(f.requests), 1)

    def test_local_validation_cannot_borrow_a_product_authority_plan(self):
        from adp.personal_authority import PersonalAuthority
        from adp.project_validation import ProjectValidation
        from adp.project_validation_github import GitHubEvidenceSource
        from adp.project_validation_types import EvidencePolicy, Phase
        from adp.runtime_limits import current_budget, operation_scope, settings_for
        with self.native_subject() as (f, native, permit):
            provider, plan = f.c.provider(f.a, permit, Request(Operation.VALIDATE))
            auth = f.c.authority.authorize(plan)
            p = f.personal.plan
            policy = f.c.authority.check_policy(plan, EvidencePolicy(plan.policy_digest, f.c.checks(),
                p["window"]["issued_at"], p["window"]["expires_at"]))
            source = GitHubEvidenceSource(p["repository"]["name"], f.personal.repository_id, f.personal.repository_id,
                f.c.checks(), native, attest=f.c.authority.native_observation, clock=f.c.clock)
            validation = ProjectValidation(provider, plan.task, policy, source, directory=f.personal.state / "checks",
                protected_roots=(f.a,), clock=f.c.clock)
            before, evidence = f.c.memory.observation(), snapshot(f.personal.state)
            with operation_scope(settings_for(f.transport), name="personal.validation_admission") as budget, \
                    patch.object(native, "get", wraps=native.get) as transport:
                self.assertIs(type(provider.authority), PersonalAuthority)
                self.assertIs(current_budget(), budget)
                self.assertEqual(plan.request, Request(Operation.VALIDATE))
                with self.assertRaisesRegex(ADPError, "borrowed personal plan"):
                    validation.request(Phase.BEFORE_PR, authorization=auth, _plan=(budget, provider, plan))
                transport.assert_not_called()
            self.assertEqual(f.c.memory.observation(), before)
            self.assertEqual(snapshot(f.personal.state), evidence)

    def native_drift(self, kind):
        from adp.project_validation_github import GitHubEvidenceSource
        with self.native_subject() as (f, native, permit):
            actual = GitHubEvidenceSource.observe
            completed, observations = [], []
            def changed(source, query):
                observed = actual(source, query)
                self.assertTrue(observed.complete)
                self.assertTrue(all(row.status == "PASS" for row in observed.results))
                observations.append(observed)
                self.change(f, permit, kind)
                completed.append(kind)
                return observed
            with self.counted() as calls, patch.object(GitHubEvidenceSource, "observe", changed):
                result = f.c.observe_checks(permit)
            self.assertEqual(completed, [kind])
            self.assertEqual(len(observations), 1)
            self.assertEqual((result["status"], result["qualified"]), ("UNKNOWN", False))
            self.assertEqual(len(calls["inspections"]), 3)
            self.assertEqual(len(f.requests), 1)
            self.assertEqual(f.c.record()["observations"], 1)
            if kind == "head":
                self.assertNotEqual(calls["inspections"][0].revision, calls["inspections"][-1].revision)
            else:
                item = f.c.guard._snapshot(f.c.task_id, permit.decision.baseline.requirement_id)[2]
                self.assertIsNone(item["active"])
                self.assertEqual(item["last"]["observation"]["outcome"], "FAIL")

    def test_native_check_reobserves_actual_source_after_complete_ci(self):
        self.native_drift("head")

    def test_native_check_reobserves_actual_guard_after_complete_ci(self):
        self.native_drift("permit")

    def test_admitted_check_interruption_accounts_original_permit_without_replay(self):
        with self.subject(reserve=False) as (f, _):
            identifier = f.c.requirement("develop", _admit=True)
            row = f.c.record()
            # Accounting-only partial-state fixture, no Developer/code approval.
            row.update(phase="CHECKS", developer="synthetic-only-accounting-fixture")
            f.c.save(row)
            with patch.object(f.c, "observe_checks", side_effect=OSError("Synthetic lost check observation")) as query, \
                    self.assertRaises(OSError):
                f.c.check_stage()
            query.assert_called_once()
            self.assertEqual(f.c.record()["coordination"]["check_state"], "SUBMITTED")
            original = f.c.guard._snapshot(f.c.task_id, identifier)[2]["active"]
            with patch.object(f.c, "observe_checks", side_effect=AssertionError("No replacement query")) as query, \
                    patch.object(f.c.guard, "begin", wraps=f.c.guard.begin) as begin:
                f.c.check_stage()
            query.assert_not_called(); begin.assert_not_called()
            item = f.c.guard._snapshot(f.c.task_id, identifier)[2]
            self.assertIsNone(item["active"])
            self.assertEqual(item["last"]["context"], original["context"])
            self.assertEqual(item["last"]["action"], original["action"])
            self.assertEqual(item["last"]["action"]["hypothesis"], "personal:checks:synthetic-only-accounting-fixture")
            self.assertEqual(f.c.record()["gates"][-1]["reason"], "LOST_CHECK_DELIVERY")
            # Status is a separate cold read, not continued use of a writer
            # projection deliberately poisoned by missing code evidence.
            before = snapshot(f.personal.state)
            self.assertEqual(Context().run(f.c.status)["status"], "BLOCKED_CODE_REVIEW")
            self.assertEqual(snapshot(f.personal.state), before)
            self.assertEqual(len(f.requests), 1)
