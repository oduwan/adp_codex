"""Current GitHub meaning with retained immutable review witnesses; offline."""
from dataclasses import replace
import unittest

from adp.discovery import DependencyPlanner, complete_snapshot, review_subject
from adp.discovery_schema import contract_changes, contract_digest, data, load_track
from adp.discovery_types import Coverage, Relation, Status, Target, Text
from adp.errors import ADPError
from discovery_fixtures import Authority, assessed, discover, issue


class CurrentContractTests(unittest.TestCase):
    def setUp(self):
        self.snapshot, _ = discover([issue(1), issue(2)])
        self.authority = Authority()
        self.planner = DependencyPlanner(authority=self.authority, clock=lambda: 100)
        self.reviews = assessed(self.snapshot, self.authority)

    def test_twelve_incidental_refreshes_coalesce_current_view_and_keep_review(self):
        track = self.planner.plan((self.snapshot,), reviews=self.reviews)
        witness = track.candidates[0].reviews
        original = self.snapshot.issues[0]
        for n in range(12):
            current = replace(original, updated_at=str(n), revision=str(n).zfill(64),
                comments=(Text(str(n), "Non-governing discussion", "someone", str(n), "fixture:comment"),),
                relations=(Relation("RELATED", Target("alpha/product", 2), "NATIVE", "timeline:" + str(n)),))
            snapshot = replace(self.snapshot, issues=(current, self.snapshot.issues[1]))
            track = self.planner.plan((snapshot,), previous=track)
            self.assertEqual(track.candidates[0].status, Status.READY)
            self.assertEqual(track.candidates[0].reviews, witness)
            self.assertEqual(len(track.candidates[0].observation_history), 1)
            self.assertEqual(load_track(data(track)), track)

    def test_same_source_new_requirements_invalidate_only_dependent_judgment(self):
        original = self.planner.plan((self.snapshot,), reviews=self.reviews)
        edited = replace(self.snapshot, issues=(replace(self.snapshot.issues[0], body="Changed acceptance"), self.snapshot.issues[1]))
        current = self.planner.plan((edited,), previous=original)
        self.assertEqual([c.status for c in current.candidates], [Status.NEEDS_SPEC, Status.READY])
        self.assertEqual(current.candidates[0].reviews, original.candidates[0].reviews)
        self.assertEqual(contract_changes(self.snapshot.issues[0], edited.issues[0]), ("body",))
        self.assertEqual(edited.repository.checkout_sha, self.snapshot.repository.checkout_sha)

    def test_unrelated_incomplete_metadata_does_not_poison_selected_task(self):
        other = self.snapshot.issues[1]
        from adp.discovery_schema import key
        coverage = tuple(replace(c, status="UNKNOWN") if c.name == "issue:" + key(other.identity) + ":blocked_by" else c
                         for c in self.snapshot.coverage)
        snapshot = replace(self.snapshot, coverage=coverage)
        self.assertFalse(complete_snapshot(snapshot))
        self.assertTrue(complete_snapshot(snapshot, (self.snapshot.issues[0].identity,)))
        track = self.planner.plan((snapshot,), reviews=self.reviews)
        self.assertEqual([c.status for c in track.candidates], [Status.READY, Status.UNKNOWN])

    def test_designated_labels_and_assignees_are_relevant_only_when_declared(self):
        before = self.snapshot.issues[0]
        after = replace(before, labels=("scope:restricted",), assignees=("owner",))
        self.assertEqual(contract_digest(before), contract_digest(after))
        self.assertEqual(contract_changes(before, after, governing_labels=("scope:restricted",), governing_assignees=True),
                         ("labels", "assignees"))
        review = self.authority.sign((self.snapshot,), replace(self.reviews[0], evidence=None,
            governing_labels=("scope:restricted",)))
        snapshot = replace(self.snapshot, issues=(after, self.snapshot.issues[1]))
        self.assertNotEqual(review_subject((self.snapshot,), review), review_subject((snapshot,), review))

    def test_explicit_decision_content_and_route_are_bound(self):
        before = self.snapshot.issues[0]
        reference = before.url + "#issuecomment-99"
        before = replace(before, body="Acceptance follows " + reference,
            comments=(Text("99", "Required check", "project", "then", reference),))
        after = replace(before, comments=(replace(before.comments[0], body="Different required check"),))
        self.assertEqual(contract_changes(before, after), ("decisions",))
        snapshot = replace(self.snapshot, issues=(before, self.snapshot.issues[1]))
        own = self.authority.sign((snapshot,), replace(self.reviews[0], evidence=None), reviewer="project")
        self.assertEqual(self.planner.plan((snapshot,), reviews=(own,)).candidates[0].status, Status.NEEDS_SPEC)
        ordinary = replace(snapshot, issues=(replace(before, body="Ordinary bounded acceptance"), self.snapshot.issues[1]))
        independent = self.authority.sign((ordinary,), replace(self.reviews[0], evidence=None), reviewer="project")
        self.assertEqual(self.planner.plan((ordinary,), reviews=(independent,)).candidates[0].status, Status.READY)
        wrong = replace(before, body="See https://github.com/elsewhere/product/issues/7#issuecomment-99")
        with self.assertRaisesRegex(ADPError, "Required referenced decision is unavailable"):
            contract_digest(wrong)

    def test_pr_identity_and_required_native_dependencies_remain_action_operands(self):
        original = self.snapshot.issues[0]
        edited = replace(original, relations=(Relation("BLOCKED_BY", Target("alpha/product", 2,
            self.snapshot.issues[1].identity.issue_id), "NATIVE", "fixture:native"),))
        self.assertEqual(contract_changes(original, edited), ("prerequisites",))
        snapshot = replace(self.snapshot, issues=(edited, self.snapshot.issues[1]))
        track = self.planner.plan((snapshot,), reviews=self.reviews)
        # #106 preserves semantic reassessment while exposing the actual
        # unaccepted native dependency as the immediate readiness blocker.
        self.assertEqual(track.candidates[0].status, Status.BLOCKED_DEPENDENCY)
        self.assertEqual(track.candidates[0].reviews, (self.reviews[0],))


if __name__ == "__main__":
    unittest.main()
