"""Real CLI status dispatch, no-intent owned fixture, no Worker or GitHub write."""
import contextlib
import hashlib
import io
import json
import time
from unittest.mock import patch

from adp.cli import main, parser
from adp.codex_runtime import CodexExecRuntime
from adp.guard import ProgressGuard
from adp.memory import Memory
from adp.personal_authority import PersonalAuthority
from adp.personal_enrollment import apply_personal
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import approval
from adp.personal_track import PersonalTrack
from personal_fixtures import PersonalFixture
from test_config import run, snapshot

# Test inventory is the released contract, independently compared with parsers.
STATUS_COMMANDS = ("status", "track-status", "publication-status", "product-status", "report-status")


class StatusDispatchTests(PersonalFixture):
    def setUp(self):
        super().setUp()
        self.now = int(time.time())
        self.transport.api.responses[self.prefix + "/branches/trunk"].body["commit"] = {"sha": run(self.a, "rev-parse", "HEAD")}
        plan, original, docs = self.plan()
        self.personal = apply_personal(plan, original, docs, approved=approval(plan), authorized=True,
            transport=self.transport, clock=lambda: self.now)
        c = PersonalCoordinator(self.personal, self.transport, None, clock=lambda: self.now)
        _, token = PersonalTrack.registration(c, (1,))
        PersonalTrack.register(c, (1,), reviewed=token, authorized=True)
        # A disposable already present feature is a fixture prerequisite, not
        # proof of scope review or a delegated ADP execution.
        run(self.a, "worktree", "add", "-b", plan["feature"]["branch"], str(self.personal.feature))
        self.diagnostic = self.personal.state / "runtime-diagnostics.json"
        self.diagnostic.write_bytes(b"protected previous external-operation evidence\n")
        self.diagnostic.chmod(0o600)

    def invoke(self, family, action):
        output = io.StringIO()
        argv = [family, action, "--repo", str(self.a), "--remote", "forge", "--directory", str(self.directory)]
        if family == "codex":argv.append("--personal")
        with (patch("adp.personal_cli.discovery_token", return_value="synthetic-token"),
              patch("adp.personal_cli.PersonalGitHubRead", return_value=self.transport),
              patch("time.time", return_value=self.now), contextlib.redirect_stdout(output)):
            code = main(argv)
        return json.loads(output.getvalue()), code

    def test_every_supported_status_dispatch_preserves_diagnostics_and_state(self):
        from adp.personal_cli import ACTIONS, PUBLICATION, PRODUCT, TRACK, STATUSES
        actual = {c for c in ACTIONS + PUBLICATION + PRODUCT + TRACK if c == "status" or c.endswith("-status")}
        self.assertEqual(actual, set(STATUSES))
        self.assertEqual(actual, set(STATUS_COMMANDS))
        for family in ("personal", "codex"):
            for action in STATUS_COMMANDS:
                with self.subTest(family=family, action=action):
                    before = snapshot(self.base)
                    raw = self.diagnostic.read_bytes()
                    with (patch.object(Memory, "_checkpoint", side_effect=AssertionError("No canonical writes")),
                          patch.object(ProgressGuard, "register", side_effect=AssertionError("No admission")),
                          patch.object(ProgressGuard, "begin", side_effect=AssertionError("No reservation")),
                          patch.object(PersonalAuthority, "operator_evidence", side_effect=AssertionError("No evidence issuance")),
                          patch.object(CodexExecRuntime, "dispatch", side_effect=AssertionError("No Worker")),
                          patch.object(CodexExecRuntime, "cancel", side_effect=AssertionError("No cancellation"))):
                        report, code = self.invoke(family, action)
                    self.assertEqual(code, 4 if action == "product-status" else 0, report)
                    self.assertEqual(report["command"], action)
                    self.assertEqual(report["mode"], "READ_ONLY")
                    self.assertEqual(self.diagnostic.read_bytes(), raw)
                    self.assertEqual(report["runtime_diagnostics"]["status"], "OBSERVED_NOT_PERSISTED")
                    self.assertEqual(hashlib.sha256(self.diagnostic.read_bytes()).hexdigest(), hashlib.sha256(raw).hexdigest())
                    self.assertEqual(snapshot(self.base), before)
                    self.assertNotIn(report["status"], ("RUNNING", "READY", "ACCEPTED"))

    def test_unavailable_statuses_never_cancel_or_replace_and_remain_read_only(self):
        # Break the actual protected input parser, not the dispatch/status body.
        intent = self.directory / "personal.json"
        intent.write_bytes(b"not valid retained enrollment JSON")
        for family in ("personal", "codex"):
            for action in STATUS_COMMANDS:
                with self.subTest(family=family, action=action):
                    before = snapshot(self.base)
                    with (patch.object(CodexExecRuntime, "dispatch", side_effect=AssertionError("No replacement")),
                          patch.object(CodexExecRuntime, "cancel", side_effect=AssertionError("No cancellation"))):
                        report, code = self.invoke(family, action)
                    self.assertEqual(code, 4)
                    blocker = report["blockers"][0]
                    self.assertEqual(blocker["subreason"], "UNKNOWN")
                    self.assertIn("Do not cancel foreground", blocker["action"])
                    self.assertEqual(snapshot(self.base), before)

    def test_nonexistent_pr_status_is_not_an_accepted_alias(self):
        for family in ("personal", "codex"):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                parser().parse_args([family, "pr-status"])

    def test_refused_status_after_validated_enrollment_preserves_original_evidence(self):
        faults = {"status": self.personal.state / "run.json", "publication-status": self.personal.state / "publication.json",
            "product-status": self.personal.state / "product.json", "report-status": self.personal.state / "report.json",
            "track-status": self.personal.state / "track/index.json"}
        for family in ("personal", "codex"):
            for action, path in faults.items():
                with self.subTest(family=family, action=action):
                    original = path.read_bytes() if path.exists() else None
                    path.write_bytes(b"unavailable current observation"); path.chmod(0o600)
                    before = snapshot(self.base)
                    with (patch.object(Memory, "_checkpoint", side_effect=AssertionError("No reconciliation")),
                          patch.object(ProgressGuard, "register", side_effect=AssertionError("No admission")),
                          patch.object(ProgressGuard, "begin", side_effect=AssertionError("No reservation")),
                          patch.object(CodexExecRuntime, "dispatch", side_effect=AssertionError("No replacement")),
                          patch.object(CodexExecRuntime, "cancel", side_effect=AssertionError("No cancellation"))):
                        report, code = self.invoke(family, action)
                    self.assertEqual(code, 4)
                    self.assertEqual(report["runtime_diagnostics"]["status"], "OBSERVED_NOT_PERSISTED")
                    self.assertEqual(snapshot(self.base), before)
                    if original is None:path.unlink()
                    else:path.write_bytes(original)

    def test_ordinary_refused_execution_still_retains_its_own_diagnostics(self):
        from adp.personal_cli import run as personal_run
        args = parser().parse_args(["personal", "publish", "--repo", str(self.a), "--remote", "forge", "--directory", str(self.directory),
            "--reviewed", "not-an-approved-publication"])
        original = self.diagnostic.read_bytes()
        c = PersonalCoordinator(self.personal, None, None, clock=lambda: self.now)
        before = c.memory.inspect()
        with (patch.object(ProgressGuard, "register", side_effect=AssertionError("No admission")),
              patch.object(ProgressGuard, "begin", side_effect=AssertionError("No reservation"))):
            report, code = personal_run(args, clock=lambda: self.now)
        self.assertEqual(code, 4)
        self.assertEqual(report["runtime_diagnostics"]["status"], "RETAINED")
        self.assertNotEqual(self.diagnostic.read_bytes(), original)
        self.assertEqual(json.loads(self.diagnostic.read_bytes())["operations"][-1]["name"], "publication.publish")
        self.assertEqual(c.memory.inspect(), before)
