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
        with self.assertRaisesRegex(Exception, 'Personal plan changed'):
            self.track.next_preview(product, choices, approved=proposal['setup_approval'])
        newer = self.track.next_preview(product, choices)
        self.assertNotEqual(newer['approval'], proposal['approval'])
        with self.assertRaises(Exception):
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
        external['body'] += ' Changed product acceptance.'
        self.c.readiness = SimpleNamespace(reviews=lambda snapshots: tuple(__import__('adp.discovery_schema', fromlist=['typed']).typed(
            __import__('adp.discovery_types', fromlist=['ReadinessReview']).ReadinessReview, r) for r in worker['context']['track_preparation']['readiness_reviews']))
        with self.assertRaises(PersonalBlocked) as stale:
            self.c.fresh()
        self.assertEqual(stale.exception.reason, 'EXTERNAL_PREREQUISITE_ASSESSMENT_REQUIRED')
