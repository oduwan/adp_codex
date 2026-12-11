"""One observation owns required native meaning across supported acquisition paths."""
from copy import deepcopy
from dataclasses import replace
import unittest

from adp.discovery import DependencyPlanner, complete_snapshot, review_subject
from adp.discovery_github import Response
from adp.discovery_schema import work_contract
from adp.discovery_types import Selection, Status
from adp.personal_publication import read_originals
from adp.personal_storage import PersonalBlocked
from discovery_fixtures import Authority, assessed, discover, issue, responses
from adp.discovery_github import FixtureTransport


class RequiredSourceConsistencyTests(unittest.TestCase):
    prefix = '/repos/alpha/product'
    reference = 'https://github.com/alpha/product/issues/2#issuecomment-99'
    route = prefix + '/issues/2/comments?per_page=100&page=1'

    def comment(self, body='Acceptance v1', *, reference=None, identifier=99):
        ref = reference or self.reference
        repo, number = ref.removeprefix('https://github.com/').split('/issues/')
        number = number.partition('#')[0]
        return {'id': identifier, 'node_id': 'IC-' + str(identifier), 'body': body,
            'user': {'id': 8, 'node_id': 'U-project'}, 'updated_at': 'then', 'html_url': ref,
            'issue_url': 'https://api.github.com/repos/' + repo + '/issues/' + number,
            'url': 'https://api.github.com/repos/' + repo + '/issues/comments/' + str(identifier)}

    def rows(self):
        return [issue(1, body='Decision: ' + self.reference), issue(2, body='Decision: ' + self.reference), issue(3)]

    def test_shared_own_external_comment_cannot_keep_old_review_ready(self):
        rows = self.rows()
        original = self.comment()
        baseline, _ = discover(rows, selection=Selection('repo-opaque-A'), changed={self.route: Response(200, [original])})
        authority = Authority()
        reviews = assessed(baseline, authority)
        changed = self.comment('Acceptance v2')
        current, reader = discover(rows, selection=Selection('repo-opaque-A'), changed={
            self.route: (Response(200, [original]), Response(200, [changed]))})
        second = next(i for i in current.issues if i.number == 2)
        self.assertEqual(reader.calls.count(self.route), 2)
        self.assertFalse(complete_snapshot(current, (second.identity,)))
        plan = DependencyPlanner(authority=authority, clock=lambda: 100).plan((current,),
            selection=Selection('repo-opaque-A'), reviews=reviews)
        self.assertNotEqual(next(c for c in plan.candidates if c.issue.number == 2).status, Status.READY)
        self.assertEqual(next(c for c in plan.candidates if c.issue.number == 3).status, Status.READY)
        self.assertIn('Acceptance v1', str(work_contract(baseline.issues[1])))

    def test_targeted_reader_refuses_shared_comment_conflict(self):
        entries = responses(self.rows())
        entries[self.route] = (Response(200, [self.comment()]), Response(200, [self.comment('Acceptance v2')]))
        reader = FixtureTransport(entries)
        with self.assertRaises(PersonalBlocked):
            read_originals(reader, 'repo-opaque-A', 'alpha/product',
                (self.prefix + '/issues/1', self.prefix + '/issues/2'), clock=lambda: 100, request_limit=128)

    def test_scoped_unscoped_and_other_repository_share_the_binding_rule(self):
        for scoped, foreign in ((False, False), (True, True)):
            with self.subTest(scoped=scoped, foreign=foreign):
                ref = 'https://github.com/beta/governance/issues/8#issuecomment-99' if foreign else self.reference
                route = '/repos/beta/governance/issues/8/comments?per_page=100&page=1' if foreign else self.route
                rows = [issue(1, body='Decision: ' + ref), issue(2, body='Decision: ' + ref), issue(3)]
                current, _ = discover(rows, selection=Selection('repo-opaque-A') if scoped else None,
                    changed={route: (Response(200, [self.comment(reference=ref)]),
                        Response(200, [self.comment('Acceptance v2', reference=ref)]))})
                earlier = next(i for i in current.issues if i.number == (2 if scoped else 1))
                self.assertFalse(complete_snapshot(current, (earlier.identity,)))
                unrelated = next(i for i in current.issues if i.number == 3)
                self.assertTrue(complete_snapshot(current, (unrelated.identity,)))

    def test_complete_absence_partial_missing_and_known_partial_change_are_distinct(self):
        next_page = 'https://api.github.com' + self.route.replace('&page=1', '&page=2')
        link = (('link', '<' + next_page + '>; rel="next"'),)
        variants = [
            ('absent', Response(200, []), 'CHANGED', 'ABSENT'),
            ('failed', Response(502, None), 'UNKNOWN', 'unavailable'),
            ('partial-missing', Response(200, [], link), 'UNKNOWN', 'partial'),
            ('partial-changed', Response(200, [self.comment('Acceptance v2')], link), 'CHANGED', 'changed'),
        ]
        for name, response, status, detail in variants:
            with self.subTest(observation=name):
                current, _ = discover(self.rows(), selection=Selection('repo-opaque-A'), max_pages=1,
                    changed={self.route: (Response(200, [self.comment()]), response)})
                earlier = next(i for i in current.issues if i.number == 2)
                from adp.discovery_schema import key
                bound = [c for c in current.coverage if c.name.startswith('issue:' + key(earlier.identity) + ':decision-comment:') and c.name.endswith(':contract')]
                self.assertEqual(len(bound), 1)
                self.assertEqual(bound[0].status, status)
                self.assertIn(detail.lower(), bound[0].detail.lower())
                self.assertFalse(complete_snapshot(current, (earlier.identity,)))
                self.assertIn('Acceptance v1', str(work_contract(earlier)))

    def test_partial_equivalent_source_preserves_earlier_witness_only(self):
        page2 = self.route.replace('&page=1', '&page=2')
        link = (('link','<https://api.github.com' + page2 + '>; rel="next"'),)
        current, reader = discover(self.rows(), selection=Selection('repo-opaque-A'), changed={
            self.route:(Response(200, [self.comment()]), Response(200, [self.comment()], link)),
            page2:Response(502, None)})
        by_number = {i.number:i for i in current.issues}
        self.assertTrue(complete_snapshot(current, (by_number[2].identity,)))
        self.assertFalse(complete_snapshot(current, (by_number[1].identity,)))
        self.assertEqual(reader.calls.count(self.route), 2)

    def test_native_identity_routes_and_author_are_required_operands(self):
        changes = [('body', 'Acceptance v2'), ('user', {'node_id': 'U-other'}), ('node_id', 'IC-foreign'),
            ('html_url', 'https://github.com/beta/foreign/issues/2#issuecomment-99'),
            ('issue_url', 'https://api.github.com/repos/alpha/product/issues/9'),
            ('url', 'https://api.github.com/repos/alpha/product/issues/comments/98')]
        for field, value in changes:
            changed = self.comment(); changed[field] = value
            with self.subTest(field=field):
                current, _ = discover(self.rows(), selection=Selection('repo-opaque-A'),
                    changed={self.route: (Response(200, [self.comment()]), Response(200, [changed]))})
                earlier = next(i for i in current.issues if i.number == 2)
                self.assertFalse(complete_snapshot(current, (earlier.identity,)))

    def test_equivalent_timestamp_and_unrelated_discussion_keep_review_applicable(self):
        old, _ = discover(self.rows(), selection=Selection('repo-opaque-A'), changed={self.route: Response(200, [self.comment()])})
        authority = Authority(); reviews = assessed(old, authority)
        equivalent = self.comment(); equivalent.update(updated_at='later')
        equivalent['user']['login'] = 'renamed-display-only'
        unrelated = self.comment('Unrelated discussion', identifier=100,
            reference=self.reference.replace('99', '100'))
        current, reader = discover(self.rows(), selection=Selection('repo-opaque-A'),
            changed={self.route: (Response(200, [self.comment()]), Response(200, [equivalent, unrelated]))})
        plan = DependencyPlanner(authority=authority, clock=lambda: 100).plan((current,), reviews=reviews,
            selection=Selection('repo-opaque-A'))
        self.assertTrue(all(c.status == Status.READY for c in plan.candidates))
        self.assertEqual(reader.calls.count(self.route), 2)
        self.assertEqual(review_subject((old,), reviews[1]), review_subject((current,), reviews[1]))

    def test_subsequent_consistent_content_needs_its_own_judgment(self):
        old, _ = discover(self.rows(), selection=Selection('repo-opaque-A'), changed={self.route: Response(200, [self.comment()])})
        authority = Authority(); reviews = assessed(old, authority); retained = deepcopy(old)
        current, _ = discover(self.rows(), selection=Selection('repo-opaque-A'),
            changed={self.route: Response(200, [self.comment('Acceptance v2')])})
        plan = DependencyPlanner(authority=authority, clock=lambda: 100).plan((current,), reviews=reviews,
            selection=Selection('repo-opaque-A'))
        self.assertTrue(all(c.status == Status.NEEDS_SPEC for c in plan.candidates if c.issue.number in (1, 2)))
        fresh = assessed(current, authority)
        self.assertTrue(all(c.status == Status.READY for c in DependencyPlanner(authority=authority, clock=lambda: 100).plan(
            (current,), reviews=fresh, selection=Selection('repo-opaque-A')).candidates))
        self.assertEqual(old, retained)

    def test_a_later_reversion_does_not_heal_contradicted_witnesses(self):
        ref = 'https://github.com/beta/governance/issues/8#issuecomment-99'
        route = '/repos/beta/governance/issues/8/comments?per_page=100&page=1'
        rows = [issue(n, body='Decision: ' + ref) for n in (1, 2, 3)]
        current, _ = discover(rows, selection=Selection('repo-opaque-A'), changed={route: (
            Response(200, [self.comment(reference=ref)]),
            Response(200, [self.comment('Acceptance v2', reference=ref)]),
            Response(200, [self.comment(reference=ref)]))})
        for number in (2, 3):
            self.assertFalse(complete_snapshot(current, (next(i.identity for i in current.issues if i.number == number),)))

    def test_transitive_issue_and_comment_paths_trigger_lazy_own_binding(self):
        own = 'https://github.com/alpha/product/issues/1#issuecomment-77'
        first = self.comment(reference=own, identifier=77)
        later = {**deepcopy(first), 'event': 'commented', 'body': 'Acceptance v2'}
        for through in ('issue', 'comment'):
            rows = [issue(1, body=('Architecture: https://github.com/alpha/product/issues/2' if through == 'issue'
                else 'Decision: ' + self.reference)), issue(2, body='Decision: ' + own)]
            changes = {self.prefix + '/issues/1/comments?per_page=100&page=1': Response(200, [first]),
                self.prefix + '/issues/1/timeline?per_page=100&page=1': Response(200, [later]),
                self.route: Response(200, [self.comment('Decision: ' + own)])}
            with self.subTest(through=through):
                current, reader = discover(rows, task=1, changed=changes)
                self.assertFalse(complete_snapshot(current, (current.issues[0].identity,)))
                self.assertEqual(reader.calls.count(self.prefix + '/issues/1/comments?per_page=100&page=1'), 1)

    def test_equivalent_native_timeline_comment_is_not_a_new_requirement(self):
        own = 'https://github.com/alpha/product/issues/1#issuecomment-99'
        row = self.comment(reference=own)
        current, _ = discover([issue(1, body='Decision: ' + own)], task=1, changed={
            self.prefix + '/issues/1/comments?per_page=100&page=1': Response(200, [row]),
            self.prefix + '/issues/1/timeline?per_page=100&page=1': Response(200, [{**row, 'event': 'commented', 'updated_at': 'later'}])})
        self.assertTrue(complete_snapshot(current, (current.issues[0].identity,)))

    def test_native_relation_and_cross_reference_documents_propagate_known_content(self):
        for endpoint in ('dependencies/blocked_by', 'sub_issues', 'timeline'):
            for full in (True, False):
                rows = [issue(1, body='Architecture: https://github.com/alpha/product/issues/2'), issue(2)]
                late = issue(2, body='Changed authoritative requirement')
                if not full:
                    late = {k:v for k,v in late.items() if k in ('id', 'node_id', 'url', 'number')}
                payload = [{'event':'cross-referenced', 'source':{'issue':late}}] if endpoint == 'timeline' else [late]
                with self.subTest(endpoint=endpoint, full=full):
                    current, _ = discover(rows, task=1, changed={self.prefix + '/issues/1/' + endpoint + '?per_page=100&page=1': Response(200, payload)})
                    selected = next(i for i in current.issues if i.number == 1)
                    self.assertEqual(complete_snapshot(current, (selected.identity,)), not full)

    def test_document_absence_requires_complete_authenticated_inventory(self):
        route = self.prefix + '/issues?state=all&sort=created&direction=asc&per_page=100&page=1'
        rows = [issue(1, body='Architecture: https://github.com/alpha/product/issues/2'), issue(2)]
        link = (('link','<https://api.github.com' + route.replace('&page=1','&page=2') + '>; rel="next"'),)
        for partial in (False, True):
            with self.subTest(partial=partial):
                current, _ = discover(rows, task=1, max_pages=1,
                    changed={route:(Response(200, rows),Response(200, rows[:1], link if partial else ()))})
                bound = next(c for c in current.coverage if ':decision-issue:' in c.name and c.name.endswith(':contract'))
                self.assertEqual(bound.status, 'UNKNOWN' if partial else 'CHANGED')
                self.assertEqual('ABSENT' in bound.detail, not partial)

    def test_partial_semantic_native_payloads_invalidate_required_operands(self):
        for endpoint in ('dependencies/blocked_by', 'sub_issues', 'timeline', 'author-only', 'commented'):
            with self.subTest(endpoint=endpoint):
                rows = [issue(1, body='Architecture: https://github.com/alpha/product/issues/2'), issue(2)]
                late = issue(2, body='Changed authoritative requirement'); late.pop('title')
                path = endpoint
                if endpoint == 'timeline':
                    payload = [{'event':'cross-referenced', 'source':{'issue':late}}]
                elif endpoint == 'author-only':
                    payload = [{k:v for k,v in late.items() if k in ('id', 'node_id', 'url', 'number', 'user')}]
                    payload[0]['user'] = {'node_id':'U-changed'}; path = 'sub_issues'
                elif endpoint == 'commented':
                    rows[0]['body'] = 'Decision: ' + self.reference
                    late = self.comment('Acceptance v2'); late.pop('user')
                    payload = [{**late, 'event':'commented'}]; path = 'timeline'
                else:
                    payload = [late]
                current, _ = discover(rows, task=1, changed={
                    self.route:Response(200, [self.comment()]),
                    self.prefix + '/issues/1/' + path + '?per_page=100&page=1': Response(200, payload)})
                bound = next(c for c in current.coverage if c.name.endswith(':contract') and ':decision-' in c.name)
                self.assertEqual(bound.status, 'UNKNOWN')
                self.assertFalse(complete_snapshot(current, (current.issues[0].identity,)))

    def test_refused_page_bounds_preserve_already_observed_governing_changes(self):
        from unittest.mock import patch
        for bound in ('page-size', 'inventory-size'):
            with self.subTest(bound=bound):
                rows = [issue(1, body='Architecture: https://github.com/alpha/product/issues/2'), issue(2)]
                payload = [issue(3), issue(4), issue(2, body='Changed authoritative requirement')]
                per_page = 2 if bound == 'page-size' else 100
                # Keep the normal inventory in bounds; only this relation
                # response crosses the existing refusal boundary.
                with patch('adp.discovery_github.MAX_ITEMS', 2):
                    current, _ = discover(rows, task=1, per_page=per_page, changed={
                        self.prefix + '/issues/1/sub_issues?per_page=' + str(per_page) + '&page=1':Response(200, payload)})
                bound = next(c for c in current.coverage if ':decision-issue:' in c.name and c.name.endswith(':contract'))
                self.assertEqual(bound.status, 'CHANGED')
                self.assertFalse(complete_snapshot(current, (current.issues[0].identity,)))

    def test_identity_only_native_projections_cannot_contradict_bound_sources(self):
        for kind in ('dependencies/blocked_by', 'sub_issues', 'timeline', 'commented'):
            for changed in (False, True):
                with self.subTest(kind=kind, changed=changed):
                    rows = [issue(1, body='Architecture: https://github.com/alpha/product/issues/2'), issue(2)]
                    row = self.comment() if kind == 'commented' else issue(2)
                    row = {k:v for k,v in row.items() if k in ('id', 'node_id', 'url', 'number')}
                    if changed: row['node_id'] = 'foreign-native-id'
                    path = 'timeline' if kind in ('timeline', 'commented') else kind
                    payload = [{'event':'cross-referenced', 'source':{'issue':row}}] if kind == 'timeline' else [row]
                    if kind == 'commented':
                        rows[0]['body'] = 'Decision: ' + self.reference
                        payload = [{**row, 'event':'commented'}]
                    current, _ = discover(rows, task=1, changed={self.route:Response(200, [self.comment()]),
                        self.prefix + '/issues/1/' + path + '?per_page=100&page=1': Response(200, payload)})
                    self.assertEqual(complete_snapshot(current, (current.issues[0].identity,)), not changed)

    def test_native_comment_routes_do_not_hide_identified_conflicts(self):
        for field, value in (('url', 'https://api.github.com/repos/alpha/product/issues/comments/98'),
                ('url', None), ('id', 98)):
            with self.subTest(field=field, value=value):
                row = self.comment('Acceptance v2'); row[field] = value
                if value is None: row.pop(field)
                current, _ = discover([issue(1, body='Decision: ' + self.reference), issue(2)], task=1, changed={
                    self.route:Response(200, [self.comment()]),
                    self.prefix + '/issues/1/timeline?per_page=100&page=1': Response(200, [{**row, 'event':'commented'}])})
                self.assertFalse(complete_snapshot(current, (current.issues[0].identity,)))
                bound = next(c for c in current.coverage if ':decision-comment:' in c.name and c.name.endswith(':contract'))
                self.assertNotIn('ABSENT', bound.detail)

    def test_native_document_routes_do_not_hide_identified_conflicts(self):
        for field, value in (('url', 'https://api.github.com/repos/alpha/product/issues/9'),
                ('url', None), ('number', 9)):
            with self.subTest(field=field, value=value):
                row = issue(2, body='Changed authoritative requirement'); row[field] = value
                if value is None: row.pop(field)
                current, _ = discover([issue(1, body='Architecture: https://github.com/alpha/product/issues/2'), issue(2)],
                    task=1, changed={self.prefix + '/issues/1/timeline?per_page=100&page=1': Response(200,
                        [{'event':'cross-referenced', 'source':{'issue':row}}])})
                self.assertFalse(complete_snapshot(current, (current.issues[0].identity,)))

    def test_collection_identity_conflicts_are_unavailable_not_complete_absence(self):
        for field in ('id', 'all-identities'):
            broken = self.comment(); broken.pop('id')
            if field == 'all-identities':
                broken = {'body':'Unidentifiable native row'}
            with self.subTest(field=field):
                current, _ = discover(self.rows(), selection=Selection('repo-opaque-A'), changed={self.route:(
                    Response(200, [self.comment()]), Response(200, [broken]))})
                bound = next(c for c in current.coverage if ':decision-comment:' in c.name and c.name.endswith(':contract'))
                self.assertEqual(bound.status, 'UNKNOWN')
                self.assertNotIn('ABSENT', bound.detail)

    def test_refused_inventory_does_not_invent_a_second_missing_observation(self):
        from unittest.mock import patch
        for kind in ('page-size', 'inventory-size'):
            with self.subTest(kind=kind):
                per_page = 3 if kind == 'page-size' else 100
                route = self.route.replace('100', str(per_page))
                others = [self.comment('Discussion', reference=self.reference.replace('99', str(n)), identifier=n) for n in (100,101,102)]
                with patch('adp.discovery_github.MAX_ITEMS', 3):
                    current, _ = discover(self.rows(), selection=Selection('repo-opaque-A'), per_page=per_page,
                        changed={route:(Response(200, [self.comment()]), Response(200, others + [self.comment()]))})
                by_number = {i.number:i for i in current.issues}
                self.assertTrue(complete_snapshot(current, (by_number[2].identity,)))
                self.assertFalse(complete_snapshot(current, (by_number[1].identity,)))

    def test_duplicate_required_comment_does_not_establish_a_current_witness(self):
        for rows in ([self.comment(), self.comment()], [self.comment(), self.comment('Acceptance v2')]):
            current, _ = discover(self.rows(), selection=Selection('repo-opaque-A'), changed={self.route:(
                Response(200, [self.comment()]), Response(200, rows))})
            earlier = next(i for i in current.issues if i.number == 2)
            self.assertFalse(complete_snapshot(current, (earlier.identity,)))

    def test_missing_content_author_and_native_identity_are_not_empty_acceptance(self):
        for field in ('body', 'user', 'node_id'):
            broken = self.comment(); broken[field] = None
            current, _ = discover(self.rows(), selection=Selection('repo-opaque-A'), changed={self.route:(
                Response(200, [self.comment()]), Response(200, [broken]))})
            earlier = next(i for i in current.issues if i.number == 2)
            self.assertFalse(complete_snapshot(current, (earlier.identity,)))
            self.assertIn('Acceptance v1', str(work_contract(earlier)))

    def test_partial_later_page_failure_preserves_known_changed_first_page(self):
        page2 = self.route.replace('&page=1', '&page=2')
        link = (('link','<https://api.github.com' + page2 + '>; rel="next"'),)
        current, reader = discover(self.rows(), selection=Selection('repo-opaque-A'), changed={
            self.route:(Response(200, [self.comment()]), Response(200, [self.comment('Acceptance v2')], link)),
            page2:Response(502, None)})
        self.assertIn(page2, reader.calls)
        earlier = next(i for i in current.issues if i.number == 2)
        from adp.discovery_schema import key
        self.assertTrue(any(c.name.startswith('issue:' + key(earlier.identity) + ':decision-comment:') and c.status == 'CHANGED'
            for c in current.coverage))
        self.assertFalse(complete_snapshot(current, (earlier.identity,)))
