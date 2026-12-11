"""Shared Guard facts/limits in actual M1; controlled evidence authority only."""
from copy import deepcopy
import json
import time
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.discovery_schema import digest
from adp.git import git
from adp.guard import GuardRefusal, ProgressGuard
from adp.guard_types import Action, ActionKind, Classification, DecisionKind, ForensicPlan, ForensicReport, Observation, Outcome, Progress, ProgressKind, Requirement
from adp.runtime_limits import BudgetRefusal, clock_domain, clock_identity
from adp.schema import key
import test_execution_clocks as clock_fixtures


class AttemptSettlementTests(unittest.TestCase):
    def setUp(self, *, task_ms=100000):
        self.f = clock_fixtures.ExecutionClockTests("runTest")
        self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.memory, self.guard, self.authority = self.f.memory, self.f.guard, self.f.authority
        self.f.step("admit", allowance_ms=task_ms)
        clock = self.memory.observation()["tasks"][key("task")]["execution_clock"]
        domain, at = clock_domain(), int(time.monotonic() * 1000)
        self.f.step("start", identity=clock_identity(clock, domain, at), domain=domain, at_ms=at, limit_ms=task_ms)
        self.spec = Requirement("contract:attempt-settlement", "gate:shared", ("done",))
        subject = self.guard.admission_subject("task", self.spec)
        self.identifier = self.guard.register("task", self.spec, self.authority.attest(subject, "admission"))
        self.action = Action("fixture:coordinator", ActionKind.CHECK, "one bounded logical step", seconds=5)
        self.permit = self.guard.begin("task", self.identifier, self.action, logical_step="f" * 64)
        self.bind(self.permit)

    def bind(self, permit):
        subject = self.guard.dispatch_clock_subject("task", self.identifier, permit, "WORKER", 5)
        proof = self.authority.attest(subject, "dispatch-clock")
        return self.guard.bind_dispatch_clock("task", self.identifier, permit, "WORKER", 5, proof)

    def item(self):
        return self.memory.observation()["state"]["progress_guard"]["requirements"][self.identifier]

    def ordinal(self):
        item = self.item()
        return (item['active']['lineage'] if item['active'] is not None else item['last']['settlement']['lineage'])['ordinal']

    def facts(self, permit=None, **changes):
        permit = permit or self.permit
        active = self.item()["active"]
        facts = dict(attempt=permit.token, logical_step=active["lineage"]["logical_step"], predecessor=active["lineage"]["predecessor"],
            dispatch="NOT_DISPATCHED", stop="NOT_STARTED", result=None, effect="NONE", verdict=None,
            outcome="NOTRUN", evidence=["fixture:positive-nonexecution"], observed_at=self.f.now,
            stopped_at=None, stop_clock=None, elapsed_ms=0, risk=None)
        facts.update(changes)
        return facts

    def settle(self, facts, permit=None):
        permit = permit or self.permit
        proof = self.authority.attest(self.guard.settlement_subject("task", self.identifier, permit, facts), "settlement")
        return self.guard.settle("task", self.identifier, permit, facts, proof)

    def successor(self, predecessor=None, *, bind=True):
        predecessor = predecessor or self.permit.token
        proof = self.authority.attest(self.guard.successor_subject("task", self.identifier, predecessor, self.action), "successor")
        result = self.guard.successor("task", self.identifier, predecessor, self.action, proof)
        if bind:self.bind(result)
        return result

    def test_late_nonexecution_is_charged_and_one_successor_survives_restart(self):
        self.f.now = 10000
        facts = self.facts(observed_at=self.f.now)
        self.assertEqual(self.settle(facts).kind, DecisionKind.ALLOW)
        checkpoint = self.memory.observation()["checkpoint"]
        historical = json.loads(git(self.memory.store, "show", checkpoint + ":state.json"))
        self.assertEqual(self.ordinal(), 1)
        self.assertTrue(self.item()["last"]["settlement"]["accounting_after_reservation_utc"])
        self.assertIsNone(self.item()["last"]["settlement"]["stop_observed_after_dispatch_limit"])
        self.assertIsNone(self.item()["approval"])
        self.settle(facts)
        self.assertEqual(self.memory.observation()["checkpoint"], checkpoint)
        self.guard = ProgressGuard(self.memory, authority=self.authority, clock=lambda: self.f.now)
        successor = self.successor()
        self.assertNotEqual(successor.token, self.permit.token)
        self.assertEqual(self.item()["active"]["lineage"]["predecessor"], self.permit.token)
        self.assertEqual(self.ordinal(), 2)
        with self.assertRaises(GuardRefusal):self.successor()
        self.assertEqual(json.loads(git(self.memory.store, "show", checkpoint + ":state.json")), historical)

    def test_stopped_timeout_has_no_product_failure_or_containment(self):
        self.f.now += 20
        facts = self.facts(dispatch="DISPATCHED", stop="STOPPED", outcome="TIMEOUT", elapsed_ms=5000,
            evidence=["fixture:bound-stop"], observed_at=self.f.now, stopped_at=105)
        self.assertEqual(self.settle(facts).kind, DecisionKind.ALLOW)
        item = self.item()
        self.assertEqual(item["last"]["observation"]["outcome"], "TIMEOUT")
        self.assertIsNone(item["last"]["settlement"]["facts"]["verdict"])
        self.assertEqual(set(item["counters"].values()), {0})
        self.assertNotEqual(self.successor().token, self.permit.token)

    def test_unknown_stop_or_effect_is_retained_and_never_admits_successor(self):
        cases = (("UNKNOWN", "NONE"), ("STOPPED", "UNKNOWN"), ("STOPPED", "CONFLICTING"))
        for stop, effect in cases:
            with self.subTest(stop=stop, effect=effect):
                facts = self.facts(dispatch="DISPATCHED", stop=stop, effect=effect, outcome="UNKNOWN",
                    evidence=["fixture:unresolved"], elapsed_ms=1000)
                # Each scenario refines the same still-active uncertainty; use
                # fresh fixtures for mutually conflicting effect observations.
                if stop != "UNKNOWN":
                    other = AttemptSettlementTests("runTest"); other.setUp(); self.addCleanup(other.doCleanups)
                    facts = other.facts(dispatch="DISPATCHED", stop=stop, effect=effect, outcome="UNKNOWN",
                        evidence=["fixture:unresolved"], elapsed_ms=1000)
                    target = other
                else:target = self
                target.settle(facts)
                self.assertEqual(target.item()["active"]["facts"], facts)
                with self.assertRaisesRegex(ADPError, "bounded settled predecessor"):target.successor()

    def test_real_fail_stays_fail_and_cannot_be_an_infrastructure_successor(self):
        facts = self.facts(dispatch="DISPATCHED", stop="STOPPED", result="runtime:actual-fail", verdict="FAIL",
            outcome="FAIL", evidence=["fixture:authenticated-judgment"], elapsed_ms=1000, stopped_at=101)
        self.settle(facts)
        self.assertEqual(self.item()["counters"]["failures"], 1)
        self.assertEqual(self.item()["last"]["observation"]["outcome"], "FAIL")
        with self.assertRaisesRegex(ADPError, "positively settled and eligible"):self.successor()

    def test_authentic_late_result_is_retained_without_approval_or_timely_stop_invention(self):
        self.f.now += 1000
        facts = self.facts(dispatch="DISPATCHED", stop="STOPPED", result="runtime:exact-pass", verdict="PASS",
            outcome="PASS", evidence=["fixture:late-result"], elapsed_ms=5000, observed_at=self.f.now)
        self.settle(facts)
        self.assertEqual(self.item()["last"]["settlement"]["facts"]["result"], "runtime:exact-pass")
        self.assertIsNone(self.item()["last"]["settlement"]["facts"]["stopped_at"])
        self.assertFalse(self.item()["last"]["settlement"]["accepted"])
        self.assertIsNone(self.item()["approval"])
        with self.assertRaisesRegex(ADPError, "positively settled and eligible"):self.successor()

    def test_distinct_authenticated_steps_do_not_share_an_arbitrary_global_attempt_cap(self):
        allowance = self.f.value()['allowance_ms']
        for index in range(5):
            self.settle(self.facts())
            self.permit = self.new_semantic_attempt(self, index)
            self.assertEqual(self.ordinal(), 1)
        self.assertEqual(len(self.item()['resources']['roots']), 6)
        self.assertEqual(self.f.value()['allowance_ms'], allowance)
        self.assertEqual(self.item()['counters'], dict(failures=0, corrections=0, explorations=0, reviews=0, stalls=0))

    def test_fixed_three_total_attempts_exhaust_without_branching_reset_or_new_semantic_round(self):
        self.settle(self.facts())
        second = self.successor()
        self.settle(self.facts(second), second)
        third = self.successor(second.token)
        self.settle(self.facts(third), third)
        before = self.memory.observation()
        self.assertEqual(self.ordinal(), 3)
        self.assertEqual(self.guard.inspect('task', self.identifier).kind, DecisionKind.OPERATOR_DECISION_REQUIRED)
        with self.assertRaises(GuardRefusal) as exhausted:self.successor(third.token)
        self.assertEqual(exhausted.exception.decision.kind, DecisionKind.OPERATOR_DECISION_REQUIRED)
        with self.assertRaises(GuardRefusal):self.successor(self.permit.token)
        self.assertEqual(self.memory.observation(), before)
        self.assertEqual(self.item()['forensic_round'], 0)
        self.assertEqual(self.item()['counters'], dict(failures=0, corrections=0, explorations=0, reviews=0, stalls=0))

    def test_literal_old_global_ordinal_settles_without_inferred_fixed_policy_or_refill(self):
        # A literal old-format record exercises compatibility, not a prospective
        # migration. Historical global ordinal 17 cannot mean per-step attempt 17.
        with self.memory.transaction():
            head, state, tasks = self.memory._start()
            item = state['progress_guard']['requirements'][self.identifier]
            roots = item['resources']
            item['resources'] = dict(limits=dict(attempts=128, samples=128000, payload_bytes=134217728),
                used=dict(attempts=17, samples=17000, payload_bytes=17 * 1048576),
                root=roots['root'], roots=roots['roots'])
            item['active']['lineage']['ordinal'] = 17
            item['active'].update(resource_sequence=0, last_charge=None)
            self.memory._checkpoint(head, state, tasks)
        self.guard = ProgressGuard(self.memory, authority=self.authority, clock=lambda:self.f.now)
        original = deepcopy(self.item()['resources'])
        from adp.guard_schema import record
        malformed = deepcopy(self.item())
        del malformed['active']['resource_sequence']
        del malformed['active']['last_charge']
        with self.assertRaisesRegex(ADPError, 'fields'):
            record(malformed, self.identifier, self.memory.repository_id)
        facts = self.facts(usage=dict(samples=7, payload_bytes=100))
        self.settle(facts)
        item = self.item()
        self.assertNotIn('lineage', item['last']['settlement'])
        self.assertEqual(item['resources']['used'], original['used'])
        self.assertEqual(item['resources']['observed'], dict(samples=7, payload_bytes=100))
        before = self.memory.observation()
        self.settle(facts)
        self.assertEqual(self.memory.observation(), before)
        with self.assertRaisesRegex(ADPError, 'Historical resource admission'):
            self.successor(bind=False)
        self.assertEqual(self.memory.observation(), before)

    def test_known_remote_presence_and_rejection_keep_distinct_settled_facts(self):
        for effect in ('PRESENT', 'REJECTED'):
            other = AttemptSettlementTests('runTest');other.setUp();self.addCleanup(other.doCleanups)
            facts = other.facts(dispatch='DISPATCHED', stop='STOPPED', effect=effect,
                outcome='PASS' if effect == 'PRESENT' else 'ERROR', evidence=['fixture:provider:' + effect])
            other.settle(facts)
            self.assertEqual(other.item()['last']['settlement']['facts'], facts)
            self.assertIsNone(other.item()['approval'])
            if effect == 'PRESENT':
                with self.assertRaisesRegex(ADPError, 'positively settled and eligible'):other.successor()
            else:self.assertNotEqual(other.successor().token, other.permit.token)

    def test_crash_after_canonical_settlement_replays_without_double_charge(self):
        facts = self.facts()
        checkpoint = self.memory._checkpoint
        def interrupted(*args, **kwargs):
            checkpoint(*args, **kwargs)
            raise RuntimeError("fixture parent interrupted after durable save")
        with patch.object(self.memory, "_checkpoint", side_effect=interrupted), self.assertRaises(RuntimeError):
            self.settle(facts)
        before = self.memory.observation()
        self.settle(facts)
        self.assertEqual(self.memory.observation(), before)
        self.assertEqual(self.ordinal(), 1)

    def test_unverified_facts_and_changed_source_or_task_budget_refuse(self):
        facts = self.facts()
        with self.assertRaisesRegex(ADPError, "verified evidence"):
            self.guard.settle("task", self.identifier, self.permit, facts, None)
        self.settle(facts)
        self.memory.set_revision("task", "b" * 40)
        with self.assertRaisesRegex(ADPError, "positively settled and eligible"):self.successor()

    def test_retained_late_pass_needs_independent_current_acceptance_and_replays_once(self):
        self.f.now += 1000
        facts = self.facts(dispatch="DISPATCHED", stop="STOPPED", result="runtime:late-pass", verdict="PASS",
            outcome="PASS", evidence=["fixture:actual-result"], elapsed_ms=5000, observed_at=self.f.now)
        self.settle(facts)
        measured = Observation(Outcome.PASS, tuple(facts["evidence"]), ("done",),
            progress=Progress(ProgressKind.CORRECTION_APPROVED, "exact-current-source", ("fixture:independent-review",)))
        subject = self.guard.progress_subject("task", self.identifier, self.permit, measured)
        proof = self.authority.attest(subject, "progress")
        self.guard.accept_settled("task", self.identifier, self.permit, measured, evidence=proof)
        before = self.memory.observation()
        self.guard.accept_settled("task", self.identifier, self.permit, measured, evidence=proof)
        self.assertEqual(self.memory.observation(), before)
        self.assertEqual(self.item()["last"]["settlement"]["facts"], facts)
        self.assertTrue(self.item()["last"]["settlement"]["accepted"])
        self.assertIsNotNone(self.item()["approval"])

    def test_dispatch_binding_reply_loss_and_late_reentry_do_not_renew_a_physical_attempt(self):
        self.settle(self.facts())
        second = self.successor(bind=False)
        checkpoint = self.memory._checkpoint
        def interrupted(*args, **kwargs):
            checkpoint(*args, **kwargs)
            raise RuntimeError('fixture dispatch-clock reply lost')
        with patch.object(self.memory, '_checkpoint', side_effect=interrupted), self.assertRaises(RuntimeError):
            self.bind(second)
        bound = deepcopy(self.item()['active']['dispatch_clock'])
        self.assertEqual(self.bind(second), bound)
        self.assertEqual(self.ordinal(), 2)
        with patch('time.monotonic', return_value=(bound['started_ms'] + bound['limit_ms'] + 1) / 1000):
            self.assertEqual(self.bind(second), bound)
            with self.assertRaises(BudgetRefusal) as refused:self.guard._attempt_remaining(bound)
        self.assertEqual(refused.exception.reason, 'WORKER_TIME_EXHAUSTED')
        self.assertEqual(self.ordinal(), 2)

    def test_unknown_fact_refinement_requires_positive_evidence_and_keeps_old_usage(self):
        facts = self.facts(dispatch="DISPATCHED", stop="UNKNOWN", effect="UNKNOWN", outcome="UNKNOWN",
            evidence=["fixture:original-uncertainty"], elapsed_ms=1200)
        self.settle(facts)
        refined = {**facts, "stop": "STOPPED", "effect": "ABSENT",
            "evidence": [*facts["evidence"], "fixture:authenticated-stop-and-effect"], "elapsed_ms": 1500}
        self.settle(refined)
        self.assertEqual(self.item()["last"]["settlement"]["facts"], refined)
        self.assertEqual(self.ordinal(), 1)
        self.successor()

    def test_missing_telemetry_cannot_be_submitted_as_positive_nonlaunch(self):
        facts = self.facts(dispatch="UNKNOWN")
        with self.assertRaisesRegex(ADPError, "Missing launch evidence"):
            self.settle(facts)
        self.assertIsNotNone(self.item()["active"])

    def test_refinement_preserves_known_timeout_separately_from_late_judgment(self):
        facts = self.facts(dispatch="DISPATCHED", stop="UNKNOWN", effect="UNKNOWN", outcome="TIMEOUT",
            evidence=["fixture:actual-timeout"], elapsed_ms=5000)
        self.settle(facts)
        positive = {**facts, "stop": "STOPPED", "effect": "ABSENT",
            "evidence": [*facts["evidence"], "fixture:later-authentic-stop-result"],
            "result": "runtime:late-pass", "verdict": "PASS"}
        before = self.memory.observation()
        with self.assertRaisesRegex(ADPError, "cannot be contradicted"):
            self.settle({**positive, "outcome": "ERROR"})
        self.assertEqual(self.memory.observation(), before)
        self.settle(positive)
        retained = self.item()["last"]["settlement"]["facts"]
        self.assertEqual((retained["outcome"], retained["verdict"]), ("TIMEOUT", "PASS"))
        self.assertIsNone(self.item()["approval"])

    def test_crash_before_successor_commit_retains_the_original_charge(self):
        self.settle(self.facts())
        before = self.memory.observation()
        with patch.object(self.memory, "_checkpoint", side_effect=RuntimeError("fixture before durable admission")), self.assertRaises(RuntimeError):
            self.successor()
        self.assertEqual(self.memory.observation(), before)
        second = self.successor()
        self.assertNotEqual(second.token, self.permit.token)
        self.assertEqual(self.ordinal(), 2)

    def test_interleaving_logical_labels_cannot_recreate_a_consumed_root(self):
        self.settle(self.facts())
        logical = "e" * 64
        with self.assertRaisesRegex(ADPError, "verified evidence"):
            self.guard.begin("task", self.identifier, self.action, logical_step=logical)
        proof = self.authority.attest(self.guard.logical_stage_subject("task", self.identifier, logical, self.action), "logical-stage")
        second = self.guard.begin("task", self.identifier, self.action, logical_step=logical, stage_evidence=proof)
        self.settle(self.facts(second), second)
        before = self.memory.observation()
        proof = self.authority.attest(self.guard.logical_stage_subject("task", self.identifier, "f" * 64, self.action), "logical-stage")
        with self.assertRaisesRegex(ADPError, "consumed logical root"):
            self.guard.begin("task", self.identifier, self.action, logical_step="f" * 64, stage_evidence=proof)
        self.assertEqual(self.memory.observation(), before)
        third = self.successor(second.token)
        self.assertNotEqual(third.token, second.token)
        self.assertEqual(self.ordinal(), 2)
        self.assertEqual(len(self.item()["resources"]["roots"]), 2)

    def test_authenticated_duration_overrun_remains_late_after_wall_rollback(self):
        self.f.now = 90
        facts = self.facts(dispatch="DISPATCHED", stop="STOPPED", outcome="TIMEOUT", elapsed_ms=6000,
            observed_at=self.f.now, evidence=["fixture:actual-relative-overrun"])
        self.settle(facts)
        self.assertTrue(self.item()["last"]["settlement"]["reported_duration_over_dispatch_limit"])
        self.assertIsNone(self.item()["last"]["settlement"]["facts"]["stopped_at"])

    def test_registered_alias_cannot_settle_refine_or_replay_another_task(self):
        self.memory.add_task("alias", "a" * 40)
        subject = self.guard.admission_subject("alias", self.spec)
        self.assertEqual(self.guard.register("alias", self.spec, self.authority.attest(subject, "admission")), self.identifier)
        facts = self.facts(dispatch="DISPATCHED", stop="UNKNOWN", effect="UNKNOWN", outcome="UNKNOWN",
            evidence=["fixture:actual-uncertainty"], elapsed_ms=1000)
        def wrong_task(value):
            proof = self.authority.attest(self.guard.settlement_subject("alias", self.identifier, self.permit, value), "settlement")
            before = self.memory.observation()
            with self.assertRaisesRegex(ADPError, "another original task or repository"):
                self.guard.settle("alias", self.identifier, self.permit, value, proof)
            self.assertEqual(self.memory.observation(), before)
        wrong_task(facts)
        self.settle(facts)
        refined = {**facts, "stop": "STOPPED", "effect": "ABSENT",
            "evidence": [*facts["evidence"], "fixture:positive-stop-and-absence"]}
        wrong_task(refined)
        self.settle(refined)
        wrong_task(refined)

    def test_worker_watchdog_starts_after_preparation_and_cannot_restart(self):
        self.settle(self.facts())
        second = self.successor(bind=False)
        prepared = self.item()["active"]["preparation_clock"]
        at = prepared["started_ms"] / 1000 + 40
        with patch("time.monotonic", return_value=at):
            bound = self.bind(second)
        self.assertEqual(bound["limit_ms"], 5000)
        self.assertEqual(bound["started_ms"], int(at * 1000))
        self.f.now = 90000  # UTC delay/adjustment cannot move a physical cap.
        with patch("time.monotonic", return_value=at + 6):
            self.assertEqual(self.bind(second), bound)
            with self.assertRaises(BudgetRefusal) as refused:self.guard._attempt_remaining(bound)
            self.assertEqual(refused.exception.reason, "WORKER_TIME_EXHAUSTED")
        with patch("adp.runtime_limits.os.readlink", return_value="time:[other]"):
            with self.assertRaisesRegex(ADPError, "original attempt clock domain"):
                self.guard._attempt_remaining(bound)

    def test_task_exhaustion_blocks_execution_but_not_authentic_settlement(self):
        now = [1000.0]
        with patch("time.monotonic", side_effect=lambda: now[0]):
            other = AttemptSettlementTests("runTest"); other.setUp(task_ms=2000); self.addCleanup(other.doCleanups)
            bound = other.item()["active"]["dispatch_clock"]
            self.assertEqual((bound["limit_ms"], bound["limit_source"]), (2000, "TASK"))
            now[0] += 2.5
            with self.assertRaises(BudgetRefusal) as refused:
                other.guard._task_remaining({'execution_clock': other.f.value()}, require_active=True)
            self.assertEqual(refused.exception.reason, 'TASK_TIME_EXHAUSTED')
            self.assertEqual(other.item()['active']['dispatch_clock'], bound)
            other.f.now = 90
            facts = other.facts(dispatch="DISPATCHED", stop="STOPPED", outcome="TIMEOUT", elapsed_ms=2500,
                evidence=["fixture:actual-task-limited-stop"], observed_at=90)
            other.settle(facts)
            self.assertTrue(other.item()["last"]["settlement"]["reported_duration_over_dispatch_limit"])
            self.assertIsNone(other.item()["last"]["settlement"]["facts"]["stopped_at"])
            with self.assertRaises(BudgetRefusal) as refused:other.successor()
            self.assertEqual(refused.exception.reason, 'TASK_TIME_EXHAUSTED')

    def test_retained_operational_error_reference_is_retryable_but_pass_and_fail_are_not(self):
        facts = self.facts(dispatch="DISPATCHED", stop="STOPPED", outcome="ERROR",
            result="runtime:authenticated-operational-error", evidence=["fixture:operational-contract"], elapsed_ms=1000)
        self.settle(facts)
        self.assertEqual(self.item()["last"]["settlement"]["facts"]["result"], facts["result"])
        self.assertEqual(set(self.item()["counters"].values()), {0})
        self.successor()
        for outcome in ("PASS", "FAIL"):
            with self.subTest(outcome=outcome):
                other = AttemptSettlementTests("runTest"); other.setUp(); self.addCleanup(other.doCleanups)
                value = other.facts(dispatch="DISPATCHED", stop="STOPPED", outcome=outcome,
                    result="runtime:retained-" + outcome.lower(), verdict="FAIL" if outcome == "FAIL" else None,
                    evidence=["fixture:actual-result-contract"], elapsed_ms=1000)
                other.settle(value)
                with self.assertRaisesRegex(ADPError, "positively settled and eligible"):other.successor()

    def test_slow_preparation_and_short_worker_do_not_become_operational_overrun(self):
        self.settle(self.facts())
        second = self.successor(bind=False)
        prepared = self.item()["active"]["preparation_clock"]
        at = prepared["started_ms"] / 1000 + 40
        with patch("time.monotonic", return_value=at):bound = self.bind(second)
        self.f.now = 141  # Past the old UTC reservation placeholder.
        facts = self.facts(second, dispatch="DISPATCHED", stop="STOPPED", outcome="PASS", verdict="PASS",
            result="runtime:authentic-short-result", evidence=["fixture:actual-short-stop"],
            elapsed_ms=1000, stopped_at=141, stop_clock={"domain": bound["domain"], "observed_ms": bound["started_ms"] + 1000})
        self.settle(facts, second)
        settled = self.item()["last"]["settlement"]
        self.assertTrue(settled["accounting_after_reservation_utc"])
        self.assertFalse(settled["reported_duration_over_dispatch_limit"])
        self.assertFalse(settled["stop_observed_after_dispatch_limit"])
        self.assertIsNone(self.item()["approval"])

    def test_unknown_genuine_risk_persists_and_refines_without_erasure_or_new_authority(self):
        for risk in ("safety", "authority", "contamination", "containment"):
            other = AttemptSettlementTests("runTest");other.setUp();self.addCleanup(other.doCleanups)
            facts = other.facts(dispatch="UNKNOWN", stop="UNKNOWN", effect="UNKNOWN", outcome="UNKNOWN", risk=risk,
                usage={"samples": 1, "payload_bytes": 25})
            other.settle(facts)
            self.assertEqual(other.item()["active"]["facts"], facts)
            self.assertEqual(other.guard.inspect("task", other.identifier).kind, DecisionKind.STOP_UNSAFE)
            self.assertEqual((other.item()["active"]["facts"] if other.item()["active"] is not None else other.item()["last"]["settlement"]["facts"])["usage"], facts["usage"])
            checkpoint = other.memory.observation()["checkpoint"]
            other.settle(facts)
            self.assertEqual(other.memory.observation()["checkpoint"], checkpoint)
            with self.assertRaisesRegex(ADPError, "cannot be contradicted"):other.settle(dict(facts, risk=None))
            with self.assertRaises(ADPError):other.bind(other.permit)
            with self.assertRaises(ADPError):other.guard.begin("task", other.identifier, other.action)
            with self.assertRaisesRegex(ADPError, "Active Guard work cannot be paused"):
                other.f.step("charge", identity=other.f.value()["open"]["id"], elapsed_ms=1000)
            final = dict(facts, dispatch="DISPATCHED", stop="STOPPED", effect="NONE", outcome="ERROR",
                evidence=[*facts["evidence"], "fixture:authentic-late-positive-stop"])
            other.settle(final)
            self.assertIsNone(other.item()["active"])
            self.assertEqual(other.item()["last"]["settlement"]["facts"], final)
            self.assertEqual((other.item()["active"]["facts"] if other.item()["active"] is not None else other.item()["last"]["settlement"]["facts"])["usage"], facts["usage"])
            self.assertEqual(other.guard.inspect("task", other.identifier).kind, DecisionKind.STOP_UNSAFE)
            with self.assertRaises(ADPError):other.successor()

    def test_original_bounded_attempt_retains_uncertain_risk_without_becoming_dispatchable(self):
        other = AttemptSettlementTests("runTest");other.setUp();self.addCleanup(other.doCleanups)
        permit = other.permit
        for index in range(3):
            if index:
                logical = digest({"genuine-evaluation": index})
                proof = other.authority.attest(other.guard.logical_stage_subject("task", other.identifier, logical, other.action), "logical-stage")
                permit = other.guard.begin("task", other.identifier, other.action, logical_step=logical, stage_evidence=proof)
                other.bind(permit)
            other.settle(other.facts(permit, dispatch="DISPATCHED", stop="STOPPED", outcome="FAIL", verdict="FAIL",
                result="fixture:actual-failed-evaluation"), permit)
        request = other.guard.request_forensic("task", other.identifier)
        plan = ForensicPlan("fixture bounded proof", "fixture discriminating observation", "fixture failed observation",
            "uncertainty retained", ("safety", "deadline"), seconds=5, samples=4, payload_bytes=100)
        report = ForensicReport(request["id"], Classification.UNCLASSIFIED, ("fixture:independent-finite-review",), "Fixture bounded review", plan)
        proof = other.authority.attest(other.guard.forensic_subject("task", other.identifier, report), "forensic")
        other.guard.accept_forensic("task", other.identifier, report, proof)
        action = Action("fixture:coordinator", ActionKind.DIAGNOSTIC, plan.action, plan.pass_means, seconds=5, samples=4, payload_bytes=100)
        logical = digest({"bounded-proof": request["id"]})
        proof = other.authority.attest(other.guard.logical_stage_subject("task", other.identifier, logical, action), "logical-stage")
        permit = other.guard.begin("task", other.identifier, action, logical_step=logical, stage_evidence=proof)
        other.bind(permit)
        from adp.schema import bundle
        original = other.memory.observation()
        for mode in ("unsafe", "operator"):
            state = deepcopy(original["state"])
            state["progress_guard"]["requirements"][other.identifier]["mode"] = mode
            with self.assertRaisesRegex(ADPError, "Bounded reservation has an inconsistent mode"):
                bundle(state, original["tasks"], other.memory.repository_id)
        facts = other.facts(permit, dispatch="UNKNOWN", stop="UNKNOWN", effect="UNKNOWN", outcome="UNKNOWN", risk="safety")
        other.settle(facts, permit)
        self.assertTrue(other.item()["active"]["bounded"])
        self.assertEqual(other.guard.inspect("task", other.identifier).kind, DecisionKind.STOP_UNSAFE)
        other.settle(dict(facts, dispatch="DISPATCHED", stop="STOPPED", effect="NONE", outcome="ERROR"), permit)
        self.assertIsNone(other.item()["active"])
        self.assertEqual(other.guard.inspect("task", other.identifier).kind, DecisionKind.STOP_UNSAFE)

    def test_retained_uncertainty_never_supplies_reserved_safety_even_without_resource_lineage(self):
        from adp.execution_policy import ReservedSafety
        from adp.policy_types import Task
        self.memory.add_task("legacy", "a" * 40)
        spec = Requirement("contract:legacy-facts", "gate:legacy", ("legacy-check",))
        proof = self.authority.attest(self.guard.admission_subject("legacy", spec), "admission")
        identifier = self.guard.register("legacy", spec, proof)
        permit = self.guard.begin("legacy", identifier, self.action)
        facts = dict(attempt=permit.token, logical_step="a" * 64, predecessor=None, dispatch="UNKNOWN", stop="UNKNOWN",
            result=None, effect="UNKNOWN", verdict=None, outcome="UNKNOWN", evidence=["fixture:unresolved-old-native"],
            observed_at=self.f.now, stopped_at=None, stop_clock=None, elapsed_ms=0, risk=None)
        proof = self.authority.attest(self.guard.settlement_subject("legacy", identifier, permit, facts), "settlement")
        self.guard.settle("legacy", identifier, permit, facts, proof)
        observed = self.memory.observation()
        state, task = observed["state"], observed["tasks"][key("legacy")]
        claim = Task(self.memory.repository_id, "legacy", "legacy", task["source_revision"], "refs/heads/work/legacy", identifier,
            state["generation"], state["progress_guard"]["task_epochs"][key("legacy")], task["iteration"], ("fixture:coordinator",))
        with self.assertRaisesRegex(ADPError, "Unresolved original attempt cannot dispatch"):
            ReservedSafety(self.guard, permit).observe(claim)
        self.assert_legacy_transitions_cannot_clear_facts("legacy", identifier, permit, facts)
        before = self.memory.observation()
        with self.assertRaisesRegex(ADPError, 'Factual legacy settlement grants no execution'):
            self.guard.begin('legacy', identifier, self.action)
        self.assertEqual(self.memory.observation(), before)

    def assert_legacy_transitions_cannot_clear_facts(self, task_id, identifier, permit, facts):
        original_time = self.f.now
        for at in (original_time, original_time + 10000):
            self.f.now = at
            measured = Observation(Outcome.UNKNOWN, ("fixture:caller-only-observation",), ("done",))
            before = self.memory.observation()
            for operation in (lambda: self.guard.observe(task_id, identifier, permit, measured),
                    lambda: self.guard.observe_stage(task_id, identifier, permit, measured),
                    lambda: self.guard.abandon(task_id, identifier, evidence_reference="fixture:caller-only-abandonment")):
                with self.assertRaisesRegex(ADPError, "authenticated settlement refinement"):
                    operation()
                self.assertEqual(self.memory.observation(), before)
        refined = dict(facts, dispatch="DISPATCHED", stop="STOPPED", effect="ABSENT", outcome="ERROR",
            observed_at=self.f.now, evidence=[*facts["evidence"], "fixture:authentic-original-stop"])
        proof = self.authority.attest(self.guard.settlement_subject(task_id, identifier, permit, refined), "settlement")
        self.guard.settle(task_id, identifier, permit, refined, proof)
        item = self.guard._snapshot(task_id, identifier)[2]
        self.assertIsNone(item["active"])
        self.assertEqual(item["last"]["settlement"]["facts"], refined)
        self.f.now = original_time

    def test_retained_lineage_facts_cannot_be_erased_by_observe_stage_or_abandon_even_late(self):
        facts = self.facts(dispatch="UNKNOWN", stop="UNKNOWN", effect="UNKNOWN", outcome="UNKNOWN",
            evidence=["fixture:authentic-original-uncertainty"])
        self.settle(facts)
        self.assert_legacy_transitions_cannot_clear_facts("task", self.identifier, self.permit, facts)

    def bounded_attempt(self):
        other = AttemptSettlementTests('runTest');other.setUp();self.addCleanup(other.doCleanups)
        for index in range(3):
            other.settle(other.facts(dispatch='DISPATCHED', stop='STOPPED', effect='NONE', outcome='FAIL', verdict='FAIL',
                result='fixture:retained-failed-result-' + str(index), evidence=['fixture:genuine-evaluation-' + str(index)]))
            if index < 2:other.permit = self.new_semantic_attempt(other, index)
        request = other.guard.request_forensic('task', other.identifier)
        plan = ForensicPlan('one bounded logical proof', 'accepted assertion verified', 'actual failure persists',
            'uncertainty retained', ('safety', 'deadline'), seconds=5, samples=4, payload_bytes=100)
        report = ForensicReport(request['id'], Classification.UNCLASSIFIED, ('fixture:independent-finite-review',), 'Fixture bounded review', plan)
        proof = other.authority.attest(other.guard.forensic_subject('task', other.identifier, report), 'forensic')
        other.guard.accept_forensic('task', other.identifier, report, proof)
        other.action = Action('fixture:coordinator', ActionKind.DIAGNOSTIC, plan.action, plan.pass_means, seconds=5, samples=4, payload_bytes=100)
        logical = digest({'bounded-logical-proof': request['id']})
        proof = other.authority.attest(other.guard.logical_stage_subject('task', other.identifier, logical, other.action), 'logical-stage')
        other.permit = other.guard.begin('task', other.identifier, other.action, logical_step=logical, stage_evidence=proof)
        other.bind(other.permit)
        return other

    @staticmethod
    def new_semantic_attempt(other, index):
        logical = digest({'next-authenticated-evaluation': index})
        proof = other.authority.attest(other.guard.logical_stage_subject('task', other.identifier, logical, other.action), 'logical-stage')
        permit = other.guard.begin('task', other.identifier, other.action, logical_step=logical, stage_evidence=proof)
        other.bind(permit)
        return permit

    def test_bounded_operational_failure_closes_and_keeps_same_plan_for_one_current_successor(self):
        other = self.bounded_attempt()
        before = other.item()
        original = other.permit
        other.settle(other.facts(dispatch='DISPATCHED', stop='STOPPED', effect='NONE', outcome='ERROR', elapsed_ms=1000))
        settled = other.item()
        self.assertEqual(settled['mode'], 'ready')
        self.assertIsNone(settled['active'])
        self.assertEqual(settled['plan'], before['plan'])
        self.assertEqual(settled['counters'], before['counters'])
        successor = other.successor()
        self.assertNotEqual(successor.token, original.token)
        self.assertTrue(other.item()['active']['bounded'])
        self.assertEqual(other.item()['active']['lineage']['predecessor'], original.token)
        with self.assertRaises(GuardRefusal):other.successor(original.token)

    def test_bounded_genuine_fail_is_retained_and_not_infrastructure_retryable(self):
        other = self.bounded_attempt()
        other.settle(other.facts(dispatch='DISPATCHED', stop='STOPPED', effect='NONE', outcome='FAIL', verdict='FAIL',
            result='fixture:retained-bounded-failed-result'))
        self.assertIsNone(other.item()['active'])
        self.assertEqual(other.item()['mode'], 'forensic')
        self.assertEqual(other.item()['counters']['failures'], 4)
        self.assertFalse(other.guard.retryable(other.item()['last']['settlement']['facts']))

    def test_bounded_pass_is_factual_until_fresh_independent_current_progress(self):
        other = self.bounded_attempt()
        facts = other.facts(dispatch='DISPATCHED', stop='STOPPED', effect='NONE', outcome='PASS', verdict='PASS',
            result='fixture:authentic-bounded-judgment')
        other.settle(facts)
        self.assertEqual(other.item()['mode'], 'forensic')
        self.assertIsNone(other.item()['approval'])
        measured = Observation(Outcome.PASS, tuple(facts['evidence']), ('done',),
            progress=Progress(ProgressKind.CORRECTION_APPROVED, 'bounded-exact-source-reviewed', tuple(facts['evidence'])))
        proof = other.authority.attest(other.guard.progress_subject('task', other.identifier, other.permit, measured), 'progress')
        other.guard.accept_settled('task', other.identifier, other.permit, measured, evidence=proof)
        self.assertTrue(other.item()['last']['settlement']['accepted'])
        self.assertEqual(other.item()['mode'], 'normal')
        self.assertIsNotNone(other.item()['approval'])

    def test_bounded_operational_successors_exhaust_same_step_without_consuming_another_plan(self):
        other = self.bounded_attempt()
        plan = deepcopy(other.item()['plan'])
        for ordinal in range(1, 4):
            other.settle(other.facts(dispatch='DISPATCHED', stop='STOPPED', effect='NONE', outcome='TIMEOUT', elapsed_ms=5000))
            self.assertEqual(other.ordinal(), ordinal)
            if ordinal < 3:other.permit = other.successor()
        before = other.memory.observation()
        with self.assertRaises(GuardRefusal) as exhausted:other.successor()
        self.assertEqual(exhausted.exception.decision.kind, DecisionKind.OPERATOR_DECISION_REQUIRED)
        self.assertEqual(other.memory.observation(), before)
        self.assertEqual(other.item()['plan'], plan)
        self.assertEqual(other.item()['forensic_round'], 1)

    def test_executed_bounded_plan_cannot_restart_under_an_alternate_logical_label(self):
        other = self.bounded_attempt()
        from adp.schema import bundle
        active = other.memory.observation()
        changed = deepcopy(active['state'])
        changed['progress_guard']['requirements'][other.identifier]['plan']['execution_step'] = digest('wrong-active-plan-step')
        with self.assertRaisesRegex(ADPError, 'changed its original execution step'):
            bundle(changed, active['tasks'], other.memory.repository_id)
        other.settle(other.facts(dispatch='DISPATCHED', stop='STOPPED', effect='NONE', outcome='PASS'))
        before = other.memory.observation()
        self.assertFalse(other.guard.retryable(other.item()['last']['settlement']['facts']))
        logical = digest('invented-alternate-label')
        proof = other.authority.attest(other.guard.logical_stage_subject('task', other.identifier, logical, other.action), 'logical-stage')
        with self.assertRaisesRegex(ADPError, 'original logical step and authenticated successor'):
            other.guard.begin('task', other.identifier, other.action, logical_step=logical, stage_evidence=proof)
        with self.assertRaisesRegex(ADPError, 'not positively settled and eligible'):other.successor()
        self.assertEqual(other.memory.observation(), before)

    def second_bounded_judgment(self, outcome):
        other = self.bounded_attempt()
        other.settle(other.facts(dispatch='DISPATCHED', stop='STOPPED', effect='NONE', outcome='FAIL', verdict='FAIL',
            result='fixture:first-bounded-failed-judgment'))
        request = other.guard.request_forensic('task', other.identifier)
        plan = ForensicPlan(other.action.hypothesis, other.action.exit_criteria, 'actual failure persists',
            'uncertainty retained', ('safety', 'deadline'), seconds=5, samples=4, payload_bytes=100)
        report = ForensicReport(request['id'], Classification.UNCLASSIFIED, ('fixture:second-independent-plan',), 'Second bounded review', plan)
        proof = other.authority.attest(other.guard.forensic_subject('task', other.identifier, report), 'forensic')
        other.guard.accept_forensic('task', other.identifier, report, proof)
        logical = digest('new-independently-reviewed-plan-root')
        proof = other.authority.attest(other.guard.logical_stage_subject('task', other.identifier, logical, other.action), 'logical-stage')
        other.permit = other.guard.begin('task', other.identifier, other.action, logical_step=logical, stage_evidence=proof)
        other.bind(other.permit)
        facts = other.facts(dispatch='DISPATCHED', stop='STOPPED', effect='NONE', outcome=outcome, verdict=outcome,
            result='fixture:second-authentic-bounded-judgment')
        other.settle(facts)
        return other, facts

    def test_second_failed_bounded_judgment_reports_operator_instead_of_unavailable_reassessment(self):
        other, facts = self.second_bounded_judgment('FAIL')
        self.assertEqual(other.item()['forensic_round'], 2)
        self.assertEqual(other.guard.inspect('task', other.identifier).kind, DecisionKind.OPERATOR_DECISION_REQUIRED)
        before = other.memory.observation()
        with self.assertRaises(GuardRefusal) as exhausted:other.guard.request_forensic('task', other.identifier)
        self.assertEqual(exhausted.exception.decision.kind, DecisionKind.OPERATOR_DECISION_REQUIRED)
        self.assertEqual(other.memory.observation(), before)
        self.assertFalse(other.guard.retryable(facts))

    def test_second_bounded_pass_still_needs_and_allows_authentic_current_progress(self):
        other, facts = self.second_bounded_judgment('PASS')
        self.assertEqual(other.guard.inspect('task', other.identifier).kind, DecisionKind.OPERATOR_DECISION_REQUIRED)
        self.assertFalse(other.item()['last']['settlement']['accepted'])
        measured = Observation(Outcome.PASS, tuple(facts['evidence']), ('done',),
            progress=Progress(ProgressKind.CORRECTION_APPROVED, 'second-current-exact-review', tuple(facts['evidence'])))
        proof = other.authority.attest(other.guard.progress_subject('task', other.identifier, other.permit, measured), 'progress')
        other.guard.accept_settled('task', other.identifier, other.permit, measured, evidence=proof)
        self.assertEqual(other.guard.inspect('task', other.identifier).kind, DecisionKind.ALLOW)
        self.assertTrue(other.item()['last']['settlement']['accepted'])
        self.assertEqual(len(other.item()['resources']['roots']), 5)
