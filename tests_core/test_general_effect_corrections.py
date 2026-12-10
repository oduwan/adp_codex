"""R1/R4: actual general owners, controlled provider, disposable Git and receipts."""
from copy import deepcopy
from dataclasses import replace
import os
from unittest.mock import patch

from adp.config import Config
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_types import Role
from adp.github_product import GitHubProductForge
from adp.network_git import GitHubCAS, GitHubGitExecutionPort, GitHubPolicyAdapter
from adp.network_http import RequestNotLaunched
from adp.policy import PolicyProvider
from adp.policy_types import Operation, Protection, Request, SourceClaim, SourceKind
from adp.runtime_limits import AuthorizationPredicate, authorization_require
from network_fixtures import ObjectServer, gv
from test_network_git import NetworkExecutionQualification
from product_flow_fixtures import ProductFixture


def nonlaunch():
    try:authorization_require(False,'Controlled completed refusal','CALLBACK_DENIED')
    except AuthorizationPredicate as predicate:raise RequestNotLaunched(predicate)


class GeneralOperandCorrections(NetworkExecutionQualification):
    # Inherit only fixture setup, not its unrelated qualification cases.
    def ready(self, *, intermediate=False):
        admission=self.admissions[0]
        if intermediate:
            (self.root/'product.py').write_text('def answer():\n    return 0\n# intermediate ancestor\n')
            gv(self.root,'add','product.py');gv(self.root,'commit','-m','Controlled intermediate ancestor')
            self.middle=gv(self.root,'rev-parse','HEAD')
            admission=replace(admission,expected_revision=self.middle)
            self.discovery.snapshot=replace(self.discovery.snapshot,repository=replace(self.discovery.snapshot.repository,checkout_sha=self.middle))
        generation=self.memory.inspect()['state']['generation']
        self.conductor._admit(admission,self.readiness.observe(),generation)
        with patch.dict(os.environ,{'TZ':'UTC'}):
            self.conductor._develop(admission,generation);self.conductor._review(admission,generation)
        _,job=self.conductor._job(admission,Role.COORDINATION,generation)
        self.admission,self.generation,self.job=admission,generation,job
        self.review=deepcopy(self.conductor._task(admission)['review'])
        self.workers=self.runtime.dispatch_count

    def push(self):
        return self.conductor._action(self.admission,self.job,Request(Operation.PUSH),self.generation,
            qualifications=lambda p,plan:self.conductor._qualifications(p,plan,self.review))

    def stopped(self):
        request=self.server.request;entered=[]
        def interrupted(method,path,body,**kw):
            if method == 'POST' and '/git/' in path:
                entered.append(path)
                if len(entered)==2:nonlaunch()
            return request(method,path,body,**kw)
        with patch.object(self.server,'request',side_effect=interrupted),self.assertRaises(OSError):self.push()
        rows=self.conductor.journal.inspect()['state']['execution']['actions']
        identifier,row=next((k,a) for k,a in rows.items() if a['operation']==Operation.PUSH)
        facts=self.conductor.journal.effect_prior(identifier,self.guard)
        self.assertEqual((facts['stop'],facts['effect']),('STOPPED','ABSENT'))
        return identifier,deepcopy(row),self.port._claim_path(identifier).read_bytes()

    def test_changed_fast_forward_ancestor_cannot_rebind_original_effect(self):
        self.ready(intermediate=True);identifier,original,claim=self.stopped()
        gv(self.product_remote,'fetch','--no-tags',str(self.root),self.middle)
        gv(self.product_remote,'update-ref',self.target.ref,self.middle,self.initial)
        sha=self.conductor._task(self.admission)['revision']
        self.assertEqual(gv(self.root,'merge-base',self.middle,sha),self.middle)
        mutations=deepcopy(self.server.mutations)
        for _ in range(2):  # An unplanned refused successor cannot erase attempt1's binding.
            with self.assertRaisesRegex(ADPError,'Original logical effect operands/policy changed'):self.push()
        self.assertEqual(self.server.mutations,mutations)
        self.assertEqual(self.conductor.journal.effect_row(identifier),original)
        self.assertEqual(self.port._claim_path(identifier).read_bytes(),claim)
        self.assertEqual(self.runtime.dispatch_count,self.workers)
        rows=[a for a in self.conductor.journal.inspect()['state']['execution']['actions'].values() if a['operation']==Operation.PUSH]
        self.assertEqual(len(rows),3)
        successor=next(a for a in rows if a['effect']['predecessor'] is not None)
        self.assertEqual(self.conductor.journal.effect_prior(next(k for k,a in self.conductor.journal.inspect()['state']['execution']['actions'].items() if a==successor),self.guard)['effect'],'NONE')
        self.assertFalse((self.service.effect_path(digest(dict(logical_step=original['effect']['logical_step'],predecessor=original['effect']['permit']['token'])))/'owner.json').exists())

    def test_later_external_presence_cannot_become_negative_original_success(self):
        self.ready();identifier,original,claim=self.stopped()
        sha=self.conductor._task(self.admission)['revision']
        gv(self.product_remote,'fetch','--no-tags',str(self.root),sha)
        gv(self.product_remote,'update-ref',self.target.ref,sha,self.initial)
        mutations=deepcopy(self.server.mutations)
        with self.assertRaises(ADPError):self.push()
        self.assertEqual(self.server.mutations,mutations)
        self.assertEqual(self.conductor.journal.effect_row(identifier),original)
        self.assertEqual(self.conductor.journal.effect_prior(identifier,self.guard)['effect'],'ABSENT')
        self.assertEqual(self.runtime.dispatch_count,self.workers)

    def test_identical_operands_successor_and_applied_lost_response(self):
        self.ready();identifier,original,claim=self.stopped()
        self.server.lose_ack=True
        result=self.push();self.assertEqual(result.status,'PRESENT')
        self.assertEqual(self.conductor.journal.effect_row(identifier),original)
        rows=[(k,a) for k,a in self.conductor.journal.inspect()['state']['execution']['actions'].items() if a['operation']==Operation.PUSH]
        self.assertEqual(len(rows),2);successor_id,successor=next((k,a) for k,a in rows if k!=identifier)
        for field in ('revision','source_ref','target','expected_target','payload','plan_digest'):
            self.assertEqual(successor[field],original[field])
        facts=self.conductor.journal.effect_prior(successor_id,self.guard)
        self.assertEqual((facts['stop'],facts['effect']),('STOPPED','PRESENT'))
        self.assertEqual(successor['effect']['predecessor'],original['effect']['permit']['token'])
        self.assertEqual(sum(kind=='ref' for kind,_ in self.server.mutations),1)
        self.assertEqual(self.runtime.dispatch_count,self.workers)
        self.assertEqual(self.push(),result)
        self.assertEqual(sum(kind=='ref' for kind,_ in self.server.mutations),1)


