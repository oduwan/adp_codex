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
from adp.discovery_github import Response
from adp.discovery_schema import digest
from adp.discovery_types import Selection
from adp.personal_track import PersonalTrack
from adp.personal_enrollment import PersonalChoices
from adp.personal_product import PersonalProduct
from adp.personal_storage import PersonalBlocked
from adp.guard_types import data
from adp.errors import ADPError
from adp.discovery_types import ReadinessReview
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
        self.enroll_track()
        external = self.add_native(4)
        external['state'], external['state_reason'] = 'closed', 'completed'
        route = self.prefix + '/issues/1/dependencies/blocked_by?per_page=100&page=1'
        self.transport.api.responses[route] = Response(200, [external])
        # Reconcile current contract before the original bounded Scope judgment.
        with self.assertRaises(PersonalBlocked) as missing:
            self.c.fresh(_reconcile=True)
        self.assertEqual(missing.exception.reason, 'EXTERNAL_PREREQUISITE_ASSESSMENT_REQUIRED')
        authority = Authority()
        def reviews(snapshots):
            snapshot = snapshots[0]
            # Synthetic verifier stands for documented project acceptance. This
            # test does not claim that closure or an actual live project passed.
            return tuple(authority.sign(snapshots, replace(r, evidence=None, completed=r.identity.issue_id == external['node_id'], observed_at=snapshot.observed_at, expires_at=self.now + 300))
                for r in assessed(snapshot, authority))
        self.c.readiness = SimpleNamespace(reviews=reviews)
        self.c.readiness_authority = authority
        observation = self.c.fresh(_reconcile=True)
        self.assertEqual(len(self.c.track.prerequisites(observation)), 1)
        self.assertNotIn(external['node_id'], [i.issue_id for i in self.track.originals])
        self.assertFalse((self.track.root / 'accepted').exists())
        packet = self.scope_only()
        self.assertEqual(len(packet.dependencies), 1)
        worker = self.c.worker(self.c.record()['original_review'])
        self.assertTrue(worker['context']['track_preparation']['readiness_reviews'][0]['completed'])
        self.assertEqual(len(self.requests), 1)
        admitted_body = external['body']
        external['body'] += ' Current externally accepted prerequisite revision.'
        self.c.fresh()
        current_context = self.c.context('develop')
        current_dependencies = current_context['prerequisites']
        self.assertEqual(current_dependencies['admitted_scope_applicability'], 'HISTORICAL_WITNESS_NOT_CURRENT_ACCEPTANCE')
        self.assertEqual(current_dependencies['current_native'][0]['contract']['body'], external['body'])
        self.assertTrue(current_dependencies['readiness_reviews'][0]['completed'])
        self.assertEqual(worker['context']['track_preparation']['snapshot']['issues'][-1]['body'], admitted_body)
        unchanged = self.c.memory.inspect()
        external['body'] += ' Another actual required condition.'
        # Real fresh acceptance is requalified, but the prior role operands must
        # not be retargeted to this newly accepted native contract.
        with self.assertRaisesRegex(ADPError, 'prerequisite context changed'):
            self.c.observe_work_contract({'context':current_context,
                'request':{'deadline':self.now + 300}})
        self.assertEqual(self.c.memory.inspect(), unchanged)
        self.assertEqual(len(self.requests), 1)
        external['body'] = admitted_body
        self.c.fresh()
        # A current authenticated adverse assessment must override the current
        # prepared positive without removing the retained Scope result.
        def adverse(snapshots):
            snapshot = snapshots[0]
            return tuple(authority.sign(snapshots, replace(r, evidence=None,
                executable=r.identity.issue_id != self.personal.plan['issue_id'],
                completed=r.identity.issue_id == external['node_id'], observed_at=snapshot.observed_at, expires_at=self.now + 300))
                for r in assessed(snapshot, authority))
        self.c.readiness = SimpleNamespace(reviews=adverse)
        status = self.track.status()[0]
        self.assertEqual(next(r for r in status['issues'] if r['issue'] == 1)['m4_status'], 'CONTEXT')
        with self.assertRaises(PersonalBlocked) as rejected:
            self.c.fresh()
        self.assertEqual(rejected.exception.reason, 'CURRENT_READINESS_REASSESSMENT_REQUIRED')
        self.c.readiness = SimpleNamespace(reviews=reviews)
        capture = {}
        dependencies = self.track.publication_prerequisites(_capture=capture)
        self.assertEqual(capture[dependencies[0]]['kind'], 'EXTERNAL_READINESS')
        self.assertTrue(self.track.qualify_external(dependencies[0], capture[dependencies[0]]))
        # Selector-only metadata on a prerequisite is not a task dispatch input.
        external.pop('milestone')
        from adp.personal_publication import read_originals
        observed = []
        read_originals(self.transport, self.rid, self.name, (self.prefix + '/issues/1', self.prefix + '/issues/4'),
            clock=lambda: self.now, request_limit=128, _issues=observed, required_fields=('milestone',))
        self.assertFalse(observed[1].milestone_observed)
        before_completion = deepcopy(self.transport.api.responses[self.prefix + '/issues/1'].body)
        self.transport.api.responses[self.prefix + '/issues/1'].body['state'] = 'closed'
        self.c.readiness = SimpleNamespace(reviews=lambda snapshots: tuple(authority.sign(snapshots, replace(r,
            evidence=None, completed=r.identity.issue_id in (external['node_id'], self.personal.plan['issue_id']),
            observed_at=snapshots[0].observed_at, expires_at=self.now + 300)) for r in assessed(snapshots[0], authority)))
        self.assertEqual(len(self.track.publication_prerequisites()), 1)
        with self.assertRaises(PersonalBlocked) as closed:
            self.c.fresh()
        self.assertEqual(closed.exception.reason, 'CURRENT_TASK_CLOSED')
        self.transport.api.responses[self.prefix + '/issues/1'].body.update(before_completion)
        external['body'] += ' Changed product acceptance.'
        self.c.readiness = SimpleNamespace(reviews=lambda snapshots: tuple(typed(ReadinessReview, r) for r in worker['context']['track_preparation']['readiness_reviews']))
        with self.assertRaises(PersonalBlocked) as stale:
            self.c.fresh()
        self.assertEqual(stale.exception.reason, 'EXTERNAL_PREREQUISITE_ASSESSMENT_REQUIRED')

    def test_current_replacement_acceptance_keeps_real_prior_adp_history(self):
        self.choices = replace(self.choices, governing_labels=('scope:restricted',))
        self.enroll_track()
        accepted = self.merged()  # One real M1/M2/native-protocol controlled sequence.
        previous = self.c.track
        identity = next(i for i, o in previous.originals.items() if o.issue.number == 1)
        immutable_receipt = previous.completion_path(identity).read_bytes()
        old_workers = {p.name: p.read_bytes() for p in (self.personal.state / 'workers').glob('*.json')}
        requests = len(self.requests)
        original = self.transport.api.responses[self.prefix + '/issues/1'].body
        original['labels'] = ['scope:restricted']
        authority = Authority()
        def reviews(snapshots, *, governed=True, completed=True):
            snapshot = snapshots[0]
            return tuple(authority.sign(snapshots, replace(r, evidence=None,
                completed=completed and r.identity == identity,
                governing_labels=('scope:restricted',) if governed else (),
                observed_at=snapshot.observed_at, expires_at=self.now + 300)) for r in assessed(snapshot, authority))
        self.c.readiness = SimpleNamespace(reviews=reviews)
        self.c.readiness_authority = authority
        state = self.c.track.status(transport=self.http)[0]
        self.assertEqual(state['next_issue'], 2)
        self.synchronize(accepted['merge'])
        self.advance(2)  # Existing exact setup/handoff; no successor Worker.
        self.c.readiness = SimpleNamespace(reviews=reviews)
        self.c.readiness_authority = authority
        capture = {}
        self.c.fresh()
        dependencies = self.c.track.publication_prerequisites(_capture=capture)
        self.assertEqual(dependencies, (identity,))
        self.assertEqual(capture[identity]['kind'], 'EXTERNAL_READINESS')
        self.assertEqual(previous.completion_path(identity).read_bytes(), immutable_receipt)
        self.assertEqual({p.name: p.read_bytes() for p in (previous.personal.state / 'workers').glob('*.json')}, old_workers)
        self.assertEqual(len(self.requests), requests)
        # A newly signed proof that omits an admitted governing field is still
        # insufficient to replace the old inapplicable result.
        self.c.readiness = SimpleNamespace(reviews=lambda snapshots: reviews(snapshots, governed=False))
        with self.assertRaises(PersonalBlocked) as omitted:
            self.c.track.publication_prerequisites()
        self.assertEqual(omitted.exception.reason, 'WORK_CONTRACT_CHANGED')
        self.c.readiness = SimpleNamespace(reviews=lambda snapshots: reviews(snapshots, completed=False))
        with self.assertRaises(PersonalBlocked) as adverse:
            self.c.track.publication_prerequisites()
        self.assertEqual(adverse.exception.reason, 'CURRENT_PREREQUISITE_REASSESSMENT_REQUIRED')
        self.c.readiness = SimpleNamespace(reviews=reviews)
        frozen = self.c.track.current(task=2).snapshot
        stale = reviews((frozen,))
        original['labels'] = []
        self.c.readiness = SimpleNamespace(reviews=lambda snapshots: stale)
        # The old accepted contract is applicable again after this edit; change
        # acceptance too so neither old history nor stale replacement can pass.
        original['body'] += ' New unresolved acceptance.'
        with self.assertRaises(PersonalBlocked) as changed:
            self.c.track.publication_prerequisites()
        self.assertEqual(changed.exception.reason, 'WORK_CONTRACT_CHANGED')
        self.assertEqual(len(self.requests), requests)
        self.assertEqual(previous.completion_path(identity).read_bytes(), immutable_receipt)
        import os, shutil
        destination = os.environ.get('ADP_TRACK_EVIDENCE_DIRECTORY')
        if destination:
            shutil.copytree(self.base, destination)
