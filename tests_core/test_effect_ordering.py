"""#120 R1a/R4a: original native facts and ordinary cold owner handoff."""
from copy import deepcopy
from dataclasses import replace
import os
import unittest
from unittest.mock import patch

from adp.conductor import Conductor
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.guard import ProgressGuard
from adp.github_product import GitHubProductForge
from adp.network_git import GitHubCAS,GitHubGitExecutionPort
from adp.network_http import UPDATE_REFS_MUTATION
from adp.schema import key
from network_fixtures import gv
from test_general_effect_corrections import GeneralReportCorrection,nonlaunch
from test_network_recovery import NetworkRecoveryTests


class GeneralOrderingTests(GeneralReportCorrection):
    def ready_ordering(self):
        with patch.dict(os.environ,{'TZ':'UTC'}):self.review()
        self.sha=self.conductor._task(self.admission)['revision']
        self.reviewed=deepcopy(self.conductor._task(self.admission)['review'])
        self.workers=self.runtime.dispatch_count

    def cold(self):
        service=GitHubCAS(self.target,self.service.transport)
        port=GitHubGitExecutionPort(self.port.config,service,self.conductor.journal)
        forge=GitHubProductForge(service,self.conductor.journal,self.authority);forge.actor_id=91
        projects=dict(self.projects,one=replace(self.projects['one'],git_port=port,forge=forge))
        guard=ProgressGuard(self.memory,authority=self.authority,clock=lambda:self.now)
        return Conductor(self.memory,guard,self.readiness,self.runtime,self.authority,projects,clock=lambda:self.now)

    def external(self,conductor=None):
        return {k:a for k,a in (conductor or self.conductor).journal.inspect()['state']['execution']['actions'].items()
            if a['operation'] in ('PUSH','PR','REPORT')}

    def complete_once(self,cold,originals):
        claims={aid:(self.port if action['operation']=='PUSH' else self.forge)._claim_path(aid).read_bytes()
            for aid,action in originals.items()}
        result=cold.resume((self.admission,),maximum_parallel=1,authorized=True)
        self.assertEqual(result['status'],'COMPLETE',result)
        actions=self.external(cold)
        self.assertEqual(len(actions),3)
        self.assertEqual(sorted(a['operation'] for a in actions.values()),['PR','PUSH','REPORT'])
        for aid,original in originals.items():
            self.assertEqual((self.port if original['operation']=='PUSH' else self.forge)._claim_path(aid).read_bytes(),claims[aid])
            current=actions[aid]
            for field in ('effect','payload','expected_target','plan_digest'):
                if field=='effect':
                    for part in ('permit','clock','seed','predecessor','logical_step'):
                        self.assertEqual(current[field][part],original[field][part])
                else:self.assertEqual(current[field],original[field])
        for aid,action in actions.items():
            facts=cold.journal.effect_prior(aid,cold.guard)
            self.assertEqual((facts['stop'],facts['effect']),('STOPPED','PRESENT'))
            self.assertIsNone(action['effect']['predecessor'])
        report_id,report=next((k,a) for k,a in actions.items() if a['operation']=='REPORT')
        publication=next(iter(cold.journal.inspect()['state']['execution']['publications'].values()))
        self.assertEqual(publication,dict(action=report_id,body_digest=digest(report['payload']['body']),reference=report['observation']['reference']))
        self.assertEqual((sum(kind=='ref' for kind,_ in self.objects.mutations),len(self.server.pulls),len(self.server.comments)),(1,1,1))
        self.assertEqual(gv(self.root,'rev-parse','HEAD'),self.sha)
        self.assertEqual(self.runtime.dispatch_count,self.workers)
        self.assertEqual(cold._task(self.admission)['review'],self.reviewed)
        counts=(deepcopy(self.objects.mutations),self.runtime.dispatch_count)
        again=self.cold().resume((self.admission,),maximum_parallel=1,authorized=True)
        self.assertEqual(again['status'],'COMPLETE',again)
        self.assertEqual(self.objects.mutations,counts[0]);self.assertEqual(self.runtime.dispatch_count,counts[1])
        for aid,action in originals.items():
            self.assertEqual((self.port if action['operation']=='PUSH' else self.forge)._claim_path(aid).read_bytes(),claims[aid])
        self.assertEqual((len(self.server.pulls),len(self.server.comments)),(1,1))

    def lose_observation(self,operation):
        observe=self.conductor.journal.observe_effect;lost=[]
        def gap(aid,*a,**k):
            if self.conductor.journal.effect_row(aid)['operation']==operation and not lost:
                lost.append(aid);raise OSError('Controlled original observation gap')
            return observe(aid,*a,**k)
        with patch.object(self.conductor.journal,'observe_effect',side_effect=gap),self.assertRaises(OSError):
            self.conductor._publish(self.admission,self.generation)
        self.assertEqual(len(lost),1)
        action=self.external()[lost[0]]
        _,_,item=self.guard._snapshot(self.admission.task_id,self.conductor._requirement(self.admission))
        self.assertEqual(item['active']['id'],action['effect']['permit']['token'])
        self.assertEqual((item['active']['facts']['stop'],item['active']['facts']['effect']),('STOPPED','UNKNOWN'))
        self.assertEqual(action['status'],'SUBMITTED')
        return self.external()

    def test_original_cas_nonlaunch_cannot_adopt_separate_actor_before_settlement(self):
        self.ready_ordering();request=self.service.transport.request;original=[]
        def refusal(method,path,body=None,**kw):
            if path=='/graphql' and body['query']==UPDATE_REFS_MUTATION:
                aid,action=next((k,a) for k,a in self.external().items() if a['operation']=='PUSH')
                self.assertIsNone(self.conductor.journal.effect_prior(aid,self.guard))
                original.append((aid,self.port._claim_path(aid).read_bytes()))
                gv(self.remote,'update-ref',self.target.ref,self.sha,action['expected_target'])
                nonlaunch()
            return request(method,path,body,**kw)
        observe=self.conductor.journal.observe_effect
        def stale_projection(aid,expected,*a,**k):
            stale=deepcopy(expected);stale.pop('effect')
            with self.assertRaisesRegex(ADPError,'original native nonexecution'):
                observe(aid,stale,*a,**k)
            return observe(aid,expected,*a,**k)
        with patch.object(self.service.transport,'request',side_effect=refusal), \
                patch.object(self.conductor.journal,'observe_effect',side_effect=stale_projection), \
                self.assertRaisesRegex(ADPError,'original native nonexecution'):
            self.conductor._publish(self.admission,self.generation)
        aid,claim=original[0];row=self.external()[aid]
        self.assertEqual((row['status'],row['observation']),('SUBMITTED',None))
        facts=self.conductor.journal.effect_prior(aid,self.guard)
        self.assertEqual((facts['stop'],facts['effect'],facts['outcome']),('STOPPED','ABSENT','ERROR'))
        self.assertEqual(self.port._claim_path(aid).read_bytes(),claim)
        self.assertEqual(sum(kind=='ref' for kind,_ in self.objects.mutations),0)
        self.assertEqual(self.runtime.dispatch_count,self.workers)

    def test_cold_original_active_push_is_reconciled_without_a_successor(self):
        self.ready_ordering();originals=self.lose_observation('PUSH')
        self.complete_once(self.cold(),originals)

    def test_cold_original_active_report_preserves_source_and_approval_fences(self):
        self.ready_ordering();originals=self.lose_observation('REPORT')
        user=self.root/'product.py';before=user.read_text();user.write_text(before+'# controlled user edit\n')
        calls=(len(self.objects.calls),len(self.server.calls))
        refused=self.cold().resume((self.admission,),maximum_parallel=1,authorized=True)
        self.assertEqual(refused['status'],'STOPPED',refused)
        self.assertEqual(user.read_text(),before+'# controlled user edit\n')
        self.assertEqual((len(self.objects.calls),len(self.server.calls)),calls)
        user.write_text(before)  # Fixture restores its controlled input after asserting preservation.
        verify=self.authority.verify
        with patch.object(self.authority,'verify',side_effect=lambda evidence,**k:False if k['purpose']=='progress' else verify(evidence,**k)):
            refused=self.cold().resume((self.admission,),maximum_parallel=1,authorized=True)
        self.assertEqual(refused['status'],'STOPPED',refused)
        self.assertEqual((sum(kind=='ref' for kind,_ in self.objects.mutations),len(self.server.pulls),len(self.server.comments)),(1,1,1))
        self.complete_once(self.cold(),originals)

    def test_cold_unknown_original_stop_cannot_query_or_repeat_mutation(self):
        from adp.execution_ports import UnconfirmedValidation
        self.ready_ordering();request=self.service.transport.request
        def unknown(method,path,body=None,**kw):
            result=request(method,path,body,**kw)
            if path=='/graphql' and body['query']==UPDATE_REFS_MUTATION:
                raise UnconfirmedValidation('network:controlled-unknown',str(self.base/'unconfirmed'))
            return result
        with patch.object(self.service.transport,'request',side_effect=unknown),self.assertRaises(ADPError):
            self.conductor._publish(self.admission,self.generation)
        actions=self.external();aid,action=next(iter(actions.items()))
        facts=self.conductor.journal.effect_prior(aid,self.guard)
        self.assertEqual((facts['stop'],facts['effect']),('UNKNOWN','UNKNOWN'))
        calls=(len(self.objects.calls),len(self.server.calls))
        cold=self.cold();result=cold.resume((self.admission,),maximum_parallel=1,authorized=True)
        self.assertEqual(result['status'],'UNKNOWN',result)
        self.assertEqual((len(self.objects.calls),len(self.server.calls)),calls)
        self.assertEqual(self.external(cold),actions)
        self.assertEqual(self.runtime.dispatch_count,self.workers)
        self.assertEqual((sum(kind=='ref' for kind,_ in self.objects.mutations),len(self.server.pulls),len(self.server.comments)),(1,0,0))

    def test_cold_final_report_settlement_before_return_needs_no_new_attempt(self):
        self.ready_ordering();returned=self.conductor._effect_return;lost=[]
        def gap(admission,job,generation):
            _,_,item=self.guard._snapshot(admission.task_id,self.conductor._requirement(admission))
            facts=(item['last'] or {}).get('settlement',{}).get('facts')
            report=next((a for a in self.external().values() if a['operation']=='REPORT'),None)
            if report is not None and facts['attempt']==report['effect']['permit']['token']:
                lost.append(deepcopy(job));raise KeyboardInterrupt('Controlled final owner return gap')
            return returned(admission,job,generation)
        with patch.object(self.conductor,'_effect_return',side_effect=gap),self.assertRaises(KeyboardInterrupt):
            self.conductor._publish(self.admission,self.generation)
        originals=self.external();before_jobs=deepcopy(self.conductor._task(self.admission)['jobs'])
        self.complete_once(self.cold(),originals)
        jobs=self.conductor._task(self.admission)['jobs']
        self.assertEqual(set(jobs),set(before_jobs))
        aid=next(aid for aid,j in jobs.items() if j['request_id']==lost[0]['request_id'])
        self.assertIsNone(jobs[aid]['result'])
        self.assertEqual(jobs[aid]['facts_checkpoint'],lost[0]['facts_checkpoint'])

    def test_cold_old_partial_m1_delivery_keeps_original_nonexecution(self):
        self.ready_ordering();returned=self.conductor._effect_return;lost=[]
        def old_return(admission,job,generation):
            report=next((a for a in self.external().values() if a['operation']=='REPORT'),None)
            if report is not None and report['status']=='OBSERVED':return  # Reproduce old observation-only lost return.
            return returned(admission,job,generation)
        with patch.object(self.conductor,'_effect_return',side_effect=old_return):
            # Run the old final deliver/measure ordering at its actual production seam.
            original_effect_parent=self.conductor._effect_parent
            def old_parent(admission,job):
                result=original_effect_parent(admission,job)
                if any(a['operation']=='REPORT' and a['status']=='OBSERVED' for a in self.external().values()):
                    # No data/counters altered: arrange the old measurement failure
                    # immediately after real immutable delivery, via the existing port.
                    job['receipt']='publication:'+job['request_id']
                    self.conductor._deliver(admission,result,job,'PASS')
                    lost.append(deepcopy(job));raise ADPError('Controlled old delivery/measurement gap')
                return result
            with patch.object(self.conductor,'_effect_parent',side_effect=old_parent),self.assertRaisesRegex(ADPError,'old delivery/measurement'):
                self.conductor._publish(self.admission,self.generation)
        self.assertEqual(len(lost),1);old=lost[0]
        aid=next(aid for aid,j in self.conductor._task(self.admission)['jobs'].items() if j['request_id']==old['request_id'])
        assignment=deepcopy(self.memory.observation()['tasks'][key(self.admission.task_id)]['assignments'][aid])
        self.assertEqual(assignment['status'],'accepted')
        self.complete_once(self.cold(),self.external())
        self.assertEqual(self.memory.observation()['tasks'][key(self.admission.task_id)]['assignments'][aid],assignment)
        self.assertEqual(self.conductor._task(self.admission)['jobs'][aid]['facts_checkpoint'],old['facts_checkpoint'])
        self.assertIsNone(self.conductor._task(self.admission)['jobs'][aid]['result'])


