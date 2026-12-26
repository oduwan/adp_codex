"""Actual M1/export/route predicates; only GitHub responses are synthetic."""
import base64
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adp import backup
from adp.errors import ADPError
from adp.memory import Memory
from adp.network_git import GitHubCAS, GitHubTarget, REF_QUERY, UPDATE_REFS_MUTATION
from adp.network_http import Response, NetworkTransportError
from adp.network_http_child import validate_request
from adp.runtime_limits import capture_measurements
from adp.schema import decode, key
from test_canonical_memory import files


class ExportTransport:
    """Controlled native responses, no live GitHub or external process."""
    def __init__(self, *, absent=False, failure=None, target=None):
        self.target=target or GitHubTarget('fixture:backup','NODE',123,'owner','project',backup.BRANCH)
        self.calls=[];self.content=None;self.absent=absent;self.failure=failure
        self.authorize_write=None
        self.metadata={'id':self.target.database_id,'node_id':self.target.node_id,'full_name':self.target.owner+'/'+self.target.name,'permissions':{'push':True},'default_branch':'main'}
    def bind_repository(self,node,database):
        if (node,database)!=(self.target.node_id,self.target.database_id):raise AssertionError('Different recipient')
    def request(self,method,path,body,*,seconds):
        validate_request(method,path,body,seconds)
        if method=='PUT' or body and body.get('query')==UPDATE_REFS_MUTATION:
            assert self.authorize_write() is True
        self.calls.append((method,path,body))
        if self.failure:raise self.failure
        if path==self.target.api:
            value=self.metadata
        elif path=='/graphql':
            if body['query']==UPDATE_REFS_MUTATION:
                update=body['variables']['input']['refUpdates'][0]
                assert update=={'name':'refs/heads/adp/backup','beforeOid':'0'*40,'afterOid':'a'*40,'force':False}
                self.absent=False
                value={'data':{'updateRefs':{'clientMutationId':body['variables']['input']['clientMutationId']}}}
            else:
                assert body['query']==REF_QUERY
                branch=body['variables']['ref'].removeprefix('refs/heads/')
                item=None if self.absent and branch==backup.BRANCH else {'name':branch,'prefix':'refs/heads/',
                     'target':{'__typename':'Commit','oid':'a'*40}}
                value={'data':{'node':{'databaseId':self.target.database_id,'id':self.target.node_id,'nameWithOwner':self.target.owner+'/'+self.target.name,'ref':item}}}
        elif method=='PUT':
            self.content=body['content'];raw=base64.b64decode(self.content)
            sha=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()
            self.sha=sha;value={'content':{'sha':sha},'commit':{'sha':'b'*40}}
        elif self.content is None:return Response(404,b'{}')
        else:value={'type':'file','sha':self.sha,'encoding':'base64','content':self.content[:24]+'\n'+self.content[24:]+'\n'}
        return Response(200,json.dumps(value).encode())


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='adp-d3-backup-');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.m=Memory(self.root/'namespace','fixture:backup',ref='refs/heads/adp/current',author=('Fixture','fixture@example.com'))
        self.m.initialize(authorized=True);self.m.claim('fixture-owner');self.m.add_task('issue-1','a'*40)
        self.target=GitHubTarget(self.m.repository_id,'NODE',123,'owner','project',backup.BRANCH)
    def run_export(self,transport,authorize=lambda:True):
        service=GitHubCAS(self.target,transport)
        result=backup.export(self.m,'owner/project',{'repository_id':self.m.repository_id,'issue_id':'issue-1'},
                             'PR_OPEN',service,authorize)
        return result,service
    def test_disabled_selection_and_personal_export_do_no_observation_or_network(self):
        self.assertIsNone(backup.selection(False,None,'owner/project'))
        with self.assertRaises(ADPError):backup.selection(False,'owner/project','owner/project')
        c=SimpleNamespace(personal=SimpleNamespace(plan={'backup_repository':None}))
        self.assertIsNone(backup.personal(c,'PR_OPEN'))
        before=files(self.root);backup.milestone(c,{},'TICKET_COMPLETE');self.assertEqual(files(self.root),before)

    def test_bounded_export_ack_observe_no_canonical_change_or_private_disclosure(self):
        secret='ghp_'+'z'*36
        (self.m.control/'private-secret').write_text(secret)
        transport=ExportTransport();before=files(self.root)
        with capture_measurements() as capture:
            result,service=self.run_export(transport)
        self.assertEqual(result['status'],'BACKUP_EXPORTED')
        self.assertEqual(files(self.root),before)
        projected=decode(base64.b64decode(transport.content))
        self.assertEqual(projected['checkpoint'],self.m.inspect()['checkpoint'])
        self.assertNotIn(secret,base64.b64decode(transport.content).decode())
        self.assertNotIn('owner',projected['state']);self.assertNotIn('execution',projected['state'])
        self.assertEqual(projected['tasks'][key('issue-1')]['source_revision'],'a'*40)
        self.assertEqual([m for m,p,b in transport.calls].count('PUT'),1)
        row=list(capture['rows'])[-1]
        self.assertEqual((row['request_attempts'],row['transport_calls']),(6,6))
        self.assertEqual(row['name'],'backup.export')
        self.assertGreater(row['operation_remaining_seconds'],0)
    def test_absent_branch_uses_one_expected_absent_native_cas_without_local_repo(self):
        transport=ExportTransport(absent=True);before=files(self.root)
        result,_=self.run_export(transport)
        self.assertEqual(result['status'],'BACKUP_EXPORTED');self.assertEqual(files(self.root),before)
        self.assertEqual(len(transport.calls),9)
        self.assertEqual(sum(b is not None and b.get('query')==UPDATE_REFS_MUTATION for _,_,b in transport.calls),1)
    def test_actual_default_branch_collision_and_changed_default_refuse_before_mutation(self):
        for drift in (False,True):
            with self.subTest(drift=drift):
                transport=ExportTransport();request=transport.request;observations=0
                def current(method,path,body,*,seconds):
                    nonlocal observations
                    if path==self.target.api:
                        observations+=1
                        if not drift or observations==2:transport.metadata['default_branch']=backup.BRANCH
                    return request(method,path,body,seconds=seconds)
                transport.request=current
                before=files(self.root);result,_=self.run_export(transport)
                self.assertEqual(result['status'],'BACKUP_FAILED')
                self.assertFalse(any(m=='PUT' or b and b.get('query')==UPDATE_REFS_MUTATION for m,_,b in transport.calls))
                self.assertEqual(files(self.root),before)
    def test_network_failure_warns_and_never_retries_or_changes_m1(self):
        transport=ExportTransport(failure=NetworkTransportError('Synthetic confirmed stop',reason='RESPONSE_UNVERIFIED'))
        before=files(self.root);result,service=self.run_export(transport)
        self.assertEqual(result['status'],'BACKUP_FAILED');self.assertEqual(len(transport.calls),1)
        self.assertEqual(files(self.root),before);self.assertEqual(service.unconfirmed_contexts(),())
    def test_unknown_stop_retains_original_hazard_without_retry_or_recovery(self):
        transport=ExportTransport(failure=OSError('Synthetic unknown stop'))
        observed=self.m.inspect();result,service=self.run_export(transport)
        self.assertEqual(result['status'],'BACKUP_FAILED');self.assertEqual(len(transport.calls),1)
        self.assertIsNone(service._hazard_path());self.assertTrue(service.unconfirmed_contexts())
        self.assertTrue(result['unconfirmed_transport'])
        self.assertFalse(list(self.m.control.glob('network-stop-*.json')))
        self.assertEqual(self.m.inspect(),observed)
        original=self.m.inspect()
        # A subsequent explicit export cannot clear or repeat an unknown request.
        result=backup.export(self.m,'owner/project',{},'PR_OPEN',service,lambda:True)
        self.assertEqual(result['status'],'BACKUP_FAILED');self.assertEqual(len(transport.calls),1)
        self.assertEqual(self.m.inspect(),original)
    def test_expired_authority_or_changed_checkpoint_refuses_before_put(self):
        transport=ExportTransport();before=self.m.inspect()
        result,_=self.run_export(transport,lambda:False)
        self.assertEqual(result['status'],'BACKUP_FAILED');self.assertFalse(transport.calls)
        self.assertEqual(self.m.inspect(),before)
        def change():self.m.add_task('changed','b'*40);return True
        result,_=self.run_export(transport,change)
        self.assertEqual(result['status'],'BACKUP_FAILED');self.assertFalse(transport.calls)
    def test_privacy_shape_and_bound_refuse_without_upload(self):
        # The real encoder enforces a smaller injected cap; no product bound is raised.
        with patch('adp.backup.MAX_JSON',100):
            transport=ExportTransport();result,_=self.run_export(transport)
            self.assertEqual(result['status'],'BACKUP_FAILED');self.assertFalse(transport.calls)
        self.m.add_task('ghp_'+'x'*36,'a'*40)
        transport=ExportTransport();result,_=self.run_export(transport)
        self.assertEqual(result['status'],'BACKUP_FAILED');self.assertFalse(transport.calls)
    def test_narrow_contents_routes_reject_generic_put_and_wrong_branch(self):
        path='/repos/owner/project/contents/.adp/backup/'+'a'*64+'/'+'b'*64+'/snapshot.json'
        payload={'message':'ADP portable snapshot','branch':'adp/backup','content':base64.b64encode(b'{}').decode()}
        validate_request('PUT',path,payload,10)
        for method,p,b in [('PUT',path.replace('snapshot.json','arbitrary.json'),payload),
                ('PUT',path,{**payload,'branch':'main'}),('PUT',path,{**payload,'content':base64.b64encode(b'x'*65537).decode()}),
                ('POST',path,payload),('GET',path,None)]:
            with self.subTest(method=method,path=p):
                with self.assertRaises((ValueError,ADPError)):validate_request(method,p,b,10)

    def test_personal_cli_hooks_only_new_accounted_milestones_not_status_or_reconcile(self):
        # Wiring-only control. Product effect/acceptance results are seeded;
        # actual external accounting is exercised separately in current_effects.
        from adp.personal_product import PersonalProduct
        from adp.personal_product_cli import dispatch
        from adp.personal_track_cli import dispatch as track_dispatch
        fields=dict(enroll_command='pr-create',reviewed='exact',authorize_pr=True,
            authorize_memory_write=True,assume_administrative_quiescence=True,confirm_project_rules=True)
        c=SimpleNamespace()
        p=SimpleNamespace(record=lambda:None,intent=lambda *a,**kw:{'status':'PR_PRESENT','accounting':'RECORDED'},
            status=lambda **kw:{'status':'PR_DRAFT'}, review_status=lambda:{'status':'NOTRUN'})
        from types import MethodType
        p.c=c
        p.create_pr=MethodType(PersonalProduct.create_pr,p)
        p._create_pr=MethodType(PersonalProduct._create_pr,p)
        args=SimpleNamespace(**fields)
        with patch('adp.personal_product_cli.ProductCoordinator',return_value=c), \
             patch('adp.personal_product_cli.PersonalProduct',return_value=p), \
             patch('adp.backup.personal',return_value={'status':'BACKUP_FAILED'}) as export:
            result=dispatch(args,None)
            self.assertEqual(result['status'],'PR_PRESENT');self.assertEqual(result['result']['backup']['status'],'BACKUP_FAILED')
            export.assert_called_once_with(c,'PR_OPEN')
            export.reset_mock();p.record=lambda:{'pull':{'id':'existing'}}
            dispatch(args,None);export.assert_not_called()
            p.record=lambda:None;args.reconcile_only=True
            dispatch(args,None);export.assert_not_called()
            args.reconcile_only=False;p.intent=lambda *a,**kw:{'status':'PR_PRESENT_GUARD_STOPPED','accounting':'UNRESOLVED_TERMINAL'}
            dispatch(args,None);export.assert_not_called()
            args.enroll_command='product-status';args.merge_method='merge'
            dispatch(args,None);export.assert_not_called()
        completion=self.root/'accepted.json';identity={'repository_id':self.m.repository_id,'issue_id':'issue-1','forge':'github'}
        receipt={'identity':identity,'source':'a'*40,'merge':'b'*40,'actor':1}
        def complete(*a,**kw):
            if not completion.exists():
                completion.write_text('immutable existing completion receipt')
                kw['_written'].append(True)
            return receipt
        track=SimpleNamespace(link={'identity':identity},completion_path=lambda i:completion,complete=complete,
            accepted=lambda i:receipt if completion.exists() else None)
        c.track=track
        track.c=c
        track.accept_completion=MethodType(__import__('adp.personal_track',fromlist=['PersonalTrack']).PersonalTrack.accept_completion,track)
        args=SimpleNamespace(enroll_command='complete',reviewed='exact',authorize_memory_write=True,confirm_project_acceptance=True)
        with patch('adp.personal_track_cli.ProductCoordinator',return_value=c), \
             patch('adp.personal_track_cli.PersonalProduct',return_value=p), \
             patch('adp.backup.personal',return_value={'status':'BACKUP_FAILED'}) as export:
            report=track_dispatch(args,None)
            self.assertEqual(report['status'],'ACCEPTED_COMPLETION');export.assert_called_once_with(c,'TICKET_COMPLETE')
            export.reset_mock();track_dispatch(args,None);export.assert_not_called()

    def test_actual_track_completion_transition_exports_once_after_canonical_commit(self):
        from adp.autonomous_track import AutonomousTrack
        from adp.discovery_types import Identity
        from adp.discovery_schema import digest
        from adp.guard_types import data
        from adp.execution_memory import ExecutionJournal
        identity=Identity(self.m.repository_id,'issue-1');journal=ExecutionJournal(self.m)
        def seed(execution,state,tasks):
            execution['tasks'][key('issue-1')]={'task_id':'issue-1','identity':data(identity),'workspace_key':'one',
                'admission':'a'*64,'issue_digest':'b'*64,'revision':'a'*40,'source_ref':'refs/heads/work/one',
                'product_iteration':1,'kind':'PRODUCT','stage':'COMPLETE','jobs':{},'review':None}
            execution['track']={'id':'c'*64,'config':'d'*64,'generation':state['generation'],'issued_at':1,'expires':301,
                'maximum_rounds':1,'used_rounds':1,'maximum_tasks':1,'maximum_parallel':1,'status':'ACTIVE','slots':{}}
        journal.change(seed)
        c=SimpleNamespace(memory=self.m,journal=journal,backup_results=[])
        before=self.m.inspect()
        def export(actual,stage):
            now=self.m.inspect()
            self.assertEqual((actual,stage),(identity,'TICKET_COMPLETE'))
            self.assertNotEqual(now['checkpoint'],before['checkpoint'])
            self.assertEqual(now['state']['execution']['track']['slots'][digest(identity)]['status'],'COMPLETE')
            raise OSError('Synthetic backup failure after accepted completion')
        c.backup_export=export
        track=AutonomousTrack.__new__(AutonomousTrack);track.c=c;track.window=SimpleNamespace(maximum_tasks=1)
        spec=SimpleNamespace(identity=identity,task_id='issue-1',workspace_key='one')
        track._slot(spec,status='COMPLETE',disposition='e'*64)
        self.assertEqual(c.backup_results[0]['status'],'BACKUP_FAILED')
        after=self.m.inspect();self.assertEqual(after['state']['revision'],before['state']['revision']+1)
        track._slot(spec,status='COMPLETE',disposition='e'*64)
        self.assertEqual(self.m.inspect(),after);self.assertEqual(len(c.backup_results),1)
