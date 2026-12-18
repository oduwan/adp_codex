"""F4 actual committed synthetic facts; no restored or newly granted authority."""
import unittest
from adp import backup
from adp.memory import Memory
from adp.schema import key,decode
from adp.discovery_schema import digest
import test_backup as previous
from test_canonical_memory import files


class BackupSnapshotTests(unittest.TestCase):
    setUp=previous.BackupTests.setUp
    run_export=previous.BackupTests.run_export

    def test_committed_results_references_and_lifecycle_facts_are_portable_without_private_payloads(self):
        request='d'*64
        assignment=self.m.assign('issue-1','worker:'+request)
        result={'outcome':'PASS','summary':'PRIVATE_RESULT_SUMMARY',
                'evidence':['fixture:independent-stopped','https://github.com/owner/project/pull/7','/private/runtime/receipt.json']}
        envelope={'schema_version':1,**{k:assignment[k] for k in ('task_key','assignment_id','generation','worker','source_revision')},'result':result}
        self.m.deliver(envelope);self.m.accept(assignment['assignment_id'])
        from adp.guard import ProgressGuard
        from adp.guard_types import Requirement,Action,ActionKind,data
        from test_canonical_memory import Authority
        authority=Authority();guard=ProgressGuard(self.m,authority=authority,clock=lambda:100)
        spec=Requirement('fixture:contract','fixture:gate',('accepted',))
        requirement=guard.register('issue-1',spec,authority.attest(guard.admission_subject('issue-1',spec),'admission'))
        permit=guard.begin('issue-1',requirement,Action('fixture-actor',ActionKind.CHECK,'Original finite action'))
        identity={'repository_id':self.m.repository_id,'issue_id':'issue-1','forge':'github'}
        tk=key('issue-1');aid='1'*64;pub='2'*64
        with self.m.transaction():
            head,state,tasks=self.m._start();e=state['execution']
            e['tasks'][tk]={'task_id':'issue-1','identity':identity,'workspace_key':'fixture-workspace',
                'admission':'3'*64,'issue_digest':'4'*64,'revision':'a'*40,'source_ref':'refs/heads/work/one',
                'product_iteration':1,'kind':'PRODUCT','stage':'COMPLETE','jobs':{},'review':None}
            e['tasks'][tk]['jobs'][assignment['assignment_id']]={'request_id':request,'role':'REVIEWER','generation':1,
                'revision':'a'*40,'source_ref':'refs/heads/work/one','host':'fixture-host','context':'independent-fixture',
                'status':'COMPLETE','permit':data(permit),'result':{'outcome':'PASS','approved':True,'criteria':['accepted'],
                    'summary':'PRIVATE_WORKER_SUMMARY','forensic':None},'receipt':'fixture:runtime-confirmed-stop',
                'checks':[],'validation_stop':'NOT_STARTED','seconds':10,'deadline':110,'samples':1,'payload_bytes':1024,
                'elapsed':1,'used_samples':1,'used_bytes':128,'started':100,'request_digest':'e'*64,
                'outside_digest':'f'*64,'admin_digest':'a'*64,'result_digest':'b'*64}
            e['actions'][aid]={'task_key':tk,'generation':1,'operation':'REPORT','revision':'a'*40,
                'source_ref':'refs/heads/work/one','target':'https://github.com/owner/project/issues/1',
                'expected_target':None,'payload':{'body':'PRIVATE_REPORT_BODY'},'status':'OBSERVED','plan_digest':'5'*64,
                'observation':{'status':'PRESENT','reference':'https://github.com/owner/project/issues/1#issuecomment-9',
                               'revision':'a'*40,'body_digest':'6'*64}}
            e['publications'][pub]={'action':aid,'body_digest':'6'*64,'reference':'https://github.com/owner/project/issues/1#issuecomment-9'}
            e['product_flows'][tk]={'original':'fixture:original','preparation':'fixture:preparation','scope':'7'*64,
                'revision':'a'*40,'phase':'COMPLETE','pull':{'id':'PR_7','number':7,'repository_id':self.m.repository_id,
                'url':'https://github.com/owner/project/pull/7'},'gates':[],'review_job':None,'delegation':'8'*64,
                'merge_result':'b'*40,'acceptance':None}
            e['lifecycles'][tk]={'packet':'fixture:packet','mode':'COMMITTED','phase':'QUALIFIED','job':None,
                'candidate':None,'gate':None,'expires':300,'policy':'9'*64,'feedback':'PRIVATE_FEEDBACK','failure':None,'journal':None}
            e['track']={'id':'a'*64,'config':'b'*64,'generation':1,'issued_at':1,'expires':300,'maximum_rounds':2,
                'used_rounds':1,'maximum_tasks':1,'maximum_parallel':1,'status':'COMPLETE',
                'slots':{digest(identity):{'identity':identity,'task_id':'issue-1','workspace_key':'fixture-workspace',
                    'packet':'fixture:packet','status':'COMPLETE','disposition':'c'*64}}}
            e['ticket_effects']['f'*64]={'task_id':'issue-1','generation':1,'requirement':requirement,'permit':data(permit),
                'request':{'operation':'TICKET_EDIT','summary':'PRIVATE_TICKET_PAYLOAD','version':'','environment':'','paths':[],
                    'report_target':'','report_body':'','issue_id':'issue-1','number':1,'issue_revision':'a'*64,
                    'edit_reference':'fixture:edit','edit_digest':'b'*64,'envelope':'fixture:bounded'},
                'reference':'fixture:edit','status':'OBSERVED','observed_revision':'c'*64,
                'receipt':'https://github.com/owner/project/issues/1','assignment':assignment['assignment_id']}
            self.m._checkpoint(head,state,tasks)
        before=files(self.root);observed,raw=backup.snapshot(self.m,identity,'TICKET_COMPLETE');value=decode(raw)
        self.assertEqual(files(self.root),before)
        self.assertEqual(value['tasks'][tk]['assignments'][assignment['assignment_id']]['result'],
            {'outcome':'PASS','approved':None,'evidence':result['evidence'][:2],'evidence_excluded':1})
        self.assertEqual(value['effects'][aid]['observation']['reference'],e['actions'][aid]['observation']['reference'])
        self.assertEqual(value['publications'][pub],e['publications'][pub])
        self.assertEqual(value['product_flows'][tk]['merge_result'],'b'*40)
        self.assertEqual(value['track']['slots'][digest(identity)]['disposition'],'c'*64)
        self.assertEqual(value['execution_tasks'][tk]['source_ref'],'refs/heads/work/one')
        self.assertEqual(value['lifecycles'][tk]['phase'],'QUALIFIED')
        self.assertEqual(value['ticket_effects']['f'*64]['identity'],{**{k:identity[k] for k in ('repository_id','issue_id')},'number':1})
        self.assertEqual(value['execution_tasks'][tk]['jobs'][assignment['assignment_id']]['receipt'],'fixture:runtime-confirmed-stop')
        self.assertEqual(value['execution_tasks'][tk]['jobs'][assignment['assignment_id']]['result']['approved'],True)
        self.assertEqual(value['requirements'][requirement]['sequence'],1)
        for private in ('PRIVATE_RESULT_SUMMARY','PRIVATE_REPORT_BODY','PRIVATE_FEEDBACK','/private/runtime',
                        'PRIVATE_WORKER_SUMMARY','PRIVATE_TICKET_PAYLOAD',permit.token,
                        observed['state']['owner']['token_hash']):self.assertNotIn(private,raw.decode())
        cold=Memory(self.m.directory,self.m.repository_id,ref=self.m.ref,author=self.m.author)
        self.assertEqual(backup.snapshot(cold,identity,'TICKET_COMPLETE')[1],raw)

    def test_actual_aggregate_bound_warns_before_http_without_truncating_accepted_evidence(self):
        # Each task is independently valid and below its canonical 64 KiB cap;
        # the combined portable projection is not. No product limit is changed.
        with self.m.transaction():
            head,state,tasks=self.m._start()
            for n in range(16):
                from copy import deepcopy
                identifier='bulk-'+str(n)
                task=deepcopy(tasks[key('issue-1')]);task.update(id=identifier,key=key(identifier),assignments={})
                tasks[key(identifier)]=task
                for j in range(8):
                    assigned=self.m._assign(state,tasks,identifier,'synthetic')
                    job=task['assignments'][assigned['assignment_id']];job['status']='accepted'
                    job['result']={'outcome':'PASS','summary':'Accepted synthetic result',
                        'evidence':['fixture:'+str(k)+'x'*490 for k in range(8)]}
            self.m._checkpoint(head,state,tasks)
        before=files(self.root);transport=previous.ExportTransport();result,_=self.run_export(transport)
        self.assertEqual(result['status'],'BACKUP_FAILED');self.assertFalse(transport.calls)
        self.assertEqual(files(self.root),before)
