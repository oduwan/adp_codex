"""Product-comment identity, least authority and actual-component recovery."""
import copy
from contextlib import nullcontext
from dataclasses import replace
from itertools import count
import json
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adp.discovery_github import API, _author, _id, _issue_revision, inferred
from adp.discovery_github import Response
from adp.discovery_schema import digest
from adp.discovery_types import Identity, Issue, Relation, Target, Text
from adp.errors import ADPError
from adp.execution_github import GitHubForgeBackend
from adp.execution_types import ExternalObservation
from adp.personal_report import PersonalReport, report_target_witness
from adp.personal_storage import PersonalBlocked
from adp.personal_report_child import validate_report
from personal_track_fixtures import TrackFixture


class PersonalReportReceiptTests(unittest.TestCase):
    def comment(self):
        return {"id": 500, "node_id": "IC_opaque", "user": {"id": 91, "node_id": "U_opaque"},
            "body": "Implemented the original behavior.", "created_at": "2026-11-09T08:00:01Z", "updated_at": "2026-11-09T08:00:01Z",
            "html_url": "https://github.com/personal/project/issues/2#issuecomment-500",
            "issue_url": API + "/repos/personal/project/issues/2"}

    def test_post_effect_target_witness_preserves_result_after_relevant_work_changes(self):
        from adp.discovery_schema import contract_digest, digest
        raw = {"id": 1002, "node_id": "I2", "number": 2, "url": API + "/repos/personal/project/issues/2",
            "title": "Original", "body": "Original acceptance", "state": "open", "updated_at": "2026-11-09T08:00:00Z"}
        before = Issue(Identity("17", "I2"), 2, "https://github.com/personal/project/issues/2", raw["title"], raw["body"],
            "open", None, raw["updated_at"], "a" * 64, (), (), ("github-user:U_original",), (), ())
        contract = contract_digest(before)
        witness = report_target_witness(before, raw, contract=contract)
        changed = dict(raw, body="Changed acceptance after actual comment delivery", state="closed", updated_at="later")
        after = report_target_witness(before, changed, contract=contract)
        self.assertNotEqual(witness["native_digest"], after["native_digest"])
        self.assertEqual(after["native_digest"], digest(changed))
        self.assertEqual(after["work_applicability"], "NOT_ASSESSED_BY_EFFECT_SETTLEMENT")
        self.assertEqual(after["permission_to_continue"], "NOT_GRANTED_BY_RESULT")
        self.assertEqual(before.body, "Original acceptance")
        for malformed in (dict(raw, node_id="I_foreign"), dict(raw, number=3), dict(raw, url=API + "/repos/foreign/project/issues/2")):
            with self.subTest(raw=malformed), self.assertRaises(ADPError):
                report_target_witness(before, malformed, contract=contract)
        with self.assertRaises(ADPError):
            report_target_witness(replace(before, body="Tampered old witness"), raw, contract=contract)

    def test_exact_report_identity_foreign_actor_alias_and_split_inventory_fail_closed(self):
        f = object.__new__(PersonalReport)
        owner = {"account_id": 91, "repository_id": "17", "read_access": True, "push_access": True, "admin_access": True}
        metadata = {"id": 17, "node_id": "R_opaque", "full_name": "personal/project", "owner": {"id": 91, "type": "User"},
            "permissions": {"pull": True, "push": True, "admin": True}}
        f.personal = SimpleNamespace(repository_id="17", plan={"issue": 2, "owner": owner})
        f.target = SimpleNamespace(api="/repos/personal/project", node_id="R_opaque")
        f.service = SimpleNamespace(bounded=lambda **kw: nullcontext(), unconfirmed_contexts=lambda: (), request=lambda *args: metadata)
        f.read = SimpleNamespace(get=lambda path: Response(200, {"id": 91} if path == "/user" else metadata))
        row = {"action": "a" * 64, "view": {"body": "Implemented the original behavior.", "revision": "b" * 40}, "comment": None}
        comment = self.comment()
        comment["body"] = row["view"]["body"] + "\n\n" + GitHubForgeBackend.marker(row["action"])
        present = ExternalObservation("PRESENT", comment["html_url"], row["view"]["revision"], digest(row["view"]["body"]))
        f.journal = SimpleNamespace(inspect=lambda: {"state": {"execution": {"actions": {row["action"]:
            {"payload": {"target": "https://github.com/personal/project/issues/2", "body": row["view"]["body"], "revision": row["view"]["revision"]}}}}}})
        inventory, observed = [comment], present
        def observe(*args, on_observation=None, **kwargs):
            if inventory is not None:
                for item in inventory:
                    on_observation(observed, item)
            return observed
        f.forge = SimpleNamespace(repository="personal/project", marker=GitHubForgeBackend.marker,
            observe=observe)
        self.assertEqual(f.observed_report(row)[1]["node_id"], "IC_opaque")
        controls = [dict(comment, id=True), dict(comment, user={"id": 91.0, "node_id": "U_opaque"}),
            dict(comment, user={"id": 92, "node_id": "U_foreign"}), dict(comment, node_id=False),
            dict(comment, html_url="https://github.com/personal/project/issues/3#issuecomment-500"),
            dict(comment, issue_url=API + "/repos/foreign/project/issues/2"), dict(comment, created_at=None),
            dict(comment, body="Different body"),
            dict(comment, body=row["view"]["body"] + "\n\n" + GitHubForgeBackend.marker("c" * 64)),
            dict(comment, body=comment["body"] + " arbitrary trailing data"),
            dict(comment, body=comment["body"].replace("\n\n", "\n"))]
        for changed in controls:
            inventory = [changed]
            with self.subTest(fields=sorted(changed)), self.assertRaises((ADPError, ValueError)):
                f.observed_report(row)
        for changed in (None, [comment, copy.deepcopy(comment)]):
            inventory = changed
            with self.assertRaises(ADPError):
                f.observed_report(row)
        inventory = [comment]
        for changed in (replace(present, reference=comment["html_url"] + "0"), replace(present, revision="c" * 40),
                replace(present, body_digest="d" * 64)):
            observed = changed
            with self.assertRaises(ADPError):
                f.observed_report(row)

    def test_report_only_comment_id_read_uses_the_bounded_child_grammar(self):
        from adp.personal_product_child import validate_product
        from adp.forge_http_child import validate_request
        validate_report('GET', '/repos/personal/project/issues/comments/500', None, 5)
        for path, body in (('/repos/personal/project/issues/comments/' + '1' * 1024, None),
                ('/repos/personal/../issues/comments/500', None),
                ('/repos/personal/project/issues/comments/0', None),
                ('/repos/personal/project/issues/comments/500?other=1', None),
                ('/repos/personal/project/issues/comments/500', {'body': 'x'})):
            with self.subTest(path=path), self.assertRaises((ValueError, ADPError)):
                validate_report('GET', path, body, 5)
        # Other selected transports retain their original grammar.
        for validator in (validate_product, validate_request):
            with self.assertRaises(ValueError):
                validator('GET', '/repos/personal/project/issues/comments/500', None, 5)

    def test_report_transport_cannot_create_pr_merge_upload_or_expand_request_bounds(self):
        from adp.runtime_limits import PARAMETERS
        request = PARAMETERS["request_timeout_seconds"]
        for seconds in (request.minimum, request.default, request.maximum):
            validate_report("POST", "/repos/personal/project/issues/2/comments", {"body": "Exact outcome"}, seconds)
        for method, path, body, seconds in (
            ("POST", "/repos/personal/project/pulls", {"body": "x"}, 5),
            ("PUT", "/repos/personal/project/pulls/10/merge", {"sha": "a" * 40, "merge_method": "merge"}, 5),
            ("POST", "/repos/personal/project/git/blobs", {"content": "x", "encoding": "utf-8"}, 5),
            ("PATCH", "/repos/personal/project/issues/2", {"state": "closed"}, 5),
            ("POST", "/graphql", {"query": "mutation { closeIssue }", "variables": {}}, 5),
            ("POST", "/repos/personal/project/issues/2/comments", {"body": "x"}, request.maximum + 1)):
            with self.subTest(method=method, path=path), self.assertRaises((ADPError, ValueError, TypeError)):
                validate_report(method, path, body, seconds)


