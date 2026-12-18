"""Selected meaning survives task admission; synthetic coordinator and forge only."""
from contextlib import contextmanager
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adp.discovery import DependencyPlanner
from adp.discovery_schema import digest
from adp.guard_types import data
from adp.discovery_types import Identity
from adp.errors import ADPError
from adp.personal_storage import PersonalBlocked
from discovery_fixtures import Authority, assessed
from personal_publication_fixtures import PersonalObjectTransport
from personal_track_fixtures import TrackFixture


class SelectedTaskDispositionTests(unittest.TestCase):
    @contextmanager
    def fixture(self):
        f = TrackFixture('runTest'); f.setUp()
        try:
            yield f
        finally:
            f.doCleanups()

    def provider(self, f, transform=lambda r, s: r):
        authority = Authority()
        def reviews(snapshots):
            snapshot = snapshots[0]
            return tuple(authority.sign(snapshots, transform(replace(r, evidence=None), snapshot))
                for r in assessed(snapshot, authority, observed_at=snapshot.observed_at, expires_at=f.now + 600)
                if r.identity.issue_id == f.personal.plan['issue_id'])
        f.c.readiness = SimpleNamespace(reviews=reviews)
        f.c.readiness_authority = authority
        return reviews

    def enroll_with_provider(self, f, transform):
        enroll = f.enroll
        def wrapped(*args, **kw):
            enroll(*args, **kw)
            self.provider(f, transform)
        f.enroll = wrapped

    def roles(self, f):
        return [json.loads(r.prompt.split('\n', 1)[1])['purpose'] for r in f.requests]

    def assert_no_effect(self, f):
        self.assertFalse((f.personal.state / 'publication.json').exists())
        self.assertEqual(f.c.memory.observation()['state']['execution']['actions'], {})

    def test_control_local_review_then_current_selected_conflict_blocks_push(self):
        with self.fixture() as f:
            f.enroll_track()
            _, token = f.c.invocation()
            self.assertEqual(f.c.run(reviewed=token, authorized=True)['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
            self.assertEqual(self.roles(f), ['original', 'develop', 'candidate', 'code'])
            self.assert_no_effect(f)
            from adp.network_git import GitHubTarget
            p = f.personal.plan
            target = GitHubTarget(f.rid, p['repository']['node_id'], 17, *f.name.split('/'), p['feature']['branch'])
            f.http = PersonalObjectTransport(f, f.store, target)
            pub = f.reconnect_publisher()
            proposal = pub.preview()
            before = list(f.http.server.mutations)
            self.provider(f, lambda r, s: replace(r, conflicts=('Selected specification and policy conflict',)))
            with self.assertRaises(PersonalBlocked) as refused:
                f.publish(proposal['approval'], publisher=pub)
            self.assertEqual(refused.exception.reason, 'CURRENT_READINESS_REASSESSMENT_REQUIRED')
            self.assertEqual(f.http.server.mutations, before)
            self.assertNotIn(target.ref, f.http.server.refs())
            self.assertEqual(self.roles(f), ['original', 'develop', 'candidate', 'code'])

    def test_unresolved_inferences_refuse_actual_preparation_after_scope(self):
        for text in ('Blocked by #2', 'Depends on #999', 'Duplicate of #999', 'Superseded by #999'):
            with self.subTest(text=text), self.fixture() as f:
                f.transport.api.responses[f.prefix + '/issues/1'].body['body'] += '\n' + text
                f.enroll_track()
                calls = []
                get = f.transport.get
                def no_target(path, **kw):
                    calls.append(path)
                    if any(path == f.prefix + '/issues/' + str(n) or path.startswith(f.prefix + '/issues/' + str(n) + '/') for n in (2, 999)):
                        raise AssertionError('No target fetch in a task')
                    return get(path, **kw)
                with patch.object(f.transport, 'get', no_target), patch.object(DependencyPlanner, 'plan', side_effect=AssertionError('No task planner')):
                    _, token = f.c.invocation()
                    with self.assertRaises(ADPError) as refused:
                        f.c.run(reviewed=token, authorized=True)
                self.assertEqual(str(refused.exception), 'Actual TicketPreparer refused the original admission')
                self.assertEqual(self.roles(f), ['original'])
                self.assertFalse((f.personal.state / 'prepared-track.json').exists())
                self.assert_no_effect(f)
                self.assertFalse(any('/issues/999' in path or '/issues/2/' in path or path == f.prefix + '/issues/2' for path in calls))

    def test_permitted_pre_scope_edit_keeps_inference_unresolved(self):
        with self.fixture() as f:
            f.enroll_track()
            f.transport.api.responses[f.prefix + '/issues/1'].body['body'] += '\nBlocked by #2'
            f.c.fresh(_reconcile=True)
            self.assertIn('Blocked by #2', f.c.contract_issue().body)
            calls, get = [], f.transport.get
            def no_target(path, **kw):
                calls.append(path)
                if path == f.prefix + '/issues/2' or path.startswith(f.prefix + '/issues/2/'):
                    raise AssertionError('No target fetch after permitted edit')
                return get(path, **kw)
            with patch.object(f.transport, 'get', no_target), patch.object(DependencyPlanner, 'plan', side_effect=AssertionError('No task planner')):
                with self.assertRaises(ADPError) as refused:
                    f.scope_only()
            self.assertEqual(str(refused.exception), 'Actual TicketPreparer refused the original admission')
            self.assertFalse((f.personal.state / 'prepared-track.json').exists())
            self.assertFalse(any('/issues/2' in path for path in calls))
            self.assertEqual(self.roles(f), ['original'])
            self.assert_no_effect(f)

    def test_current_signed_adverse_selected_review_refuses_before_worker(self):
        for disposition in ({'conflicts': ('Selected specification and policy conflict',)},
                {'specification': 'UNKNOWN'}, {'policy': 'DENIED'}, {'executable': False}):
            with self.subTest(disposition=disposition), self.fixture() as f:
                self.enroll_with_provider(f, lambda r, s: replace(r, **disposition))
                with self.assertRaises(PersonalBlocked) as refused:
                    f.enroll_track()
                self.assertEqual(refused.exception.reason, 'CURRENT_READINESS_REASSESSMENT_REQUIRED')
                self.assertEqual(self.roles(f), [])
                self.assert_no_effect(f)

    def test_explicit_dismissal_and_related_mentions_preserve_preparation(self):
        for text, dismiss, ready in (('Related to #999', False, True), ('Blocked by #999', True, True),
                ('Blocked by #999', False, False)):
            with self.subTest(text=text, dismiss=dismiss), self.fixture() as f:
                f.transport.api.responses[f.prefix + '/issues/1'].body['body'] += '\n' + text
                def disposition(r, snapshot):
                    issue = next(i for i in snapshot.issues if i.identity == r.identity)
                    return replace(r, dismissed_inferences=tuple(digest(edge) for edge in issue.relations)
                        if dismiss else ('0' * 64,))
                self.enroll_with_provider(f, disposition)
                f.enroll_track()
                if ready:
                    packet = f.scope_only()
                    self.assertEqual(packet.identity.issue_id, f.personal.plan['issue_id'])
                    if dismiss:
                        from adp.personal_runner import PersonalCoordinator
                        cold = PersonalCoordinator(f.personal, f.transport, f.c.ci_transport, runtime=f.runtime, clock=lambda: f.now)
                        self.assertIsNone(cold.readiness_authority)
                        cold.fresh()
                        from adp.personal_track_preparation import selected_admission
                        self.assertEqual(selected_admission(cold.track)['identity']['issue_id'], f.personal.plan['issue_id'])
                else:
                    with self.assertRaisesRegex(ADPError, '^Actual TicketPreparer refused the original admission$'):
                        f.scope_only()
                self.assertEqual(self.roles(f), ['original'])
                self.assert_no_effect(f)

    def test_unavailable_or_unauthenticated_rows_never_become_worker_facts(self):
        for kind in ('unsigned', 'expired', 'changed-subject', 'unrelated', 'authority-unavailable'):
            with self.subTest(kind=kind), self.fixture() as f:
                enroll = f.enroll
                def wrapped(*args, **kw):
                    enroll(*args, **kw)
                    authority, unrelated, returned = Authority(), [], []
                    def rows(snapshots):
                        snapshot = snapshots[0]
                        review = assessed(snapshot, authority, observed_at=snapshot.observed_at,
                            expires_at=f.now + 600, conflicts=('Unverified claim',))[0]
                        if kind == 'unsigned': review = replace(review, evidence=None)
                        elif kind == 'expired': review = authority.sign(snapshots, replace(review, evidence=None,
                            observed_at=f.now - 200, expires_at=f.now - 100))
                        elif kind == 'changed-subject': review = replace(review, scope='Unseen changed meaning')
                        elif kind == 'unrelated':
                            # This is an authentic unrelated judgment, not a
                            # corrupted selected signature with a foreign id.
                            if any(i.number == 2 for i in snapshot.issues):
                                unrelated[:] = [r for r in assessed(snapshot, authority, observed_at=snapshot.observed_at,
                                    expires_at=f.now + 600) if r.identity.issue_id ==
                                        f.transport.api.responses[f.prefix + '/issues/2'].body['node_id']]
                            review = unrelated[0]
                            self.assertTrue(authority.verify(review.evidence, purpose='discovery/readiness', subject=review.evidence.subject))
                        returned[:] = [review]
                        return (review,)
                    f.returned_reviews = returned
                    f.c.readiness = SimpleNamespace(reviews=rows)
                    f.c.readiness_authority = None if kind == 'authority-unavailable' else authority
                f.enroll = wrapped
                f.enroll_track()
                # Legacy H11 admissions retained raw provider rows. They must
                # not gain authority when presented from the old record either.
                legacy = f.track.admission()
                legacy.pop('readiness_review_version', None)
                legacy['readiness_reviews'] = [data(r) for r in f.returned_reviews]
                with patch.object(f.track, 'admission', return_value=legacy):
                    packet = f.scope_only()
                self.assertEqual(packet.identity.issue_id, f.personal.plan['issue_id'])
                worker = f.c.worker(f.c.record()['original_review'])
                self.assertEqual(worker['context']['track_preparation']['readiness_reviews'], [])
                self.assertEqual(self.roles(f), ['original'])
                self.assert_no_effect(f)

    def test_current_conflict_after_scope_blocks_developer(self):
        with self.fixture() as f:
            f.enroll_track(); f.scope_only()
            self.provider(f, lambda r, s: replace(r, conflicts=('Selected specification and policy conflict',)))
            with self.assertRaises(PersonalBlocked) as refused:
                _, token = f.c.invocation()
                f.c.run(reviewed=token, authorized=True)
            self.assertEqual(refused.exception.reason, 'CURRENT_READINESS_REASSESSMENT_REQUIRED')
            self.assertEqual(self.roles(f), ['original'])
            self.assert_no_effect(f)

    def test_new_confirmation_stops_at_existing_track_boundary(self):
        with self.fixture() as f:
            f.enroll_track()
            self.provider(f, lambda r, s: replace(r, confirmed_dependencies=(Identity(f.rid, 'I_new_target'),)))
            with self.assertRaises(PersonalBlocked) as refused:
                f.c.fresh()
            self.assertEqual(refused.exception.reason, 'WORK_CONTRACT_CHANGED')
            self.assertEqual(self.roles(f), [])
            self.assert_no_effect(f)

    def test_pre_correction_ready_packet_cannot_resume_unresolved_work(self):
        with self.fixture() as f:
            f.transport.api.responses[f.prefix + '/issues/1'].body['body'] += '\nBlocked by #2'
            f.enroll_track()
            from adp import personal_track_preparation as preparation
            derive = preparation.admitted_task
            def old_ready(*args, **kw):
                view = derive(*args, **kw)
                candidate = replace(view.candidates[0], status='READY', reasons=('Selected scope over admitted task',))
                return replace(view, candidates=(candidate,))
            with patch.object(preparation, 'admitted_task', old_ready):
                f.scope_only()  # Genuine immutable packet under the old rule.
            self.assertTrue((f.personal.state / 'prepared-track.json').exists())
            with self.assertRaises(PersonalBlocked) as refused:
                _, token = f.c.invocation()
                f.c.run(reviewed=token, authorized=True)
            self.assertEqual(refused.exception.reason, 'CURRENT_READINESS_REASSESSMENT_REQUIRED')
            self.assertEqual(self.roles(f), ['original'])
            self.assert_no_effect(f)

    def test_legacy_current_signed_adverse_admission_survives_missing_provider_row(self):
        with self.fixture() as f:
            self.enroll_with_provider(f, lambda r, s: replace(r, conflicts=('Selected specification and policy conflict',)))
            from adp.personal_runner import PersonalCoordinator
            # Reproduce the old registration rule; preserve the real signed
            # claim and immutable admission rather than fabricating a signature.
            with patch.object(PersonalCoordinator, 'selected_readiness', return_value=None):
                f.enroll_track()
            legacy = f.track.admission()
            legacy.pop('readiness_review_version', None)
            f.c.readiness = SimpleNamespace(reviews=lambda snapshots: ())
            with patch.object(f.track, 'admission', return_value=legacy):
                with self.assertRaises(PersonalBlocked) as refused:
                    _, token = f.c.invocation()
                    f.c.run(reviewed=token, authorized=True)
            self.assertEqual(refused.exception.reason, 'CURRENT_READINESS_REASSESSMENT_REQUIRED')
            self.assertEqual(self.roles(f), [])
            self.assert_no_effect(f)
            self.provider(f)  # A genuinely current positive resolves the old adverse disposition.
            with patch.object(f.track, 'admission', return_value=legacy):
                self.assertEqual(f.scope_only().identity.issue_id, f.personal.plan['issue_id'])
            self.assertEqual(self.roles(f), ['original'])
            self.assert_no_effect(f)
