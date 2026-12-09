"""Canonical clock boundaries in disposable Git; no Worker/provider execution."""
from copy import deepcopy
from pathlib import Path
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from adp.errors import ADPError
from adp.guard import ProgressGuard
from adp.memory import Memory
from adp.runtime_limits import (BudgetRefusal, Watchdog, clock_charge, clock_domain,
    clock_elapsed, clock_identity, clock_new, clock_resume, clock_start, clock_wait, clock_sample, clock_recover)
from adp.schema import key
from adp.storage import atomic
from test_guard import SyntheticAuthority


class ExecutionClockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(prefix="adp-active-clock-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.memory = Memory(self.root / "memory", "fixture:clock",
            ref="refs/heads/adp/current", author=("Fixture", "fixture@example.org"))
        self.memory.initialize(authorized=True)
        self.memory.claim("clock-owner")
        self.memory.add_task("task", "a" * 40)
        self.authority = SyntheticAuthority()
        self.now = 100
        self.guard = ProgressGuard(self.memory, authority=self.authority, clock=lambda: self.now)

    def step(self, operation, **operands):
        subject = self.guard.clock_subject("task", operation, operands)
        proof = self.authority.attest(subject, "task-clock/" + operation)
        return self.guard.task_clock("task", operation, operands, proof)

    def value(self):
        return self.memory.observation()["tasks"][key("task")]["execution_clock"]

    def start(self, at_ms=1000, limit_ms=10000):
        self.interval = clock_identity(self.value(), "d" * 64, at_ms)
        return self.step("start", identity=self.interval, domain="d" * 64, at_ms=at_ms, limit_ms=limit_ms)

    def test_wait_beyond_proposal_and_issue_window_preserves_consumption(self):
        self.step("admit", allowance_ms=10000)
        self.start()
        self.step("charge", identity=self.interval, elapsed_ms=1200)
        for _ in range(3):
            checkpoint = self.memory.observation()["checkpoint"]
            self.step("wait", decision="f" * 64, checkpoint=checkpoint)
            self.now += 90000  # No UTC execution countdown while quiescent.
            self.step("resume", decision="f" * 64, checkpoint=checkpoint)
            self.assertEqual(self.value()["charged_ms"], 1200)
        self.start(at_ms=2000, limit_ms=8800)
        self.step("charge", identity=self.interval, elapsed_ms=800)
        self.assertEqual(self.value()["charged_ms"], 2000)

    def test_current_proof_and_material_decision_must_match(self):
        self.step("admit", allowance_ms=10000)
        checkpoint = self.memory.observation()["checkpoint"]
        self.step("wait", decision="f" * 64, checkpoint=checkpoint)
        before = self.memory.observation()
        with self.assertRaisesRegex(ADPError, "Material decision changed"):
            self.step("resume", decision="e" * 64, checkpoint=checkpoint)
        self.assertEqual(self.memory.observation(), before)
        # Revoked/unverified evidence is refused even for unchanged material.
        operands = dict(decision="f" * 64, checkpoint=checkpoint)
        subject = self.guard.clock_subject("task", "resume", operands)
        proof = self.authority.attest(subject, "task-clock/resume")
        self.authority.accepted.clear()
        with self.assertRaisesRegex(ADPError, "External evidence authority refused"):
            self.guard.task_clock("task", "resume", operands, proof)

    def test_crash_before_and_after_wait_persistence_and_response(self):
        self.step("admit", allowance_ms=10000)
        self.start()
        # A crash while ACTIVE is not a free operator pause.
        self.guard = ProgressGuard(self.memory, authority=self.authority)
        with self.assertRaisesRegex(ADPError, "Active or different"):
            self.step("wait", decision="f" * 64, checkpoint=self.memory.observation()["checkpoint"])
        self.step("charge", identity=self.interval, elapsed_ms=1500)
        checkpoint = self.memory.observation()["checkpoint"]
        self.step("wait", decision="f" * 64, checkpoint=checkpoint)
        persisted = self.memory.observation()
        self.step("wait", decision="f" * 64, checkpoint=checkpoint)
        self.assertEqual(self.memory.observation(), persisted)
        with self.assertRaisesRegex(ADPError, "stale checkpoint"):
            self.step("wait", decision="e" * 64, checkpoint=checkpoint)
        self.memory = Memory(self.root / "memory", "fixture:clock",
            ref="refs/heads/adp/current", author=("Fixture", "fixture@example.org"))
        self.guard = ProgressGuard(self.memory, authority=self.authority)
        self.assertEqual(self.value()["charged_ms"], 1500)
        self.step("resume", decision="f" * 64, checkpoint=checkpoint)
        self.assertEqual((self.value()["waiting"], self.value()["charged_ms"]), (None, 1500))
        with self.assertRaisesRegex(ADPError, "Material decision changed"):
            self.step("resume", decision="f" * 64, checkpoint=checkpoint)

    def test_active_assignment_or_network_hazard_cannot_pause(self):
        self.step("admit", allowance_ms=10000)
        self.start()
        atomic(self.memory.control / "network-stop-test.json", b'{}')
        with self.assertRaisesRegex(ADPError, "Unconfirmed network"):
            self.step("charge", identity=self.interval, elapsed_ms=1000)
        self.assertIsNotNone(self.value()["open"])
        with self.assertRaisesRegex(ADPError, "Unconfirmed network"):
            self.step("wait", decision="f" * 64, checkpoint=self.memory.observation()["checkpoint"])
        # Separate namespace: do not clear a hazard to manufacture quiescence.
        self.memory = Memory(self.root / "other", "fixture:clock",
            ref="refs/heads/adp/current", author=("Fixture", "fixture@example.org"))
        self.memory.initialize(authorized=True); self.memory.claim("other-owner")
        self.memory.add_task("task", "a" * 40)
        self.guard = ProgressGuard(self.memory, authority=self.authority)
        self.step("admit", allowance_ms=10000)
        self.memory.assign("task", "worker:pending")
        with self.assertRaisesRegex(ADPError, "Active or uncertain assignments"):
            self.step("wait", decision="f" * 64, checkpoint=self.memory.observation()["checkpoint"])

    def test_charge_replay_and_refill_are_fenced(self):
        self.step("admit", allowance_ms=10000)
        self.start()
        self.step("charge", identity=self.interval, elapsed_ms=10000)
        checkpoint = self.memory.observation()["checkpoint"]
        self.step("charge", identity=self.interval, elapsed_ms=10000)
        self.assertEqual(self.memory.observation()["checkpoint"], checkpoint)
        with self.assertRaisesRegex(ADPError, "cannot be refilled"):
            self.step("admit", allowance_ms=10000)
        with self.assertRaisesRegex(ADPError, "exceeds cumulative"):
            self.start(limit_ms=1)
        with self.assertRaisesRegex(ADPError, "conflicts"):
            self.step("charge", identity=self.value()["last"]["id"], elapsed_ms=9999)

    def test_nested_start_cannot_renew_or_charge_twice(self):
        clock = clock_new(10000)
        identity = clock_identity(clock, "d" * 64, 1000)
        clock = clock_start(clock, identity, "d" * 64, 1000, 10000)
        self.assertEqual(clock_start(clock, identity, "d" * 64, 1000, 10000), clock)
        with self.assertRaisesRegex(ADPError, "no replacement or renewal"):
            clock_start(clock, clock_identity(clock, "d" * 64, 2000), "d" * 64, 2000, 9000)
        closed = clock_charge(clock, identity, 2000)
        self.assertEqual(clock_charge(closed, identity, 2000), closed)
        with self.assertRaisesRegex(ADPError, "stale sequence"):
            clock_start(closed, identity, "d" * 64, 1000, 10000)

    def test_clock_domain_change_and_rollback_do_not_create_free_pause(self):
        clock = clock_new(10000)
        clock = clock_start(clock, clock_identity(clock, "d" * 64, 1000), "d" * 64, 1000, 10000)
        self.assertEqual(clock_elapsed(clock["open"], "d" * 64, 1500), 500)
        with self.assertRaisesRegex(ADPError, "Original clock domain is unavailable"):
            clock_elapsed(clock["open"], "e" * 64, 1)
        with self.assertRaisesRegex(ADPError, "no recorded interrupted watchdog"):
            clock_recover(clock, clock["open"]["id"], "e" * 64)
        with self.assertRaisesRegex(ADPError, "moved backwards"):
            clock_elapsed(clock["open"], "d" * 64, 999)
        original = clock_domain()
        self.assertEqual(original, clock_domain())
        with patch("adp.codex_runtime.os.readlink", return_value="pid:[another]"):
            self.assertNotEqual(clock_domain(), original)
        real_readlink = os.readlink
        with patch("adp.runtime_limits.os.readlink", side_effect=lambda path:
                "time:[another]" if path == "/proc/self/ns/time" else real_readlink(path)):
            self.assertNotEqual(clock_domain(), original)

    def test_domain_recovery_preserves_known_usage_and_charges_only_interrupted_bound(self):
        clock = clock_new(100000)
        identity = clock_identity(clock, "d" * 64, 1000)
        clock = clock_start(clock, identity, "d" * 64, 1000, 100000, recovery_ms=5000)
        clock = clock_sample(clock, "d" * 64, 2500, 3000)
        with self.assertRaisesRegex(ADPError, "cannot decrease"):
            clock_sample(clock, "d" * 64, 2000, 3000)
        with self.assertRaisesRegex(ADPError, "cannot be refunded"):
            clock_charge(clock, identity, 1000)
        closed = clock_recover(clock, identity, "e" * 64)
        self.assertEqual(closed["charged_ms"], 4500)
        self.assertEqual(closed["last"]["basis"], "INTERRUPTED_BOUND")
        self.assertEqual(clock_recover(closed, identity, "e" * 64), closed)
        self.assertEqual(closed["allowance_ms"], 100000)

    def test_atomic_wait_charges_once_and_refuses_active_or_unknown_work(self):
        self.step("admit", allowance_ms=10000)
        self.start()
        with patch("adp.runtime_limits.clock_domain", return_value="d" * 64), patch("time.monotonic", return_value=2.5):
            checkpoint = self.memory.observation()["checkpoint"]
            result = self.step("wait", decision="f" * 64, checkpoint=checkpoint, settle=True)
        self.assertEqual((result["charged_ms"], result["open"]), (1500, None))
        self.assertEqual(result["waiting"], dict(decision="f" * 64, checkpoint=checkpoint))
        before = self.memory.observation()
        self.step("wait", decision="f" * 64, checkpoint=checkpoint, settle=True)
        self.assertEqual(self.memory.observation(), before)

    def test_pending_decision_fences_legacy_guard_admission_without_resource_lineage(self):
        from adp.guard_types import Action, ActionKind, Requirement
        self.step('admit', allowance_ms=10000)
        self.step('wait', decision='f' * 64, checkpoint=self.memory.observation()['checkpoint'])
        spec = Requirement('clock:pending-operation', 'clock:gate', ('done',))
        proof = self.authority.attest(self.guard.admission_subject('task', spec), 'admission')
        identifier = self.guard.register('task', spec, proof)
        before = self.memory.observation()
        with self.assertRaisesRegex(ADPError, 'pending task decision'):
            self.guard.begin('task', identifier, Action('fixture:legacy-owner', ActionKind.CHECK, 'one action'))
        self.assertEqual(self.memory.observation(), before)

    def test_authentic_old_domain_stop_overrun_remains_known_task_usage(self):
        from adp.guard_types import Action, ActionKind, Requirement
        self.step('admit', allowance_ms=1000000)
        domain = 'd' * 64
        self.step('start', identity=clock_identity(self.value(), domain, 0), domain=domain,
            at_ms=0, limit_ms=1000000, recovery_ms=3000)
        spec = Requirement('clock:known-native-stop', 'clock:gate', ('done',))
        proof = self.authority.attest(self.guard.admission_subject('task', spec), 'admission')
        identifier = self.guard.register('task', spec, proof)
        limits = dict(attempts=2, samples=10, payload_bytes=100)
        proof = self.authority.attest(self.guard.resource_subject('task', identifier, limits), 'resources')
        self.guard.configure_resources('task', identifier, limits, proof)
        with patch('adp.runtime_limits.clock_domain', return_value=domain), patch('time.monotonic', return_value=1):
            permit = self.guard.begin('task', identifier, Action('fixture:owner', ActionKind.CHECK,
                'bounded native step', seconds=5), logical_step='f' * 64, preparation_seconds=2)
            proof = self.authority.attest(self.guard.dispatch_clock_subject('task', identifier, permit, 'WORKER', 5), 'dispatch-clock')
            self.guard.bind_dispatch_clock('task', identifier, permit, 'WORKER', 5, proof)
        facts = dict(attempt=permit.token, logical_step='f' * 64, predecessor=None, dispatch='DISPATCHED',
            stop='STOPPED', effect='NONE', result=None, verdict=None, outcome='TIMEOUT', risk=None,
            evidence=['fixture:authentic-old-domain-stop'], observed_at=100, stopped_at=None,
            stop_clock={'domain':domain, 'observed_ms':80000}, elapsed_ms=79000)
        proof = self.authority.attest(self.guard.settlement_subject('task', identifier, permit, facts), 'settlement')
        with patch('adp.runtime_limits.clock_domain', return_value='e' * 64), patch('time.monotonic', return_value=1):
            self.guard.settle('task', identifier, permit, facts, proof)
            self.assertEqual(self.value()['open']['observed_ms'], 80000)
            self.step('recover', identity=self.value()['open']['id'], domain='e' * 64)
        self.assertGreaterEqual(self.value()['charged_ms'], 80000)
        self.assertLess(self.value()['charged_ms'], 1000000)
        self.assertEqual(self.value()['last']['basis'], 'INTERRUPTED_BOUND')

    def test_unknown_validation_stop_cannot_be_waiting(self):
        task = self.memory.observation()["tasks"][key("task")]
        state = {"progress_guard": {"requirements": {}}, "execution": {
            "actions": {}, "tasks": {task["key"]: {"jobs": {
                "1-1": {"status": "COMPLETE", "validation_stop": "UNKNOWN"}}}}}}
        with self.assertRaisesRegex(ADPError, "Unsettled execution/validation"):
            self.guard._clock_quiescent(state, task)

    def test_slow_network_uses_request_clock_and_aggregate_once(self):
        now = [0.0]
        with patch("time.monotonic", side_effect=lambda: now[0]):
            local = Watchdog("LOCAL", 10)
            now[0] += 2
            request = Watchdog("REQUEST", 60)
            with local.network(request):
                now[0] += 40
                self.assertEqual(request.remaining(), 20)
                self.assertEqual(local.remaining(), 8)
            self.assertEqual(local.remaining(), 8)
            # Aggregate counts the complete union, including network, once.
            clock = clock_new(100000)
            identity = clock_identity(clock, "d" * 64, 0)
            clock = clock_start(clock, identity, "d" * 64, 0, 100000)
            closed = clock_charge(clock, identity, int(now[0] * 1000))
            self.assertEqual(closed["charged_ms"], 42000)

    def test_worker_starts_at_dispatch_and_cleanup_has_separate_bound(self):
        now = [0.0]
        with patch("time.monotonic", side_effect=lambda: now[0]):
            preparation = Watchdog("LOCAL", 300)
            now[0] = 79.326
            worker = Watchdog("WORKER", 300)
            self.assertAlmostEqual(preparation.remaining(), 220.674)
            self.assertEqual(worker.remaining(), 300)
            from adp.runtime_limits import RuntimeLimits, RuntimeSettings, operation_scope, authorization_require, causal_details
            profile = RuntimeSettings(RuntimeLimits(60, 300, 128))
            # Reproduce the reported narrowed entry shape without attributing
            # its historically unknown refusal to any particular expired clock.
            with operation_scope(profile, seconds=220.6742780432105) as operation:
                self.assertAlmostEqual(operation.end - now[0], 220.6742780432105)
                self.assertEqual(operation.request_deadline() - now[0], 60)
                with self.assertRaises(ADPError) as denied:
                    authorization_require(False, 'Controlled consent refusal', 'CONSENT_VALIDITY', clock='CONSENT_UTC')
                self.assertEqual(causal_details(denied.exception)['reason'], 'AUTHORIZATION_UNVERIFIED')
                self.assertEqual(causal_details(denied.exception)['causal_clock'], 'CONSENT_UTC')
                operation.check()  # Positive operation/request allowance is not authorization.
            now[0] += 300
            with self.assertRaises(BudgetRefusal) as refused:worker.remaining()
            self.assertEqual(refused.exception.reason, "WORKER_TIME_EXHAUSTED")
            cleanup = Watchdog("CLEANUP", 5)
            self.assertEqual(cleanup.remaining(), 5)
            now[0] += 5
            with self.assertRaises(BudgetRefusal) as refused:cleanup.remaining()
            self.assertEqual(refused.exception.reason, "CLEANUP_TIME_EXHAUSTED")

    def test_excluded_network_never_extends_absolute_task_fuse(self):
        now = [0.0]
        with patch("time.monotonic", side_effect=lambda: now[0]):
            local = Watchdog("LOCAL", 10, deadline=30)
            request = Watchdog("REQUEST", 60)
            with self.assertRaises(BudgetRefusal) as refused:
                with local.network(request):
                    now[0] = 29
                    self.assertEqual(local.remaining(), 1)
                    now[0] = 30
            self.assertEqual(refused.exception.reason, "TASK_TIME_EXHAUSTED")
            with self.assertRaises(BudgetRefusal):local.remaining()

    def test_request_overrun_is_not_success_and_unknown_stop_keeps_precedence(self):
        from adp.execution_ports import UnconfirmedValidation
        now = [0.0]
        with patch("time.monotonic", side_effect=lambda: now[0]):
            local = Watchdog("LOCAL", 10)
            request = Watchdog("REQUEST", 1)
            with self.assertRaises(BudgetRefusal) as refused:
                with local.network(request):now[0] = 1000
            self.assertEqual(refused.exception.reason, "REQUEST_TIME_EXHAUSTED")
            request = Watchdog("REQUEST", 1)
            unknown = UnconfirmedValidation("fixture:unknown-stop", self.root / "unconfirmed")
            with self.assertRaises(UnconfirmedValidation) as refused:
                with local.network(request):
                    now[0] += 1000
                    raise unknown
            self.assertIs(refused.exception, unknown)

    def test_stale_admission_proof_and_owner_change_cannot_refill(self):
        operands = {"allowance_ms": 10000}
        subject = self.guard.clock_subject("task", "admit", operands)
        proof = self.authority.attest(subject, "task-clock/admit")
        self.memory.add_task("other-task", "a" * 40)
        with self.assertRaisesRegex(ADPError, "exact accepted baseline"):
            self.guard.task_clock("task", "admit", operands, proof)
        self.assertNotIn("execution_clock", self.memory.observation()["tasks"][key("task")])