class PersonalReportFlowTests(TrackFixture):
    def accepted_for_report(self):
        self.enroll_track()
        # Model elapsed time while establishing the synthetic accepted Issue.
        # Host Git latency otherwise exhausted CI and merge deadlines before
        # this REPORT control could run. Keep the actual limits and restore the
        # native clock before invoking REPORT.
        ticks = count()
        started = time.monotonic()
        with patch("time.monotonic", side_effect=lambda: started + next(ticks) / 1000):
            return self.merged()

    def test_acknowledged_legacy_report_status_preserves_original_dispatch_and_stop(self):
        """A settled legacy REPORT keeps original facts and refuses incomplete evidence locally."""
        from adp.cli import parser
        from adp.personal_cli import run

        self.accepted_for_report()
        initialize = PersonalReport.__init__

        def bind_writer(owner, *args, **kwargs):
            initialize(owner, *args, **kwargs)
            owner.transport.authorize_write = owner.write_authorized

        self.enterContext(patch.object(PersonalReport, '__init__', bind_writer))
        report = PersonalReport(self.c, transport=self.http)

        def cli(verb, *extra):
            args = parser().parse_args(["personal", verb, "--repo", str(self.a), "--remote", "forge",
                "--directory", str(self.personal.directory), *extra])
            return run(args, transport=self.transport, runtime=self.runtime, clock=lambda: self.now,
                publication_transport=self.http)

        effect = ("--authorize-memory-write", "--assume-administrative-quiescence", "--confirm-project-rules")
        next_scope = ("--next-issue", "2", "--path", "product", "--feature-branch", "work/issue-2", "--no-github-ci")
        proposed, _ = cli("report-preview")
        with patch.object(self.http, "request", wraps=self.http.request) as requests:
            wrote, code = cli("report", "--reviewed", proposed["approval"], "--authorize-report", *effect)
            self.assertEqual((wrote["status"], code), ("REPORTED", 0))
            self.assertEqual([call.args[0] for call in requests.call_args_list], ["GET", "POST", "GET", "GET"])
            row = report.report_record()
            state = self.c.memory.inspect()
            execution = state["state"]["execution"]
            action = execution["actions"][row["action"]]
            self.assertNotIn("effect", action)
            self.assertEqual((action["status"], action["observation"]["status"]), ("OBSERVED", "PRESENT"))
            self.assertEqual(execution["publications"][row["action"]], {"action": row["action"],
                "body_digest": digest(row["view"]["body"]), "reference": action["observation"]["reference"]})
            self.assertIsNotNone(row["after"])
            self.assertIsNone(self.c.track.next_record())
            self.assertEqual(len(self.all_comments), 1)
            effects = copy.deepcopy(self.http.effects)
            path = report.report_path
            retained = path.read_bytes()
            response = report.journal._response_path(row["action"])
            original = response.read_bytes()
            body = json.loads(original)
            self.assertTrue(body["response"]["acknowledged"])
            self.assertTrue(body["stop"]["confirmed"])
            claim = report.forge._claim_path(row["action"])
            claim_bytes = claim.read_bytes()
            identifier = next(i for i, original in self.c.track.originals.items() if original.issue.number == 1)
            completion = self.c.track.completion_path(identifier)
            accepted_bytes = completion.read_bytes()
            requests.reset_mock()
            verified, code = cli("report-status")
            self.assertEqual((verified["status"], code), ("REPORTED", 0))
            self.assertEqual((verified["controller"]["dispatch"], verified["controller"]["stop"]), ("DISPATCHED", "STOPPED"))
            result = verified["result"]
            self.assertEqual((result["action"], result["accounting"], result["native_evidence"]["source"]),
                (wrote["result"]["action"], "RECORDED", "GITHUB_COMMENT_READBACK"))
            self.assertEqual(result["native_evidence"]["observed_at_utc"], self.now)
            self.assertEqual([call.args[0] for call in requests.call_args_list], ["GET"])
            with patch.dict(self.all_comments[0], body=self.all_comments[0]["body"] + " extra"):
                requests.reset_mock()
                discovery = len(self.transport.calls)
                blocked, code = cli("report-status")
                self.assertEqual((blocked["status"], code), ("BLOCKED", 4))
                self.assertEqual(blocked["blockers"][0]["code"], "REPORT_COMMENT_UNVERIFIED")
                self.assertEqual(blocked["controller"]["next_step"], "RECONCILE_ORIGINAL_REPORT")
                self.assertFalse(blocked["controller"]["proposal"])
                self.assertIsNone(blocked["approval"])
                refused = blocked["result"]
                self.assertEqual((refused["action"], refused["accounting"], refused["publication_recording"],
                    refused["current_verification"]), (row["action"], "RECORDED", "RECORDED", "UNKNOWN"))
                self.assertEqual(refused["effect_evidence"]["delivery"], "PRESENT")
                self.assertEqual((blocked["controller"]["dispatch"], blocked["controller"]["stop"]), ("DISPATCHED", "STOPPED"))
                requests.assert_called_once()
                self.assertEqual(requests.call_args.args[:2], ("GET", self.prefix + "/issues/comments/500"))
                self.assertEqual(len(self.transport.calls), discovery)
            self.assertEqual((path.read_bytes(), response.read_bytes(), claim.read_bytes(), completion.read_bytes()),
                (retained, original, claim_bytes, accepted_bytes))
            self.assertEqual(self.c.memory.inspect(), state)
            requests.reset_mock()
            restored, code = cli("report-status")
            self.assertEqual((restored["status"], code, restored["result"]), ("REPORTED", 0, result))
            self.assertEqual([call.args[0] for call in requests.call_args_list], ["GET"])
            body["stop"].update(confirmed=False, request_timely=False, operation_timely=False)
            missing_after = json.dumps({**row, "after": None}).encode()
            for strip_stop in (False, True):
                with self.subTest(missing_target=True, conflicting_stop=strip_stop):
                    try:
                        path.write_bytes(missing_after)
                        if strip_stop:
                            response.write_text(json.dumps(body))
                        held_response = response.read_bytes()
                        discovery = len(self.transport.calls)
                        requests.reset_mock()
                        for verb, operands in (
                                ("report-status", ()), ("report-preview", ()),
                                ("advance-preview", ("--allow-operation", "REPORT", "--stop-after", "REPORT", *effect)),
                                ("next-preview", (*next_scope, "--seconds", "3600")),
                                ("advance-preview", ("--allow-operation", "NEXT", "--stop-after", "NEXT",
                                    "--authorize-memory-write", *next_scope, "--next-seconds", "3600"))):
                            blocked, code = cli(verb, *operands)
                            self.assertEqual((blocked["status"], code), ("BLOCKED", 4))
                            self.assertEqual(blocked["blockers"][0]["code"], "REPORT_RECEIPT_UNVERIFIED")
                            self.assertEqual(blocked["controller"]["next_step"], "RESTORE_EXACT_REPORT_EVIDENCE")
                            self.assertFalse(blocked["controller"]["proposal"])
                            self.assertIsNone(blocked["approval"])
                            self.assertIsNone(blocked.get("setup_approval"))
                            controller = blocked["controller"]
                            self.assertEqual((controller["dispatch"], controller["stop"]),
                                ("UNKNOWN", "UNKNOWN") if strip_stop else ("DISPATCHED", "STOPPED"))
                            refused = blocked["result"]
                            self.assertEqual((refused["action"], refused["canonical_status"], refused["accounting"],
                                refused["publication_recording"], refused["current_verification"]),
                                (row["action"], "OBSERVED", "RECORDED", "RECORDED", "UNKNOWN"))
                            self.assertEqual(refused["effect_evidence"]["delivery"], "PRESENT")
                            self.assertEqual((refused["retry"], refused["subsequent_operations"]),
                                ("NOT_AUTHORIZED", "NOT_AUTHORIZED"))
                        requests.assert_not_called()
                        self.assertEqual(len(self.transport.calls), discovery)
                        self.assertIsNone(self.c.track.next_record())
                        self.assertEqual((path.read_bytes(), response.read_bytes()), (missing_after, held_response))
                    finally:
                        path.write_bytes(retained)
                        response.write_bytes(original)
            requests.reset_mock()
            restored, code = cli("report-status")
            self.assertEqual((restored["status"], code, restored["result"]), ("REPORTED", 0, result))
            retained_preview, code = cli("report-preview")
            self.assertEqual((retained_preview["status"], code, retained_preview["approval"]),
                ("REPORT_PROPOSED", 0, proposed["approval"]))
            self.assertEqual([call.args[0] for call in requests.call_args_list], ["GET"])
            requests.reset_mock()
            try:
                response.write_text(json.dumps(body))
                with self.assertRaises(PersonalBlocked) as audit:
                    self.c.track.audit_accepted(identifier, transport=self.http, runtime=self.runtime)
                self.assertEqual(audit.exception.reason, "REPORT_RECEIPT_UNVERIFIED")
                for verb in ("report-status", "report-preview"):
                    blocked, code = cli(verb)
                    self.assertEqual((blocked["status"], code), ("BLOCKED", 4))
                    self.assertEqual(blocked["blockers"][0]["code"], "REPORT_RECEIPT_UNVERIFIED")
                    self.assertIsNone(blocked["approval"])
                    self.assertEqual(blocked["result"]["accounting"], "RECORDED")
                    self.assertEqual(blocked["result"]["current_verification"], "UNKNOWN")
                requests.assert_not_called()
                response.unlink()
                verified, code = cli("report-status")
                self.assertEqual((verified["status"], code), ("REPORTED", 0))
                self.assertEqual((verified["controller"]["dispatch"], verified["controller"]["stop"]), ("UNKNOWN", "UNKNOWN"))
                self.assertEqual([call.args[0] for call in requests.call_args_list], ["GET"])
            finally:
                response.write_bytes(original)
                response.chmod(0o600)
            self.assertEqual(len(self.all_comments), 1)
            self.assertEqual(self.http.effects, effects)
            self.assertEqual((path.read_bytes(), response.read_bytes(), claim.read_bytes()), (retained, original, claim_bytes))
            self.assertEqual(self.c.memory.inspect(), state)
            self.assertEqual(completion.read_bytes(), accepted_bytes)

    def test_one_lost_response_report_reconciles_exact_original_without_duplicate_or_budget_reset(self):
        accepted = self.accepted_for_report()
        report = PersonalReport(self.c, transport=self.http)
        self.http.authorize_write = report.write_authorized
        proposed = report.report_preview()
        before = self.c.memory.inspect()
        with self.assertRaises(ADPError):
            report.report(reviewed=proposed["approval"], authorized=False, authorize_memory=True,
                assume_quiescence=True, confirm_rules=True)
        self.assertEqual(before, self.c.memory.inspect())
        self.assertEqual(self.all_comments, [])
        self.http.report_loss = "after"
        result = report.report(reviewed=proposed["approval"], authorized=True, authorize_memory=True,
            assume_quiescence=True, confirm_rules=True)
        self.assertEqual(result["status"], "REPORTED")
        self.assertEqual(len(self.all_comments), 1)
        state = self.c.memory.inspect()
        again = report.report(reviewed=proposed["approval"], authorized=True, authorize_memory=True,
            assume_quiescence=True, confirm_rules=True)
        self.assertEqual(again["reference"], result["reference"])
        self.assertEqual(len(self.all_comments), 1)
        self.assertEqual(state["state"]["progress_guard"], self.c.memory.inspect()["state"]["progress_guard"])
        self.assertEqual(len([row for row in self.http.effects if row[1].endswith("/comments")]), 1)
        self.assertIn(accepted["source"], self.all_comments[0]["body"])
        self.assertNotIn("SYNTHETIC", self.all_comments[0]["body"])
        self.assertEqual(self.c.track.status(transport=self.http)[0]["next_issue"], 2)
        identity = next(i for i, original in self.c.track.originals.items() if original.issue.number == 1)
        from adp.cli import parser
        from adp.personal_cli import run
        state = self.c.memory.inspect()
        receipt = self.c.track.completion_path(identity).read_bytes()
        def cli(verb):
            args = parser().parse_args(["personal", verb, "--repo", str(self.a), "--remote", "forge",
                "--directory", str(self.personal.directory)])
            return run(args, transport=self.transport, runtime=self.runtime, clock=lambda: self.now,
                publication_transport=self.http)
        with patch.object(self.http, "request", wraps=self.http.request) as requests:
            intact, code = cli("report-status")
            self.assertEqual((intact["status"], code), ("REPORTED", 0))
            self.assertEqual(requests.call_count, 1)
            requests.reset_mock()
            withheld = report.report_path.with_suffix(".missing")
            report.report_path.rename(withheld)
            try:
                for verb in ("report-status", "report-preview"):
                    blocked, code = cli(verb)
                    self.assertEqual((blocked["status"], code), ("BLOCKED", 4))
                    self.assertEqual(blocked["blockers"][0]["code"], "REPORT_RECEIPT_MISSING")
                    self.assertEqual(blocked["result"]["effect_evidence"]["delivery"], "PRESENT")
                    self.assertEqual(blocked["result"]["publication_recording"], "RECORDED")
                    self.assertIsNone(blocked["approval"])
                with self.assertRaisesRegex(ADPError, "Restore the exact"):
                    self.c.track.audit_accepted(identity, transport=self.http, runtime=self.runtime)
                requests.assert_not_called()
            finally:
                withheld.rename(report.report_path)
            self.assertEqual(cli("report-status")[0]["status"], "REPORTED")
        self.assertEqual(self.c.track.completion_path(identity).read_bytes(), receipt)
        self.assertEqual(self.c.memory.inspect(), state)
        self.assertEqual(len(self.all_comments), 1)
        with self.assertRaises(ADPError):
            self.c.track.original_issue(identity, replace(self.c.track.originals[identity].issue,
                body='Changed original acceptance requirements after publication'))
