"""Native selection/order and retained facts; no execution or ADP history needed."""
from dataclasses import replace
import unittest

from adp.discovery import DependencyPlanner, selected_member, eligible
from adp.discovery_github import Response
from adp.discovery_schema import data, load_track
from adp.discovery_types import Selection, Status
from adp.errors import ADPError
from discovery_fixtures import Authority, assessed, discover, issue


class CurrentBacklogTests(unittest.TestCase):
    def setUp(self):
        self.authority = Authority()
        self.planner = DependencyPlanner(authority=self.authority, clock=lambda: 100)
        self.rows = [issue(n, state="closed" if n == 4 else "open") for n in (1, 2, 3, 4)]
        for row in self.rows:
            row["milestone"] = {"number": 1 if row["number"] != 4 else 2}
        self.rows[0]["body"] = "Aggregate implementation children; context only."
        self.rows[1]["labels"] = ["priority:low"]
        self.rows[2]["labels"] = ["priority:high"]
        self.parent = "/repos/alpha/product/issues/1/sub_issues?per_page=100&page=1"

    def observe(self, rows=None, edges=None):
        changes = {self.parent: Response(200, [self.rows[1], self.rows[2]])}
        changes.update({f"/repos/alpha/product/issues/{n}/dependencies/blocked_by?per_page=100&page=1": Response(200, targets)
                       for n, targets in (edges or {}).items()})
        return discover(self.rows if rows is None else rows, changed=changes)[0]

    def selection(self, snapshot, **changes):
        return replace(Selection(snapshot.repository.id, milestone=1, order="PRIORITY_LABELS",
            priority_labels=("priority:high", "priority:low"), context=(snapshot.issues[0].identity,)), **changes)

    @staticmethod
    def ready(track):
        by_id = {c.identity: c for c in track.candidates}
        return [by_id[i].issue.number for i in track.order if by_id[i].executable and by_id[i].status == Status.READY]

    def test_native_milestone_and_priority_with_contextual_umbrella(self):
        snapshot = self.observe()
        selection = self.selection(snapshot)
        track = self.planner.plan((snapshot,), selection=selection, reviews=assessed(snapshot, self.authority))
        self.assertTrue(track.selection_complete)
        self.assertEqual(self.ready(track), [3, 2])
        parent = track.candidates[0]
        self.assertEqual(parent.status, Status.CONTEXT)
        self.assertTrue(parent.selected)
        self.assertFalse(parent.executable)
        self.assertEqual(parent.prerequisites, ())
        self.assertEqual(load_track(data(track)), track)
        own_scope = self.planner.plan((snapshot,), selection=replace(selection, context=()),
            reviews=assessed(snapshot, self.authority))
        self.assertEqual(own_scope.candidates[0].status, Status.READY)
        self.assertTrue(own_scope.candidates[0].executable)

    def test_future_addition_removal_priority_and_refresh_preserve_old_witnesses(self):
        snapshot = self.observe()
        selection = self.selection(snapshot)
        first = self.planner.plan((snapshot,), selection=selection, reviews=assessed(snapshot, self.authority))
        new = issue(5); new.update(milestone={"number": 1}, labels=["priority:high"])
        changed = self.observe([*self.rows, new])
        second = self.planner.plan((changed,), previous=first, reviews=assessed(changed, self.authority))
        self.assertEqual(self.ready(second), [3, 5, 2])
        self.assertEqual(second.candidates[1].reviews, first.candidates[1].reviews)
        self.rows[1]["milestone"] = {"number": 2}
        self.rows[2]["labels"] = ["priority:low"]
        refreshed = self.observe([*self.rows, new])
        third = self.planner.plan((refreshed,), previous=second, reviews=assessed(refreshed, self.authority))
        self.assertEqual(self.ready(third), [5, 3])
        self.assertFalse(next(c for c in third.candidates if c.issue.number == 2).selected)
        self.assertEqual(len(next(c for c in third.candidates if c.issue.number == 2).observation_history), 1)

    def test_external_prerequisite_can_be_accepted_without_any_adp_history(self):
        snapshot = self.observe(edges={2: [self.rows[3]]})
        selection = self.selection(snapshot)
        reviews = list(assessed(snapshot, self.authority))
        blocked = self.planner.plan((snapshot,), selection=selection, reviews=tuple(reviews))
        self.assertEqual(blocked.candidates[1].status, Status.BLOCKED_DEPENDENCY)
        external = self.authority.sign((snapshot,), replace(reviews[3], completed=True, evidence=None))
        ready = self.planner.plan((snapshot,), selection=selection, reviews=(*reviews[:3], external))
        self.assertEqual(ready.candidates[1].status, Status.READY)
        self.assertEqual(ready.candidates[3].status, Status.DONE)
        self.assertFalse(ready.candidates[3].selected)
        self.assertTrue(all(not c.progress for c in ready.candidates))
        self.assertEqual(self.ready(ready), [3, 2])
        reopened = replace(snapshot, issues=(*snapshot.issues[:3], replace(snapshot.issues[3], state="open")))
        changed = self.planner.plan((reopened,), previous=ready)
        self.assertNotEqual(changed.candidates[3].status, Status.DONE)
        self.assertEqual(changed.candidates[1].status, Status.BLOCKED_DEPENDENCY)

    def test_required_membership_field_and_order_configuration_are_specific(self):
        snapshot = self.observe()
        missing = replace(snapshot, issues=(*snapshot.issues[:3], replace(snapshot.issues[3], milestone_observed=False)))
        track = self.planner.plan((missing,), selection=self.selection(snapshot), reviews=assessed(missing, self.authority))
        self.assertFalse(track.selection_complete)
        self.assertIsNone(selected_member(track.selection, missing.issues[3]))
        with self.assertRaisesRegex(ADPError, "Unsupported backlog ordering field"):
            self.planner.plan((snapshot,), selection=self.selection(snapshot, order="GITHUB_PROJECTS"))

    def test_unavailable_unrelated_context_does_not_invalidate_selected_ready_set(self):
        snapshot = self.observe()
        from adp.discovery_schema import key
        prefix = "issue:" + key(snapshot.issues[3].identity) + ":comments"
        snapshot = replace(snapshot, coverage=tuple(replace(c, status="UNKNOWN") if c.name == prefix else c for c in snapshot.coverage))
        track = self.planner.plan((snapshot,), selection=self.selection(snapshot), reviews=assessed(snapshot, self.authority))
        self.assertTrue(track.selection_complete)
        self.assertEqual(self.ready(track), [3, 2])

    def test_native_cycles_and_missing_dependencies_remain_blocked(self):
        for edges in ({2: [self.rows[2]], 3: [self.rows[1]]}, {2: [issue(99)]}):
            snapshot = self.observe(edges=edges)
            track = self.planner.plan((snapshot,), selection=self.selection(snapshot), reviews=assessed(snapshot, self.authority))
            self.assertEqual(track.candidates[1].status, Status.BLOCKED_DEPENDENCY)
            self.assertNotIn(2, self.ready(track))

    def test_ready_priority_is_independent_of_already_done_topological_waves(self):
        self.rows[0]["state"] = "closed"
        snapshot = self.observe(edges={3: [self.rows[0]]})
        reviews = list(assessed(snapshot, self.authority))
        reviews[0] = self.authority.sign((snapshot,), replace(reviews[0], completed=True, evidence=None))
        track = self.planner.plan((snapshot,), selection=self.selection(snapshot), reviews=tuple(reviews))
        self.assertEqual([c.issue.number for c in eligible(track)], [3, 2])

    def test_scoped_adapter_skips_unrelated_denied_context_but_reads_external_closure(self):
        from adp.discovery_types import Identity
        selection = Selection("repo-opaque-A", milestone=1, context=(Identity("repo-opaque-A", self.rows[0]["node_id"]),))
        denied = "/repos/alpha/product/issues/4/comments?per_page=100&page=1"
        snapshot, transport = discover(self.rows, selection=selection, changed={denied: Response(403, {})})
        _, full = discover(self.rows)
        self.assertEqual(len(full.calls) - len(transport.calls), 12)
        self.assertNotIn(denied, transport.calls)
        self.assertTrue(self.planner.plan((snapshot,), selection=selection).selection_complete)
        edge = "/repos/alpha/product/issues/2/dependencies/blocked_by?per_page=100&page=1"
        required, transport = discover(self.rows, selection=selection, changed={edge: Response(200, [self.rows[3]])})
        from adp.discovery import complete_snapshot
        self.assertIn("/repos/alpha/product/issues/4/dependencies/blocked_by?per_page=100&page=1", transport.calls)
        self.assertTrue(complete_snapshot(required, (required.issues[3].identity,)))
        required, _ = discover(self.rows, selection=selection, changed={edge: Response(200, [self.rows[3]]),
            "/repos/alpha/product/issues/4/dependencies/blocked_by?per_page=100&page=1": Response(403, {})})
        self.assertFalse(complete_snapshot(required, (required.issues[3].identity,)))

    def test_task_observes_selected_identity_and_direct_edge_without_reading_target(self):
        from adp.discovery import complete_snapshot
        from adp.discovery_types import Identity
        selection = Selection("repo-opaque-A", milestone=1, context=(Identity("repo-opaque-A", self.rows[0]["node_id"]),))
        edge = "/repos/alpha/product/issues/2/dependencies/blocked_by?per_page=100&page=1"
        snapshot, transport = discover(self.rows, selection=selection, task=2, changed={edge: Response(200, [self.rows[3]]),
            "/repos/alpha/product/issues/4/dependencies/blocked_by?per_page=100&page=1": Response(403, {})})
        selected = next(i for i in snapshot.issues if i.number == 2)
        self.assertEqual(selected.identity.issue_id, self.rows[1]["node_id"])
        self.assertTrue(complete_snapshot(snapshot, (selected.identity,)))
        direct = [r for r in selected.relations if r.kind == "BLOCKED_BY" and r.confidence == "NATIVE"]
        self.assertEqual([(r.target.number, r.target.issue_id) for r in direct], [(4, self.rows[3]["node_id"])])
        self.assertIn(edge, transport.calls)
        self.assertFalse(any(path == "/repos/alpha/product/issues/4" or path.startswith("/repos/alpha/product/issues/4/")
            for path in transport.calls), transport.calls)

    def test_malformed_inventory_member_cannot_disappear_into_complete_selection(self):
        malformed = {"number": 5, "milestone": {"number": 1}, "title": "Unknown identity"}
        snapshot, _ = discover([*self.rows, malformed])
        track = self.planner.plan((snapshot,), selection=self.selection(snapshot))
        self.assertFalse(track.selection_complete)

    def test_completed_claim_does_not_override_current_denied_policy(self):
        snapshot = self.observe()
        reviews = list(assessed(snapshot, self.authority))
        reviews[1] = self.authority.sign((snapshot,), replace(reviews[1], evidence=None, completed=True, policy="DENIED"))
        track = self.planner.plan((snapshot,), reviews=tuple(reviews))
        self.assertEqual(track.candidates[1].status, Status.BLOCKED_OPERATOR)

    def test_closing_inventory_binds_hydrated_work_but_not_unrelated_body(self):
        from copy import deepcopy
        from adp.discovery import complete_snapshot
        route = "/repos/alpha/product/issues?state=all&sort=created&direction=asc&per_page=100&page=1"
        selection = Selection("repo-opaque-A", milestone=1)
        changed = deepcopy(self.rows)
        changed[1]["body"] += " Changed acceptance at closing inventory."
        snapshot, _ = discover(self.rows, selection=selection, task=2,
            changed={route: (Response(200, self.rows), Response(200, changed))})
        self.assertFalse(complete_snapshot(snapshot, (snapshot.issues[1].identity,)))
        changed = deepcopy(self.rows)
        changed[3]["body"] += " Unrelated future context edit."
        snapshot, _ = discover(self.rows, selection=selection, task=2,
            changed={route: (Response(200, self.rows), Response(200, changed))})
        self.assertTrue(complete_snapshot(snapshot, (snapshot.issues[1].identity,)))


if __name__ == "__main__":
    unittest.main()
