"""One current enrollment/scope witness with small relevance variants; synthetic."""
from copy import deepcopy
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend((str(ROOT / "tests"), str(ROOT / "tests_m7")))
from personal_track_fixtures import TrackFixture
from adp.discovery_schema import contract_digest, digest
from adp.guard_types import data
from adp.personal_storage import PersonalBlocked


class WorkReconciliationTests(TrackFixture):
    def test_current_prejudgment_contract_then_incidental_refresh_and_bounded_amendment(self):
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
        self.assertEqual(len(self.requests), 1)
        canonical = self.c.memory.inspect()
        worker = deepcopy(scope)
        raw["updated_at"] = "2026-12-07T00:00:00Z"
        self.c.fresh()
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(self.c.worker(scope["request"]["id"]), worker)
        raw["body"] += " Another relevant requirement."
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
