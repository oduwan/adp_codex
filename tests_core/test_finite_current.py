"""Finite current-work boundaries; actual M1/M2, controlled Worker/native ports."""
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

from adp.guard_types import Outcome
from adp.errors import ADPError
from adp.personal_runner import AdvanceSelection
from personal_fixtures import PersonalFixture
import test_result_projection as projection
from test_personal_advance import AdvanceFixture
from discovery_fixtures import issue, responses
from adp.discovery_github import Response
from adp.personal_enrollment import PersonalChoices
from adp.discovery_schema import digest
from types import SimpleNamespace
from adp.personal_product import PersonalProduct
from adp.guard_types import ActionKind
import json


class EvidenceBoundaryTests(PersonalFixture):
    enroll = projection.ResultProjectionTests.enroll
    interrupted = projection.ResultProjectionTests.interrupted

    def dispatch(self,request):
        observed=projection.ResultProjectionTests.dispatch(self,request)
        if getattr(self,'nonapproving_code',False) and json.loads(request.prompt.split('\n',1)[1])['purpose']=='code':
            observed=replace(observed,result=replace(observed.result,approved=False,criteria=(),summary='Concrete independent source finding'))
            self.observed[request.id]=observed
        return observed

    def boundary(self, purpose, outcome):
        worker = self.interrupted(purpose,outcome)
        self.c.worker_accounted(worker)
        before, count = self.c.memory.inspect(),len(self.requests)
        for _ in range(2):
            _, token = self.c.invocation()
            result = self.c.run(reviewed=token,authorized=True)
            self.assertEqual(result['status'],'DEVELOPMENT_EVIDENCE_REQUIRED')
            actual = next(w for w in result['workers'] if w['request_id']==worker['request']['id'])
            self.assertEqual((actual['verdict']['outcome'],actual['accounting']),(outcome,'ACCOUNTED'))
        self.assertEqual((self.c.memory.inspect(),len(self.requests)),(before,count))
        self.assertEqual(self.c.record()['feedback'][-1],worker['observation']['result'])

    def test_developer_unknown_is_not_an_automatic_correction(self):
        self.boundary('develop',Outcome.UNKNOWN)

    def test_developer_notrun_keeps_original_accounting_without_replacement(self):
        self.boundary('develop',Outcome.NOTRUN)

    def test_code_unknown_does_not_dispatch_another_developer(self):
        self.boundary('code',Outcome.UNKNOWN)

    def test_developer_error_is_retained_without_automatic_replacement(self):
        self.boundary('develop',Outcome.ERROR)
        from adp.cli import parser
        from adp.personal_cli import run
        self.transport.api.responses[self.prefix+'/issues/1'].body['body'] += ' New current requirements.'
        args=parser().parse_args(['personal','doctor','--repo',str(self.a),'--remote','forge','--directory',str(self.directory)])
        before,count=self.c.memory.inspect(),len(self.requests)
        report,status=run(args,transport=self.transport,runtime=self.runtime,clock=lambda:self.now)
        self.assertEqual((status,report['blockers'][0]['code']),(4,'WORK_CONTRACT_CHANGED'))
        actual=next(w for w in report['result']['workers'] if w['role']=='develop')
        self.assertEqual((actual['verdict']['outcome'],actual['accounting']),('ERROR','ACCOUNTED'))
        self.assertEqual(actual['applicability']['contract'],'DIFFERENT_LAST_OBSERVED_REQUIREMENTS')
        self.assertEqual((self.c.memory.inspect(),len(self.requests)),(before,count))

    def test_developer_skip_is_retained_without_automatic_replacement(self):
        self.boundary('develop',Outcome.SKIP)

    def test_preview_contract_cannot_change_between_revalidation_and_scope_admission(self):
        from adp.discovery_schema import work_contract
        self.purpose,self.outcome='develop',Outcome.PASS
        self.enroll()
        contract=work_contract(self.c.contract_issue(),**self.personal.plan['contract_policy'])
        self.transport.api.responses[self.prefix+'/issues/1'].body['body'] += ' New current requirement after preview.'
        _,token=self.c.invocation()
        with self.assertRaises(ADPError) as changed:
            self.c.run(reviewed=token,authorized=True,_work=contract)
        self.assertEqual(changed.exception.reason,'ADVANCE_WORK_CONTRACT_CHANGED')
        self.assertEqual(self.requests,[])
        self.assertFalse(any(self.c.memory.inspect()['tasks'][k]['assignments'] for k in self.c.memory.inspect()['tasks']))

    def test_current_preview_contract_reaches_the_actual_unused_scope(self):
        from adp.discovery_schema import work_contract
        self.purpose,self.outcome='develop',Outcome.PASS
        self.enroll()
        raw=self.transport.api.responses[self.prefix+'/issues/1'].body
        raw['body'] += ' Current clarification inside the original admitted paths.'
        expected=work_contract(replace(self.c.contract_issue(),body=raw['body']),**self.personal.plan['contract_policy'])
        execute=self.c.workers.execute
        def stop_after_scope(purpose,*args,**kwargs):
            worker=execute(purpose,*args,**kwargs)
            if purpose=='original':raise projection.Interrupted('Controlled stop after actual current Scope')
            return worker
        _,token=self.c.invocation()
        with patch.object(self.c.workers,'execute',side_effect=stop_after_scope),self.assertRaises(projection.Interrupted):
            self.c.run(reviewed=token,authorized=True,_work=expected)
        worker=self.c.workers.records()[0]
        self.assertEqual(len(self.requests),1)
        self.assertEqual((worker['purpose'],worker['phase']),('original','ACCOUNTED'))
        self.assertEqual(worker['context']['original']['body'],raw['body'])
        self.assertTrue(worker['observation']['stopped'])

    def test_actual_nonapproving_reviewer_translation_remains_a_failed_evaluation(self):
        self.nonapproving_code=True
        worker=self.interrupted('code',Outcome.PASS)
        self.c.worker_accounted(worker)
        self.assertFalse(worker['observation']['result']['approved'])
        item=self.c.guard._snapshot(self.c.task_id,worker['requirement'])[2]
        self.assertEqual(item['last']['observation']['outcome'],'FAIL')
        before,count=self.c.memory.inspect(),len(self.requests)
        prospective={'purpose':'develop','request':{'id':'f'*64},'context':self.c.context('develop')}
        self.assertEqual(self.c.development_kind(prospective),ActionKind.CORRECTION)
        self.assertEqual((self.c.memory.inspect(),len(self.requests)),(before,count))

    def test_infrastructure_gate_status_alone_supplies_no_source_correction(self):
        flow=PersonalProduct.__new__(PersonalProduct)
        flow.personal=SimpleNamespace(plan={'check_requirements':'PRESENT'})
        for status in ('ERROR','TIMEOUT','CANCELLED','UNKNOWN','FAIL'):
            gate={'status':status}
            flow.record=lambda:{'gates':[gate],'review':None}
            self.assertEqual(flow.correction_feedback(),gate if status=='FAIL' else None)


