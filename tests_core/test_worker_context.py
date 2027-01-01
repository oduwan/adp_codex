"""Role-visible material and real personal boundaries; external ports synthetic."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.extend((str(Path(__file__).resolve().parents[1]/'tests'),
                 str(Path(__file__).resolve().parents[1]/'tests_m7')))
from discovery_fixtures import discover, issue
from personal_fixtures import PersonalFixture
from personal_track_fixtures import TrackFixture
import test_personal_execution as previous
from test_config import snapshot
from adp.discovery_schema import digest, typed, work_contract
from adp.discovery_types import Identity, Issue, ReadinessReview
from adp.errors import ADPError
from adp.guard_types import data, Outcome
from adp.personal_track_preparation import ContextAuthority, review_material, reviewed_identities, semantic_bundle, unsigned_policy
from adp.personal_workers import model_context, prompt, PersonalWorkers, PROMPT_VERSION
from adp.policy import PolicyProvider
from adp.policy_types import Rules, SourceClaim, SourceKind


def context(purpose='original'):
    native, _ = discover([issue(n, body='Complete original acceptance é '+str(n)) for n in (1,2,3)])
    original=data(native.issues[0])
    rules=Rules(checks=('unit',),reviews=1)
    sources=[data(SourceClaim(kind,reference,'a'*64,rules,100,200)) for kind,reference in (
        (SourceKind.OPERATOR,'operator:scope'),(SourceKind.GOVERNANCE,'git:HEAD:AGENTS.md'))]
    value={'prompt_version':5,'development_protocol':2,'purpose':purpose,'repository_id':native.repository.id,
        'original':original,'governance':[{'path':'AGENTS.md','object':'b'*40,'content':'COMPLETE GOVERNANCE é\n'}],
        'paths':['product'],'feature_branch':'work/task','revision':'a'*40,'prescribed_checks':['unit'],
        'check_knowledge':'PRESENT','branch_rules':[{'required':['unit']}],
        'scope_limit':'Only complete original scope','evidence_limit':'UNKNOWN is not PASS',
        'commit_message':'Task 1','commit_body':'Refs #1','supported_operations':'Only bounded local operations',
        'local_validation':'Developer local readiness, not independent review',
        'track_preparation':{'schema_version':2,'selected':original['identity'],'snapshot':data(native),
            'readiness_review_version':1,'readiness_reviews':[],
            'contract_policy':{'governing_labels':[], 'governing_assignees':False},
            'originals':[{'issue':deepcopy(original)}],
            'scope':{'allowed_paths':['product'],'checks':['unit'],'dependencies':[],'goal':'Complete original'},
            'proposal':{'parts':['complete original'],'changes':[]},'policy_sources':sources,
            'policy_snapshot':{'documents':[],'diagnostics':[]},'completion_observations':[],
            'judgment':'Assess original and actual prerequisite dispositions'}}
    if purpose!='original':
        value.pop('track_preparation')
        value.update(feedback=[],project_gates=[])
    if purpose=='develop':value['development_attempt']={'kind':'INITIAL','predecessor':None,'finding':None}
    if purpose in ('candidate','code','product'):
        value.update(developer='d'*64,developer_local_result={'outcome':'PASS','approved':False,'summary':'Actual local report'},
            diff='EXACT DIFF é\n',index_digest='e'*64)
    if purpose=='product':
        value.update(criterion='complete original',pull={'number':7,'node_id':'PR_7'},validation_binding='f'*64,
            actual_post_pr_evidence={'status':'PASS','provenance':'exact-SHA actual #21 fixture'},original_relation_delta=[],
            source_base='b'*40,prior_code_review={'request_id':'c'*64,'revision':'a'*40,'purpose':'code',
                'result':{'outcome':'PASS','approved':True,'criteria':['code'],'summary':'Synthetic prior judgment'},
                'receipt':'runtime:synthetic:prior','binding':'d'*64})
    return value


class RoleProjectionTests(unittest.TestCase):
    def test_role_material_original_governance_diff_and_current_ci_are_lossless(self):
        for purpose in ('original','develop','candidate','code','product'):
            with self.subTest(purpose=purpose):
                full=context(purpose);before=deepcopy(full);visible=model_context(purpose,full)
                self.assertEqual(full,before)
                self.assertEqual(visible['original'],full['original'])
                self.assertEqual(visible['governance'],full['governance'])
                self.assertEqual(visible['local_validation'],full['local_validation'])
                self.assertEqual(json.loads(prompt(purpose,full).split('\n',1)[1]),visible)
                if purpose!='original':self.assertNotIn('commit_message',visible)
                if purpose in ('candidate','code','product'):
                    if purpose=='product':self.assertNotIn('diff',visible)
                    else:self.assertEqual(visible['diff'],full['diff'])
                    self.assertEqual(visible['developer_local_result'],full['developer_local_result'])
                if purpose=='product':self.assertEqual(visible['actual_post_pr_evidence'],full['actual_post_pr_evidence'])

    def test_unrelated_inventory_is_retained_locally_but_does_not_inflate_scope_input(self):
        full=context();original=prompt('original',full)
        for n in range(20,40):
            other=deepcopy(full['original']);other.update(number=n,body='UNRELATED_'*500,
                identity={**other['identity'],'issue_id':'other'+str(n)})
            full['track_preparation']['snapshot']['issues'].append(other)
        self.assertEqual(prompt('original',full),original)
        self.assertEqual(len(full['track_preparation']['snapshot']['issues']),23)
        self.assertNotIn('UNRELATED_',original)

    def test_native_chain_related_ambiguity_foreign_and_unknown_dispositions_remain_visible(self):
        full=context();bundle=full['track_preparation'];rows=bundle['snapshot']['issues'];name=bundle['snapshot']['repository']['name']
        def relation(number,confidence='NATIVE',repository=name,kind='BLOCKED_BY'):
            return {'kind':kind,'confidence':confidence,'source':'synthetic native fixture',
                'target':{'repository':repository,'number':number,'issue_id':rows[number-1]['identity']['issue_id']}}
        full['original']['relations']=[relation(2),relation(3,kind='DUPLICATE')]
        rows[0]=deepcopy(full['original']);rows[1]['relations']=[relation(3),relation(1,repository='foreign/project')]
        bundle['originals']=[{'issue':deepcopy(i)} for i in rows[:2]]
        bundle['scope']['dependencies']=[rows[1]['identity']]
        visible=review_material(full)['native_prerequisites']
        # The direct prerequisite retains its own native, foreign and ambiguous
        # edges, but those edges do not confer Scope authority over Issue 3.
        self.assertEqual(visible['issues'],[rows[1]])
        self.assertEqual(visible['issues'][0]['relations'][1]['target']['repository'],'foreign/project')
        self.assertFalse(visible['completion_observations'])
        bundle['completion_observations'] = [{'identity': x['identity']} for x in rows[1:]]
        self.assertEqual(review_material(full)['native_prerequisites']['completion_observations'],
                         bundle['completion_observations'][:1])
        self.assertEqual(reviewed_identities(full),{typed(Identity,i['identity']) for i in rows[:2]})
        self.assertIn('DUPLICATE',prompt('original',full))
        # A visible related Issue is not automatically a reviewed prerequisite.
        full['original']['relations']=[relation(3,kind='DUPLICATE'),relation(2,confidence='TENTATIVE')]
        rows[0]=deepcopy(full['original'])
        bundle['originals']=[{'issue':deepcopy(full['original'])}]
        bundle['scope']['dependencies']=[]
        self.assertEqual(review_material(full)['native_prerequisites']['issues'],[])
        self.assertEqual(review_material(full)['native_prerequisites']['completion_observations'],[])
        self.assertEqual(reviewed_identities(full),{typed(Identity,full['original']['identity'])})
        self.assertIn('TENTATIVE',prompt('original',full))

    def test_equal_rules_share_one_interpretation_without_losing_source_provenance(self):
        full=context();sources=full['track_preparation']['policy_sources'];material=review_material(full)['policy']
        self.assertEqual(len(material['interpretations']),1)
        reconstructed=[{**{k:v for k,v in s.items() if k!='interpretation'},
            'rules':material['interpretations'][s['interpretation']]} for s in material['sources']]
        self.assertEqual(reconstructed,sources)
        sources[-1]['rules']['reviews']=2
        self.assertEqual(len(review_material(full)['policy']['interpretations']),2)

    def test_distinct_findings_and_exact_latest_correction_target_survive_deduplication(self):
        full=context('develop');a={'outcome':'FAIL','summary':'Actual failed unit check'};b={'outcome':'UNKNOWN','summary':'Unresolved other check'}
        full['feedback']=[a,b,deepcopy(a)];full['project_gates']=[deepcopy(a),{'status':'PASS','check':'other'}]
        full['development_attempt']={'kind':'CORRECTION','predecessor':'d'*64,'finding':digest(a)}
        visible=model_context('develop',full)
        self.assertEqual(visible['feedback'],[b,a]);self.assertEqual(visible['development_attempt'],full['development_attempt'])
        self.assertEqual(digest(visible['feedback'][-1]),visible['development_attempt']['finding'])
        self.assertEqual(visible['project_gates'],[{'status':'PASS','check':'other'}])
        self.assertIn('Actual failed unit check',prompt('develop',full))

    def test_explicit_prompt_version_refuses_old_unknown_or_foreign_role_without_rewriting(self):
        full=context();before=deepcopy(full)
        for version in (None,2,3,4,12,True):
            bad=deepcopy(full)
            if version is None:bad.pop('prompt_version')
            else:bad['prompt_version']=version
            with self.subTest(version=version),self.assertRaisesRegex(ADPError,'prompt version'):
                prompt('original',bad)
        for key,version in (('schema_version',None),('schema_version',1),('schema_version',2.0),
                            ('readiness_review_version',None),('readiness_review_version',True),
                            ('readiness_review_version',1.0),('readiness_reviews',None)):
            bad=deepcopy(full)
            if version is None:bad['track_preparation'].pop(key)
            else:bad['track_preparation'][key]=version
            with self.subTest(key=key,version=version),self.assertRaisesRegex(ADPError,'Track preparation format'):
                prompt('original',bad)
        with self.assertRaises(ADPError):prompt('code',full)
        self.assertEqual(full,before)

    def test_accounting_material_is_unaccepted_and_unknown_not_new_authority(self):
        full=context();episode={'historical_terminal':'PERMANENT_STOP_UNSAFE_OVERDUE_ACCOUNTING',
            'worker_timeliness':'UNKNOWN','source_acceptance':'UNACCEPTED','candidate_source':{'tracked_diff':'EXACT ORIGINAL DIFF'}}
        full['accounting_episode']=episode
        self.assertEqual(model_context('original',full)['accounting_episode'],episode)
        self.assertIn('UNACCEPTED',prompt('original',full))
        full['track_preparation']['originals'][0]['issue']['body']='substituted scope'
        with self.assertRaisesRegex(ADPError,'representations differ'):prompt('original',full)


class WorkerContextEntryTests(PersonalFixture):
    enroll=previous.PersonalExecutionTests.enroll
    dispatch=previous.PersonalExecutionTests.dispatch

    def test_required_material_over_limit_refuses_before_new_request_or_reservation(self):
        self.enroll();self.c.initialize_run();full=deepcopy(self.c.context('original'))
        full['original']['body']='REQUIRED é ACCEPTANCE\n'*2000
        self.assertGreater(len(prompt('original',full).encode()),32768)
        before=snapshot(self.base);state=self.c.memory.inspect()
        with self.assertRaisesRegex(ADPError,'Narrow the actual task'):
            self.c.workers.execute('original',full,self.a)
        self.assertEqual(self.requests,[]);self.assertEqual(self.c.memory.inspect(),state)
        self.assertEqual(snapshot(self.base),before)

    def test_actual_correction_contains_recorded_failed_check_and_reaches_independent_review(self):
        self.enroll();actual=self.runtime.dispatch;captured=[]
        def dispatch(request):
            observed=actual(request);material=json.loads(request.prompt.split('\n',1)[1])
            if material['purpose']=='develop':
                captured.append(material)
                if len(captured)==1:
                    failed=subprocess.run([sys.executable,'-B','-c','assert False, "CONTROLLED_FAILED_CHECK"'],
                        cwd=request.workspace,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=10,check=False)
                    self.assertEqual(failed.returncode,1)
                    observed=replace(observed,result=replace(observed.result,outcome=Outcome.FAIL,
                        summary=failed.stdout.decode()[-700:]))
                    self.observed[request.id]=observed
            return observed
        with patch.object(self.runtime,'dispatch',side_effect=dispatch):
            _,token=self.c.invocation();result=self.c.run(reviewed=token,authorized=True)
        self.assertEqual(result['status'],'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual([m['development_attempt']['kind'] for m in captured],['INITIAL','CORRECTION'])
        self.assertIn('CONTROLLED_FAILED_CHECK',json.dumps(captured[-1]['feedback']))
        self.assertEqual(digest(captured[-1]['feedback'][-1]),captured[-1]['development_attempt']['finding'])
        self.assertEqual([json.loads(r.prompt.split('\n',1)[1])['purpose'] for r in self.requests],
            ['original','develop','develop','candidate','code'])
        history = self.c.status()['workers']
        developers = [w for w in history if w['role'] == 'develop']
        self.assertEqual(developers[0]['projection'], 'HISTORICAL')
        self.assertEqual([w['verdict']['outcome'] for w in developers], ['FAIL', 'PASS'])
        self.assertTrue(all(w['accounting'] == 'ACCOUNTED' for w in developers))


class WorkerContextTrackTests(TrackFixture):
    def test_actual_accepted_predecessor_next_scope_preparation_is_ready(self):
        # Actual first-ticket lifecycle is prerequisite setup for the changed
        # positive preparation path, not a genuine/runtime macro qualification.
        self.enroll_track();completed=self.merged()
        self.settle_report()
        self.synchronize(completed['merge']);self.advance(2)
        evidence=ContextAuthority.evidence;attested=[]
        def capture(authority,purpose,payload):
            result=evidence(authority,purpose,payload)
            if purpose=='discovery/readiness':attested.append(payload.identity)
            return result
        with patch.object(ContextAuthority,'evidence',capture):
            packet=self.scope_only()
        by_number={o.issue.number:i for i,o in self.c.track.originals.items()}
        self.assertEqual(packet.identity,by_number[2])
        self.assertEqual(set(attested),{by_number[2]})
        self.assertNotIn(by_number[3],attested)
        worker=self.c.original_approval();visible=model_context('original',worker['context'])
        material=visible['track_preparation']['native_prerequisites']
        self.assertEqual([x['number'] for x in material['issues']],[1])
        self.assertEqual([typed(Identity,x['identity']) for x in material['completion_observations']],[by_number[1]])
        self.assertEqual(worker['request']['prompt'], self.requests[-1].prompt)
        self.assertEqual(json.loads(self.requests[-1].prompt.split('\n', 1)[1]), visible)
        self.assertEqual(material['issues'], [completed['original']['issue']])
        self.assertEqual(material['completion_observations'], self.track.admission()['completions'])
        self.assertEqual(material['completion_observations'][0]['source'], completed['source'])
        self.assertEqual(len(self.requests),6)
        self.assertEqual(worker['phase'],'ACCOUNTED')

    def test_actual_five_role_inputs_preserve_review_binding_and_current_ci(self):
        """Only the independent selection reaches Scope. All five real requests must keep their exact prompt."""
        captured=[];execute=PersonalWorkers.execute
        def observe(workers,purpose,full,workspace,**kwargs):
            rendered=prompt(purpose,full);visible=json.loads(rendered.split('\n',1)[1])
            self.assertEqual(visible['original'],json.loads(json.dumps(work_contract(typed(Issue, full['original']), **full['contract_policy']))));self.assertEqual(visible['governance'],full['governance'])
            if purpose=='original':
                bundle = full['track_preparation']
                self.assertEqual(bundle['selected'], selected['identity'])
                self.assertEqual(full['original'], selected)
                self.assertEqual([o['issue'] for o in bundle['originals']], [selected])
                self.assertEqual(bundle['scope']['dependencies'], [])
                self.assertNotIn('snapshot',visible['track_preparation'])
                self.assertEqual(visible['track_preparation']['native_prerequisites']['issues'],[])
                self.assertEqual(visible['track_preparation']['native_prerequisites']['completion_observations'], [])
            if purpose in ('candidate','code'):self.assertEqual(visible['diff'],full['diff'])
            if purpose=='product':
                self.assertNotIn('diff',visible)
                self.assertTrue(full['diff'])
            if purpose=='product':self.assertEqual(visible['actual_post_pr_evidence'],full['actual_post_pr_evidence'])
            result=execute(workers,purpose,full,workspace,**kwargs)
            self.assertEqual(result['request']['prompt'],rendered)
            self.assertEqual(self.requests[-1].prompt, rendered)
            captured.append((purpose,len(rendered.encode())))
            return result
        with patch.object(PersonalWorkers,'execute',observe):
            self.enroll_track()
            selected = self.personal.intent['original']
            self.assertEqual(selected['number'], 1)
            self.assertEqual({o.issue.number for o in self.track.originals.values()}, {1, 2, 3})
            self.local_and_publish();self.create_pr()
            self.assertEqual(self.execute_product('CI',accept_native=True)['status'],'PASS')
            self.assertEqual(self.execute_product('REVIEW')['status'],'PRODUCT_REVIEWED')
        self.assertEqual([x[0] for x in captured],['original','develop','candidate','code','product'])
        self.assertEqual(len(self.requests),5)
        print('ACTUAL_ROLE_PROMPT_BYTES',json.dumps(captured),flush=True)

    def test_actual_semantic_authority_refuses_unseen_future_or_changed_worker_material(self):
        self.enroll_track();self.scope_only();bundle=semantic_bundle(self.track);worker=self.c.original_approval()
        adapter,source,claims=unsigned_policy(self.c);policy=PolicyProvider(adapter,authority=self.c.authority,clock=self.c.clock)
        policy.sources=tuple(self.c.authority.source(policy,claim,source) for claim in claims)
        authority=ContextAuthority(self.track,worker,bundle,policy)
        future=next(i for i in self.track.originals if i!=typed(Identity,bundle['selected']))
        scope=bundle['scope'];review=ReadinessReview(future,'Complete future',('unseen',),(),completed=True)
        before=self.c.memory.inspect();requests=len(self.requests)
        with self.assertRaisesRegex(ADPError,'Unreviewed future original'):
            authority.evidence('discovery/readiness',review)
        self.assertFalse(authority.receipts)
        # Even a retained completion label does not expand the actually shown
        # semantic subject. This pure subject negative cannot issue a proof.
        authority.bundle={**bundle,'completion_observations':[{'identity':data(future)}]}
        with self.assertRaisesRegex(ADPError,'Unreviewed future original'):
            authority.subject('discovery/readiness',review)
        altered=deepcopy(worker);altered['context']['original']['body']='foreign meaning'
        authority=ContextAuthority(self.track,altered,bundle,policy)
        with self.assertRaisesRegex(ADPError,'Actual original Reviewer differs'):
            authority.evidence('discovery/readiness',review)
        self.assertEqual(self.c.memory.inspect(),before);self.assertEqual(len(self.requests),requests)
