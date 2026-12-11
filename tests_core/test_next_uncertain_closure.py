"""Decision-local NEXT proof across native prerequisite closures; no Workers."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from adp.discovery_github import Response
from adp.discovery_schema import digest
from adp.discovery_types import Identity, ReadinessReview, Selection
from adp.errors import ADPError
from adp.personal_enrollment import PersonalChoices
from discovery_fixtures import Authority, pull, issue
from personal_track_fixtures import TrackFixture
import test_current_track as native


class NextUncertainClosureTests(TrackFixture):
    add_native = native.CurrentTrackTests.add_native

    def deps(self, number, rows=None, status=200):
        route = self.prefix+'/issues/'+str(number)+'/dependencies/blocked_by?per_page=100&page=1'
        self.transport.api.responses[route] = Response(status, rows if status == 200 else None)

    def setup_track(self, *, milestone_selection=True, context=()):
        for n in (1,2,3): self.transport.api.responses[self.prefix+'/issues/'+str(n)].body['milestone']={'number':1}
        contexts=tuple(Identity(self.rid,self.transport.api.responses[self.prefix+'/issues/'+str(n)].body['node_id']) for n in context)
        self.enroll_track(selector=Selection(self.rid,milestone=1 if milestone_selection else None,context=contexts)); self.add_native(4)
        _, consent = self.c.invocation('cancel')
        self.c.run(reviewed=consent,authorized=True,operation='cancel')
        self.canonical = self.c.memory.inspect()
        self.retained = {p:p.read_bytes() for p in (self.track.root/'archive').rglob('*') if p.is_file()}
        self.registration = (self.track.root/'registration.json').read_bytes()
        self.accepted_numbers = {3}; self.scope_numbers = set(); self.frozen = False
        self.active_pulls = {}
        self.confirmed = {}
        self.claim_changes = {}
        self.authority = Authority()
        def reviews(snapshots):
            if self.frozen: return self.last_reviews
            snapshot = snapshots[0]; result=[]
            for row in snapshot.issues:
                if row.number in self.accepted_numbers | self.scope_numbers:
                    claim = ReadinessReview(row.identity,'Distinct bounded project work',('Observed acceptance',),
                        ('project:verified-policy',),specification='KNOWN',policy='KNOWN',
                        completed=row.number in self.accepted_numbers,
                        active_prs=self.active_pulls.get(row.number,()),
                        confirmed_dependencies=self.confirmed.get(row.number,()),
                        observed_at=snapshot.observed_at,expires_at=self.now+300)
                    result.append(self.authority.sign(snapshots,replace(claim,**self.claim_changes.get(row.number,{}))))
            self.last_reviews = tuple(result)
            return self.last_reviews
        self.c.readiness = SimpleNamespace(reviews=reviews)
        self.c.readiness_authority = self.authority
        self.three = self.transport.api.responses[self.prefix+'/issues/3'].body
        self.three.update(state='closed',state_reason='completed')
        self.deps(2,[self.three]); self.deps(3,[])

    def current(self):
        return self.track.status()[0]

    def no_later_proposal(self):
        view = self.current(); self.assertIsNone(view['next_issue'])
        self.assertEqual(view['next_blocker']['issue'],2)
        candidate = next(r for r in view['issues'] if r['issue']==4)
        choices = PersonalChoices(4,self.track.root/'windows'/digest(candidate['identity']),
            ('product',),branch='work/issue-4',github_ci=False)
        with self.assertRaises(ADPError): self.track.next_preview(None,choices)
        return view

    def unchanged(self):
        self.assertEqual(self.requests,[])
        self.assertEqual(self.c.memory.inspect(),self.canonical)
        self.assertEqual((self.track.root/'registration.json').read_bytes(),self.registration)
        self.assertTrue(all(p.read_bytes()==body for p,body in self.retained.items()))

    def test_direct_and_transitive_accepted_closure_unknown_defers_actual_preview(self):
        self.setup_track()
        for depth in (1,2):
            with self.subTest(depth=depth):
                target=3
                if depth==2:
                    five=self.add_native(5,milestone=2); five.update(state='closed',state_reason='completed')
                    self.accepted_numbers.add(5); self.deps(3,[five]); self.deps(5,[]); target=5
                # The deeper necessary node is later and outside the issued milestone selector.
                self.assertEqual(self.current()['next_issue'],2)
                self.deps(target,status=502)
                view=self.no_later_proposal()
                self.assertEqual(next(r for r in view['issues'] if r['issue']==target)['m4_status'],'UNKNOWN')
                self.deps(target,[])
                self.assertEqual(self.current()['next_issue'],2)
        self.unchanged()

    def test_independent_known_noncompletion_and_cycle_override_unknown_branch(self):
        self.setup_track(); five=self.add_native(5); six=self.add_native(6)
        self.deps(2,[self.three,five]); self.deps(3,status=502); self.deps(5,[])
        self.assertEqual(self.current()['next_issue'],4)  # Complete nonaccepted #5 is sufficient.
        self.accepted_numbers.update((5,6))
        self.deps(5,[six]); self.deps(6,[five])
        self.assertEqual(self.current()['next_issue'],4)  # Fully observed cycle is sufficient.
        self.deps(6,status=502)
        self.no_later_proposal()  # Neither branch now supplies proof.
        self.deps(6,[five]); self.assertEqual(self.current()['next_issue'],4)
        self.unchanged()

    def test_missing_target_is_unresolved_but_verified_duplicate_is_excluded(self):
        self.setup_track()
        self.deps(2,[issue(99,name='outside/project')])
        self.no_later_proposal()
        self.deps(2,[self.three]); self.assertEqual(self.current()['next_issue'],2)
        identity=next(i.identity for i in self.track.current().snapshot.issues if i.number==3)
        self.scope_numbers.add(2)
        original=self.c.readiness.reviews
        def duplicate(snapshots):
            values=original(snapshots)
            return tuple(self.authority.sign(snapshots,replace(r,duplicate_of=identity,evidence=None)) if r.identity.issue_id.endswith('2') else r for r in values)
        self.c.readiness.reviews=duplicate
        self.assertEqual(self.current()['next_issue'],4)
        self.deps(2,[self.three,issue(99,name='outside/project')])
        self.assertEqual(self.current()['next_issue'],4)  # Qualified own duplicate survives the independent missing branch.
        self.unchanged()

    def test_closed_state_needs_its_own_stability_proof_before_excluding(self):
        self.setup_track(); two=self.transport.api.responses[self.prefix+'/issues/2'].body
        two.update(state='closed',state_reason='not_planned'); self.deps(2,[])
        self.assertEqual(self.current()['next_issue'],4)
        route=self.prefix+'/issues/2'
        opened={**deepcopy(two),'state':'open','state_reason':None}
        self.transport.api.responses[route]=Response(200,opened)
        self.no_later_proposal()  # A conflicting closed witness cannot exclude #2.
        two.update(state='open',state_reason=None)
        self.assertEqual(self.current()['next_issue'],2)
        self.unchanged()

    def test_parent_execution_unknown_and_propagated_own_in_progress(self):
        self.setup_track(); self.deps(2,[])
        child=self.add_native(6,milestone=2); self.scope_numbers.add(2)
        self.transport.api.responses[self.prefix+'/issues/2/sub_issues?per_page=100&page=1']=Response(200,[child])
        pr=pull(10,name=self.name,rid=self.rid)
        self.transport.api.responses[self.prefix+'/pulls?state=all&sort=created&direction=asc&per_page=100&page=1']=Response(200,[pr])
        self.transport.api.responses[self.prefix+'/pulls/10']=Response(200,pr)
        event={'event':'cross-referenced','source':{'issue':{**pr,'pull_request':{}}}}
        timeline=self.prefix+'/issues/2/timeline?per_page=100&page=1'
        self.transport.api.responses[timeline]=Response(200,[event])
        self.assertEqual(self.current()['next_issue'],2)
        self.frozen=True; self.transport.api.responses[timeline]=Response(502,None)
        self.no_later_proposal()  # Missing context can restore the known distinct parent scope.
        self.transport.api.responses[timeline]=Response(200,[event])
        self.assertEqual(self.current()['next_issue'],2)
        self.frozen=False
        self.accepted_numbers.add(4)
        original=self.transport.api.responses[self.prefix+'/issues/1'].body
        original['milestone']={'number':2}  # Settled cancellation stays NOT_ACCEPTED, outside current selection.
        self.assertEqual(self.current()['next_issue'],2)
        self.frozen=True; self.transport.api.responses[timeline]=Response(502,None)
        terminal=self.no_later_proposal()
        self.assertEqual((terminal['status'],terminal['next_blocker']['reason']),('BLOCKED','UNRESOLVED_EXECUTABLE_SCOPE'))
        self.transport.api.responses[timeline]=Response(200,[event])
        self.assertEqual(self.current()['next_issue'],2)
        self.frozen=False; self.accepted_numbers.remove(4); original['milestone']={'number':1}
        self.active_pulls[2]=(next(p.identity for p in self.track.current().snapshot.pulls if p.number==10),)
        self.deps(2,[self.three]); self.deps(3,status=502)
        view=self.current()
        self.assertEqual(next(r for r in view['issues'] if r['issue']==2)['m4_status'],'BLOCKED_DEPENDENCY')
        self.assertEqual(view['next_issue'],4)  # Its independent observed PR still excludes duplicate execution.
        self.deps(2,[self.three,issue(99,name='outside/project')]); self.deps(3,[])
        for changes in ({},{'executable':False,'active_prs':()},{'policy':'UNKNOWN','active_prs':()}):
            self.claim_changes[2]=changes
            self.assertEqual(self.current()['next_issue'],4)
        self.unchanged()

    def test_unavailable_subject_can_restore_completion_but_expired_claim_cannot(self):
        self.setup_track(context=(3,))
        five=self.add_native(5,milestone=2); five.update(state='closed',state_reason='completed')
        six=self.add_native(6,milestone=2)
        five['body']+='\nArchitecture: https://github.com/'+self.name+'/issues/6'
        self.accepted_numbers.add(5); self.deps(3,[five]); self.deps(5,[])
        self.assertEqual(self.current()['next_issue'],2)
        self.frozen=True
        source=self.prefix+'/issues/6'; complete=self.transport.api.responses[source]
        self.transport.api.responses[source]=Response(502,None)
        view=self.no_later_proposal()
        # #3's own complete inputs alone do not prove noncompletion when its
        # authenticated completion can regain applicability after #5's source read.
        self.assertEqual(next(r for r in view['issues'] if r['issue']==3)['m4_status'],'CONTEXT')
        seven=self.add_native(7,milestone=2); self.deps(2,[self.three,seven])
        self.assertEqual(self.current()['next_issue'],4)  # A separate complete nonaccepted sibling suffices.
        get=self.transport.get; inventory=self.prefix+'/issues?state=all&sort=created&direction=asc&per_page=100&page=1'; calls=0
        def metadata_drift(path):
            nonlocal calls
            response=get(path)
            if path==inventory:
                calls+=1
                if calls%2==0:
                    rows=deepcopy(response.body); next(r for r in rows if r['number']==5)['milestone']={'number':1}
                    return Response(200,rows)
            return response
        with patch.object(self.transport,'get',side_effect=metadata_drift), self.assertRaises(ADPError) as refused:
            self.current()
        self.assertEqual(refused.exception.reason,'SELECTOR_OBSERVATION_INCOMPLETE')
        self.deps(2,[self.three]); self.now+=301
        self.assertEqual(self.current()['next_issue'],4)  # Expired claims require new judgment, not restoration.
        self.now-=301; self.transport.api.responses[source]=complete
        self.assertEqual(self.current()['next_issue'],2)
        self.unchanged()

    def test_unqualified_assessment_edge_and_cycle_cannot_prove_exclusion(self):
        self.setup_track(); self.deps(2,[]); self.accepted_numbers.clear(); self.scope_numbers.add(2)
        five=self.add_native(5,milestone=2)
        two=self.transport.api.responses[self.prefix+'/issues/2'].body
        two['body']+='\nArchitecture: https://github.com/'+self.name+'/issues/5'
        self.confirmed[2]=(next(i.identity for i in self.track.current().snapshot.issues if i.number==3),)
        inventory=self.prefix+'/issues?state=all&sort=created&direction=asc&per_page=100&page=1'
        get=self.transport.get
        for cycle in (False,True):
            with self.subTest(cycle=cycle):
                self.deps(3,[two] if cycle else []); five['body']='Governing v1'; self.frozen=False
                self.assertEqual(self.current()['next_issue'],4)
                self.frozen=True; calls=0
                def later(path):
                    nonlocal calls
                    response=get(path)
                    if path==inventory:
                        calls+=1
                        if calls%2==0:
                            rows=deepcopy(response.body); next(r for r in rows if r['number']==5)['body']='Governing v2'
                            return Response(200,rows)
                    return response
                with patch.object(self.transport,'get',side_effect=later): self.no_later_proposal()
                five['body']='Governing v2'
                self.assertEqual(self.current()['next_issue'],2)  # Old assessment/edge no longer applies.
        self.unchanged()

    def test_chosen_root_pending_extra_subject_cannot_publish_next(self):
        self.setup_track(milestone_selection=False); self.deps(2,[])
        five=self.add_native(5); six=self.add_native(6)
        five['body']+='\nArchitecture: https://github.com/'+self.name+'/issues/6'
        self.deps(5,[]); self.accepted_numbers.update((2,5))
        self.confirmed[2]=(next(i.identity for i in self.track.current().snapshot.issues if i.number==5),)
        self.assertEqual(self.current()['next_issue'],4)  # #2 is independently DONE.
        self.frozen=True; route=self.prefix+'/issues/6'; complete=self.transport.api.responses[route]
        self.transport.api.responses[route]=Response(502,None)
        view=self.no_later_proposal()  # Unverified completion loses its extra edge; #2 must not become a positive winner.
        self.assertEqual(view['next_blocker']['reason'],'REQUIRED_CURRENT_SUBJECT_UNAVAILABLE')
        self.transport.api.responses[route]=complete
        self.assertEqual(self.current()['next_issue'],4)
        self.unchanged()

    def test_shared_layered_prerequisites_keep_decisive_leaf_unknown(self):
        self.setup_track()
        layers=[(5+2*n,6+2*n) for n in range(7)]
        rows={}
        for pair in layers:
            for n in pair:
                rows[n]=self.add_native(n,milestone=2)
                rows[n].update(state='closed',state_reason='completed')
                self.accepted_numbers.add(n)
        self.deps(2,[rows[n] for n in layers[0]])
        for depth,pair in enumerate(layers):
            for n in pair: self.deps(n,[rows[v] for v in layers[depth+1]] if depth+1<len(layers) else [])
        self.assertEqual(self.current()['next_issue'],2)
        self.deps(layers[-1][-1],status=502)
        self.no_later_proposal()
        self.deps(layers[-1][-1],[])
        self.assertEqual(self.current()['next_issue'],2)
        self.unchanged()
