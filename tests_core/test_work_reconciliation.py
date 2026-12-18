"""One current enrollment/scope witness with small relevance variants; synthetic."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend((str(ROOT / "tests"), str(ROOT / "tests_m7")))
from personal_track_fixtures import TrackFixture
from adp.guard_types import data
from adp.personal_storage import PersonalBlocked
from adp.personal_track import PersonalTrack
from adp.discovery_types import Relation, Target


class WorkReconciliationTests(TrackFixture):
    def test_current_prejudgment_contract_then_incidental_refresh_and_bounded_amendment(self):
        self.choices = replace(self.choices, governing_labels=("scope:restricted",))
        self.enroll_track()
        admission = deepcopy(self.personal.intent)
        raw = self.transport.api.responses[self.prefix + "/issues/1"].body
        raw["body"] += " Current acceptance clarification within the same product path."
        self.c.fresh(_reconcile=True)
        packet = self.scope_only()
        scope = self.c.worker(self.c.record()["original_review"])
        self.assertIn("Current acceptance clarification", scope["context"]["original"]["body"])
        self.assertEqual(packet.prepared_issue_revision, self.c.contract_issue().revision)
        self.assertEqual(packet.original_issue_revision, self.c.contract_issue().revision)
        self.assertEqual(self.personal.intent, admission)
        identity = self.c.contract_issue().identity
        witnessed = self.c.track.originals[identity]
        self.assertEqual(data(witnessed.issue), scope["context"]["original"])
        self.assertEqual(PersonalTrack(self.c).originals[identity], witnessed)
        self.assertNotEqual(self.c.track.archive.reference(witnessed), self.c.track.archive.frozen_reference(identity))
        self.c.fresh()
        seed = self.c.track.seed()
        stale = replace(seed, issues=tuple(replace(i, relations=(Relation("BLOCKED_BY",
            Target(self.name, 2, next(o.issue.identity.issue_id for o in self.c.track.originals.values() if o.issue.number == 2)),
            "NATIVE", "fixture:old-edge"),)) if i.identity == identity else i for i in seed.issues))
        with patch.object(self.c.track, "seed", return_value=stale):
            self.c.fresh()
        missing = replace(self.c.contract_issue(), relations=(Relation("BLOCKED_BY", Target(self.name, 99, "I_unavailable"),
            "NATIVE", "fixture:required"),))
        with patch.object(self.c, "contract_issue", return_value=missing), self.assertRaises(PersonalBlocked) as absent:
            self.c.fresh()
        self.assertEqual(absent.exception.reason, "WORK_CONTRACT_CHANGED")
        other = next(i for i, original in self.c.track.originals.items() if original.issue.number == 2)
        changed = replace(self.c.track.originals[other].issue, labels=("scope:restricted",))
        with self.assertRaises(PersonalBlocked) as governing:
            self.c.track.original_issue(other, changed)
        self.assertEqual(governing.exception.reason, "WORK_CONTRACT_CHANGED")
        self.assertEqual(len(self.requests), 1)
        canonical = self.c.memory.inspect()
        worker = deepcopy(scope)
        raw["updated_at"] = "2026-12-07T00:00:00Z"
        self.c.fresh()
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(self.c.worker(scope["request"]["id"]), worker)
        raw["body"] += " Another relevant requirement."
        # There is no COMPLETE receipt for this current task. Its changed
        # contract must refuse; accepted-fact authority is covered separately.
        with self.assertRaises(PersonalBlocked) as status:
            self.c.track.status(runtimes=self.runtime_by_identity)
        self.assertEqual(status.exception.reason, "WORK_CONTRACT_CHANGED")
        with self.assertRaises(PersonalBlocked) as stale:
            self.c.fresh()
        self.assertEqual(stale.exception.reason, "WORK_CONTRACT_CHANGED")
        with self.assertRaises(PersonalBlocked) as dispatch:
            self.c.authorize_worker(scope)
        self.assertEqual(dispatch.exception.reason, "WORK_CONTRACT_CHANGED")
        with self.assertRaises(PersonalBlocked) as exhausted:
            self.c.fresh(_reconcile=True)
        self.assertEqual(exhausted.exception.reason, "CONTRACT_JUDGMENT_BUDGET_EXHAUSTED")
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(self.c.worker(scope["request"]["id"]), worker)
        self.assertEqual(len(self.requests), 1)
