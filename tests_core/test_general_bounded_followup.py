"""One actual Forensic plan feeds D stages without another Developer attempt."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import patch

from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_types import Role
from adp.git import value
from adp.guard_types import Action, ActionKind, DecisionKind
from adp.schema import key
from execution_fixtures import ExecutionFixture
from test_config import run
from test_forensic_journal import ForensicJournalTests


class BoundedFollowupTests(unittest.TestCase):
    def fixture(self, *, unchanged=False):
        f=ForensicJournalTests('runTest')
        if unchanged:
            setup=ExecutionFixture.setUp
            def initial_goal_met(instance):
                setup(instance)
                root=instance.projects['one'].root
                (root/'product.py').write_text('def answer():\n    return 42\n')
                run(root,'add','product.py');run(root,'commit','-m','Fixture baseline already meets original goal')
                revision=value(root,'rev-parse','HEAD')
                instance.initial=revision
                instance.admissions=tuple(replace(a,expected_revision=revision) if a.workspace_key=='one' else a
                    for a in instance.admissions)
                snapshot=instance.discovery.snapshot
                instance.discovery.snapshot=replace(snapshot,repository=replace(snapshot.repository,checkout_sha=revision))
            with patch.object(ExecutionFixture,'setUp',initial_goal_met):f.setUp()
        else:f.setUp()
        self.addCleanup(f.doCleanups)
        f.generation=f.memory.observation()['state']['generation']
        self.assertEqual(f.conductor._forensic(f.admission,f.generation)['status'],'FORENSIC_REVIEWED')
        self.assertEqual(f.item()['mode'],'ready')
        return f

    def develop(self,f):
        plan=deepcopy(f.item()['plan'])
        counters=deepcopy(f.item()['counters'])
        f.conductor._develop(f.admission,f.generation)
        developer=next(j for j in f.jobs().values() if j['role']==Role.DEVELOPER)
        self.assertEqual(f.item()['mode'],'ready')
        self.assertEqual(f.item()['plan']['report'],plan['report'])
        self.assertEqual(f.item()['plan']['execution_step'],developer['seed']['logical_step'])
        self.assertEqual(f.item()['counters'],counters)
        self.assertEqual(developer['seconds'],plan['report']['plan']['seconds'])
        action=Action('worker:fresh-unrelated-developer',ActionKind.CORRECTION,
            plan['report']['plan']['action'],plan['report']['plan']['pass_means'],seconds=developer['seconds'])
        logical=digest({'forbidden':'fresh Developer after consumed bounded action'})
        proof=f.authority.grant(purpose='logical-stage',subject=f.guard.logical_stage_subject(
            f.admission.task_id,f.identifier,logical,action))
        with self.assertRaisesRegex(ADPError,'original logical step'):
            f.guard.begin(f.admission.task_id,f.identifier,action,logical_step=logical,stage_evidence=proof)
        return developer

    def test_actual_forensic_bounded_developer_local_stages_and_current_independent_review(self):
        f=self.fixture()
        before=value(f.projects['one'].root,'rev-parse','HEAD')
        developer=self.develop(f)
        self.assertNotEqual(value(f.projects['one'].root,'rev-parse','HEAD'),before)
        stages=[a for a in f.conductor.journal.inspect()['state']['execution']['actions'].values()
            if a['operation'] in ('STAGE','COMMIT')]
        self.assertCountEqual([a['operation'] for a in stages],['STAGE','COMMIT'])
        self.assertTrue(all(a['status']=='OBSERVED' and a['observation']['status']=='PRESENT' for a in stages))
        original=deepcopy(developer)
        f.conductor._review(f.admission,f.generation)
        self.assertEqual(f.conductor._task(f.admission)['stage'],'PUBLISH')
        self.assertEqual(f.item()['mode'],'normal')
        self.assertIsNone(f.item()['plan'])
        self.assertEqual(f.runtime.develop_count,1)
        self.assertEqual(f.runtime.dispatch_count,3)
        self.assertEqual(next(j for j in f.jobs().values() if j['role']==Role.DEVELOPER),original)

    def test_unchanged_source_finishes_bounded_plan_without_fake_commit(self):
        f=self.fixture(unchanged=True)
        dispatch=f.runtime.dispatch
        def reported_criteria(request,**kwargs):
            observed=dispatch(request,**kwargs)
            if request.role==Role.DEVELOPER:
                observed=replace(observed,result=replace(observed.result,criteria=('criterion:answer',)))
                f.runtime.observations[request.id]=observed
            return observed
        f.runtime.dispatch=reported_criteria
        before=value(f.projects['one'].root,'rev-parse','HEAD')
        self.develop(f)
        self.assertIn('criterion:answer',f.item()['unresolved'])
        self.assertEqual(value(f.projects['one'].root,'rev-parse','HEAD'),before)
        self.assertFalse(any(a['operation'] in ('STAGE','COMMIT')
            for a in f.conductor.journal.inspect()['state']['execution']['actions'].values()))
        f.conductor._review(f.admission,f.generation)
        self.assertEqual(f.conductor._task(f.admission)['stage'],'PUBLISH')
        self.assertEqual(value(f.projects['one'].root,'rev-parse','HEAD'),before)
        self.assertEqual(f.item()['mode'],'normal')
        self.assertEqual(f.runtime.dispatch_count,3)

    def test_followup_infrastructure_successors_keep_original_plan_and_fixed_three(self):
        f=self.fixture(unchanged=True)
        developer=self.develop(f)
        plan=deepcopy(f.item()['plan']);counters=deepcopy(f.item()['counters'])
        f.runtime.failures=3
        for ordinal in range(1,4):
            with self.assertRaisesRegex(ADPError,'operational interruption'):
                f.conductor._review(f.admission,f.generation)
            reviewer=[j for j in f.jobs().values() if j['role']==Role.REVIEWER][-1]
            facts=f.conductor._worker_facts(f.admission,reviewer)
            self.assertEqual((facts['stop'],facts['outcome'],facts['verdict']),('STOPPED','TIMEOUT',None))
            self.assertEqual(f.item()['last']['settlement']['lineage']['ordinal'],ordinal)
            self.assertEqual(f.item()['plan'],plan)
            self.assertEqual(f.item()['counters'],counters)
        before=f.runtime.dispatch_count
        with self.assertRaises(ADPError):f.conductor._review(f.admission,f.generation)
        self.assertEqual(f.runtime.dispatch_count,before)
        self.assertEqual(f.runtime.develop_count,1)
        self.assertEqual(f.guard.inspect(f.admission.task_id,f.identifier).kind,DecisionKind.OPERATOR_DECISION_REQUIRED)
        self.assertEqual(next(j for j in f.jobs().values() if j['role']==Role.DEVELOPER),developer)

    def test_completed_unapproved_reviewer_pass_consumes_plan_and_allows_existing_reassessment(self):
        f=self.fixture(unchanged=True)
        self.develop(f)
        dispatch=f.runtime.dispatch
        def unapproved(request,**kwargs):
            observed=dispatch(request,**kwargs)
            if request.role==Role.REVIEWER:
                observed=replace(observed,result=replace(observed.result,approved=False,criteria=(),
                    summary='Actual inspection completed without an independent source approval'))
                f.runtime.observations[request.id]=observed
            return observed
        f.runtime.dispatch=unapproved
        revision=value(f.projects['one'].root,'rev-parse','HEAD')
        f.conductor._review(f.admission,f.generation)
        self.assertEqual(f.item()['mode'],'forensic')
        self.assertIsNone(f.item()['plan'])
        self.assertEqual(f.guard.inspect(f.admission.task_id,f.identifier).kind,DecisionKind.FORENSIC_REQUIRED)
        reviewed=next(j for j in f.jobs().values() if j['role']==Role.REVIEWER)
        self.assertEqual((reviewed['result']['outcome'],reviewed['result']['approved']),('PASS',False))
        self.assertEqual(f.conductor._forensic(f.admission,f.generation)['status'],'FORENSIC_REVIEWED')
        self.assertEqual(f.item()['forensic_round'],2)
        self.assertEqual(value(f.projects['one'].root,'rev-parse','HEAD'),revision)
        self.assertEqual(f.runtime.develop_count,1)

    def test_actual_lifecycle_candidate_observation_follows_bounded_developer(self):
        from lifecycle_fixtures import LifecycleFixture
        from adp.project_validation_types import ResultStatus
        f=LifecycleFixture('runTest');f.setUp();self.addCleanup(f.doCleanups)
        f.attach()
        f.statuses=[ResultStatus.FAIL,ResultStatus.FAIL,ResultStatus.FAIL,ResultStatus.PASS]
        f.runtime.serial_corrections=True
        for _ in range(3):f.conductor._develop(f.admission,f.generation)
        identifier=f.conductor._requirement(f.admission)
        self.assertEqual(f.guard.inspect(f.admission.task_id,identifier).kind,DecisionKind.FORENSIC_REQUIRED)
        self.assertEqual(f.conductor._forensic(f.admission,f.generation)['status'],'FORENSIC_REVIEWED')
        plan=deepcopy(f.guard._snapshot(f.admission.task_id,identifier)[2]['plan'])
        f.conductor._develop(f.admission,f.generation)
        current=f.guard._snapshot(f.admission.task_id,identifier)[2]
        self.assertEqual((current['mode'],current['forensic_round']),('ready',1))
        self.assertEqual(current['plan']['report'],plan['report'])
        self.assertEqual(len(f.queries),4)
        self.assertEqual(f.life.record(f.admission)['phase'],'REVIEW')
        f.conductor._review(f.admission,f.generation)
        self.assertEqual(f.conductor._task(f.admission)['stage'],'PUBLISH')
        self.assertEqual(f.guard._snapshot(f.admission.task_id,identifier)[2]['mode'],'normal')
        self.assertEqual(f.runtime.develop_count,4)
        self.assertEqual(sum(r.role==Role.FORENSIC for r in f.runtime.requests.values()),1)
        self.assertEqual(sum(r.role==Role.REVIEWER for r in f.runtime.requests.values()),1)

    def test_cycle_recovers_approved_reviewer_after_lost_progress_without_another_forensic(self):
        f=self.fixture(unchanged=True)
        self.develop(f)
        measured=f.conductor._measured
        lost=[]
        def interrupted(admission,job,*args,**kwargs):
            if job['role']==Role.REVIEWER and not lost:
                lost.append(job['request_id'])
                raise OSError('Controlled loss after stopped Reviewer delivery before current progress')
            return measured(admission,job,*args,**kwargs)
        with patch.object(f.conductor,'_measured',side_effect=interrupted):
            with self.assertRaises(OSError):f.conductor._review(f.admission,f.generation)
        reviewer=deepcopy(next(j for j in f.jobs().values() if j['role']==Role.REVIEWER))
        self.assertEqual(reviewer['status'],'COMPLETE')
        self.assertEqual(f.item()['mode'],'forensic')
        self.assertIsNone(f.item()['plan'])
        original_facts=deepcopy(f.conductor._worker_facts(f.admission,reviewer))
        self.assertEqual((original_facts['stop'],original_facts['verdict']),('STOPPED','PASS'))
        revision=value(f.projects['one'].root,'rev-parse','HEAD')
        with patch.object(f.conductor,'_publish',return_value=None):
            status=f.conductor._cycle(f.admission,f.generation)
        self.assertEqual(status['status'],'PUBLISH')
        self.assertEqual(f.item()['mode'],'normal')
        self.assertEqual(f.runtime.dispatch_count,3)
        self.assertEqual(sum(r.role==Role.FORENSIC for r in f.runtime.requests.values()),1)
        self.assertEqual(sum(r.role==Role.DEVELOPER for r in f.runtime.requests.values()),1)
        self.assertEqual(sum(r.role==Role.REVIEWER for r in f.runtime.requests.values()),1)
        self.assertEqual(value(f.projects['one'].root,'rev-parse','HEAD'),revision)
        current=next(j for j in f.jobs().values() if j['role']==Role.REVIEWER)
        for field in ('request_id','revision','host','result','receipt','context','permit','facts_checkpoint','request_digest','seed'):
            self.assertEqual(current[field],reviewer[field])
        self.assertEqual(f.conductor._worker_facts(f.admission,current),original_facts)
        self.assertTrue(all(amount==0 for amount in f.item()['counters'].values()))
