"""REPORT phase boundaries with synthetic receipts; no workers or live HTTP."""
import base64
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from adp.codex_runtime import CodexExecRuntime
from adp.discovery_schema import digest, typed
from adp.discovery_types import Identity, Issue
from adp.errors import ADPError
from adp.execution_memory import ExecutionJournal
from adp.github_product import GitHubProductForge
from adp.guard import ProgressGuard
from adp.guard_types import Attestation, Permit, data
from adp.network_http import NetworkTransportError
from adp.personal_history import _anchor
from adp.personal_report_child import validate_report
from adp.personal_storage import read_private
from adp.personal_track import PersonalTrack
from adp.schema import encode, key
from adp.storage import atomic
import test_accounting_writers as writers


class ReportPhaseTests(unittest.TestCase):
    def writer(self):
        helper = writers.AccountingWriterTests()
        f, p = helper.writer("REPORT")
        self.addCleanup(helper.doCleanups)
        f.service._confirmed_stop()  # Pre-effect stage, no request started.
        return f, p

    def test_short_actual_forge_submission_and_lost_response_never_dispatch_twice(self):
        for loss in (None, "before", "after"):
            with self.subTest(loss=loss):
                f, p = self.writer()
                p.c.memory.config = SimpleNamespace(identity=f.target.memory_id)
                p.c.memory.control = f.control
                p.c.runtime = None
                journal = ExecutionJournal.__new__(ExecutionJournal)
                journal.memory, journal.inspect = p.c.memory, p.c.memory.inspect
                # This unit deliberately supplies a partial canonical action,
                # not a real M1 checkpoint. Keep that seam explicit at the new
                # response handoff; Issue85's real-Memory tests qualify storage
                # and accounting. Do not relax the production journal schema.
                journal.retain_response = Mock()
                authority = SimpleNamespace(verify=lambda proof, **kw: proof.subject == kw["subject"])
                forge = GitHubProductForge(f.service, journal, authority, personal=True)
                p.forge = forge
                payload = {"target": "https://github.com/owned/disposable/issues/1",
                    "body": "Implemented the original requirement.", "revision": p.c.revision()}
                action = f.snapshot["state"]["execution"]["actions"][f.identifier]
                action.update(status="PREPARED", payload=payload)
                dispatch = forge.prepare_dispatch(f.identifier, action)
                action["status"] = "SUBMITTED"
                p._writing = (f.identifier, deepcopy(action), deepcopy(f.snapshot))
                p.active["view"].update(original_observation={}, facts={})
                p.live = lambda: p.active["view"]
                p.original, p.facts = lambda: {}, lambda: {}
                p._policy_final = Mock(return_value=True)
                def accepted(*args, **kw):
                    self.assertFalse(f.service.unconfirmed_contexts())
                    self.assertTrue(p._submitted_authorized(_observed=f.c.memory.inspect()))
                    return {"separately_qualified": "completion"}
                p.c.track = SimpleNamespace(link={"identity": data(Identity(f.target.memory_id, "original"))}, accepted=accepted)
                posts, comments = [], []
                def reply(raw, seconds, **kw):
                    request = json.loads(raw)
                    if request["method"] == "POST":
                        posts.append(request)
                        if loss == "before":raise NetworkTransportError("Synthetic confirmed stop before effect")
                        comments.append({"body": request["body"]["body"],
                            "html_url": payload["target"] + "#issuecomment-1"})
                        if loss == "after":raise NetworkTransportError("Synthetic confirmed stop after effect")
                        body = comments[-1]
                    else:
                        body = comments if "/comments?" in request["path"] else {"id": 17, "full_name": "owned/disposable"}
                    return json.dumps({"status": 200, "headers": [],
                        "body_base64": base64.b64encode(json.dumps(body).encode()).decode()}).encode()
                f.child.side_effect = reply
                f.transport.validator = validate_report
                f.transport.authorize_write = p.write_authorized
                effect = Attestation("fixture:operator", "fixture:effect", digest({"id": f.identifier, "plan": "exact", "payload": payload}))
                with f.service.bounded():
                    observed = forge.submit(f.identifier, "REPORT", payload, authorization=effect,
                        plan_digest="exact", dispatch=dispatch, validate=p.final_boundary,
                        baseline=typed(Permit, p.active["reservation"]).decision.baseline)
                    self.assertEqual(observed.status, "UNKNOWN" if loss == "before" else "PRESENT")
                    with self.assertRaisesRegex(ADPError, "one-use"):
                        forge.submit(f.identifier, "REPORT", payload, authorization=effect,
                            plan_digest="exact", dispatch=dispatch, validate=p.final_boundary)
                    self.assertEqual(forge.observe(f.identifier, "REPORT", payload, attempted=True), observed)
                self.assertEqual(len(posts), 1)
                self.assertEqual(len(comments), 0 if loss == "before" else 1)
                self.assertFalse(f.service.unconfirmed_contexts())
                p._policy_final.assert_called_once_with()
                journal.retain_response.assert_called_once()
                receipt = journal.retain_response.call_args
                self.assertEqual(receipt.args[0], f.identifier)
                self.assertEqual(receipt.args[2], forge._claim_path(f.identifier))
                self.assertEqual(receipt.args[3], {"intent": f.identifier, "generation": action["generation"],
                    "payload": digest(payload), "operation": "REPORT", "repository": forge.repository_id})
                self.assertEqual(receipt.args[4], {"acknowledged": False,
                    "digest": digest(comments[-1] if loss is None else None)})
                self.assertTrue(receipt.args[5]["confirmed"])
                self.assertTrue(receipt.args[5]["request_timely"])
                self.assertTrue(receipt.args[5]["operation_timely"])
                self.assertEqual(receipt.kwargs["target"], f.target)


class ActivationAvailabilityTests(unittest.TestCase):
    def test_missing_activation_is_domain_refusal_at_first_historical_consumer(self):
        with TemporaryDirectory() as directory:
            root = SimpleNamespace(directory=Path(directory))
            memory = SimpleNamespace(inspect=Mock(side_effect=AssertionError("No canonical mutation/observation before activation")))
            with self.assertRaisesRegex(ADPError, "Exact episode activation is missing"):
                _anchor(root, memory, {}, {}, {})
            memory.inspect.assert_not_called()

    def test_invalid_activation_and_unrelated_io_are_not_hidden_as_missing(self):
        with TemporaryDirectory() as directory:
            from adp.personal_episode import episode_directory
            root = SimpleNamespace(directory=Path(directory))
            path = episode_directory(root) / "activation.json"
            path.parent.mkdir(parents=True)
            for raw in (b"not-json", encode({"wrong": "fields"})):
                atomic(path, raw)
                with self.assertRaises(ADPError) as error:_anchor(root, None, {}, {}, {})
                self.assertNotIn("activation is missing", str(error.exception))
            with patch("adp.personal_history.read_private", side_effect=PermissionError("Synthetic protected I/O")), \
                 self.assertRaises(PermissionError):_anchor(root, None, {}, {}, {})
