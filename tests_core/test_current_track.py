"""Current native selector, original disposition, exact NEXT; synthetic Git/M1/M2."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend((str(ROOT / 'tests'), str(ROOT / 'tests_m7')))
from personal_track_fixtures import TrackFixture
from discovery_fixtures import issue, responses, Authority, assessed
from adp.discovery import DependencyPlanner
from adp.discovery_github import Response
from adp.discovery_schema import digest
from adp.discovery_types import Selection
from adp.personal_track import PersonalTrack
from adp.personal_enrollment import PersonalChoices
from adp.personal_product import PersonalProduct
from adp.personal_storage import PersonalBlocked
from adp.guard_types import data
from adp.errors import ADPError
from adp.discovery_types import Identity, ReadinessReview
from adp.discovery_schema import typed


class CurrentTrackTests(TrackFixture):
    def add_native(self, number, *, milestone=1, priority='high', dependencies=()):
        row = issue(number, name=self.name)
        row.update(milestone={'number': milestone}, labels=['priority:' + priority])
        entries = responses([row], name=self.name, rid=self.rid)
        for path, response in entries.items():
            if path.startswith(self.prefix + '/issues/' + str(number)):
                self.transport.api.responses[path] = response
        inventory = self.transport.api.responses[self.prefix + '/issues?state=all&sort=created&direction=asc&per_page=100&page=1'].body
        inventory.append(row)
        self.transport.api.responses[self.prefix + f'/issues/{number}/dependencies/blocked_by?per_page=100&page=1'] = Response(200, list(dependencies))
        return row

    def test_release_refresh_preserves_selector_and_governing_fields(self):
        """The bounded release read protects membership, rank and declared work, ignoring incidental edits."""
        for n in (1, 2, 3):
            self.transport.api.responses[self.prefix + '/issues/' + str(n)].body.update(
                milestone={'number': 1}, labels=['track'])
        self.choices = replace(self.choices, github_ci=False, governing_labels=('required',), governing_assignees=True)
        self.enroll_track(selector=Selection(self.rid, milestone=1, labels=('track',),
            order='PRIORITY_LABELS', priority_labels=('priority:high',)))
        future = self.add_native(4)
        future['labels'].append('track')
        _, token = self.c.invocation('cancel')
        self.c.run(reviewed=token, authorized=True, operation='cancel')
        target = next(i for i in self.track.current().snapshot.issues if i.number == 4)
        choices = PersonalChoices(4, self.track.root / 'windows' / digest(target.identity), ('product',),
            branch='work/issue-4', github_ci=False)
        view = self.track.next_preview(None, choices)['result']
        # Isolate the accepted release check with a real current plan. Cancellation itself needs no REPORT.
        for change in ({'milestone': None}, {'labels': ['priority:high']}, {'labels': ['track']},
                {'labels': [*future['labels'], 'required']}, {'assignees': [{'id': 42}]}):
            with self.subTest(change=change), patch.dict(future, change):
                with self.assertRaises(PersonalBlocked) as refused:
                    self.track._check_release_source(view)
                self.assertEqual(refused.exception.reason, 'WORK_CONTRACT_CHANGED')
        for change in ({'milestone': {}}, {'labels': None}, {'assignees': None},
                {'labels': [*future['labels'], 'track']}, {'assignees': [{'id': 42}, {'id': 42}]}):
            with self.subTest(change=change), patch.dict(future, change):
                with self.assertRaises(PersonalBlocked) as refused:
                    self.track._check_release_source(view)
                self.assertEqual(refused.exception.reason, 'SELECTOR_OBSERVATION_INCOMPLETE')
        with patch.dict(future, updated_at='2026-12-07T01:02:03Z', labels=[*future['labels'], 'unrelated']):
            self.track._check_release_source(view)


    def test_settled_cancel_without_eligible_successor_is_blocked(self):
        self.enroll_track(numbers=(1,))
        _, token = self.c.invocation('cancel')
        self.c.run(reviewed=token, authorized=True, operation='cancel')
        before = self.c.memory.inspect()
        status, _, completed = self.track.status()
        self.assertEqual(status['status'], 'BLOCKED')
        self.assertIsNone(status['next_issue'])
        self.assertFalse(completed)
        self.assertEqual(self.c.memory.inspect(), before)
        self.assertEqual(self.requests, [])

    def test_dynamic_next_after_settled_cancel_is_current_and_no_successor_worker(self):
        for number in (1, 2, 3):
            self.transport.api.responses[self.prefix + '/issues/' + str(number)].body['milestone'] = {'number': 1}
        self.enroll_track(selector=Selection(self.rid, milestone=1, order='PRIORITY_LABELS', priority_labels=('priority:high', 'priority:low')))
        original = deepcopy(self.personal.intent)
        history = deepcopy(self.track.index)
        future = self.add_native(4)
        # Unrelated deep context is deliberately inaccessible. Inventory identity
        # and selector fields remain available and current.
        unrelated = self.add_native(5, milestone=2)
        self.transport.api.responses[self.prefix + '/issues/5/comments?per_page=100&page=1'] = Response(403, {})
        before = self.c.memory.inspect()
        _, token = self.c.invocation('cancel')
        result = self.c.run(reviewed=token, authorized=True, operation='cancel')
        self.assertEqual(result['completion'], 'NOT_ACCEPTED')
        status, observation, accepted = self.track.status()
        self.assertEqual(status['next_issue'], 4)
        self.assertEqual(next(r for r in status['issues'] if r['issue'] == 1)['status'], 'CANCELLED')
        self.assertEqual(next(r for r in status['issues'] if r['issue'] == 2)['status'], 'BLOCKED_DEPENDENCY')
        self.assertFalse(accepted)
        self.assertEqual(self.track.index, history)
        self.assertEqual(self.personal.intent, original)
        self.assertNotIn(4, [o.issue.number for o in PersonalTrack(self.c).originals.values()])
        target = next(i for i in observation.snapshot.issues if i.number == 4)
        choices = PersonalChoices(4, self.track.root / 'windows' / digest(target.identity), ('product',),
            branch='work/issue-4', checks=('unit',), accept_native_job_records=True)
        product = None
        proposal = self.track.next_preview(product, choices)
        # A linked active PR precludes transfer even when the selected task
        # otherwise needs only its first independent scope review.
        from discovery_fixtures import pull
        pr = pull(10, name=self.name, rid=self.rid, state="open")
        linked = dict(pr, pull_request={'url': self.prefix + '/pulls/10'})
        active = {path: response for path, response in responses([], [pr], name=self.name, rid=self.rid).items()
                  if '/pulls' in path}
        active[self.prefix + '/issues/4/timeline?per_page=100&page=1'] = Response(200,
            [{'event': 'cross-referenced', 'source': {'issue': linked}}])
        with patch.dict(self.transport.api.responses, active):
            with self.assertRaises(PersonalBlocked) as conflict:
                self.track.next_preview(None, choices)
            self.assertEqual(conflict.exception.reason, 'ACTIVE_PR_RECONCILIATION_REQUIRED')
            self.assertIsNone(self.track.next_record())
        future['updated_at'] = '2026-12-07T01:02:03Z'
        self.assertEqual(self.track.next_preview(product, choices, approved=proposal['setup_approval'])['approval'], proposal['approval'])
        future['body'] += ' New required acceptance.'
        with self.assertRaisesRegex(ADPError, 'Personal plan changed'):
            self.track.next_preview(product, choices, approved=proposal['setup_approval'])
        newer = self.track.next_preview(product, choices)
        self.assertNotEqual(newer['approval'], proposal['approval'])
        with self.assertRaises(ADPError):
            self.track.next(product, choices, reviewed=proposal['approval'], setup_approval=proposal['setup_approval'], authorized=True)
        self.assertTrue(self.c.memory.observation()['local_owner'])
        self.assertEqual(len(self.requests), 0)
        self.assertEqual(len(self.track.links()), 1)
        future['body'] = future['body'].replace(' New required acceptance.', '')
        enrolled = self.track.next(product, choices, reviewed=proposal['approval'], setup_approval=proposal['setup_approval'], authorized=True)
        self.assertEqual(enrolled['execution'], 'NOT_STARTED')
        self.assertFalse(self.c.memory.observation()['local_owner'])
        self.assertEqual(len(self.requests), 0)
        from adp.personal_runner import PersonalCoordinator
        from adp.personal_storage import load_state
        child = load_state(Path(enrolled['directory']))
        cold = PersonalCoordinator(child, self.transport, self.c.ci_transport, clock=lambda: self.now)
        self.assertIn(target.identity, cold.track.originals)
        self.assertEqual(cold.track.selection, self.track.selection)
        self.assertEqual(len(cold.track.links()), 2)

    def test_historical_pr_scope_is_allowed_and_active_conflict_stops_new_admission(self):
        self.enroll_track()
        from discovery_fixtures import pull
        pr = pull(10, name=self.name, rid=self.rid, state="closed")
        for path, response in responses([], [pr], name=self.name, rid=self.rid).items():
            if '/pulls' in path:
                self.transport.api.responses[path] = response
        cross = deepcopy(pr)
        cross['pull_request'] = {'url': self.prefix + '/pulls/10'}
        self.transport.api.responses[self.prefix + '/issues/1/timeline?per_page=100&page=1'] = Response(200,
            [{'event': 'cross-referenced', 'source': {'issue': cross}}])
        self.c.fresh()
        packet = self.scope_only()
        self.assertIsNotNone(packet)
        self.assertEqual(len(self.requests), 1)
        pr['state'] = 'open'
        with self.assertRaises(PersonalBlocked) as conflict:
            self.c.fresh()
        self.assertEqual(conflict.exception.reason, 'ACTIVE_PR_RECONCILIATION_REQUIRED')
        self.assertEqual(len(self.requests), 1)

    def test_external_provider_native_acceptance_without_adp_history_and_closure_refusal(self):
        external = self.add_native(4)
        external.update(state='closed', state_reason='completed')
        route = self.prefix + '/issues/1/dependencies/blocked_by?per_page=100&page=1'
        self.transport.api.responses[route] = Response(200, [external])
        self.transport.api.responses[self.prefix + '/issues/1'].body['body'] += '\nBlocked by #4'
        self.enroll()
        with self.assertRaisesRegex(ADPError, 'Initial task prerequisites'):
            PersonalTrack.registration(self.c, (1, 2, 3))
        authority = Authority()
        def reviews(snapshots, *, completed=True, stale=False):
            snapshot = snapshots[0]
            return tuple(authority.sign(snapshots, replace(r, evidence=None,
                completed=completed and r.identity.issue_id == external['node_id'],
                confirmed_dependencies=(Identity(self.rid, external['node_id']),) if r.identity.issue_id == self.personal.plan['issue_id'] else (),
                observed_at=snapshot.observed_at - (400 if stale else 0),
                expires_at=self.now - 1 if stale else self.now + 300)) for r in assessed(snapshot, authority))
        self.c.readiness_authority = authority
        for completed, stale in ((False, False), (True, True)):
            self.c.readiness = SimpleNamespace(reviews=lambda snapshots: reviews(snapshots, completed=completed, stale=stale))
            with self.assertRaisesRegex(ADPError, 'Initial task prerequisites'):
                PersonalTrack.registration(self.c, (1, 2, 3))
        self.c.readiness = SimpleNamespace(reviews=reviews)
        _, token = PersonalTrack.registration(self.c, (1, 2, 3))
        self.now += 1  # Same material judgment with fresh observation/proof times.
        self.assertEqual(PersonalTrack.registration(self.c, (1, 2, 3))[1], token)
        self.track = PersonalTrack.register(self.c, (1, 2, 3), reviewed=token, authorized=True)
        admitted_body = external['body']
        # The admitted external fact is context. Only the current selected
        # disposition can be refreshed; predecessors are never provider input.
        def selected_only(snapshots):
            self.assertEqual([i.number for s in snapshots for i in s.issues], [1])
            return ()
        self.c.readiness = SimpleNamespace(reviews=selected_only)
        get, calls = self.transport.get, []
        def no_target(path, **kw):
            calls.append(path)
            if path == self.prefix + '/issues/4' or path.startswith(self.prefix + '/issues/4/'):
                raise AssertionError('No admitted target refresh')
            return get(path, **kw)
        with patch.object(self.transport, 'get', no_target), patch.object(DependencyPlanner,
                'plan', side_effect=AssertionError('No planner in admitted Scope')):
            packet = self.scope_only()
        self.assertEqual(packet.dependencies, (Identity(self.rid, external['node_id']),))
        self.assertFalse(any('/issues/4' in path for path in calls))
        external['body'] += ' Later work on this externally accepted result.'
        self.c.fresh()
        context = self.c.context('develop')
        self.assertEqual(context['prerequisites']['issues'][0]['body'], admitted_body)
        self.c.observe_work_contract({'context': context, 'request': {'deadline':self.now + 300}})
        raw = self.transport.api.responses[self.prefix + '/issues/1'].body
        raw['state'] = 'closed'
        with self.assertRaises(PersonalBlocked) as closed:self.c.fresh()
        self.assertEqual(closed.exception.reason, 'CURRENT_TASK_CLOSED')
        self.assertEqual(len(self.requests), 1)

    def test_confirmed_inference_uses_admitted_external_completion_without_target_read(self):
        external = self.add_native(4)
        external.update(state='closed', state_reason='completed')
        self.transport.api.responses[self.prefix + '/issues/1'].body['body'] += '\nBlocked by #4'
        self.enroll()
        authority = Authority()
        def reviews(snapshots):
            snapshot = snapshots[0]
            return tuple(authority.sign(snapshots, replace(r, evidence=None,
                confirmed_dependencies=(Identity(self.rid, external['node_id']),) if r.identity.issue_id == self.personal.plan['issue_id'] else (),
                completed=r.identity.issue_id == external['node_id']))
                for r in assessed(snapshot, authority, observed_at=snapshot.observed_at, expires_at=self.now + 600))
        self.c.readiness = SimpleNamespace(reviews=reviews)
        self.c.readiness_authority = authority
        _, token = PersonalTrack.registration(self.c, (1, 2, 3))
        self.track = PersonalTrack.register(self.c, (1, 2, 3), reviewed=token, authorized=True)
        from adp.personal_runner import PersonalCoordinator
        self.c = PersonalCoordinator(self.personal, self.transport, self.c.ci_transport,
            runtime=self.runtime, clock=lambda: self.now)
        self.track = self.c.track
        self.assertIsNone(self.c.readiness_authority)
        get, calls = self.transport.get, []
        def no_target(path, **kw):
            calls.append(path)
            if path == self.prefix + '/issues/4' or path.startswith(self.prefix + '/issues/4/'):
                raise AssertionError('No confirmed target refresh')
            return get(path, **kw)
        with patch.object(self.transport, 'get', no_target), patch.object(DependencyPlanner, 'plan', side_effect=AssertionError('No task planner')):
            packet = self.scope_only()
        self.assertEqual(packet.dependencies, (Identity(self.rid, external['node_id']),))
        self.assertEqual([r['purpose'] for r in self.c.workers.records()], ['original'])
        self.assertFalse(any('/issues/4' in path for path in calls))

    def test_recorded_acceptance_remains_done_when_old_contract_changes(self):
        from adp.discovery import DependencyPlanner
        self.enroll_track()
        snapshot = self.track.current().snapshot
        accepted = next(i for i in snapshot.issues if i.number == 1)
        changed = replace(snapshot, issues=tuple(replace(i, body='Later defect becomes new work',
            labels=('scope:restricted',)) if i.identity == accepted.identity else i for i in snapshot.issues))
        planned = DependencyPlanner(clock=lambda:self.now).plan((changed,), _accepted=(accepted,))
        self.assertEqual(next(c for c in planned.candidates if c.identity == accepted.identity).status, 'DONE')
        missing = DependencyPlanner(clock=lambda:self.now).plan((changed,))
        self.assertNotEqual(next(c for c in missing.candidates if c.identity == accepted.identity).status, 'DONE')
        # A conflicting native number/identity is a boundary error, never a new
        # acceptance fact for a replacement Issue at the same route.
        conflict = replace(changed, issues=tuple(replace(i, identity=replace(i.identity, issue_id='I_conflict'))
            if i.identity == accepted.identity else i for i in changed.issues))
        with self.assertRaisesRegex(ADPError, 'conflicts with its recorded completion'):
            DependencyPlanner(clock=lambda:self.now).plan((conflict,), _accepted=(accepted,))