class PersonalOrderingTests(NetworkRecoveryTests):
    def test_original_cas_nonlaunch_is_settled_before_refusing_external_presence(self):
        pub=self.ready();approval=pub.preview()['approval'];request=self.http.request
        workers=deepcopy(self.c.workers.records());sha=self.c.revision();claims=[]
        def refused(method,path,body,**kw):
            if path=='/graphql' and body['query']==UPDATE_REFS_MUTATION:
                self.assertTrue(self.http.authorize_write())
                aid=pub.record()['action_id']
                self.assertIsNone(pub.journal.effect_prior(aid,pub.guard))
                claims.append((aid,pub.port._claim_path(aid).read_bytes()))
                gv(self.http.server.root,'update-ref',pub.target.ref,sha)
                self.nonlaunch()
            return request(method,path,body,**kw)
        with patch.object(self.http,'request',side_effect=refused),self.assertRaisesRegex(ADPError,'original native nonexecution'):
            self.publish(approval)
        aid,claim=claims[0];row=pub.journal.effect_row(aid)
        self.assertEqual((row['status'],row['observation']),('SUBMITTED',None))
        facts=pub.journal.effect_prior(aid,pub.guard)
        self.assertEqual((facts['stop'],facts['effect'],facts['outcome']),('STOPPED','ABSENT','ERROR'))
        self.assertEqual(pub.port._claim_path(aid).read_bytes(),claim)
        self.assertIsNone(pub.record()['pending_observation'])
        self.assertEqual(sum(kind=='ref' for kind,_ in self.http.server.mutations),0)
        self.assertEqual(self.c.workers.records(),workers);self.assertEqual(self.c.revision(),sha)
        with self.assertRaisesRegex(ADPError,'original settled nonexecution'):
            self.reconnect_publisher().reconcile(pub.record())
        self.assertEqual(pub.journal.effect_row(aid),row)

    def test_cold_lost_negative_projection_uses_original_native_facts(self):
        pub=self.ready();approval=pub.preview()['approval'];request=self.http.request
        workers=deepcopy(self.c.workers.records());sha=self.c.revision();claims=[]
        def refused(method,path,body,**kw):
            if path=='/graphql' and body['query']==UPDATE_REFS_MUTATION:
                self.assertTrue(self.http.authorize_write())
                aid=pub.record()['action_id'];claims.append((aid,pub.port._claim_path(aid).read_bytes()))
                gv(self.http.server.root,'update-ref',pub.target.ref,sha)
                self.nonlaunch()
            return request(method,path,body,**kw)
        with patch.object(self.http,'request',side_effect=refused), \
                patch.object(pub.journal,'settle_effect',side_effect=OSError('Controlled original native/canonical gap')), \
                self.assertRaises(OSError):self.publish(approval)
        aid,claim=claims[0];row=pub.journal.effect_row(aid)
        self.assertEqual((row['status'],row['observation']),('SUBMITTED',None))
        self.assertIsNone(pub.journal.effect_prior(aid,pub.guard))
        self.assertEqual(pub.service._effect_record(aid)['final_request']['status'],'NOT_LAUNCHED')
        cold=self.reconnect_publisher()
        with self.assertRaisesRegex(ADPError,'original settled nonexecution'):
            self.publish(approval,publisher=cold)
        facts=cold.journal.effect_prior(aid,cold.guard)
        self.assertEqual((facts['stop'],facts['effect'],facts['outcome']),('STOPPED','ABSENT','ERROR'))
        self.assertEqual(cold.port._claim_path(aid).read_bytes(),claim)
        self.assertIsNone(cold.journal.effect_row(aid)['observation'])
        self.assertEqual(sum(kind=='ref' for kind,_ in self.http.server.mutations),0)
        self.assertEqual(self.c.workers.records(),workers);self.assertEqual(self.c.revision(),sha)


def load_tests(loader,tests,pattern):
    return unittest.TestSuite(cls(name) for cls in (GeneralOrderingTests,PersonalOrderingTests)
        for name in cls.__dict__ if name.startswith('test_'))
