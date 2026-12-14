"""H6 composed production CLI qualification, controlled native participants only.

No live model, target, pilot, installation or authority is exercised here.
"""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
import unittest
from unittest.mock import patch

from adp.codex_runtime import CodexExecRuntime
from adp.discovery_schema import digest
from adp.execution_memory import invocation_lock
from adp.git import value
from adp.personal_publication import PersonalPublication
from adp.personal_storage import load_state
from adp.runtime_limits import RuntimeLimits, RuntimeSettings
from adp.schema import key
from test_personal_hotfix_lifecycle import LifecycleCLI
import test_personal_plan_material as private_plan


CONTENT = 'qualified H6 product\n'
TICKET = 'Write product exactly as ' + repr(CONTENT) + '; preserve every other file.'


class HotfixComposedQualification(LifecycleCLI, unittest.TestCase):
    class Fixture(private_plan.PlanMaterialCLI.Fixture):
        def setUp(self):
            super().setUp()
            self.transport.api.responses[self.prefix + '/issues/1'].body['body'] = TICKET

        def local_and_publish(self):
            super().local_and_publish()  # Existing port preparation only; no PUSH.
            self.http.runtime_settings = self.http.server.runtime_settings = RuntimeSettings(RuntimeLimits(operation_timeout_seconds=300))
            self.command.write_text('''#!/usr/bin/env python3
import json,os,subprocess,sys
from pathlib import Path
if '--version' in sys.argv:print('controlled-H6-participant');sys.exit(0)
if '--help' in sys.argv:print('--json --output-schema --ephemeral --ignore-user-config --sandbox');sys.exit(0)
context=json.loads(sys.stdin.read().split('\\n',1)[1]);purpose=context['purpose']
root=Path(sys.argv[sys.argv.index('-C')+1])
assert context['original']['body']=='''+repr(TICKET)+'''
assert context['paths']==['product'] and context['development_protocol']==2
print(json.dumps({'type':'thread.started','thread_id':'controlled-H6:'+str(os.getpid())}),flush=True)
def git(*args):return subprocess.check_output(['git','-C',str(root),*args],text=True).strip()
if purpose=='original':assert (root/'product').read_text()=='unchanged\\n'
else:
 if purpose=='develop':(root/'product').write_text('''+repr(CONTENT)+''')
 assert (root/'product').read_text()=='''+repr(CONTENT)+'''
 if purpose=='candidate':assert git('diff','--cached','--name-only')=='product'
 if purpose in ('code','product'):
  assert git('rev-parse','HEAD')==context['revision']
  assert git('diff-tree','--no-commit-id','--name-only','-r','HEAD')=='product'
  assert subprocess.check_output(['git','-C',str(root),'show',context['revision']+':product'],text=True)=='''+repr(CONTENT)+'''
summary='Controlled independent H6 '+purpose+' assertion of original, scope, staged/source bytes'
if purpose=='develop':
 subprocess.check_call([sys.executable,'-I','-c',"from pathlib import Path;assert Path('product').read_text()=="+repr('''+repr(CONTENT)+''')],cwd=root)
 summary=json.dumps({'change':'Exact admitted product edit','checks':[{'command':'controlled native Python assertion of actual product bytes','outcome':'PASS','result':'Exact content matched'}],'limitations':'Controlled fixture participant; no live model qualification'})
result={'outcome':'PASS','approved':purpose!='develop','criteria':[] if purpose=='develop' else [purpose],'summary':summary,'forensic':None}
print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':json.dumps(result)}}),flush=True)
print(json.dumps({'type':'turn.completed'}),flush=True)
''')
            self.command.chmod(0o700)
    fixture_type = Fixture

    def setUp(self):
        # Explicit fixture profile matches the retained pilot; no production
        # default, user configuration or watchdog is changed.
        settings = RuntimeSettings(RuntimeLimits(operation_timeout_seconds=300))
        self.enterContext(patch('adp.runtime_limits.load_runtime_limits', return_value=settings))
        super().setUp()
        self.proofs = []
        self.original_diagnostics = {}
        self.addCleanup(self.retain)

    def reopen(self):
        f = self.f
        f.runtime = CodexExecRuntime(f.personal.state/'runtime', executable=str(f.command))
        dispatch = f.runtime.dispatch
        def launched(request, **kwargs):
            f.requests.append(request)
            return dispatch(request, **kwargs)
        f.runtime.dispatch = launched
        return super().reopen()

    def retain(self):
        destination = os.environ.get('ADP_HOTFIX_EVIDENCE_DIRECTORY')
        if destination:
            path = Path(destination) / self._testMethodName
            path.mkdir(mode=0o700, parents=True)
            (path / 'proof.json').write_text(json.dumps(self.proofs, indent=2) + '\n')
            saved = path / 'original-diagnostics'; saved.mkdir(mode=0o700)
            for sha, raw in self.original_diagnostics.items(): (saved/(sha+'.json')).write_bytes(raw)
            shutil.copytree(self.f.base, path / 'fixture', symlinks=True)

    def emit(self, phase, **facts):
        row = dict(phase=phase, **facts); self.proofs.append(row)
        print('H6_COMPOSED ' + json.dumps(row, sort_keys=True), flush=True)

    def test_retained_pilot_recovery_private_plan_and_remaining_lifecycle(self):
        f = self.f
        p = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
        self.ok('run', '--reviewed', p['approval'], '--authorize-execution', status='LOCAL_DRAFT_CODE_REVIEWED')
        self.reopen(); workers = deepcopy(f.c.workers.records()); source = f.c.revision()
        tree = value(f.personal.feature, 'rev-parse', 'HEAD^{tree}')
        self.assertEqual(len(workers), 4)
        self.assertEqual(len(f.requests), 4)
        self.assertEqual({w['purpose'] for w in workers}, {'original','develop','candidate','code'})
        self.assertTrue(all(w['phase']=='ACCOUNTED' and w['observation']['stopped'] for w in workers))
        self.assertEqual(len({w['observation']['context_id'] for w in workers}), 4)
        self.assertEqual((f.personal.feature/'product').read_text(), CONTENT)
        self.assertEqual(f.personal.plan['execution_semantics']['version'], 3)
        self.assertEqual(f.personal.plan['execution_semantics']['task_ms'], 3600000)
        self.assertEqual(f.personal.plan['execution_semantics']['runtime_limits'],
            {'request_timeout_seconds':10,'operation_timeout_seconds':300,'request_limit':128})
        self.emit('REVIEWED', revision=source, tree=tree, workers=[w['request']['id'] for w in workers])

        (f.personal.feature/'product').write_text(CONTENT+'unreviewed drift\n')
        denied,code=self.command('publication-preview')
        self.assertEqual((code,denied['status']),(4,'BLOCKED'),denied)
        self.assertFalse(f.c.memory.observation()['state']['execution']['actions'])
        self.assertEqual(f.c.workers.records(),workers);self.assertFalse(f.http.server.mutations)
        (f.personal.feature/'product').write_text(CONTENT)  # Only this disposable fixture's bytes.
        p = self.ok('publication-preview', status='PUBLICATION_PROPOSED')
        pub = PersonalPublication(f.c, transport=f.http)
        view, _, binding = pub.proposed()
        # Authentic supported legacy consent, derived from actual material view
        # and private binding, emulates the retained pre-hotfix publish1 intent.
        old_token = '.'.join(('publish1',str(view['issued_at']),str(view['expires_at']),view['nonce'],
            digest({'view':view,'private_credential':binding})))
        original = PersonalPublication.attempt_proof
        def expire(owner, purpose, subject, payload):
            if purpose=='dispatch-clock':
                action=owner.journal.effect_row(owner.record()['action_id'])
                self.assertIsNotNone(action['effect']['permit']);self.assertIsNone(action['effect']['clock'])
                f.now=owner.window(owner.record())['expires_at']
            return original(owner,purpose,subject,payload)
        with patch.object(PersonalPublication,'attempt_proof',expire):
            failed, code = self.command('publish','--reviewed',old_token,'--authorize-publication',
                '--assume-administrative-quiescence','--confirm-project-publication-rules','--accept-plan-unavailable')
        self.assertEqual((code,failed['status']),(4,'BLOCKED'),(failed,self.rejections[-3:]))
        self.assertEqual(failed['blockers'][0]['cause']['reason'],'CONSENT_EXPIRED')
        self.assertEqual(failed['runtime_diagnostics']['status'],'RETAINED')
        failure_sha=failed['runtime_diagnostics']['sha256']
        self.reopen()
        with patch.object(f.http,'request',side_effect=AssertionError('Cold settled replay must use zero HTTP')), \
                patch.object(f.runtime,'dispatch',side_effect=AssertionError('No completed Worker repeats')):
            settled,code=self.command('publish','--reviewed',old_token,'--reconcile-only','--authorize-memory-write')
        self.assertEqual((code,settled['status']),(4,'NETWORK_ATTEMPT_STOPPED'),settled)
        self.assertEqual(tuple(settled['result']['facts'][n] for n in ('dispatch','stop','effect','outcome')),
            ('NOT_DISPATCHED','NOT_STARTED','NONE','NOTRUN'))
        self.assertEqual(settled['result']['factual_settlement'],'RECORDED')
        self.assertIs(settled['result']['operation_succeeded'],False)
        archive=f.personal.state/'runtime-diagnostics'
        original_diagnostics={sha:(archive/(sha+'.json')).read_bytes() for sha in
            (failure_sha,settled['runtime_diagnostics']['sha256'])}
        self.original_diagnostics.update(original_diagnostics)
        self.assertEqual(len(original_diagnostics),2)
        for sha,raw in original_diagnostics.items():self.assertEqual(hashlib.sha256(raw).hexdigest(),sha)
        latest=(f.personal.state/'runtime-diagnostics.json').read_bytes()
        status,_=self.command('status')
        self.assertEqual(status['runtime_diagnostics']['status'],'OBSERVED_NOT_PERSISTED')
        self.assertEqual((f.personal.state/'runtime-diagnostics.json').read_bytes(),latest)
        for sha,raw in original_diagnostics.items():self.assertEqual((archive/(sha+'.json')).read_bytes(),raw)
        self.reopen();pub=PersonalPublication(f.c,transport=f.http)
        old_row=deepcopy(pub.record());old_action=deepcopy(pub.journal.effect_row(old_row['action_id']))
        guard=pub.guard._snapshot(f.c.task_id,old_row['requirement'])[2]
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'],1)
        self.assertEqual((guard['active'],guard['mode']),(None,'normal'))
        proofs={p:p.read_bytes() for p in pub.evidence.glob('*.json')}
        checkpoint=f.c.memory.observation()['checkpoint']; run=deepcopy(f.c.record())
        parked=deepcopy(self.clock());self.assertIsNone(parked['open'])
        f.now+=10000
        with patch('time.monotonic',return_value=time.monotonic()+10000):self.assertEqual(self.clock(),parked)
        self.reopen();self.assertEqual(self.clock(),parked)
        self.assertGreater(f.now,old_row['view']['expires_at'])
        self.assertGreater(f.now,f.personal.plan['window']['expires_at'])
        self.emit('COLD_SETTLED', checkpoint=checkpoint, facts=settled['result']['facts'],
            diagnostic_sha256=list(original_diagnostics), original_task_clock=parked)

        with invocation_lock(f.c.memory.control,memory=f.c.memory):f.c.open_task_clock()
        active=self.clock(); end=(active['open']['started_ms']+active['allowance_ms']-active['charged_ms']+1000)/1000
        with patch('time.monotonic',return_value=end),invocation_lock(f.c.memory.control,memory=f.c.memory):f.c.close_task_clock()
        self.assertGreater(self.clock()['charged_ms'],self.clock()['allowance_ms'])
        with patch.object(f.http,'request',side_effect=AssertionError('Local reset needs no HTTP')):
            p=self.ok('task-time-preview',status='TASK_TIME_RESET_PROPOSED')
            reset=self.ok('reset-task-time','--reviewed',p['approval'],'--authorize-memory-write',status='TASK_TIME_RESET')
        self.reopen();self.assertEqual(self.clock()['charged_ms'],0);self.assertIsNone(self.clock()['open'])
        old_tasks=f.c.memory._read_ref(reset['result']['before_checkpoint'])[1]
        self.assertGreater(old_tasks[key(f.c.task_id)]['execution_clock']['charged_ms'],3600000)
        with patch.object(f.runtime,'dispatch',side_effect=AssertionError('Refresh only authority, retain reviewed Workers')):
            p=self.ok('status','--for-operation','resume','--seconds','3600',status='CONTINUATION_PROPOSED')
            self.assertTrue(p['approval'].startswith('pc2.'))
            authorized=self.ok('resume','--reviewed',p['approval'],'--authorize-execution',status='CONTINUATION_AUTHORIZED')
            ordinary=authorized['result']['execution_preview']['approval']
            self.ok('resume','--reviewed',ordinary,'--authorize-execution',status='LOCAL_DRAFT_CODE_REVIEWED')
            self.reopen();p=self.ok('publication-preview',status='PUBLICATION_PROPOSED')
            idle=deepcopy(self.clock());f.now+=400  # Beyond the finite300s machine allowance.
            self.assertEqual(self.clock(),idle)
            self.assertLess(f.now,f.personal.plan['window']['expires_at'])
            again=self.ok('publication-preview',status='PUBLICATION_PROPOSED');self.assertEqual(again['approval'],p['approval'])
            self.ok('publish','--reviewed',p['approval'],'--authorize-publication','--accept-plan-unavailable',
                '--assume-administrative-quiescence','--confirm-project-publication-rules',status='PUBLISHED_UNACCEPTED')
        self.reopen();pub=PersonalPublication(f.c,transport=f.http);row=pub.record();action=pub.journal.effect_row(row['action_id'])
        self.assertEqual(pub.journal.effect_row(old_row['action_id']),old_action)
        self.assertEqual((row['view'],row['approval']),(old_row['view'],old_token))
        self.assertEqual(action['effect']['logical_step'],old_action['effect']['logical_step'])
        self.assertEqual(action['effect']['predecessor'],old_action['effect']['permit']['token'])
        guard=pub.guard._snapshot(f.c.task_id,row['requirement'])[2]
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'],2)
        self.assertTrue(0<action['effect']['clock']['limit_ms']<=300000)
        self.assertEqual(f.c.workers.records(),workers);self.assertEqual(f.c.record(),run)
        self.assertEqual(len(f.requests),4)
        self.assertEqual(f.c.revision(),source);self.assertEqual(value(f.personal.feature,'rev-parse','HEAD^{tree}'),tree)
        self.assertTrue(all(path.read_bytes()==raw for path,raw in proofs.items()))
        self.assertEqual(sum(kind=='ref' for kind,_ in f.http.server.mutations),1)
        self.emit('ORDINAL_TWO_PUBLISHED', action=action, reviewed_source=source, reviewed_tree=tree)

        p=self.ok('pr-preview','--title',self.title,'--body',self.body,status='PR_PROPOSED')
        self.assertIn('plan_disabled_rules_assent',p['result'])
        self.ok('pr-create','--reviewed',p['approval'],'--title',self.title,'--body',self.body,
            '--authorize-pr','--accept-plan-unavailable',*self.effect,status='PR_PRESENT')
        self.assertEqual(len(f.all_pulls),1);self.current_authority()
        p=self.ok('ci-preview',status='ADVANCE_PROPOSED')
        self.ok('check-ci','--reviewed',p['approval'],'--authorize-execution',status='NOT_REQUIRED')
        p=self.ok('product-preview','--for-operation','review',status='ADVANCE_PROPOSED')
        self.ok('product-resume','--for-operation','review','--reviewed',p['approval'],'--authorize-execution',status='PRODUCT_REVIEWED')
        self.reopen();all_workers=deepcopy(f.c.workers.records());self.assertEqual(len(all_workers),5)
        self.assertEqual(len(f.requests),5)
        for before in workers:self.assertIn(before,all_workers)
        policy=f.product.record()['intents'][0]['view']['facts']['policy']
        self.assertEqual(policy['availability']['protection_absence'],'NOT_INDEPENDENTLY_OBSERVED')
        self.assertEqual(policy['availability']['rules']['status'],'PLAN_UNAVAILABLE')
        self.manual_merge();self.reopen();self.ok('product-status',status='MERGED_EXTERNALLY_VERIFIED')
        p=self.ok('completion-preview',status='COMPLETION_PROPOSED')
        self.ok('complete','--reviewed',p['approval'],'--authorize-memory-write','--confirm-project-acceptance',status='ACCEPTED_COMPLETION')
        options=('--next-issue','2','--path','product','--feature-branch','work/issue-2','--no-github-ci','--seconds','3600')
        denied,code=self.command('next-preview',*options)
        self.assertEqual((code,denied['status']),(4,'BLOCKED'),denied)
        self.assertFalse((f.personal.state/'next-intent.json').exists())
        p=self.ok('report-preview',status='REPORT_PROPOSED')
        self.ok('report','--reviewed',p['approval'],'--authorize-report',*self.effect,status='REPORTED')
        self.assertEqual(len(f.all_comments),1)
        self.reopen();f.synchronize(f.all_pulls[0]['merge_commit_sha'])
        p=self.ok('next-preview',*options,status='NEXT_PROPOSED')
        execute=(*options,'--reviewed',p['approval'],'--setup-approved',p['setup_approval'],'--authorize-memory-write')
        with patch.object(f.runtime,'dispatch',side_effect=AssertionError('NEXT cannot launch a child Worker')):
            result=self.ok('next',*execute,status='NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
            child=load_state(Path(result['result']['directory']));before=child.memory().observation();intent=deepcopy(child.intent)
            self.ok('next',*execute,status='NEXT_ALREADY_ENROLLED')
        self.assertEqual(child.memory().observation(),before);self.assertEqual(child.intent,intent)
        self.assertFalse(before['tasks']);self.assertEqual(child.admission_plan['execution_semantics']['task_ms'],3600000)
        self.assertEqual(f.c.workers.records(),all_workers)
        self.assertEqual(len(f.all_pulls),1);self.assertEqual(len(f.all_comments),1)
        self.assertFalse(any(method=='PUT' for method,_,_ in f.http.effects))
        self.assertEqual(f.c.memory._read_ref(checkpoint)[0]['execution']['actions'][old_row['action_id']],old_action)
        self.emit('COMPLETE_REPORT_NEXT', child_directory=str(child.directory), child_admission=digest(child.admission_plan),
            original_workers=len(workers), total_workers=len(all_workers), pr_count=len(f.all_pulls), report_count=len(f.all_comments),
            ci='NOT_REQUIRED', policy=policy)
