"""Actual general validation stages preserve independent review and prefixes."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import json
import sys
import unittest

from adp.errors import ADPError
from adp.execution_ports import SubprocessValidation
from adp.execution_types import CheckCommand, Role
from adp.guard_types import Outcome
from adp.git import value
from execution_fixtures import ExecutionFixture


def receipt(passed=True):
    return {'denominator':1,'counts':{v:1 if v==('PASS' if passed else 'FAIL') else 0 for v in Outcome},'quarantined':0}


class GeneralValidationTests(unittest.TestCase):
    def fixture(self):
        f=ExecutionFixture('runTest');f.setUp();self.addCleanup(f.doCleanups)
        f.admission=f.admissions[0];f.generation=f.memory.observation()['state']['generation']
        f.identifier=f.conductor._requirement(f.admission)
        return f

    def prepare(self,f,commands):
        f.rules['one']=replace(f.rules['one'],checks=tuple(c.name for c in commands))
        project=replace(f.projects['one'],validation=SubprocessValidation(commands,trusted_disposable=True))
        f.projects['one']=f.conductor.projects['one']=project
        f.conductor._admit(f.admission,f.readiness.observe(),f.generation)
        f.conductor._develop(f.admission,f.generation)
        return project

    def test_stopped_incomplete_matrix_resumes_first_unfinished_unit_without_reviewer_or_developer(self):
        f=self.fixture()
        first,second,marker=(f.base/n for n in ('first-launches','second-launches','first-interruption'))
        (f.projects['one'].root/'.git/info/exclude').write_text('ignored-validation.log\n')
        first_argv=(sys.executable,'-B','-c',"from pathlib import Path;import json;Path('ignored-validation.log').write_text('owned validation output');Path("+repr(str(first))+").open('a').write('launch\\n');print("+repr(json.dumps(receipt()))+")")
        second_argv=(sys.executable,'-B','-c',"from pathlib import Path;import time;Path("+repr(str(second))+").open('a').write('launch\\n');p=Path("+repr(str(marker))+");interrupted=not p.exists();p.touch();time.sleep(20 if interrupted else 0);print("+repr(json.dumps(receipt()))+")")
        project=self.prepare(f,(CheckCommand('first',first_argv,3,1),CheckCommand('second',second_argv,1,1)))
        revision=value(project.root,'rev-parse','HEAD')
        with self.assertRaisesRegex(ADPError,'Validation operational interruption'):
            f.conductor._review(f.admission,f.generation)
        task=deepcopy(f.conductor._task(f.admission))
        review_id=next(aid for aid,j in task['jobs'].items() if j['role']==Role.REVIEWER)
        reviewed=task['jobs'][review_id]
        self.assertEqual([c['outcome'] for c in reviewed['checks']],['PASS','TIMEOUT'])
        self.assertEqual(reviewed['validation_stop'],'CONFIRMED')
        self.assertEqual(reviewed['status'],'COMPLETE')
        self.assertEqual(f.runtime.dispatch_count,2)
        original_actions=deepcopy(f.conductor.journal.inspect()['state']['execution']['actions'])
        original_validation=next(a for a in original_actions.values() if a['operation']=='VALIDATE')
        facts=f.conductor._facts_at(f.admission,original_validation['local']['facts_checkpoint'],original_validation['local']['permit']['token'])
        self.assertEqual((facts['outcome'],facts['verdict'],facts['stop']),('TIMEOUT',None,'STOPPED'))
        counters=deepcopy(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['counters'])
        owned=project.root/'ignored-validation.log'
        self.assertEqual(owned.read_text(),'owned validation output')
        owned.write_text('later user edit')
        with self.assertRaisesRegex(ADPError,'Cached worker evidence differs'):
            f.conductor._review(f.admission,f.generation)
        self.assertEqual(owned.read_text(),'later user edit')
        self.assertEqual(f.runtime.dispatch_count,2)
        owned.write_text('owned validation output')  # Controlled restoration of the original fixture operand.
        output=f.memory.control/'validation'/original_validation['local']['permit']['token']/'output-000.bin'
        retained_output=output.with_name('retained-original-output.bin')
        output.rename(retained_output)
        try:
            with self.assertRaises(ADPError):f.conductor._review(f.admission,f.generation)
            self.assertEqual(f.conductor.journal.inspect()['state']['execution']['actions'][next(
                aid for aid,a in original_actions.items() if a==original_validation)],original_validation)
            self.assertEqual(f.conductor._facts_at(f.admission,original_validation['local']['facts_checkpoint'],
                original_validation['local']['permit']['token']),facts)
            self.assertEqual(f.runtime.dispatch_count,2)
            self.assertEqual((len(first.read_text().splitlines()),len(second.read_text().splitlines())),(1,1))
        finally:
            retained_output.rename(output)
        f.conductor._review(f.admission,f.generation)
        finished=f.conductor._task(f.admission)
        self.assertEqual(finished['stage'],'PUBLISH')
        self.assertEqual(finished['revision'],revision)
        self.assertEqual(f.runtime.dispatch_count,2)
        self.assertEqual(f.runtime.develop_count,1)
        self.assertEqual((first.read_text().splitlines(),second.read_text().splitlines()),(['launch'],['launch','launch']))
        current=finished['jobs'][review_id]
        for field in ('request_id','context','result','receipt','revision','permit','facts_checkpoint'):
            self.assertEqual(current[field],reviewed[field])
        self.assertEqual([c['outcome'] for c in current['checks']],['PASS','PASS'])
        validations=[a for a in f.conductor.journal.inspect()['state']['execution']['actions'].values() if a['operation']=='VALIDATE']
        self.assertEqual(len(validations),2)
        successor=next(a for a in validations if a['local']['predecessor'] is not None)
        self.assertEqual(successor['local']['predecessor'],original_validation['local']['permit']['token'])
        for aid,action in original_actions.items():self.assertEqual(f.conductor.journal.inspect()['state']['execution']['actions'][aid],action)
        self.assertEqual(counters,{name:0 for name in counters})

    def test_genuine_validation_fail_requires_real_correction_and_does_not_reuse_cached_developer(self):
        f=self.fixture()
        dispatch=f.runtime.dispatch
        def incorrect_once(request,**kwargs):
            actual=dispatch(request,**kwargs)
            if request.role==Role.DEVELOPER and f.runtime.develop_count==1:
                (Path(request.workspace)/'product.py').write_text('def answer():\n    return 0\n')
            return actual
        f.runtime.dispatch=incorrect_once
        project=self.prepare(f,f.projects['one'].validation.commands)
        failed_sha=value(project.root,'rev-parse','HEAD')
        self.assertEqual(failed_sha,f.initial)  # No fabricated source change for the new semantic step.
        f.conductor._review(f.admission,f.generation)
        original=deepcopy(f.conductor._task(f.admission))
        self.assertEqual(original['stage'],'DEVELOP')
        self.assertEqual(original['product_iteration'],2)
        self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['last']['settlement']['facts']['verdict'],'FAIL')
        f.conductor._develop(f.admission,f.generation)
        corrected=f.conductor._task(f.admission)
        self.assertEqual(corrected['stage'],'REVIEW')
        self.assertNotEqual(corrected['revision'],failed_sha)
        self.assertEqual((project.root/'product.py').read_text(),'def answer():\n    return 42\n')
        self.assertEqual(f.runtime.develop_count,2)
        for aid,job in original['jobs'].items():self.assertEqual(corrected['jobs'][aid],job)

    def test_first_genuine_failure_is_binding_before_would_be_timeout_or_same_sha_pass(self):
        f=self.fixture()
        first,second,second_seen=(f.base/n for n in ('binding-first-launches','binding-later-launches','binding-later-seen'))
        first_argv=(sys.executable,'-B','-c',
            "from pathlib import Path;p=Path("+repr(str(first))+");again=p.exists();p.open('a').write('launch\\n');print("
            +repr(json.dumps(receipt()))+" if again else "+repr(json.dumps(receipt(False)))+")")
        second_argv=(sys.executable,'-B','-c',
            "from pathlib import Path;import time;Path("+repr(str(second))+").open('a').write('launch\\n');p=Path("
            +repr(str(second_seen))+");again=p.exists();p.touch();time.sleep(0 if again else 20);print("
            +repr(json.dumps(receipt()))+")")
        project=self.prepare(f,(CheckCommand('first',first_argv,3,1),CheckCommand('later',second_argv,1,1)))
        revision=value(project.root,'rev-parse','HEAD')
        f.conductor._review(f.admission,f.generation)
        task=deepcopy(f.conductor._task(f.admission))
        aid,reviewed=next((aid,j) for aid,j in task['jobs'].items() if j['role']==Role.REVIEWER)
        self.assertEqual(task['stage'],'DEVELOP')
        self.assertEqual(task['revision'],revision)
        self.assertEqual(task['product_iteration'],2)
        self.assertEqual([c['outcome'] for c in reviewed['checks']],['FAIL','NOTRUN'])
        self.assertEqual(reviewed['validation_stop'],'CONFIRMED')
        self.assertEqual(f.runtime.dispatch_count,2)
        self.assertEqual(f.runtime.develop_count,1)
        self.assertEqual(first.read_text().splitlines(),['launch'])
        self.assertFalse(second.exists())
        self.assertFalse(second_seen.exists())
        actions=deepcopy(f.conductor.journal.inspect()['state']['execution']['actions'])
        validations=[a for a in actions.values() if a['operation']=='VALIDATE']
        self.assertEqual(len(validations),1)
        original=validations[0]
        facts=f.conductor._facts_at(f.admission,original['local']['facts_checkpoint'],original['local']['permit']['token'])
        self.assertEqual((facts['stop'],facts['outcome'],facts['verdict'],facts['risk']),('STOPPED','FAIL','FAIL',None))
        self.assertFalse(f.guard.retryable(facts))
        counters=deepcopy(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['counters'])
        self.assertEqual(counters['failures'],1)
        # Re-read the same original validation owner twice. The first check's
        # participant would now return PASS; a genuine completed FAIL is not an
        # operational-retry opportunity or a reason to run later inventory.
        for _ in range(2):
            checks=f.conductor._validation(f.admission,aid,reviewed)
            self.assertEqual([c.outcome for c in checks],['FAIL','NOTRUN'])
            self.assertEqual(f.conductor._facts_at(f.admission,original['local']['facts_checkpoint'],
                original['local']['permit']['token']),facts)
        self.assertEqual(first.read_text().splitlines(),['launch'])
        self.assertFalse(second.exists())
        self.assertEqual(f.conductor.journal.inspect()['state']['execution']['actions'],actions)
        self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['counters'],counters)
        self.assertEqual(f.conductor._task(f.admission)['stage'],'DEVELOP')
        self.assertEqual(value(project.root,'rev-parse','HEAD'),revision)
        self.assertEqual(f.runtime.dispatch_count,2)
        self.assertFalse(f.conductor.journal.inspect()['state']['execution']['publications'])

    def test_failed_check_with_changed_git_administration_has_no_semantic_verdict(self):
        f=self.fixture()
        argv=(sys.executable,'-B','-c',
            "import subprocess;subprocess.run(['git','config','fixture.validation-change','observed'],check=True);print("
            +repr(json.dumps(receipt(False)))+")")
        project=self.prepare(f,(CheckCommand('first',argv,3,1),))
        revision=value(project.root,'rev-parse','HEAD')
        with self.assertRaisesRegex(ADPError,'Validation source/admin changed'):
            f.conductor._review(f.admission,f.generation)
        action=next(a for a in f.conductor.journal.inspect()['state']['execution']['actions'].values()
            if a['operation']=='VALIDATE')
        facts=f.conductor._facts_at(f.admission,action['local']['facts_checkpoint'],action['local']['permit']['token'])
        self.assertEqual((facts['dispatch'],facts['stop'],facts['risk']),('DISPATCHED','STOPPED','contamination'))
        self.assertIsNone(facts['verdict'])
        item=f.guard._snapshot(f.admission.task_id,f.identifier)[2]
        self.assertEqual(item['counters']['failures'],0)
        self.assertEqual(f.guard.inspect(f.admission.task_id,f.identifier).kind,'STOP_UNSAFE')
        stops=project.validation.stop_facts(f.memory.control/'validation'/action['local']['permit']['token'],
            project.root,revision,action['local']['clock'])
        self.assertEqual(len(stops),1)
        self.assertTrue(stops[0]['stopped'])
        self.assertTrue(stops[0]['capture']['cli_started'])
        self.assertEqual(value(project.root,'config','--get','fixture.validation-change'),'observed')
        self.assertEqual(value(project.root,'rev-parse','HEAD'),revision)
        self.assertEqual(f.runtime.dispatch_count,2)
        self.assertFalse(f.conductor.journal.inspect()['state']['execution']['publications'])

    def test_second_cleanup_timeout_keeps_unknown_after_direct_exit_then_reconciles_original_stop(self):
        import subprocess
        from unittest.mock import patch
        from adp.execution_ports import UnconfirmedValidation
        f=self.fixture()
        first,second=(f.base/n for n in ('native-first-launches','native-later-launches'))
        def argv(path):
            return (sys.executable,'-B','-c',"from pathlib import Path;Path("+repr(str(path))+").open('a').write('launch\\n');print("+repr(json.dumps(receipt()))+")")
        project=self.prepare(f,(CheckCommand('first',argv(first),3,1),CheckCommand('later',argv(second),3,1)))
        real=subprocess.Popen;hidden={};waits=[]
        class InterruptedWait:
            def __init__(self,process,path):self.process,self.path=process,path
            def __getattr__(self,name):return getattr(self.process,name)
            def wait(self,timeout=None):
                waits.append(timeout)
                if len(waits)==1:
                    self.process.wait(timeout=timeout)  # Actual whole tree has exited.
                    hidden['path']=self.path;hidden['quarantine']=self.path.with_name('quarantined-'+self.path.name)
                    self.path.rename(hidden['quarantine'])  # Original native evidence is temporarily unavailable.
                raise subprocess.TimeoutExpired(self.process.args,timeout)
        def popen(args,*a,**kw):
            process=real(args,*a,**kw)
            if isinstance(args,(list,tuple)) and any(str(v).endswith('execution_supervisor.py') for v in args) and '--receipt' in args:
                path=Path(args[args.index('--receipt')+1])
                if path.parent.parent.name=='validation' and not hidden:
                    return InterruptedWait(process,path)
            return process
        with patch('adp.execution_ports.subprocess.Popen',side_effect=popen):
            with self.assertRaises(UnconfirmedValidation):f.conductor._review(f.admission,f.generation)
        self.assertEqual(len(waits),2)
        self.assertEqual(waits[-1],8)
        task=deepcopy(f.conductor._task(f.admission));aid,job=next((a,j) for a,j in task['jobs'].items() if j['role']==Role.REVIEWER)
        self.assertEqual([c['outcome'] for c in job['checks']],['TIMEOUT','NOTRUN'])
        self.assertEqual(job['validation_stop'],'UNKNOWN')
        action=next(a for a in f.conductor.journal.inspect()['state']['execution']['actions'].values() if a['operation']=='VALIDATE')
        facts=f.conductor._facts_at(f.admission,action['local']['facts_checkpoint'],action['local']['permit']['token'])
        self.assertEqual((facts['stop'],facts['outcome'],facts['verdict']),('UNKNOWN','TIMEOUT',None))
        self.assertFalse(second.exists())
        with self.assertRaises(ADPError):f.conductor._review(f.admission,f.generation)
        self.assertEqual(f.runtime.dispatch_count,2)
        self.assertEqual(len(first.read_text().splitlines()),1)
        hidden['quarantine'].rename(hidden['path'])
        f.conductor._review(f.admission,f.generation)
        self.assertEqual(f.conductor._task(f.admission)['stage'],'PUBLISH')
        self.assertEqual(f.runtime.dispatch_count,2)
        self.assertEqual(len(first.read_text().splitlines()),2)
        self.assertEqual(len(second.read_text().splitlines()),1)
        self.assertEqual(f.conductor._task(f.admission)['jobs'][aid]['receipt'],job['receipt'])
        actions=[a for a in f.conductor.journal.inspect()['state']['execution']['actions'].values() if a['operation']=='VALIDATE']
        self.assertEqual(len(actions),2)
        predecessor=next(a for a in actions if a['local']['predecessor'] is None)
        settled=f.conductor._facts_at(f.admission,predecessor['local']['facts_checkpoint'],predecessor['local']['permit']['token'])
        self.assertEqual((settled['stop'],settled['outcome'],settled['verdict']),('STOPPED','TIMEOUT',None))

    def test_corrupt_output_retains_authentic_stop_without_adopting_or_repeating_review(self):
        from unittest.mock import patch
        from adp.execution_ports import UnconfirmedValidation
        f=self.fixture()
        command=CheckCommand('first',(sys.executable,'-B','-c','print('+repr(json.dumps(receipt()))+')'),3,1)
        project=self.prepare(f,(command,))
        observed=project.validation._observed;altered=[]
        def corrupt(directory,*args):
            path=directory/'output-000.bin'
            if path.exists() and not altered:
                altered.append(path.read_bytes());path.write_bytes(b'changed original output')
            return observed(directory,*args)
        with patch.object(project.validation,'_observed',side_effect=corrupt):
            with self.assertRaises(UnconfirmedValidation):f.conductor._review(f.admission,f.generation)
        action=next(a for a in f.conductor.journal.inspect()['state']['execution']['actions'].values() if a['operation']=='VALIDATE')
        facts=f.conductor._facts_at(f.admission,action['local']['facts_checkpoint'],action['local']['permit']['token'])
        self.assertEqual((facts['stop'],facts['risk']),('STOPPED','contamination'))
        self.assertIsNone(facts['verdict'])
        self.assertEqual(f.runtime.dispatch_count,2)
        self.assertEqual(f.guard.inspect(f.admission.task_id,f.identifier).kind,'STOP_UNSAFE')

    def test_parent_pid_save_failure_keeps_stopped_operational_attempt_and_one_successor(self):
        import subprocess
        from unittest.mock import patch
        import adp.execution_ports as ports
        from adp.execution_ports import UnconfirmedValidation
        from adp.schema import decode
        f=self.fixture()
        launches=f.base/'pid-save-validation-launches'
        command=CheckCommand('first',(sys.executable,'-B','-c',
            "from pathlib import Path;Path("+repr(str(launches))+").open('a').write('launch\\n');print("+repr(json.dumps(receipt()))+")"),3,1)
        project=self.prepare(f,(command,))
        original_popen,original_atomic=subprocess.Popen,ports.atomic
        processes,failed=[],[]
        def popen(argv,*args,**kwargs):
            process=original_popen(argv,*args,**kwargs)
            if isinstance(argv,(tuple,list)) and '--receipt' in argv:
                path=Path(argv[argv.index('--receipt')+1])
                if path.parent.parent.name=='validation':processes.append(process)
            return process
        def atomic(path,raw,*args,**kwargs):
            if path.name=='check-000.json' and path.parent.parent.name=='validation':
                intent=decode(raw)
                if intent['phase']=='SUBMITTED' and intent['pid'] is not None and not failed:
                    process=next(p for p in processes if p.pid==intent['pid'])
                    process.wait(timeout=10)  # Actual native receipt/output exists before parent persistence fails.
                    failed.append(intent['pid'])
                    raise OSError('controlled parent PID persistence failure')
            return original_atomic(path,raw,*args,**kwargs)
        with patch('adp.execution_ports.subprocess.Popen',side_effect=popen),patch('adp.execution_ports.atomic',side_effect=atomic):
            with self.assertRaises(UnconfirmedValidation):f.conductor._review(f.admission,f.generation)
        self.assertEqual(len(failed),1)
        self.assertEqual(launches.read_text().splitlines(),['launch'])
        task=deepcopy(f.conductor._task(f.admission))
        review_id=next(aid for aid,j in task['jobs'].items() if j['role']==Role.REVIEWER)
        reviewed=task['jobs'][review_id]
        action_id,action=next((aid,a) for aid,a in f.conductor.journal.inspect()['state']['execution']['actions'].items()
            if a['operation']=='VALIDATE')
        action=deepcopy(action)
        facts=f.conductor._facts_at(f.admission,action['local']['facts_checkpoint'],action['local']['permit']['token'])
        self.assertEqual((facts['stop'],facts['risk'],facts['verdict']),('STOPPED',None,None))
        self.assertIn(facts['outcome'],('ERROR','UNKNOWN'))
        self.assertEqual(reviewed['validation_stop'],'CONFIRMED')
        self.assertNotEqual(reviewed['checks'][0]['outcome'],'PASS')
        self.assertTrue(f.guard.retryable(facts))
        self.assertEqual(f.runtime.dispatch_count,2)
        f.conductor._review(f.admission,f.generation)
        self.assertEqual(launches.read_text().splitlines(),['launch','launch'])
        self.assertEqual(f.runtime.dispatch_count,2)
        self.assertEqual(f.conductor._task(f.admission)['stage'],'PUBLISH')
        self.assertEqual(f.conductor.journal.inspect()['state']['execution']['actions'][action_id],action)
        successor=next(a for a in f.conductor.journal.inspect()['state']['execution']['actions'].values()
            if a['operation']=='VALIDATE' and a['local']['predecessor'] is not None)
        self.assertEqual(successor['local']['predecessor'],action['local']['permit']['token'])
        successor_facts=f.conductor._facts_at(f.admission,successor['local']['facts_checkpoint'],successor['local']['permit']['token'])
        self.assertEqual(successor_facts['stop'],'STOPPED')
        current=f.conductor._task(f.admission)['jobs'][review_id]
        for field in ('request_id','context','result','receipt','revision','permit','facts_checkpoint'):
            self.assertEqual(current[field],reviewed[field])
        self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['counters']['failures'],0)

    def test_cold_unknown_stop_refines_original_receipt_without_accepting_late_pass(self):
        from unittest.mock import patch
        from adp.conductor import Conductor
        from adp.execution_ports import UnconfirmedValidation
        f=self.fixture()
        launches=f.base/'unknown-validation-launches'
        command=CheckCommand('first',(sys.executable,'-B','-c',
            "from pathlib import Path;Path("+repr(str(launches))+").open('a').write('launch\\n');print("+repr(json.dumps(receipt()))+")"),3,1)
        project=self.prepare(f,(command,))
        observe,hidden=project.validation._observed,{}
        def absent(directory,*args):
            path=directory/'stop-000.json'
            if path.exists() and not hidden:
                hidden.update(path=path,retained=directory/'retained-original-stop.json')
                path.rename(hidden['retained'])
            return observe(directory,*args)
        with patch.object(project.validation,'_observed',side_effect=absent):
            with self.assertRaises(UnconfirmedValidation):f.conductor._review(f.admission,f.generation)
        task=deepcopy(f.conductor._task(f.admission))
        review_id=next(aid for aid,j in task['jobs'].items() if j['role']==Role.REVIEWER)
        reviewed=task['jobs'][review_id]
        action=next(a for a in f.conductor.journal.inspect()['state']['execution']['actions'].values() if a['operation']=='VALIDATE')
        facts=f.conductor._facts_at(f.admission,action['local']['facts_checkpoint'],action['local']['permit']['token'])
        self.assertEqual((facts['stop'],facts['outcome'],facts['risk']),('UNKNOWN','UNKNOWN',None))
        self.assertEqual(reviewed['checks'][0]['outcome'],'UNKNOWN')
        f.conductor=Conductor(f.memory,f.guard,f.readiness,f.runtime,f.authority,f.projects,clock=lambda:f.now)
        self.assertIn('validation:'+reviewed['request_id'],f.conductor._quiesce((f.admission,),cancel=False))
        with self.assertRaises(ADPError):f.conductor._review(f.admission,f.generation)
        self.assertEqual(launches.read_text().splitlines(),['launch'])
        self.assertEqual(f.runtime.dispatch_count,2)
        hidden['retained'].rename(hidden['path'])
        f.conductor._review(f.admission,f.generation)
        self.assertEqual(launches.read_text().splitlines(),['launch','launch'])
        self.assertEqual(f.runtime.dispatch_count,2)
        self.assertEqual(f.conductor._task(f.admission)['stage'],'PUBLISH')
        rows=[a for a in f.conductor.journal.inspect()['state']['execution']['actions'].values() if a['operation']=='VALIDATE']
        self.assertEqual(len(rows),2)
        predecessor=next(a for a in rows if a['local']['predecessor'] is None)
        settled=f.conductor._facts_at(f.admission,predecessor['local']['facts_checkpoint'],predecessor['local']['permit']['token'])
        self.assertEqual((settled['stop'],settled['outcome'],settled['risk'],settled['verdict']),('STOPPED','UNKNOWN',None,None))
        current=f.conductor._task(f.admission)['jobs'][review_id]
        for field in ('request_id','context','result','receipt','revision','permit','facts_checkpoint'):
            self.assertEqual(current[field],reviewed[field])

    def test_policy_preparation_precedes_clock_and_final_grant_denial_settles_nonlaunch(self):
        from unittest.mock import patch
        f=self.fixture()
        project=self.prepare(f,f.projects['one'].validation.commands)
        authorize=f.conductor._authorize_policy;grant=f.authority.grant
        prepare=project.validation.prepare;rules=f.rules['one'];declared=[]
        preparations=[];dispatches=[]
        def policy(*args,**kw):
            active=f.guard._snapshot(f.admission.task_id,f.identifier)[2]['active']
            if active['action']['actor']=='conductor:local-stage':
                self.assertIsNone(active['dispatch_clock'])
                self.assertEqual(active['preparation_clock']['kind'],'PREPARATION')
                preparations.append(active['id'])
            return authorize(*args,**kw)
        def declaration(*args,**kw):
            result=prepare(*args,**kw)
            if not declared:
                from adp.policy_types import Permission,Operation,Effect
                declared.append(True)
                f.rules['one']=replace(rules,permissions=tuple(Permission(p.operation,Effect.DENY)
                    if p.operation==Operation.VALIDATE else p for p in rules.permissions))
            return result
        def machine(*,purpose,subject,context=None):
            if purpose=='execution/validate':
                actions=f.conductor.journal.inspect()['state']['execution']['actions']
                pending=[a for a in actions.values() if a['operation']=='VALIDATE' and a['status']=='SUBMITTED']
                self.assertEqual(len(pending),1)
                self.assertEqual(pending[0]['local']['clock']['kind'],'LOCAL')
                dispatches.append(pending[0]['local']['permit']['token'])
                if len(dispatches)==1:return None
            return grant(purpose=purpose,subject=subject,context=context)
        with patch.object(f.conductor,'_authorize_policy',side_effect=policy),patch.object(f.authority,'grant',side_effect=machine),patch.object(project.validation,'prepare',side_effect=declaration):
            with self.assertRaisesRegex(ADPError,'M3 VALIDATE refused'):
                f.conductor._review(f.admission,f.generation)
            first=deepcopy(next(a for a in f.conductor.journal.inspect()['state']['execution']['actions'].values() if a['operation']=='VALIDATE'))
            first_facts=f.conductor._facts_at(f.admission,first['local']['facts_checkpoint'],first['local']['permit']['token'])
            self.assertEqual((first_facts['dispatch'],first_facts['stop']),('NOT_DISPATCHED','NOT_STARTED'))
            self.assertIsNone(first['local']['clock'])
            self.assertEqual(dispatches,[])
            f.rules['one']=rules
            with self.assertRaisesRegex(ADPError,'exact-operation authority: execution/validate'):
                f.conductor._review(f.admission,f.generation)
            original=deepcopy(next(a for a in f.conductor.journal.inspect()['state']['execution']['actions'].values() if a['operation']=='VALIDATE' and a['local']['predecessor'] is not None))
            facts=f.conductor._facts_at(f.admission,original['local']['facts_checkpoint'],original['local']['permit']['token'])
            self.assertEqual((facts['dispatch'],facts['stop'],facts['risk']),('NOT_DISPATCHED','NOT_STARTED',None))
            self.assertIsNone(facts['verdict'])
            self.assertFalse(any((f.memory.control/'validation'/original['local']['permit']['token']).glob('stop-*.json')))
            self.assertEqual(f.runtime.dispatch_count,2)
            f.conductor._review(f.admission,f.generation)
        self.assertEqual(f.conductor._task(f.admission)['stage'],'PUBLISH')
        self.assertEqual((len(preparations),len(dispatches),f.runtime.dispatch_count),(6,2,2))
        actions=[a for a in f.conductor.journal.inspect()['state']['execution']['actions'].values() if a['operation']=='VALIDATE']
        self.assertEqual(len(actions),3)
        self.assertIn(first,actions)
        self.assertIn(original,actions)
        successor=next(a for a in actions if a['local']['predecessor'] == original['local']['permit']['token'])
        self.assertEqual(successor['local']['predecessor'],original['local']['permit']['token'])
