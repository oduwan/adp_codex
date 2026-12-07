"""One ordinary registered/cancelled predecessor; current graph variants, no Workers."""
from copy import deepcopy
from unittest.mock import patch

from adp.discovery_github import Response
from adp.errors import ADPError
from adp.personal_storage import load_state
from adp.personal_track import PersonalTrack
import test_current_cli as next_cli
from test_current_registration import RegistrationCLIBase


class CurrentCycleNextTests(RegistrationCLIBase):
    add_native = next_cli.CurrentNextCLITests.add_native
    cli = next_cli.CurrentNextCLITests.cli

    def deps(self, number, rows=None, *, status=200):
        route = self.prefix + '/issues/' + str(number) + '/dependencies/blocked_by?per_page=100&page=1'
        self.transport.api.responses[route] = Response(status, rows if status == 200 else None)

    def current(self):
        return self.track.status(transport=self.transport)[0]

    def test_real_cli_independent_next_preserves_cycle_and_current_order_fences(self):
        self.current_registration()  # Real CLI + incidental future refresh, same consent.
        self.future = self.add_native(4)
        two = self.transport.api.responses[self.prefix + '/issues/2'].body
        three = self.transport.api.responses[self.prefix + '/issues/3'].body
        self.deps(2, [three]); self.deps(3, [two])
        self.assertIsNone(self.current()['next_issue'])  # Unsettled original still owns the track.
        _, reviewed = self.c.invocation('cancel')
        cancelled = self.c.run(reviewed=reviewed, authorized=True, operation='cancel')
        self.assertEqual((cancelled['status'], cancelled['completion']), ('CANCELLED', 'NOT_ACCEPTED'))
        self.assertFalse((self.personal.state / 'product.json').exists())
        historical = {p: p.read_bytes() for p in (self.track.root / 'archive').rglob('*') if p.is_file()}
        registration = (self.track.root / 'registration.json').read_bytes()
        canonical = self.c.memory.inspect()
        view = self.current()
        rows = {r['issue']: r for r in view['issues']}
        self.assertEqual(rows[1]['status'], 'CANCELLED')
        self.assertEqual(rows[1]['completion'], 'NOT_ACCEPTED')
        self.assertEqual(rows[2]['native_blockers'], [3])
        self.assertEqual(rows[3]['native_blockers'], [2])
        self.assertEqual(rows[4]['m4_status'], 'NEEDS_SPEC')
        self.assertEqual((view['status'], view['next_issue']), ('NEXT_SCOPE_REQUIRED', 4))
        with (patch('adp.personal_track_cli.PersonalProduct', side_effect=AssertionError('NEXT has no Product')),
                patch('adp.personal_track_cli.PersonalReport', side_effect=AssertionError('Cancelled original needs no REPORT'))):
            proposed, code = self.cli('next-preview', required=False)
        self.assertEqual((code, proposed['status']), (0, 'NEXT_PROPOSED'))
        self.assertEqual(proposed['result']['plan']['issue'], 4)
        self.assertEqual(self.requests, [])
        timeline = self.prefix + '/issues/2/timeline?per_page=100&page=1'
        original_timeline = self.transport.api.responses[timeline]
        self.transport.api.responses[timeline] = Response(502, None)
        self.assertEqual(self.current()['next_issue'], 4)  # Known cycle excludes #2 despite unrelated context uncertainty.
        self.transport.api.responses[timeline] = original_timeline
        self.deps(4, [two])
        dependent = self.current()
        self.assertIsNone(dependent['next_issue'])
        self.assertEqual(next(r for r in dependent['issues'] if r['issue'] == 4)['native_blockers'], [2])
        self.deps(4, [])
        self.deps(2, [])  # Resolve the current component; earliest #2 becomes eligible.
        self.assertEqual(self.current()['next_issue'], 2)
        self.deps(2, [three])  # Recreating its native edge recomputes #4.
        self.assertEqual(self.current()['next_issue'], 4)
        self.deps(4, status=403)
        with self.assertRaises(ADPError):
            self.current()  # Authentication refusal retains its global stop.
        self.deps(4, status=502)
        self.assertIsNone(self.current()['next_issue'])
        self.assertEqual(self.cli('next-preview', required=False)[1], 4)
        self.deps(4, [])
        self.deps(2, status=502)  # Earlier UNKNOWN must not be silently skipped.
        earlier = self.current()
        self.assertIsNone(earlier['next_issue'])
        self.assertEqual(next(r for r in earlier['issues'] if r['issue'] == 2)['m4_status'], 'UNKNOWN')
        self.assertEqual(self.cli('next-preview', required=False)[1], 4)
        self.deps(2, [])
        self.assertEqual(self.current()['next_issue'], 2)
        self.deps(2, [three])
        self.add_native(5)
        self.deps(5, status=502)  # Later uncertainty is not this decision's operand.
        self.assertEqual(self.current()['next_issue'], 4)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual((self.track.root / 'registration.json').read_bytes(), registration)
        self.assertTrue(all(path.read_bytes() == body for path, body in historical.items()))
        self.assertEqual(self.transport.api.responses[self.prefix + '/issues/2/dependencies/blocked_by?per_page=100&page=1'].body, [three])
        self.assertEqual(self.transport.api.responses[self.prefix + '/issues/3/dependencies/blocked_by?per_page=100&page=1'].body, [two])
        # Combined #107 operator boundary: the independent candidate has an
        # explicit governing source and a native historical unmerged PR. Reuse
        # this settled fixture to refuse stale exact NEXT consent on both drifts.
        self.future['body'] += '\nArchitecture: https://github.com/' + self.name + '/issues/2'
        from discovery_fixtures import pull
        historical_pr = pull(10, name=self.name, rid=self.rid, state='closed')
        self.transport.api.responses[self.prefix + '/pulls?state=all&sort=created&direction=asc&per_page=100&page=1'].body.append(historical_pr)
        self.transport.api.responses[self.prefix + '/pulls/10'] = Response(200, historical_pr)
        cross = deepcopy(historical_pr)
        cross['pull_request'] = {'url': self.prefix + '/pulls/10'}
        self.transport.api.responses[self.prefix + '/issues/4/timeline?per_page=100&page=1'] = Response(200, [
            {'event': 'cross-referenced', 'source': {'issue': cross}}])
        proposed, code = self.cli('next-preview', required=False)
        self.assertEqual((code, proposed['status']), (0, 'NEXT_PROPOSED'))
        get = self.transport.get
        inventory = self.prefix + '/issues?state=all&sort=created&direction=asc&per_page=100&page=1'
        for operand in ('governing-source', 'required-pr'):
            calls = 0
            def drift(path):
                nonlocal calls
                response = get(path)
                if path == inventory:
                    calls += 1
                    if operand == 'governing-source' and calls % 2 == 0:
                        rows = deepcopy(response.body)
                        next(r for r in rows if r['number'] == 2)['body'] += ' New governing requirement.'
                        return Response(200, rows)
                if operand == 'required-pr' and path == self.prefix + '/pulls/10':
                    row = deepcopy(response.body)
                    row.update(merged=True, merged_at='2026-12-07T22:00:00Z',
                        merge_commit_sha='e' * 40, merged_by={'id': 91})
                    return Response(200, row)
                return response
            from adp.discovery_github import GitHubDiscoveryAdapter
            from adp.discovery import complete_snapshot
            from adp.discovery_schema import key as issue_key
            discovered = []
            discover = GitHubDiscoveryAdapter.discover
            def capture(adapter):
                snapshot = discover(adapter)
                discovered.append(snapshot)
                return snapshot
            with (self.subTest(required_operand=operand), patch.object(self.transport, 'get', side_effect=drift),
                    patch.object(GitHubDiscoveryAdapter, 'discover', capture)):
                refused, code = self.cli('next', required=False, reviewed=proposed['approval'],
                    setup=proposed['setup_approval'], authorize=True)
                self.assertEqual(code, 4, refused)
            qualified_refusal = False
            for snapshot in discovered:
                selected = next((i.identity for i in snapshot.issues if i.number == 4), None)
                if selected is None:
                    continue
                records = [c for c in snapshot.coverage if c.status == 'CHANGED' and
                    (c.name == 'pull-stable:10' if operand == 'required-pr' else
                     c.name.startswith('issue:' + issue_key(selected) + ':decision-issue:') and c.name.endswith(':contract'))]
                if records:
                    self.assertFalse(complete_snapshot(snapshot, (selected,)))
                    qualified_refusal = True
            self.assertTrue(qualified_refusal, operand)
            self.assertEqual(self.c.memory.inspect(), canonical)
            self.assertEqual(self.requests, [])
        # Removing only the injected inconsistent responses restores the exact
        # fixture's original facts; production does not retry or reverse edits.
        enrolled, code = self.cli('next', required=False, reviewed=proposed['approval'], setup=proposed['setup_approval'], authorize=True)
        self.assertEqual((code, enrolled['status']), (0, 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED'))
        from pathlib import Path
        child = load_state(Path(enrolled['result']['directory']))
        self.assertTrue(child.memory().inspect()['local_owner'])
        self.assertFalse(self.c.memory.inspect()['local_owner'])
        self.assertFalse((child.state / 'run.json').exists())
        self.assertFalse(list((child.state / 'workers').glob('*.json')))
        self.assertEqual(self.requests, [])
        self.assertEqual(len(PersonalTrack(self.c).originals), 4)


from adp.discovery_types import Selection
from personal_track_fixtures import TrackFixture


class PriorityCycleNextTests(TrackFixture):
    add_native = CurrentCycleNextTests.add_native
    deps = CurrentCycleNextTests.deps
    current = CurrentCycleNextTests.current

    def test_priority_order_controls_which_unknown_component_can_compete(self):
        self.enroll_track(selector=Selection(self.rid, order='PRIORITY_LABELS',
            priority_labels=('priority:high', 'priority:low')))
        four = self.add_native(4, priority='low')
        self.add_native(5, priority='high')
        two = self.transport.api.responses[self.prefix + '/issues/2'].body
        three = self.transport.api.responses[self.prefix + '/issues/3'].body
        self.deps(2, [three]); self.deps(3, [two])
        _, reviewed = self.c.invocation('cancel')
        self.c.run(reviewed=reviewed, authorized=True, operation='cancel')
        canonical = self.c.memory.inspect()
        self.deps(5, status=502)
        self.assertIsNone(self.current()['next_issue'])  # Higher priority #5 competes despite its later number.
        four['labels'] = ['priority:high']
        self.assertEqual(self.current()['next_issue'], 4)  # Now #5 is later in the configured order.
        self.deps(2, status=502)
        self.assertEqual(self.current()['next_issue'], 4)  # Lower priority #2 is not an earlier operand.
        four['labels'] = ['priority:low']
        self.assertIsNone(self.current()['next_issue'])
        self.assertEqual(self.c.memory.inspect(), canonical)
        self.assertEqual(self.requests, [])
