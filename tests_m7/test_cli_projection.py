"""JSON compaction preserves complete proposal operands and signed readers."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from adp.cli import emit, main
from adp.errors import ADPError
from adp.personal_cli import _run
from adp.runtime_limits import BudgetRefusal
from types import SimpleNamespace


class CLIProjectionTests(unittest.TestCase):
    def test_compact_and_pretty_keep_all_proposal_evidence_and_exact_approval(self):
        proposal = {"schema_version": 1, "approval": "exact-original-approval", "plan": {
            "repository": "owned/repo", "issue": 1, "branch": "work/one", "sha": "a" * 40,
            "checks": ["unit"], "permissions": {"merge": False}, "window": {"expires_at": 1300},
            "paths": ["product"], "memory_ref": "refs/adp/coordination"}, "questions": [], "result": None}
        records = []
        for pretty in (False, True):
            output = io.StringIO()
            with contextlib.redirect_stdout(output): emit(proposal, pretty=pretty)
            raw = output.getvalue()
            self.assertEqual(json.loads(raw), proposal)
            records.append(raw)
        self.assertEqual(records[1], json.dumps(proposal, sort_keys=True, indent=2, ensure_ascii=True) + "\n")
        self.assertLess(len(records[0].encode()), len(records[1].encode()))
        self.assertEqual(len(records[0].splitlines()), 1)

    def test_cli_pretty_flag_does_not_change_signed_machine_report(self):
        report = {"schema_version": 1, "command": "capabilities", "mode": "READ_ONLY", "status": "AVAILABLE", "facts": []}
        for pretty in (False, True):
            output = io.StringIO()
            with patch("adp.codex_cli.run", return_value=(report, 0)), contextlib.redirect_stdout(output):
                self.assertEqual(main([*( ["--pretty"] if pretty else []), "codex", "capabilities"]), 0)
            self.assertEqual(json.loads(output.getvalue()), report)

    def test_known_nested_refusal_has_safe_original_correlation_but_no_raw_payload(self):
        error = BudgetRefusal("REQUEST_DEADLINE_EXHAUSTED", "PRIVATE_EXCEPTION ghp_SECRET")
        error.request_ordinal, error.last_reached_stage = 2, "http.supervisor_launched"
        with patch("adp.personal_cli.require", side_effect=error):
            report, code = _run(SimpleNamespace(enroll_command="publish"))
        self.assertEqual(code, 4)
        blocker = report["blockers"][0]
        self.assertEqual((blocker["code"], blocker["request_ordinal"], blocker["last_reached_stage"]),
            ("REQUEST_DEADLINE_EXHAUSTED", 2, "http.supervisor_launched"))
        self.assertNotIn("PRIVATE_EXCEPTION", json.dumps(report))
        self.assertNotIn("ghp_SECRET", json.dumps(report))

    def test_bad_causal_metadata_cannot_disclose_arbitrary_context(self):
        error = OSError("PRIVATE_EXCEPTION ghp_SECRET")
        error.reason, error.request_ordinal, error.last_reached_stage = "CREDENTIAL_UNAVAILABLE", "private-request", "private-stage"
        with patch("adp.personal_cli.require", side_effect=error):
            report, code = _run(SimpleNamespace(enroll_command="publish"))
        self.assertEqual(code, 4)
        self.assertEqual(report["blockers"][0]["code"], "CREDENTIAL_UNAVAILABLE")
        self.assertIsNone(report["blockers"][0]["request_ordinal"])
        self.assertIsNone(report["blockers"][0]["last_reached_stage"])
        self.assertNotIn("private-", json.dumps(report))
