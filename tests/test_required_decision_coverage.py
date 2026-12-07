"""Required governing/PR observations remain required at their consumers."""
from copy import deepcopy
from dataclasses import replace
import unittest

from adp.discovery import DependencyPlanner, complete_snapshot, review_subject
from adp.discovery_github import FixtureTransport, GitHubDiscoveryAdapter, Response
from adp.discovery_types import Relation, Status, Target
from adp.personal_publication import read_originals
from adp.personal_storage import PersonalBlocked
from discovery_fixtures import Authority, assessed, discover, issue, pull, responses


class RequiredDecisionCoverageTests(unittest.TestCase):
    prefix = '/repos/alpha/product'
    reference = 'https://github.com/alpha/product/issues/2'

    def observe(self, rows, prs=(), *, closing_issue=None, closing_pull=None, detail=None):
        entries = responses(rows, list(prs))
        if prs:
            cross = deepcopy(prs[0])
            cross['pull_request'] = {'url': self.prefix + '/pulls/' + str(cross['number'])}
            entries[self.prefix + '/issues/1/timeline?per_page=100&page=1'] = Response(200, [
                {'event': 'cross-referenced', 'source': {'issue': cross}}])
        transport = FixtureTransport(entries)
        original = transport.get
        counts = {}
        def get(path):
            counts[path] = counts.get(path, 0) + 1
            result = original(path)
            for kind, change in (('issues', closing_issue), ('pulls', closing_pull)):
                if path == self.prefix + '/' + kind + '?state=all&sort=created&direction=asc&per_page=100&page=1' and counts[path] == 2 and change:
                    values = deepcopy(result.body)
                    change(values)
                    return Response(200, values)
            if detail is not None and path == self.prefix + '/pulls/10':
                value = deepcopy(result.body)
                detail(value)
                return Response(200, value)
            return result
        transport.get = get
        snapshot = GitHubDiscoveryAdapter('alpha/product', transport, expected_id='repo-opaque-A',
            task=1, clock=lambda: 100).discover()
        return snapshot, transport

    @staticmethod
    def selected(snapshot):
        return next(i for i in snapshot.issues if i.number == 1)

    def plan(self, snapshot, reviews=None):
        authority = Authority()
        if reviews is None:
            reviews = assessed(snapshot, authority)
        return DependencyPlanner(authority=authority, clock=lambda: 100).plan((snapshot,), reviews=reviews)

    def test_governing_issue_closing_drift_blocks_old_readiness_and_preserves_witness(self):
        rows = [issue(1, body='Architecture: ' + self.reference), issue(2, body='Acceptance v1: only parse strings'), issue(3)]
        before, _ = self.observe(rows)
        authority = Authority()
        reviews = assessed(before, authority)
        old = deepcopy(before)
        def edited(values):
            values[1]['body'] = 'Acceptance v2: parse strings AND reject invalid input'
        mixed, transport = self.observe(rows, closing_issue=edited)
        self.assertFalse(complete_snapshot(mixed, (self.selected(mixed).identity,)))
        planned = DependencyPlanner(authority=authority, clock=lambda: 100).plan((mixed,), reviews=reviews)
        self.assertNotEqual(planned.candidates[0].status, Status.READY)
        self.assertEqual(before, old)
        self.assertIn('Acceptance v1', self.selected(before).comments[0].body)
        rows[1]['body'] = 'Acceptance v2: parse strings AND reject invalid input'
        current, current_transport = self.observe(rows)
        self.assertTrue(complete_snapshot(current, (self.selected(current).identity,)))
        self.assertNotEqual(review_subject((current,), reviews[0]), review_subject((before,), reviews[0]))
        self.assertEqual(DependencyPlanner(authority=authority, clock=lambda: 100).plan((current,), reviews=reviews).candidates[0].status,
            Status.NEEDS_SPEC)
        self.assertEqual(len(transport.calls), len(current_transport.calls))

    def test_unrelated_closing_issue_edit_does_not_veto_selected_governing_work(self):
        rows = [issue(1, body='Architecture: ' + self.reference), issue(2), issue(3)]
        snapshot, _ = self.observe(rows, closing_issue=lambda values: values[2].update(body='Unrelated future edit'))
        self.assertTrue(complete_snapshot(snapshot, (self.selected(snapshot).identity,)))
        self.assertEqual(self.plan(snapshot).candidates[0].status, Status.READY)

    def test_governing_closing_title_body_author_are_required_but_metadata_is_incidental(self):
        rows = [issue(1, body='Architecture: ' + self.reference), issue(2)]
        for field in ('title', 'body', 'user', 'updated_at', 'labels'):
            def edit(values):
                values[1][field] = ({'node_id': 'U-new-author'} if field == 'user' else
                    ['discussion-only'] if field == 'labels' else 'changed')
            with self.subTest(field=field):
                snapshot, _ = self.observe(rows, closing_issue=edit)
                self.assertEqual(complete_snapshot(snapshot, (self.selected(snapshot).identity,)),
                    field in ('updated_at', 'labels'))

    def test_required_linked_pr_detail_drift_cannot_be_complete_or_ready(self):
        snapshot, _ = self.observe([issue(1)], [pull(10)], detail=lambda value: value['head'].update(sha='c' * 40))
        self.assertTrue(any(c.name == 'pull-stable:10' and c.status == 'CHANGED' for c in snapshot.coverage))
        self.assertFalse(complete_snapshot(snapshot, (self.selected(snapshot).identity,)))
        self.assertNotEqual(self.plan(snapshot).candidates[0].status, Status.READY)

    def test_required_linked_pr_missing_live_operands_cannot_be_ready(self):
        for field in ('head', 'base', 'merged', 'draft'):
            def missing(value):
                if field in ('head', 'base'):
                    value[field]['ref'] = None
                else:
                    value[field] = None
            with self.subTest(field=field):
                snapshot, _ = self.observe([issue(1)], [pull(10)], detail=missing)
                self.assertFalse(complete_snapshot(snapshot, (self.selected(snapshot).identity,)))
                self.assertNotEqual(self.plan(snapshot).candidates[0].status, Status.READY)

    def test_required_linked_pr_closing_drift_stays_required_when_global_churn_is_scoped(self):
        snapshot, _ = self.observe([issue(1)], [pull(10)],
            closing_pull=lambda values: values[0]['head'].update(sha='f' * 40))
        self.assertFalse(complete_snapshot(snapshot, (self.selected(snapshot).identity,)))
        self.assertNotEqual(self.plan(snapshot).candidates[0].status, Status.READY)

    def test_native_pr_list_without_detail_only_merged_field_is_supported(self):
        for state in ('open', 'closed'):
            record = pull(10, state=state)
            record.pop('merged')
            record['merged_at'] = None
            with self.subTest(state=state):
                snapshot, _ = self.observe([issue(1)], [record], detail=lambda value: value.update(merged=False))
                self.assertTrue(complete_snapshot(snapshot, (self.selected(snapshot).identity,)))

    def test_unrelated_pr_detail_and_closing_churn_are_not_required_operands(self):
        prs = [pull(10), pull(20)]
        def unrelated(values):
            values[1]['head']['sha'] = 'd' * 40
        snapshot, transport = self.observe([issue(1)], prs, closing_pull=unrelated)
        self.assertNotIn(self.prefix + '/pulls/20', transport.calls)
        self.assertTrue(complete_snapshot(snapshot, (self.selected(snapshot).identity,)))
        self.assertEqual(self.plan(snapshot).candidates[0].status, Status.READY)

    def test_historical_closed_unmerged_pr_does_not_require_live_operands(self):
        historical = pull(10, state='closed')
        historical['head'] = {}
        historical['base'].update(sha=None, ref=None)
        historical['draft'] = None
        snapshot, _ = self.observe([issue(1)], [historical],
            closing_pull=lambda values: values[0].update(head={'sha': 'e' * 40}))
        self.assertTrue(complete_snapshot(snapshot, (self.selected(snapshot).identity,)))
        self.assertEqual(self.plan(snapshot).candidates[0].status, Status.READY)

    def test_historical_pr_without_live_base_object_still_has_verified_native_identity(self):
        historical = pull(10, state='closed')
        historical.update(head={}, base={}, draft=None)
        snapshot, _ = self.observe([issue(1)], [historical])
        self.assertTrue(complete_snapshot(snapshot, (self.selected(snapshot).identity,)))
        self.assertEqual(self.plan(snapshot).candidates[0].status, Status.READY)

    def test_linked_pr_qualifies_against_its_explicit_owner_snapshot_without_crawling(self):
        primary, first_transport = discover([issue(1)], task=1)
        owner, owner_transport = discover([issue(2, name='beta/product')],
            [pull(10, name='beta/product', rid='repo-opaque-B')], name='beta/product', rid='repo-opaque-B')
        linked = replace(primary.issues[0], relations=(Relation('PULL_REQUEST',
            Target('beta/product', 10, owner.pulls[0].identity.issue_id), 'NATIVE', 'fixture:cross-reference'),))
        primary = replace(primary, issues=(linked,))
        snapshots = (primary, owner)
        authority = Authority()
        reviews = assessed(primary, authority, snapshots=snapshots)
        planner = DependencyPlanner(authority=authority, clock=lambda: 100)
        calls = (tuple(first_transport.calls), tuple(owner_transport.calls))
        self.assertEqual(planner.plan(snapshots, reviews=reviews).candidates[0].status, Status.READY)
        self.assertTrue(complete_snapshot(primary, (linked.identity,), snapshots=snapshots))
        self.assertFalse(complete_snapshot(primary, (linked.identity,)))
        self.assertNotEqual(planner.plan((primary,), reviews=reviews).candidates[0].status, Status.READY)
        incomplete = replace(owner, coverage=tuple(replace(c, status='CHANGED') if c.name == 'pull-stable:10' else c
            for c in owner.coverage))
        self.assertNotEqual(planner.plan((primary, incomplete), reviews=reviews).candidates[0].status, Status.READY)
        unrelated = replace(owner, coverage=tuple(replace(c, status='UNKNOWN') if c.name.endswith(':blocked_by') else c
            for c in owner.coverage))
        self.assertEqual(planner.plan((primary, unrelated), reviews=reviews).candidates[0].status, Status.READY)
        changed_transport = FixtureTransport(responses([issue(2, name='beta/product')],
            [pull(10, name='beta/product', rid='repo-opaque-B')], name='beta/product', rid='repo-opaque-B'))
        get = changed_transport.get
        header_reads = 0
        def changed_owner(path):
            nonlocal header_reads
            response = get(path)
            if path == '/repos/beta/product':
                header_reads += 1
                if header_reads == 2:
                    return Response(200, {**response.body, 'id': 'changed-repository-identity'})
            return response
        changed_transport.get = changed_owner
        changed = GitHubDiscoveryAdapter('beta/product', changed_transport,
            expected_id='repo-opaque-B', clock=lambda: 100).discover()
        self.assertTrue(any(c.name == 'context-stable' and c.status == 'CHANGED' for c in changed.coverage))
        self.assertNotEqual(planner.plan((primary, changed), reviews=reviews).candidates[0].status, Status.READY)
        self.assertEqual((tuple(first_transport.calls), tuple(owner_transport.calls)), calls)

    def test_targeted_reader_refuses_governing_source_drift_observed_by_later_operand(self):
        rows = [issue(1, body='Architecture: ' + self.reference), issue(2, body='Acceptance v1')]
        reader = FixtureTransport(responses(rows))
        original = reader.get
        count = 0
        def get(path):
            nonlocal count
            response = original(path)
            if path == self.prefix + '/issues/2':
                count += 1
                if count > 1:
                    changed = deepcopy(response.body)
                    changed['body'] = 'Acceptance v2'
                    return Response(200, changed)
            return response
        reader.get = get
        with self.assertRaises(PersonalBlocked) as refused:
            read_originals(reader, 'repo-opaque-A', 'alpha/product',
                (self.prefix + '/issues/1', self.prefix + '/issues/2'), clock=lambda: 100, request_limit=128)
        self.assertEqual(refused.exception.reason, 'REQUIRED_ISSUE_OBSERVATION_INCOMPLETE')
