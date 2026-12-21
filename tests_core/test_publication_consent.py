"""H3 through parsed production CLI and disposable native controlled fixtures."""
from copy import deepcopy
import time
import unittest
from unittest.mock import patch

from adp.cli import parser
from adp.discovery_schema import digest
from adp.discovery_github import Response
from adp.errors import ADPError
from adp.execution_memory import ExecutionJournal, invocation_lock
from adp.execution_ports import UnconfirmedValidation
from adp.git import value
from adp.guard_types import Attestation
from adp.personal_cli import run
from adp.personal_publication import PersonalPublication
from adp.schema import key
from adp.personal_storage import read_private
import test_publication_clock as publication


class PublicationConsentTests(unittest.TestCase):
    def setUp(self):
        self.f = publication.PublicationClockTests('runTest')
        self.f.setUp(); self.addCleanup(self.f.doCleanups)

    def command(self, verb, *extra):
        f = self.f
        args = parser().parse_args(['codex', verb, '--personal', '--repo', str(f.a),
            '--remote', 'forge', '--directory', str(f.directory), *extra])
        return run(args, transport=f.transport, runtime=f.runtime, clock=lambda:f.now,
            publication_transport=f.http)

    def proposal(self):
        result, code = self.command('publication-preview')
        self.assertEqual((code,result['status']),(0,'PUBLICATION_PROPOSED'),result)
        self.assertIsNotNone(result['approval'],result)
        return result

    def current_authority(self, *, publication_approval=None):
        f = self.f
        proposal, code = self.command('status','--for-operation','resume','--seconds','3600')
        self.assertEqual((code,proposal['status']),(0,'CONTINUATION_PROPOSED'),proposal)
        consent, code = self.command('resume','--reviewed',proposal['approval'],'--authorize-execution')
        self.assertEqual((code,consent['status']),(0,'CONTINUATION_AUTHORIZED'),consent)
        ordinary = consent['result']['execution_preview']['approval']
        blocked, code = self.command('publication-preview')
        self.assertEqual(code,4,blocked); self.assertIsNone(blocked['approval'])  # Consume the parked response first.
        if publication_approval is not None:
            pending = deepcopy(f.clock())
            self.assertEqual(pending['waiting']['choice']['operation'], 'resume')
            refused, code = f.invoke(publication_approval)
            self.assertEqual((code,refused['status']),(4,'BLOCKED'),refused)
            self.assertEqual(f.clock(),pending)
            self.assertFalse(f.http.server.mutations)
            self.assertFalse(f.c.memory.observation()['state']['execution']['actions'])
        resumed, code = self.command('resume','--reviewed',ordinary,'--authorize-execution')
        self.assertEqual((code,resumed['status']),(0,'LOCAL_DRAFT_CODE_REVIEWED'),resumed)
        f.reopen(); f.c.live()

    def settled_original(self):
        """Use the original publish1 protocol, still verified by the real CLI."""
        f=self.f; pub=f.ready()
        view, _, binding = pub.proposed()
        approval='.'.join(('publish1',str(view['issued_at']),str(view['expires_at']),view['nonce'],
            digest({'view':view,'private_credential':binding})))
        original=PersonalPublication.attempt_proof
        def predispatch(p,purpose,subject,payload):
            if purpose=='dispatch-clock':raise ADPError('Controlled original permit/dispatch-clock gap')
            return original(p,purpose,subject,payload)
        with patch.object(PersonalPublication,'attempt_proof',predispatch):failed,code=f.invoke(approval)
        self.assertEqual((code,failed['status']),(4,'BLOCKED'),failed)
        with patch.object(f.http,'request',side_effect=AssertionError('Native PREPARED settlement needs no HTTP')):
            settled,code=f.invoke(approval,reconcile=True)
        self.assertEqual((code,settled['status']),(4,'NETWORK_ATTEMPT_STOPPED'),settled)
        self.assertEqual(tuple(settled['result']['facts'][n] for n in ('dispatch','stop','effect','outcome')),
            ('NOT_DISPATCHED','NOT_STARTED','NONE','NOTRUN'))
        pub=f.reopen(); row=deepcopy(pub.record()); action=deepcopy(pub.journal.effect_row(row['action_id']))
        self.assertEqual(action['status'],'PREPARED')
        _,_,guard=pub.guard._snapshot(f.c.task_id,row['requirement'])
        self.assertIsNone(guard['active']); self.assertEqual(guard['mode'],'normal')
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'],1)
        return pub,approval,row,action

    def test_ordinary_delayed_approval_uses_current_bounded_admission_once(self):
        f=self.f; pub=f.ready(); workers=deepcopy(f.c.workers.records()); sha=f.c.revision()
        proposal=self.proposal()
        f.now=proposal['result']['expires_at']+1  # Beyond the former publication window.
        self.assertLess(f.now,f.personal.plan['window']['expires_at'])
        with patch.object(f.runtime,'dispatch',side_effect=AssertionError('Retain completed Workers')):
            published,code=f.invoke(proposal['approval'])
        self.assertEqual((code,published['status']),(0,'PUBLISHED_UNACCEPTED'),published)
        pub=f.reopen(); row=pub.record(); action=pub.journal.effect_row(row['action_id'])
        self.assertEqual(f.c.workers.records(),workers); self.assertEqual(f.c.revision(),sha)
        self.assertIsNone(f.clock()['open'])
        self.assertLessEqual(action['effect']['clock']['limit_ms'],pub.service.limits.operation_timeout_seconds*1000)
        self.assertGreater(action['effect']['clock']['limit_ms'],0)
        self.assertEqual(sum(kind=='ref' for kind,_ in f.http.server.mutations),1)
        before=deepcopy(action)
        with patch.object(f.http,'request',side_effect=AssertionError('Replay must not use HTTP')):
            replay,code=f.invoke(row['approval'],reconcile=True)
        self.assertEqual((code,replay['status']),(0,'PUBLISHED_UNACCEPTED'),replay)
        self.assertEqual(pub.journal.effect_row(row['action_id']),before)

    def test_legacy_settled_original_recovers_after_both_expiries_and_explicit_reset(self):
        f=self.f; pub,old_approval,old_row,old_action=self.settled_original()
        workers=deepcopy(f.c.workers.records()); run_before=deepcopy(f.c.record()); sha=f.c.revision()
        tree=value(f.personal.feature,'rev-parse','HEAD^{tree}')
        proofs={p:p.read_bytes() for p in pub.evidence.glob('*.json')}
        with invocation_lock(f.c.memory.control,memory=f.c.memory):f.c.open_task_clock()
        clock=f.clock(); end=(clock['open']['started_ms']+clock['allowance_ms']-clock['charged_ms']+1000)/1000
        with patch('time.monotonic',return_value=end):
            with invocation_lock(f.c.memory.control,memory=f.c.memory):f.c.close_task_clock()
        self.assertGreater(f.clock()['charged_ms'],f.clock()['allowance_ms'])
        f.now+=10000; f.reopen()
        self.assertGreater(f.now,old_row['view']['expires_at'])
        self.assertGreater(f.now,f.personal.plan['window']['expires_at'])
        reset,code=self.command('task-time-preview')
        self.assertEqual((code,reset['status']),(0,'TASK_TIME_RESET_PROPOSED'),reset)
        reset,code=self.command('reset-task-time','--reviewed',reset['approval'],'--authorize-memory-write')
        self.assertEqual((code,reset['status']),(0,'TASK_TIME_RESET'),reset)
        f.reopen(); self.assertEqual(f.clock()['charged_ms'],0); self.assertIsNone(f.clock()['open'])
        with patch.object(f.runtime,'dispatch',side_effect=AssertionError('No completed Worker repeats')):
            self.current_authority()
            proposal=self.proposal()
            again=self.proposal(); self.assertEqual(again['approval'],proposal['approval'])
            published,code=f.invoke(proposal['approval'])
        self.assertEqual((code,published['status']),(0,'PUBLISHED_UNACCEPTED'),published)
        pub=f.reopen(); current=pub.record(); action=pub.journal.effect_row(current['action_id'])
        self.assertEqual(pub.journal.effect_row(old_row['action_id']),old_action)
        self.assertEqual((current['view'],current['approval']),(old_row['view'],old_approval))
        self.assertEqual(action['effect']['logical_step'],old_action['effect']['logical_step'])
        self.assertEqual(action['effect']['predecessor'],old_action['effect']['permit']['token'])
        _,_,guard=pub.guard._snapshot(f.c.task_id,current['requirement'])
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'],2)
        self.assertEqual(f.c.workers.records(),workers); self.assertEqual(f.c.record(),run_before)
        self.assertEqual(f.c.revision(),sha); self.assertEqual(value(f.personal.feature,'rev-parse','HEAD^{tree}'),tree)
        self.assertTrue(all(p.read_bytes()==body for p,body in proofs.items()))
        self.assertEqual(sum(kind=='ref' for kind,_ in f.http.server.mutations),1)
        self.assertEqual(len([a for a in pub.journal.inspect()['state']['execution']['actions'].values()
            if a.get('effect',{}).get('logical_step')==old_action['effect']['logical_step']]),2)
        self.assertIsNone(f.clock()['open'])

    def test_same_publication_answer_survives_expired_enclosing_authority(self):
        """An exact delayed PUSH uses its own permit after ordinary consent settles."""
        f=self.f; f.ready(); proposal=self.proposal()
        workers=deepcopy(f.c.workers.records()); sha=f.c.revision(); parked=deepcopy(f.clock())
        tree=value(f.personal.feature,'rev-parse','HEAD^{tree}')
        self.assertIsNone(parked['open'])
        f.now+=10000; f.reopen()
        self.assertEqual(f.clock(),parked)
        with patch.object(f.runtime,'dispatch',side_effect=AssertionError('No completed Worker repeats')):
            refused,code=f.invoke(proposal['approval'])
            self.assertEqual((code,refused['status']),(4,'BLOCKED'),refused)
            self.assertFalse(f.http.server.mutations)
            self.assertFalse(f.c.memory.observation()['state']['execution']['actions'])
            self.current_authority(publication_approval=proposal['approval'])
            self.assertEqual(self.proposal()['approval'],proposal['approval'])
            grant=deepcopy(f.personal.grant)
            self.assertTrue(grant['approval'].startswith('pc2.'))
            f.now+=10000  # The same answer can now obtain its operation's finite window.
            self.assertGreater(f.now,grant['expires_at'])
            f.reopen(); before=deepcopy(f.clock())
            self.assertIsNone(before['waiting'])
            at=[int(time.monotonic())+1]; proposed=PersonalPublication.proposed

            def prepare(owner, *args, **kwargs):
                self.assertIsNotNone(f.clock()['open'])
                at[0]+=2
                return proposed(owner, *args, **kwargs)

            # Model two seconds of preparation independently of fixture host load.
            with patch('time.monotonic',side_effect=lambda:at[0]), patch.object(PersonalPublication,'proposed',prepare):
                published,code=f.invoke(proposal['approval'])
        self.assertEqual((code,published['status']),(0,'PUBLISHED_UNACCEPTED'),published)
        pub=f.reopen(); self.assertEqual(f.c.workers.records(),workers); self.assertEqual(f.c.revision(),sha)
        self.assertEqual(value(f.personal.feature,'rev-parse','HEAD^{tree}'),tree)
        self.assertEqual(f.personal.grant,grant)
        row=pub.record()
        self.assertEqual((row['approval'],row['view']['issued_at']),(proposal['approval'],f.now))
        self.assertLessEqual(row['view']['expires_at']-f.now,300)
        action=pub.journal.effect_row(row['action_id'])
        self.assertLessEqual(action['effect']['clock']['limit_ms'],pub.service.limits.operation_timeout_seconds*1000)
        clock=f.clock()
        self.assertEqual(clock['allowance_ms'],parked['allowance_ms'])
        self.assertEqual(clock['charged_ms'],before['charged_ms']+2000)
        self.assertLess(clock['charged_ms'],parked['allowance_ms'])
        self.assertIsNone(clock['open'])
        self.assertEqual(sum(kind=='ref' for kind,_ in f.http.server.mutations),1)

    def test_expired_authority_recovers_only_authentic_undeclared_successor(self):
        f=self.f; pub,old_approval,old_row,old_action=self.settled_original()
        workers=deepcopy(f.c.workers.records()); sha=f.c.revision(); proposal=self.proposal()
        with patch.object(ExecutionJournal,'declare_effect',side_effect=OSError('Controlled original selector/declaration gap')):
            stopped,code=f.invoke(proposal['approval'])
        self.assertEqual((code,stopped['status']),(4,'BLOCKED'),stopped)
        pub=f.reopen(); cursor=deepcopy(pub.record()); before=f.c.memory.observation()
        self.assertNotEqual(cursor['action_id'],old_row['action_id'])
        self.assertNotIn(cursor['action_id'],before['state']['execution']['actions'])
        self.assertEqual(pub.journal.effect_row(old_row['action_id']),old_action)
        f.now+=10000
        # A corrupt private selector is negative fixture input, never a repair
        # or authority source. Restore only this disposable fixture's exact bytes.
        pub.save({**cursor,'action_id':'e'*64})
        denied,code=self.command('status','--for-operation','resume','--seconds','3600')
        self.assertEqual((code,denied['status']),(4,'BLOCKED'),denied)
        f.reopen(); self.assertEqual(f.c.memory.observation(),before)
        pub=f.reopen(); pub.save(cursor)
        with patch.object(f.runtime,'dispatch',side_effect=AssertionError('Retain completed Workers')):
            self.current_authority()
            current=self.proposal(); published,code=f.invoke(current['approval'])
        self.assertEqual((code,published['status']),(0,'PUBLISHED_UNACCEPTED'),published)
        pub=f.reopen(); self.assertEqual(pub.record()['action_id'],cursor['action_id'])
        self.assertEqual(pub.journal.effect_row(old_row['action_id']),old_action)
        self.assertEqual((pub.record()['view'],pub.record()['approval']),(old_row['view'],old_approval))
        _,_,guard=pub.guard._snapshot(f.c.task_id,cursor['requirement'])
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'],2)
        self.assertEqual(f.c.workers.records(),workers); self.assertEqual(f.c.revision(),sha)
        self.assertEqual(sum(kind=='ref' for kind,_ in f.http.server.mutations),1)

    def test_current_credential_scope_and_native_permissions_refuse_stale_answer(self):
        f=self.f; f.ready(); proposal=self.proposal(); before=deepcopy(f.c.workers.records())
        originals=f.transport.api.responses
        issue_path=f.prefix+'/issues/1'; repo_path=f.prefix
        issue=originals[issue_path]; repo=originals[repo_path]
        changed_issue=Response(200,{**issue.body,'body':issue.body['body']+'\nChanged required behavior'})
        changed_repo=Response(200,{**repo.body,'permissions':{'pull':True,'push':False,'admin':False}})
        for kind in ('credential','scope','permission'):
            with self.subTest(kind=kind):
                if kind=='credential':f.http.credential_binding='d'*64
                if kind=='scope':originals[issue_path]=changed_issue
                if kind=='permission':originals[repo_path]=changed_repo
                result,code=f.invoke(proposal['approval'])
                self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
                f.reopen(); self.assertFalse(f.c.memory.observation()['state']['execution']['actions'])
                self.assertFalse(f.http.server.mutations); self.assertEqual(f.c.workers.records(),before)
                f.http.credential_binding='c'*64; originals[issue_path]=issue; originals[repo_path]=repo

    def test_current_machine_window_remains_finite_and_proofs_cannot_escape_it(self):
        f=self.f; pub=f.ready(); proposal=self.proposal(); validate=PersonalPublication.validate_dispatch
        seen=[]
        def expired(p,**kwargs):
            seen.append(deepcopy(p._current)); f.now=p._current['expires_at']+1
            self.assertLess(f.now,f.personal.plan['window']['expires_at'])
            return validate(p,**kwargs)
        with patch.object(PersonalPublication,'validate_dispatch',expired):result,code=f.invoke(proposal['approval'])
        self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
        self.assertEqual(len(seen),1); self.assertLessEqual(seen[0]['expires_at']-seen[0]['issued_at'],300)
        self.assertFalse(f.http.server.mutations)
        pub=f.reopen(); self.assertIsNone(pub._current)
        proofs=[(p,read_private(p)) for p in pub.evidence.glob('*.json')]
        nonfactual=[(p,b) for p,b in proofs if b['kind']!='attempt' or b['purpose']!='settlement']
        self.assertTrue(nonfactual)
        for path,body in nonfactual:
            proof=Attestation(body['principal'],'personal-publication:'+path.stem,body['subject'])
            self.assertFalse(pub.verify(proof,purpose=body['purpose'],subject=body['subject']))

    def test_unknown_stop_refuses_current_preview_and_replay_without_another_attempt(self):
        f=self.f; pub=f.ready(); proposal=self.proposal(); request=f.http.request
        def unknown(method,path,body,**kwargs):
            if method=='POST' and '/git/' in path:
                self.assertTrue(f.http.authorize_write())
                raise UnconfirmedValidation('fixture:unknown-publication-stop',str(f.directory))
            return request(method,path,body,**kwargs)
        with patch.object(f.http,'request',unknown):result,code=f.invoke(proposal['approval'])
        self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
        pub=f.reopen(); row=pub.record(); old=deepcopy(pub.journal.effect_row(row['action_id']))
        markers={p:p.read_bytes() for p in f.c.memory.control.glob('network-stop-*.json')}
        self.assertTrue(markers)
        f.now+=10000
        with patch.object(f.http,'request',side_effect=AssertionError('Unknown stop forbids another request')):
            preview,code=self.command('publication-preview')
            self.assertEqual(code,4,preview); self.assertIsNone(preview['approval'])
            replay,code=f.invoke(proposal['approval'])
            self.assertEqual((code,replay['status']),(4,'BLOCKED'),replay)
        self.assertEqual(pub.journal.effect_row(row['action_id']),old)
        self.assertEqual({p:p.read_bytes() for p in f.c.memory.control.glob('network-stop-*.json')},markers)
        self.assertEqual(len(pub.journal.inspect()['state']['execution']['actions']),1)
        self.assertFalse(f.http.server.mutations)