class GeneralReportCorrection(ProductFixture):
    def setUp(self):
        super().setUp()
        gv(self.root,'remote','set-url','team',self.target.endpoint+'.git')
        cfg=Config.discover(self.root,remote='team',repository_id=self.config.identity)
        self.objects=ObjectServer(self.remote,self.target)
        forge_server=self.server
        class Provider:
            runtime_settings=self.objects.runtime_settings
            def bind_repository(inner,node,database):self.objects.bind_repository(node,database)
            def request(inner,method,path,body=None,**kw):
                port=self.objects if path=='/graphql' or '/git/' in path or '/rules/branches/' in path else forge_server
                return port.request(method,path,body,**kw)
        self.service=GitHubCAS(self.target,Provider())
        self.port=GitHubGitExecutionPort(cfg,self.service,self.conductor.journal)
        self.forge=GitHubProductForge(self.service,self.conductor.journal,self.authority);self.forge.actor_id=91
        def factory(admission,safety):
            adapter=GitHubPolicyAdapter(cfg,self.service,governance=(),fingerprint_worktree=True)
            provider=PolicyProvider(adapter,authority=self.authority,safety=safety,clock=lambda:self.now)
            source=SourceClaim(SourceKind.OPERATOR,'fixture:general-network','b'*64,self.rules['one'],self.now,self.now+300)
            provider.sources=(replace(source,evidence=self.authority.grant(purpose='policy/operator',subject=provider.source_subject(source))),)
            snapshot=adapter.inspect();protections=[]
            for ref in (snapshot.source_ref,'refs/heads/trunk'):
                old=next((r.revision for r in snapshot.remote_refs if r.name==ref),None)
                p=Protection(ref,old,True,True,False,(),1,(),(),'fixture:network-protection',self.now,self.now+300)
                protections.append(replace(p,evidence=self.authority.grant(purpose='policy/protection',subject=provider.protection_subject(p))))
            provider.protections=tuple(protections);return provider
        self.projects['one']=replace(self.projects['one'],git_port=self.port,forge=self.forge,policy_factory=factory,product_flow=None)
        self.conductor.projects=self.projects

    def test_actual_no_productflow_publish_links_only_successful_report_successor(self):
        with patch.dict(os.environ,{'TZ':'UTC'}):self.review()
        workers=self.runtime.dispatch_count;review=deepcopy(self.conductor._task(self.admission)['review'])
        request=self.server.request;entered=[]
        def refused(method,path,body=None,**kw):
            if method=='POST' and path.endswith('/comments') and not entered:
                entered.append(path);nonlaunch()
            return request(method,path,body,**kw)
        with patch.object(self.server,'request',side_effect=refused),self.assertRaises((ADPError,OSError)) as failure:
            self.conductor._publish(self.admission,self.generation)
        actions=self.conductor.journal.inspect()['state']['execution']['actions']
        self.assertTrue(any(a['operation']==Operation.REPORT for a in actions.values()),str(failure.exception))
        first,original=next((k,deepcopy(a)) for k,a in actions.items() if a['operation']==Operation.REPORT)
        self.assertEqual(self.conductor.journal.effect_prior(first,self.guard)['effect'],'ABSENT')
        self.assertEqual(len(self.server.pulls),1);self.assertEqual(len(self.server.comments),0)
        mutations=deepcopy(self.objects.mutations)
        self.conductor._publish(self.admission,self.generation)
        actions=self.conductor.journal.inspect()['state']['execution']['actions']
        reports=[(k,a) for k,a in actions.items() if a['operation']==Operation.REPORT]
        self.assertEqual(len(reports),2);successful,row=next((k,a) for k,a in reports if k!=first)
        self.assertEqual(actions[first],original)
        facts=self.conductor.journal.effect_prior(successful,self.guard)
        self.assertEqual((facts['stop'],facts['effect']),('STOPPED','PRESENT'))
        publication=next(iter(self.conductor.journal.inspect()['state']['execution']['publications'].values()))
        self.assertEqual(publication,dict(action=successful,body_digest=digest(row['payload']['body']),reference=row['observation']['reference']))
        self.assertEqual(row['effect']['predecessor'],original['effect']['permit']['token'])
        self.assertEqual(self.objects.mutations,mutations)
        self.assertEqual((len(self.server.pulls),len(self.server.comments)),(1,1))
        self.assertEqual(self.runtime.dispatch_count,workers)
        self.assertEqual(self.conductor._task(self.admission)['review'],review)
        from adp.conductor import Conductor
        from adp.guard import ProgressGuard
        cold_service=GitHubCAS(self.target,self.service.transport)
        cold_port=GitHubGitExecutionPort(self.port.config,cold_service,self.conductor.journal)
        cold_forge=GitHubProductForge(cold_service,self.conductor.journal,self.authority);cold_forge.actor_id=91
        projects=dict(self.projects,one=replace(self.projects['one'],git_port=cold_port,forge=cold_forge))
        cold_guard=ProgressGuard(self.memory,authority=self.authority,clock=lambda:self.now)
        cold=Conductor(self.memory,cold_guard,self.readiness,self.runtime,self.authority,projects,clock=lambda:self.now)
        again=cold.resume((self.admission,),maximum_parallel=1,authorized=True)
        self.assertEqual(cold.journal.inspect()['state']['execution']['publications'],self.conductor.journal.inspect()['state']['execution']['publications'])
        self.assertEqual(again['status'],'COMPLETE',again)
        repeated=cold.resume((self.admission,),maximum_parallel=1,authorized=True)
        self.assertEqual(repeated['status'],'COMPLETE',repeated)
        self.assertEqual(self.objects.mutations,mutations)
        self.assertEqual((len(self.server.pulls),len(self.server.comments)),(1,1))
        self.assertEqual(self.runtime.dispatch_count,workers)


def load_tests(loader, tests, pattern):
    # These classes reuse existing fixture setup. Only their newly defined cases
    # belong to this correction suite; imported/inherited qualification is reused.
    import unittest
    return unittest.TestSuite(cls(name) for cls in (GeneralOperandCorrections,GeneralReportCorrection)
        for name in cls.__dict__ if name.startswith('test_'))
