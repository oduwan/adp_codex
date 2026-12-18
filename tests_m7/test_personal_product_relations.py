"""Own publication observations cannot rewrite the admitted original ticket."""
from dataclasses import replace
import unittest

from adp.discovery_types import Identity, Issue, Relation, Target
from adp.errors import ADPError
from adp.guard_types import data
from adp.discovery_schema import contract_digest
from adp.discovery import DependencyPlanner, review_subject
from discovery_fixtures import Authority, assessed, discover, issue, pull


class PersonalProductRelationTests(unittest.TestCase):
    def setUp(self):
        self.issue = Issue(Identity("17", "I_original"), 1, "https://github.com/owned/project/issues/1",
            "Original scope", "Original acceptance", "open", None, "2026-11-09T08:00:00Z", "a" * 64,
            (), (), ("github-user:91",), (), ())
        self.pull = {"id": "2010", "node_id": "PR_actual", "number": 10}
        self.edge = Relation("PULL_REQUEST", Target("owned/project", 10, "PR_actual"), "NATIVE",
            "https://api.github.com/repos/owned/project/issues/1/timeline#" + "b" * 64)

    def test_native_pr_relation_payload_is_provenance_and_not_the_work_contract(self):
        current = replace(self.issue, relations=(self.edge,), updated_at="later")
        self.assertEqual(contract_digest(self.issue), contract_digest(current))
        self.assertNotEqual(data(self.issue), data(current))
        self.assertEqual(self.issue.relations, ())
        for changed in (replace(current, title="Extra functionality"), replace(current, body="Changed acceptance"),
                replace(current, relations=(replace(self.edge, kind="BLOCKED_BY"),))):
            self.assertNotEqual(contract_digest(self.issue), contract_digest(changed))

    def test_active_pr_identity_is_a_separate_required_readiness_operand(self):
        snapshot, _ = discover([issue()], [pull()])
        native = snapshot.pulls[0]
        linked = replace(snapshot.issues[0], relations=(Relation("PULL_REQUEST", Target(snapshot.repository.name,
            native.number, native.identity.issue_id), "NATIVE", "fixture:native"),))
        snapshot = replace(snapshot, issues=(linked,))
        authority = Authority()
        review = assessed(snapshot, authority)[0]
        changed = replace(snapshot, pulls=(replace(native, identity=Identity(native.identity.repository_id, "PR_replaced")),))
        self.assertNotEqual(review_subject((snapshot,), review), review_subject((changed,), review))
        planned = DependencyPlanner(authority=authority, clock=lambda: 100).plan((changed,), reviews=(review,))
        self.assertEqual(str(planned.candidates[0].status), "BLOCKED_DEPENDENCY")
