"""Read-only status facts are not replacement authority or foreground liveness."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from adp.errors import ADPError
from adp.execution_types import RuntimeStatus
from adp.guard_types import Action, ActionKind, DecisionKind, Observation, Outcome
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import PersonalBlocked, guard_observation, private_directory
from adp.schema import key
from adp.discovery_schema import digest
from test_config import snapshot
import test_guard as fixtures


class StatusObservationTests(fixtures.GuardFixture):
    def coordinator(self):
        c = PersonalCoordinator.__new__(PersonalCoordinator)
        inspect = self.memory.inspect
        c.memory = SimpleNamespace(inspect=lambda: {**inspect(), "local_owner": True})
        c.personal = SimpleNamespace(repository_id="17", feature=Path(self.temp.name), plan={"issue": 1,
            "feature": {"branch": "work/one"}, "window": {"expires_at": self.now + 1000}, "checkout": {"head": "a" * 40}})
        c.episode = False
        c.task_id, c.guard, c.clock = "task-A", self.guard, lambda: self.now
        c.record = lambda: None
        c.runtime = SimpleNamespace(host="synthetic-host", observe=Mock(), cancel=Mock(side_effect=AssertionError("Status cannot cancel")))
        c.workers = SimpleNamespace(records=lambda: [])
        return c

    def test_active_reservation_is_not_a_terminal_failure_or_running_process(self):
        self.guard.begin("task-A", self.identifier, Action("developer", ActionKind.CHECK, "one"))
        c = self.coordinator()
        before = snapshot(Path(self.temp.name))
        result = c.status()
        self.assertEqual(result["status"], "ACTIVE_RESERVATION")
        self.assertEqual(result["progress_guard"], [DecisionKind.FORENSIC_REQUIRED])  # Replacement fence remains.
        self.assertEqual(result["guard_observations"][0]["exhausted_counters"], [])
        self.assertEqual(result["guard_observations"][0]["reservation_clock"], "UTC_UNIX_SECONDS")
        c.runtime.observe.assert_not_called(); c.runtime.cancel.assert_not_called()
        self.assertEqual(snapshot(Path(self.temp.name)), before)

    def test_running_requires_actual_bound_runtime_and_current_pending_assignment(self):
        self.guard.begin("task-A", self.identifier, Action("developer", ActionKind.CHECK, "one"))
        c = self.coordinator()
        observed = c.memory.inspect()
        request = {"id": "runtime-request", "revision": "a" * 40, "generation": 1}
        row = {"host": c.runtime.host, "purpose": "develop", "phase": "SUBMITTED", "request": request, "assignment": {"assignment_id": "assignment"}}
        c.workers.records = lambda: [row]
        task = observed["tasks"][key("task-A")]
        task["assignments"]["assignment"] = {"status": "pending", "generation": observed["state"]["generation"], "source_revision": "a" * 40, "worker": "worker:" + request["id"]}
        c.memory.inspect = lambda: observed
        actual = SimpleNamespace(request_id=request["id"], request_digest=digest(request), host=c.runtime.host,
            status=RuntimeStatus.RUNNING, stopped=False)
        c.runtime.observe.return_value = actual
        self.assertEqual(c.status()["status"], "RUNNING")
        for field, wrong in (("request_digest", "foreign"), ("host", "foreign"), ("status", RuntimeStatus.UNKNOWN), ("stopped", None)):
            original = getattr(actual, field); setattr(actual, field, wrong)
            self.assertEqual(c.status()["status"], "ACTIVE_RESERVATION")
            setattr(actual, field, original)
        assignment = task["assignments"]["assignment"]
        for subject, field, wrong in ((assignment, "worker", "worker:foreign"),
                (assignment, "generation", 2), (task, "source_revision", "b" * 40),
                (row, "host", "foreign-host"), (request, "generation", 2)):
            original = subject[field]; subject[field] = wrong
            actual.request_digest = digest(request)
            self.assertEqual(c.status()["status"], "ACTIVE_RESERVATION")
            subject[field] = original; actual.request_digest = digest(request)
        c.runtime.cancel.assert_not_called()

    def test_expired_reservation_and_unsafe_accounting_remain_distinct(self):
        permit = self.guard.begin("task-A", self.identifier, Action("developer", ActionKind.CHECK, "one"))
        c = self.coordinator()
        self.now += 301
        before = snapshot(Path(self.temp.name))
        result = c.status()
        self.assertEqual(result["guard_observations"][0]["disposition"], "EXPIRED_RESERVATION")
        self.assertEqual(result["status"], "BLOCKED_PROGRESS_GUARD")
        self.assertEqual(snapshot(Path(self.temp.name)), before)
        self.guard.observe("task-A", self.identifier, permit, Observation(Outcome.UNKNOWN, ("fixture:stop",), tuple(self.item()["unresolved"])))
        result = c.status()
        self.assertEqual(result["guard_observations"][0]["disposition"], "STOP_UNSAFE")
        self.assertEqual(result["guard_observations"][0]["exhausted_counters"], [])
        self.assertEqual(result["progress_guard"], [DecisionKind.STOP_UNSAFE])

    def test_actual_threshold_and_window_expiry_are_not_inferred_from_active_work(self):
        c = self.coordinator()
        self.now += 1000
        self.assertEqual(c.status()["status"], "WINDOW_EXPIRED")
        self.run_attempt(); self.run_attempt(); self.run_attempt()
        result = c.status()
        self.assertEqual(result["guard_observations"][0]["disposition"], "FORENSIC_REQUIRED")
        self.assertIn("failures", result["guard_observations"][0]["exhausted_counters"])
        self.assertEqual(result["status"], "BLOCKED_PROGRESS_GUARD")

    def test_unavailable_canonical_observation_neither_reads_workers_nor_cancels(self):
        c = self.coordinator()
        c.memory.inspect = lambda: {"health": "DIVERGED"}
        c.workers.records = Mock(side_effect=AssertionError("No coherent subject"))
        result = c.status()
        self.assertEqual((result["status"], result["foreground"]), ("OBSERVATION_UNAVAILABLE", "UNKNOWN"))
        c.workers.records.assert_not_called(); c.runtime.cancel.assert_not_called()
        c.memory.inspect = Mock(side_effect=ADPError("PRIVATE_CONCURRENT_CAUSE"))
        from test_personal_refusal_diagnostics import RefusalDiagnosticsTests
        blocker = RefusalDiagnosticsTests().command(ADPError("PRIVATE_HOST ghp_SECRET"))
        self.assertEqual(blocker["subreason"], "UNKNOWN")
        self.assertIn("Do not cancel", blocker["action"])

    def test_reviewed_status_uses_existing_requirement_without_issuing_evidence(self):
        c = self.coordinator()
        row = {"phase": "LOCAL_DRAFT_CODE_REVIEWED", "generation": 1, "code_review": "review", "revision": "a" * 40, "gates": []}
        c.record = lambda: row
        c.worker = lambda _: {"purpose": "code", "request": {"revision": "a" * 40}}
        c.workers.actual = Mock()
        c.check_administration = Mock()
        c.specification = lambda _: self.spec
        c.requirement = Mock(side_effect=AssertionError("Read-only status must not issue evidence or register"))
        guard = self.guard
        c.guard = SimpleNamespace(_decision=guard._decision, _snapshot=guard._snapshot, require_approval=Mock())
        before = snapshot(Path(self.temp.name))
        def value(root, *args): return "a" * 40 if args[0] == "rev-parse" else "refs/heads/work/one" if args[0] == "symbolic-ref" else ""
        with patch("adp.personal_runner.value", side_effect=value):
            self.assertEqual(c.status()["code_review"], "CURRENT_LOCAL_SOURCE")
        c.guard.require_approval.assert_called_once_with("task-A", self.identifier)
        c.workers.actual.assert_called_once_with(c.worker("review"), approval=True, accounted=True)
        c.requirement.assert_not_called()
        self.assertEqual(snapshot(Path(self.temp.name)), before)
        with patch("adp.personal_runner.value", return_value="changed"):
            self.assertEqual(c.status()["status"], "BLOCKED_CODE_REVIEW")

    def test_known_path_permissions_are_actionable_without_automatic_repair(self):
        path = Path(self.temp.name) / "protected"; path.mkdir(mode=0o700); path.chmod(0o775)
        before = snapshot(Path(self.temp.name))
        with self.assertRaises(PersonalBlocked) as caught:private_directory(path)
        self.assertEqual((caught.exception.reason, caught.exception.subreason), ("LOCAL_PATH_PROTECTION_UNVERIFIED", "UNSAFE_PERMISSIONS"))
        self.assertNotIn(str(path), str(caught.exception))
        self.assertEqual(snapshot(Path(self.temp.name)), before)

    def test_track_reports_active_guard_pending_without_relaxing_admission(self):
        from adp.personal_track import PersonalTrack
        issue_id = "native-original"
        task_id = "personal:" + digest({"repository": "17", "issue": issue_id})
        self.memory.mutate_task(task_id, add=True)
        identifier = self.register(self.spec, task=task_id)
        self.guard.begin(task_id, identifier, Action("developer", ActionKind.CHECK, "one"))
        actual = self.memory.inspect()
        actual["state"]["execution"] = {"actions": {}}
        personal = SimpleNamespace(directory=Path(self.temp.name), repository_id="17", intent={"kind": "PERSONAL"},
            plan={"issue_id": issue_id}, memory=lambda: SimpleNamespace(inspect=lambda: actual, control=self.memory.control))
        track = PersonalTrack.__new__(PersonalTrack)
        track.c = SimpleNamespace(clock=lambda: self.now, episode=False, transport=SimpleNamespace())
        track.current = lambda: SimpleNamespace(snapshot=SimpleNamespace(observed_at=self.now))
        track.links = lambda: [{"identity": {"repository_id": "17", "issue_id": issue_id, "forge": "github"}, "directory": str(personal.directory)}]
        track.accepted = Mock(return_value=None)
        before = snapshot(Path(self.temp.name))
        with patch("adp.personal_track.load_state", return_value=personal), self.assertRaises(PersonalBlocked) as caught:
            track.status()
        self.assertEqual((caught.exception.reason, caught.exception.status, caught.exception.subreason),
            ("TRACK_GUARD_UNSETTLED", "PENDING", "ACTIVE_RESERVATION"))
        self.assertEqual(snapshot(Path(self.temp.name)), before)
        # The exact same incomplete subject remains fenced; no readiness or
        # successor enrollment is inferred from this observational PENDING.
        actual["state"]["execution"]["actions"]["effect"] = {"status": "SUBMITTED"}
        with patch("adp.personal_track.load_state", return_value=personal), self.assertRaises(PersonalBlocked) as caught:
            track.status()
        self.assertEqual((caught.exception.reason, caught.exception.subreason), ("TRACK_EFFECT_UNSETTLED", "UNSETTLED_EFFECT"))
        self.assertEqual(snapshot(Path(self.temp.name)), before)

    def test_status_diagnostics_are_returned_without_changing_retained_evidence(self):
        from adp import runtime_limits as limits
        from adp.personal_cli import _retain_measurements
        path = Path(self.temp.name)
        state = path / "private"; state.mkdir(mode=0o700)
        retained = state / "runtime-diagnostics.json"; retained.write_bytes(b"original retained evidence")
        with limits.capture_measurements() as capture, limits.operation_scope(limits.RuntimeSettings(), name="product.report_status"):
            limits.reached("effect.observed")
        before = snapshot(path)
        result = _retain_measurements(SimpleNamespace(state=state), capture, 1, command="report-status")
        self.assertEqual(result["status"], "OBSERVED_NOT_PERSISTED")
        self.assertEqual(result["last_operation"]["name"], "product.report_status")
        self.assertEqual(snapshot(path), before)

    def test_reservation_deadline_equality_matches_original_guard_boundary(self):
        self.guard.begin("task-A", self.identifier, Action("developer", ActionKind.CHECK, "one"))
        item = self.item()
        self.assertEqual(guard_observation(item, item["active"]["deadline"])["disposition"], "ACTIVE_RESERVATION")
        self.assertEqual(guard_observation(item, item["active"]["deadline"] + 1)["disposition"], "EXPIRED_RESERVATION")

    def test_observation_only_review_still_refuses_changed_admitted_baseline(self):
        from dataclasses import replace
        c = self.coordinator()
        c.episode = False
        c.specification = lambda _: replace(self.spec, acceptance=("changed",))
        c.memory.observation = lambda: {**self.memory.inspect(), "local_owner": True}
        c.memory._task = self.memory._task
        c.personal.repository_id = self.memory.config.identity
        c.record = lambda: {"generation": self.memory.inspect()["state"]["generation"]}
        before = snapshot(Path(self.temp.name))
        with patch.object(c.guard, "register", wraps=c.guard.register) as registration, \
             self.assertRaisesRegex(ADPError, "accepted baseline"):
            c.review_requirement(_observation_only=True)
        registration.assert_not_called()
        self.assertEqual(snapshot(Path(self.temp.name)), before)