class CancelAdvanceTests(AdvanceFixture):
    def test_settled_cancel_uses_actual_next_without_acceptance_report_or_worker(self):
        selected = self.start()
        row = issue(4,name=self.name)
        self.transport.api.responses.update({path:value for path,value in responses([row],name=self.name,rid=self.rid).items()
            if path.startswith(self.prefix+'/issues/4')})
        self.transport.api.responses[self.prefix+'/issues?state=all&sort=created&direction=asc&per_page=100&page=1'].body.append(row)
        _, token = self.c.invocation('cancel')
        self.c.run(reviewed=token,authorized=True,operation='cancel')
        before = self.c.memory.inspect()
        stopped = self.c.advance_preview(selected,transport=self.http)
        self.assertEqual((stopped['status'],stopped['completion']),('CANCELLED','NOT_ACCEPTED'))
        observation = self.track.current()
        target = next(i for i in observation.snapshot.issues if i.number==4)
        choices = PersonalChoices(4,self.track.root/'windows'/digest(target.identity),('product',),
            branch='work/issue-4',checks=('unit',),accept_native_job_records=True)
        next_selected = replace(selected,operations=('NEXT',),stop_after='NEXT',next_choices=choices)
        proposal = self.c.advance_preview(next_selected,transport=self.http)
        self.assertIsNone(proposal['result']['accepted_completion'])
        self.assertEqual(proposal['result']['settled_disposition']['kind'],'CANCELLED')
        result = self.c.advance(next_selected,reviewed=proposal['approval'],authorized=True,transport=self.http)
        self.assertEqual(result['status'],'NEXT_PROPOSED')
        self.assertEqual(result['result']['result']['plan']['issue'],4)
        self.assertEqual(self.c.memory.inspect(),before)
        self.assertEqual(self.requests,[])
        self.assertEqual(self.http.effects,[])
        self.assertFalse((self.personal.state/'report.json').exists())
        self.assertFalse((self.track.root/'accepted').exists())
