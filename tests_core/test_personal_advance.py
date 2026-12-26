"""Finite actual coordinator/CLI boundaries; controlled Worker/GitHub responses."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.extend((str(Path(__file__).resolve().parents[1]/'tests'),str(Path(__file__).resolve().parents[1]/'tests_m7')))
from adp.cli import parser
from adp.errors import ADPError
from adp.guard_types import data
from adp.personal_product import PersonalProduct
from adp.personal_product_review import ProductCoordinator
from adp.personal_publication import PersonalPublication
from adp.personal_report import PersonalReport
from adp.personal_runner import AdvanceSelection
from adp.personal_track import PersonalTrack
from adp.network_git import GitHubTarget
from personal_fixtures import NativePersonalReads
from personal_track_fixtures import TrackFixture,TrackTransport
from personal_product_fixtures import ProductFixture


class SelectionTests(unittest.TestCase):
    def test_optional_backup_failure_does_not_invalidate_actual_owning_lease(self):
        import tempfile
        from adp import backup
        from adp.execution_memory import invocation_lock
        from adp.memory import Memory
        from adp.network_git import GitHubCAS
        from adp.schema import key
        from test_backup import ExportTransport
        with tempfile.TemporaryDirectory(prefix='adp-advance-backup-') as root:
            memory=Memory(Path(root)/'namespace','fixture:backup',ref='refs/heads/adp/current',author=('Fixture','fixture@example.org'))
            memory.initialize(authorized=True);memory.claim('explicit-fixture-owner');memory.add_task('original','a'*40)
            http=ExportTransport(failure=OSError('Explicit synthetic optional transport uncertainty'))
            service=GitHubCAS(http.target,http)
            with invocation_lock(memory.control,memory=memory) as lease:
                view=memory._owning_view();before=memory.observation()
                result=backup.export(memory,'owner/project',{'repository_id':memory.repository_id,'issue_id':'original'},
                    'PR_OPEN',service,lambda:True)
                self.assertEqual(result['status'],'BACKUP_FAILED');self.assertTrue(result['unconfirmed_transport'])
                self.assertEqual(memory.observation(),before);self.assertIs(memory._owning_view(),view)
                self.assertFalse(view['invalid']);self.assertIs(view['lease'],lease)
                self.assertFalse(list(memory.control.glob('network-stop-*.json')))
                self.assertEqual(len(http.calls),1);self.assertTrue(service.unconfirmed_contexts())
                memory.set_revision('original','b'*40)  # Actual next canonical transition, same owner/lease.
                current=memory.observation()
                self.assertNotEqual(current['checkpoint'],before['checkpoint'])
                self.assertEqual(current['tasks'][key('original')]['source_revision'],'b'*40)
                self.assertIs(memory._owning_view(),view);self.assertFalse(view['invalid'])

    def test_explicit_selection_and_both_cli_routes_preserve_original_window(self):
        value=AdvanceSelection(('RUN',))
        self.assertFalse(value.authorize_memory);self.assertFalse(value.confirm_acceptance)
        self.assertIsNone(value.next_choices)
        for bad in (replace(value,operations=('RUN','RUN')),replace(value,operations=('READY',)),
                    replace(value,confirm_rules=1),replace(value,confirm_acceptance=True),
                    replace(value,next_reviewed='unpaired')):
            with self.assertRaises(ADPError):bad.values()
        for family in ('personal','codex'):
            args=parser().parse_args([family,'advance-preview','--repo','/tmp/source','--remote','origin',
                '--directory','/tmp/private',*(['--personal'] if family=='codex' else [])])
            self.assertFalse(hasattr(args,'seconds'));self.assertEqual(args.allow_operation,[])
            self.assertEqual(args.enroll_command,'advance-preview')


class AdvanceFixture(TrackFixture):
    def start(self, numbers=(1,2,3)):
        self.choices=replace(self.choices,seconds=3600,checks=('unit',) if self.choices.github_ci else (),
            accept_native_job_records=self.choices.github_ci is True)
        self.enroll_track(numbers)
        plan=self.personal.plan
        target=GitHubTarget(self.rid,plan['repository']['node_id'],17,*self.name.split('/'),plan['feature']['branch'])
        self.http=TrackTransport(self,self.store,target)
        from adp.discovery_schema import typed
        from adp.discovery_types import Identity
        self.http_by_identity[typed(Identity,self.personal.intent['original']['identity'])]=self.http
        self.c=ProductCoordinator(self.personal,self.transport,NativePersonalReads(self),runtime=self.runtime,clock=lambda:self.now)
        self.track=self.c.track
        owners=[]
        def authorize():
            active=[obj for obj in owners if getattr(obj,'_dispatching',False) or getattr(obj,'_writing',None) is not None]
            self.assertEqual(len(active),1,'Synthetic port must call the actual sole dispatching writer')
            return active[0].write_authorized()
        for owner in (PersonalPublication, PersonalProduct, PersonalReport):
            def bind(obj, *args, _init=owner.__init__, **kwargs):
                _init(obj, *args, **kwargs)
                owners.append(obj)
                obj.transport.authorize_write = authorize
            self.enterContext(patch.object(owner, '__init__', bind))
        return AdvanceSelection(('RUN','PUSH','PR','CI','REVIEW'),'REVIEW',
            'Original task implementation','Implement the admitted task. Refs #1',
            authorize_memory=True,assume_quiescence=True,confirm_rules=True,accept_native=True)

    def advance(self, choices):
        proposed=self.c.advance_preview(choices,transport=self.http)
        try:
            return self.c.advance(choices,reviewed=proposed['approval'],authorized=True,transport=self.http)
        except ADPError as error:
            from adp.runtime_limits import causal_details
            print('ADVANCE_REFUSAL',getattr(error,'reason',None),causal_details(error),file=sys.stderr,flush=True)
            raise

    def tearDown(self):
        import os,shutil
        destination=os.environ.get('ADP_CURRENT_ADVANCE_EVIDENCE_DIRECTORY')
        if destination and self.base.exists() and not Path(destination).exists():
            shutil.copytree(self.base,destination)
        super().tearDown()

    def capture_ci(self):
        """Retain the actual pre-accounting result even on a closing refusal."""
        from adp.discovery_schema import digest
        from adp.personal_storage import read_private
        original=PersonalProduct.conclude_ci;receipts=[]
        def capture(flow,entry,result):
            identifier=entry['reservation']['requirement']
            evidence={'result':deepcopy(result),'entry':deepcopy(entry)}
            try:evidence['before']=deepcopy(self.c.memory.inspect()['state']['progress_guard']['requirements'][identifier])
            except (ADPError,OSError) as error:evidence['before_unavailable']=type(error).__name__
            if result.get('gate') is not None:
                try:evidence['receipt']=read_private(self.personal.state/'product-checks'/(digest(result['gate']['request'])+'.json'))
                except (ADPError,OSError) as error:evidence['receipt_unavailable']=type(error).__name__
            try:
                return original(flow,entry,result)
            finally:
                try:evidence['after']=deepcopy(self.c.memory.inspect()['state']['progress_guard']['requirements'][identifier])
                except (ADPError,OSError) as error:evidence['after_unavailable']=type(error).__name__
                receipts.append(evidence)
                print('ACTUAL_CI_ACCOUNTING',json.dumps(evidence,sort_keys=True),flush=True)
        patch.object(PersonalProduct,'conclude_ci',capture).start()
        from adp.project_validation import ProjectValidation
        import traceback
        original_unknown=ProjectValidation._unknown
        def retain_unknown(validation,request,reason):
            cause=sys.exception()
            if cause is not None:
                print('ACTUAL_PROJECT_OBSERVATION_REFUSAL',json.dumps({'reason':reason,'type':type(cause).__name__,
                    'message':str(cause)[:512],'frames':[{'file':Path(f.filename).name,'function':f.name,'line':f.lineno}
                        for f in traceback.extract_tb(cause.__traceback__)[-8:]]},sort_keys=True),flush=True)
            return original_unknown(validation,request,reason)
        patch.object(ProjectValidation,'_unknown',retain_unknown).start()
        return receipts


class AdvanceTests(AdvanceFixture):
    def test_actual_single_lease_five_roles_and_separate_readiness_acceptance_report(self):
        ci_receipts=self.capture_ci()
        choices=self.start();before=self.c.memory.inspect()
        # Current GitHub requirements can evolve before the unused Scope
        # judgment without replacing setup or expanding paths/limits.
        original=self.transport.api.responses[self.prefix+'/issues/1'].body
        original['body'] += ' Clarified acceptance within the same admitted paths.'
        proposed=self.c.advance_preview(choices,transport=self.http)
        self.assertEqual(proposed['result']['original']['body'],original['body'])
        original['updated_at']='2026-12-07T10:00:00Z'
        unrelated=self.transport.api.responses[self.prefix+'/issues/3'].body
        unrelated['body'] += ' Future task clarification.'
        self.assertEqual(self.c.advance_preview(choices,transport=self.http)['approval'],proposed['approval'])
        original['body'] += ' Another current requirement.'
        with self.assertRaises(ADPError):
            self.c.advance(choices,reviewed=proposed['approval'],authorized=True,transport=self.http)
        self.assertEqual(self.requests,[])
        original['body']=original['body'].replace(' Another current requirement.','')
        self.assertEqual(self.c.memory.inspect(),before);self.assertEqual(self.requests,[])
        self.assertEqual(proposed['result']['window'],self.personal.plan['window'])
        self.assertEqual(proposed['result']['window']['expires_at'],4600)
        # Keep the actual CI validator and its deadline independent of host
        # filesystem latency while processing the controlled native responses.
        observe_ci = PersonalProduct.observe_ci
        request = self.http.request
        def controlled_ci(owner, *args, **kwargs):
            clock = time.monotonic()
            def timed_request(*operands, **options):
                nonlocal clock
                answer = request(*operands, **options)
                clock += .05
                return answer
            with patch('time.monotonic', side_effect=lambda: clock), patch.object(self.http, 'request', timed_request):
                return observe_ci(owner, *args, **kwargs)
        with patch.object(PersonalProduct, 'observe_ci', controlled_ci):
            result=self.c.advance(choices,reviewed=proposed['approval'],authorized=True,transport=self.http)
        self.assertEqual(result['status'],'PRODUCT_REVIEWED',result)
        self.assertEqual(len(self.requests),5)
        self.assertEqual(len({o.context_id for o in self.observed.values() if o.context_id}),5)
        self.assertTrue(all(w['phase']=='ACCOUNTED' for w in self.c.workers.records()))
        self.assertEqual([x['stage'] for x in result['stages']],['RUN','PUSH','PR','CI','REVIEW'])
        state=self.c.memory.inspect();requests=len(self.requests);effects=deepcopy(self.http.effects)
        for n in range(12):
            original['updated_at']='2026-12-07T11:00:'+str(n).zfill(2)+'Z'
            self.c.fresh()
            self.assertEqual(len(self.requests),requests)
            self.assertEqual(self.c.memory.inspect(),state)
        self.http.rules=[{'type':'required_linear_history'}]
        changed=self.advance(choices)
        self.assertEqual(changed['status'],'POLICY_REASSESSMENT_REQUIRED',changed)
        self.assertEqual(self.c.memory.inspect(),state);self.assertEqual(len(self.requests),requests)
        self.assertEqual(self.http.effects,effects)
        self.http.rules=[]
        # A ready manual proposal really has a token. It is still a waiting
        # boundary, not delegated authority to create a MERGE intent.
        self.all_pulls[0]['draft']=False
        manual=replace(choices,operations=('MERGE',),stop_after='MERGE')
        state=self.c.memory.inspect();run=deepcopy(self.c.record())
        intents=(self.personal.state/'product.json').read_bytes();effects=deepcopy(self.http.effects)
        with patch.object(PersonalProduct,'intent',side_effect=AssertionError('Manual MERGE intent forbidden')):
            waiting=self.advance(manual)
        self.assertEqual(waiting['status'],'WAITING_HUMAN_APPROVAL',waiting)
        self.assertIsNotNone(waiting['result']['approval'])
        self.assertEqual(self.c.memory.inspect(),state);self.assertEqual(self.c.record(),run)
        self.assertEqual((self.personal.state/'product.json').read_bytes(),intents)
        self.assertEqual(self.http.effects,effects);self.assertEqual(len(self.requests),requests)
        print('ACTUAL_MANUAL_MERGE_WAITING',json.dumps({'status':waiting['status'],
            'proposal_has_token':waiting['result']['approval'] is not None,
            'before_checkpoint':state['checkpoint'],'after_checkpoint':self.c.memory.inspect()['checkpoint'],
            'worker_count':requests,'put_count':sum(m=='PUT' for m,_,_ in self.http.effects),
            'ci_charge':run['observations'],'product_history_unchanged':True},sort_keys=True),flush=True)
        self.all_pulls[0]['draft']=True
        later=replace(choices,operations=('MERGE','COMPLETE','REPORT'),stop_after='REPORT',delegate_merge=True,accept_envelope=True)
        waiting=self.advance(later)
        self.assertEqual(waiting['status'],'WAITING_HUMAN_APPROVAL')
        self.assertFalse(any(m=='PUT' for m,_,_ in self.http.effects))
        self.all_pulls[0]['draft']=False  # Actual separate synthetic project actor.
        merged=self.advance(later)
        self.assertEqual(merged['status'],'AWAITING_ACCEPTANCE',merged)
        self.assertFalse(self.track.completion_path(next(i for i,o in self.track.originals.items() if o.issue.number==1)).exists())
        actual=replace(later,completion_reviewed=merged['result']['approval'],confirm_acceptance=True)
        completed=self.advance(actual)
        self.assertEqual(completed['status'],'REPORTED',completed)
        self.assertEqual(len(self.requests),5)
        self.assertEqual([m for m,_,_ in self.http.effects],['POST','PUT','POST'])
        self.assertEqual(len(self.all_comments),1)
        # A new current delegation observes the settled original; no duplicate effects.
        again=self.advance(actual)
        self.assertEqual(again['status'],'REPORTED',again)
        self.assertEqual([m for m,_,_ in self.http.effects],['POST','PUT','POST'])
        # NEXT has separate current native base and successor scope decisions.
        original_personal=self.personal
        old_memory=self.c.memory
        original_id=next(i for i,o in self.track.originals.items() if o.issue.number==1)
        receipt=self.track.accepted(original_id,transport=self.http,runtime=self.runtime)
        print('ACTUAL_ORDINARY_BEFORE_NEXT',json.dumps({'source':receipt['source'],'merge':receipt['merge'],
            'workers':len(self.requests),'ci_charges':self.c.record()['observations'],
            'premerge_ci':ci_receipts[-1],'comment_count':len(self.all_comments),
            'pull_count':len(self.all_pulls),'effects':[m for m,_,_ in self.http.effects]},sort_keys=True),flush=True)
        successor=self.next_choices(2)
        next_selected=replace(actual,operations=('NEXT',),stop_after='NEXT',confirm_acceptance=False,
            completion_reviewed=None,next_choices=successor)
        before=old_memory.inspect();workers=len(self.requests)
        with self.assertRaisesRegex(ADPError,'Synchronize'):
            self.advance(next_selected)
        self.assertEqual(old_memory.inspect(),before);self.assertEqual(len(self.requests),workers)
        self.synchronize(receipt['merge'])  # Explicit separate project actor; engine never fetches.
        from network_fixtures import gv
        self.assertEqual(gv(self.a,'rev-parse','HEAD'),receipt['merge'])
        self.assertEqual(gv(self.store,'rev-parse','refs/heads/trunk'),receipt['merge'])
        before=old_memory.inspect()
        try:proposed=self.advance(next_selected)
        except BaseException as error:
            after=old_memory.inspect()
            print('ACTUAL_NEXT_ADMISSION_REFUSAL',json.dumps({'type':type(error).__name__,'predicate':str(error),
                'original_default_head':original_personal.plan['checkout']['head'],
                'current_default_head':gv(self.a,'rev-parse','HEAD'),'native_base':receipt['merge'],
                'feature_source':self.c.revision(),'before_checkpoint':before['checkpoint'],
                'after_checkpoint':after['checkpoint'],'canonical_unchanged':before==after,
                'workers_before':workers,'workers_after':len(self.requests)},sort_keys=True),flush=True)
            raise
        self.assertEqual(proposed['status'],'NEXT_PROPOSED',proposed)
        next_selected=replace(next_selected,next_reviewed=proposed['result']['approval'],
            setup_approved=proposed['result']['setup_approval'])
        advanced=self.advance(next_selected)
        self.assertEqual(advanced['status'],'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED',advanced)
        from adp.personal_storage import load_state
        child=load_state(Path(advanced['directory']))
        self.assertEqual(child.plan['issue'],2)
        self.assertEqual(child.plan['checkout']['head'],receipt['merge'])
        self.assertIsNone(old_memory.inspect()['state']['owner'])
        self.assertIsNotNone(child.memory().inspect()['state']['owner'])
        self.assertEqual(len(self.requests),workers)
        self.assertEqual(len(self.all_comments),1);self.assertEqual(len(self.all_pulls),1)
        self.assertEqual(original_personal.intent['approval'],self.personal.intent['approval'])
        # Cold successor qualification reuses the actual accepted receipt as
        # current context, without launching a successor Worker.
        cold=ProductCoordinator(child,self.transport,NativePersonalReads(self),runtime=self.runtime,clock=lambda:self.now)
        # The static discovery fixture still names the old default commit;
        # that mismatch must refuse before new admission, preserving history.
        with self.assertRaisesRegex(ADPError,'native base differs'):
            cold.fresh()
        material=cold.track.admission()['completions']
        self.assertEqual(len(material),1)
        from adp.network_git import GitHubCAS
        from adp.personal_product_http import PersonalProjectRead
        p=child.plan
        target=GitHubTarget(self.rid,p['repository']['node_id'],17,*self.name.split('/'),p['feature']['branch'])
        native=TrackTransport(self,self.store,target)
        service=GitHubCAS(target,native);service.bind_control(cold.memory.control)
        cold.transport=PersonalProjectRead(service)
        current=cold.fresh()
        material=cold.track.admission()['completions']
        self.assertEqual(len(material),1)
        self.assertEqual(material[0]['source'],receipt['source'])
        self.assertEqual(len(self.requests),workers)
        import os,shutil
        destination=os.environ.get('ADP_CURRENT_ADVANCE_EVIDENCE_DIRECTORY')
        if destination:shutil.copytree(self.base,destination)

    def test_missing_or_changed_delegation_and_pending_intents_never_launch(self):
        choices=self.start();proposed=self.c.advance_preview(choices,transport=self.http)
        state=self.c.memory.inspect()
        with self.assertRaisesRegex(ADPError,'Separately approve'):
            self.c.advance(choices,reviewed=proposed['approval'],authorized=False,transport=self.http)
        with self.assertRaisesRegex(ADPError,'changed under'):
            self.c.advance(replace(choices,stop_after='MERGE'),reviewed=proposed['approval'],authorized=True,transport=self.http)
        self.assertEqual(self.c.memory.inspect(),state);self.assertEqual(self.requests,[])
        self.assertEqual(self.http.effects,[])
        # No missing stage permission is inferred from the requested milestone.
        none=self.advance(replace(choices,operations=()))
        self.assertEqual(none['status'],'NOT_DELEGATED');self.assertEqual(self.requests,[])
        self.c.initialize_run()
        with patch.object(self.c.workers,'finish',side_effect=OSError('Controlled interruption before original accounting')):
            with self.assertRaisesRegex(OSError,'original accounting'):
                self.c.workers.execute('original',self.c.context('original'),self.a)
        worker=self.c.workers.records()[0];self.assertEqual(worker['phase'],'STOPPED')
        state=self.c.memory.inspect();requests=len(self.requests)
        pending=self.advance(choices)
        self.assertEqual(pending['status'],'RECONCILIATION_REQUIRED',pending)
        self.assertEqual(pending['result']['requests'],[worker['request']['id']])
        self.assertEqual(self.c.memory.inspect(),state);self.assertEqual(len(self.requests),requests)

    def test_ordinary_current_window_expires_without_renewal_or_new_worker(self):
        choices=self.start();proposed=self.c.advance_preview(choices,transport=self.http)
        state=self.c.memory.inspect();self.now=4600
        with self.assertRaisesRegex(ADPError,'expired'):
            self.c.advance(choices,reviewed=proposed['approval'],authorized=True,transport=self.http)
        self.assertEqual(self.c.memory.inspect(),state);self.assertEqual(self.requests,[])
        self.assertEqual(self.personal.plan['window']['expires_at'],4600)


class InterruptionTests(ProductFixture):
    def test_exact_private_ci_and_merge_prefixes_stop_before_replacement_proposals(self):
        self.choices=replace(self.choices,seconds=3600,checks=('unit',),accept_native_job_records=True)
        f=self.product_ready();self.create_pr()
        selected=AdvanceSelection(('CI','REVIEW','MERGE'),'MERGE',authorize_memory=True,
            assume_quiescence=True,confirm_rules=True,accept_native=True,delegate_merge=True,accept_envelope=True)
        original=f.execution_preview('CI',accept_native=True)
        before=self.c.memory.inspect();requests=len(self.requests)
        with patch.object(f,'_execute_selected',side_effect=OSError('Controlled private CI prefix')):
            with self.assertRaisesRegex(OSError,'private CI prefix'):
                f.execute('CI',reviewed=original['approval'],authorized=True,accept_native=True)
        self.assertEqual(self.c.memory.inspect(),before)
        proposed=self.c.advance_preview(selected,transport=self.http)
        with patch.object(PersonalProduct,'execution_preview',side_effect=AssertionError('Replacement proposal forbidden')):
            result=self.c.advance(selected,reviewed=proposed['approval'],authorized=True,transport=self.http)
        self.assertEqual(result['status'],'RECONCILIATION_REQUIRED',result)
        self.assertEqual(result['result']['executions'][0]['approval'],original['approval'])
        self.assertEqual(result['result']['executions'][0]['phase'],'PREPARED')
        self.assertEqual(self.c.memory.inspect(),before);self.assertEqual(len(self.requests),requests)
        # Separately selected manual recovery uses the actual original token;
        # no Worker or external request was dispatched by that PREPARED prefix.
        f=self.reconnect_product()
        result=f.execute('CI',reviewed=original['approval'],authorized=True,accept_native=True)
        self.assertEqual(result['status'],'PASS',result)
        self.product=f;self.execute_product('REVIEW')
        self.http.pulls[0]['draft']=False
        original=f.proposed('MERGE',method='merge',delegate=True)
        actual_live=PersonalProduct.live
        def interrupted(obj,*args,**kwargs):
            if obj.active is not None and obj.active['view']['operation']=='MERGE':
                raise OSError('Controlled private MERGE prefix')
            return actual_live(obj,*args,**kwargs)
        with patch.object(PersonalProduct,'live',interrupted):
            with self.assertRaisesRegex(OSError,'private MERGE prefix'):
                self.merge_product(original)
        state=self.c.memory.inspect();requests=len(self.requests);effects=deepcopy(self.http.effects)
        intent=f.record()['intents'][-1]
        self.assertNotIn(intent['action'],state['state']['execution']['actions'])
        proposed=self.c.advance_preview(selected,transport=self.http)
        with patch.object(PersonalProduct,'proposed',side_effect=AssertionError('Replacement effect proposal forbidden')):
            result=self.c.advance(selected,reviewed=proposed['approval'],authorized=True,transport=self.http)
        self.assertEqual(result['status'],'RECONCILIATION_REQUIRED',result)
        self.assertEqual(result['result']['executions'][0]['approval'],original['approval'])
        self.assertEqual(result['result']['executions'][0]['phase'],'PRIVATE_INTENT')
        self.assertEqual(self.c.memory.inspect(),state);self.assertEqual(len(self.requests),requests)
        self.assertEqual(self.http.effects,effects)
