"""Focused H3 initial/unadmitted recovery through the production personal CLI."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_memory import ExecutionJournal, invocation_lock
from adp.guard import ProgressGuard
from adp.personal_publication import PersonalPublication
from adp.schema import encode
from adp.storage import atomic
import test_publication_consent as h3


class PublicationUnadmittedTests(unittest.TestCase):
    def setUp(self):
        self.h=h3.PublicationConsentTests('runTest')
        self.h.setUp(); self.addCleanup(self.h.doCleanups); self.f=self.h.f

    def retained(self, boundary):
        f=self.f; pub=f.ready(); view,_,binding=pub.proposed()
        approval='.'.join(('publish1',str(view['issued_at']),str(view['expires_at']),view['nonce'],
            digest({'view':view,'private_credential':binding})))
        target,name,error={
            'intent':(PersonalPublication,'initialize',OSError('Controlled initial intent/initialize gap')),
            'descriptor':(ExecutionJournal,'declare_effect',OSError('Controlled descriptor/declaration gap')),
            'prepared':(ExecutionJournal,'reserve_effect',OSError('Controlled declaration/admission gap')),
            'refused':(ProgressGuard,'begin',ADPError('Controlled before original admission')),
        }[boundary]
        with patch.object(target,name,side_effect=error):result,code=f.invoke(approval)
        self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
        pub=f.reopen(); row=deepcopy(pub.record()); before=f.c.memory.observation()
        self.assertEqual(row['approval'],approval)
        self.assertEqual(row['action_id'],digest({'personal-publication':row['view']}))
        action=before['state']['execution']['actions'].get(row['action_id'])
        if boundary in ('intent','descriptor'):
            self.assertIsNone(action)
            self.assertIsNone(row['reservation'] if boundary=='intent' else row['reservation']['permit'])
        else:
            self.assertEqual(action['status'],'PREPARED' if boundary=='prepared' else 'OBSERVED')
            if boundary=='refused':self.assertEqual(action['observation']['reference'],'network:unadmitted')
            self.assertIsNone(action['effect']['permit']); self.assertIsNone(action['effect']['clock'])
            self.assertIsNone(action['effect']['facts_checkpoint'])
            _,_,guard=pub.guard._snapshot(f.c.task_id,row['requirement'])
            self.assertIsNone(guard['active']); self.assertIsNone(guard['last'])
            self.assertEqual(guard['sequence'],action['effect']['seed']['sequence'])
        self.assertFalse(f.http.server.mutations)
        return pub,row,deepcopy(action)

    def recover(self,boundary):
        f=self.f; pub,row,original=self.retained(boundary)
        workers=deepcopy(f.c.workers.records()); run=deepcopy(f.c.record()); sha=f.c.revision()
        f.now+=10000; f.reopen()
        self.assertGreater(f.now,row['view']['expires_at'])
        self.assertGreater(f.now,f.personal.plan['window']['expires_at'])
        if boundary=='prepared':
            with invocation_lock(f.c.memory.control,memory=f.c.memory):f.c.open_task_clock()
            clock=f.clock(); end=(clock['open']['started_ms']+clock['allowance_ms']-clock['charged_ms']+1000)/1000
            with patch('time.monotonic',return_value=end):
                with invocation_lock(f.c.memory.control,memory=f.c.memory):f.c.close_task_clock()
            self.assertGreater(f.clock()['charged_ms'],f.clock()['allowance_ms'])
            reset,code=self.h.command('task-time-preview')
            self.assertEqual((code,reset['status']),(0,'TASK_TIME_RESET_PROPOSED'),reset)
            reset,code=self.h.command('reset-task-time','--reviewed',reset['approval'],'--authorize-memory-write')
            self.assertEqual((code,reset['status']),(0,'TASK_TIME_RESET'),reset)
            f.reopen(); self.assertEqual(f.clock()['charged_ms'],0); self.assertIsNone(f.clock()['open'])
        with patch.object(f.runtime,'dispatch',side_effect=AssertionError('Retain completed Workers')):
            self.h.current_authority()
            proposal=self.h.proposal(); again=self.h.proposal()
            self.assertEqual(proposal['approval'],again['approval'])
            pub=f.reopen(); current=pub.record()
            self.assertEqual(current,row)
            actions=f.c.memory.observation()['state']['execution']['actions']
            self.assertEqual(actions.get(row['action_id']),original)
            published,code=f.invoke(proposal['approval'])
        self.assertEqual((code,published['status']),(0,'PUBLISHED_UNACCEPTED'),published)
        pub=f.reopen(); current=pub.record(); action=pub.journal.effect_row(current['action_id'])
        self.assertEqual(current['action_id'],row['action_id'])
        self.assertEqual((current['view'],current['approval']),(row['view'],row['approval']))
        if original is not None:self.assertEqual(action['effect']['seed'],original['effect']['seed'])
        self.assertEqual(action['effect']['logical_step'],digest({'personal-publication':row['view']}))
        self.assertIsNone(action['effect']['predecessor'])
        _,_,guard=pub.guard._snapshot(f.c.task_id,current['requirement'])
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'],1)
        self.assertEqual(len([a for a in pub.journal.inspect()['state']['execution']['actions'].values()
            if a.get('effect',{}).get('permit') is not None]),1)
        self.assertEqual(f.c.workers.records(),workers); self.assertEqual(f.c.record(),run)
        self.assertEqual(f.c.revision(),sha); self.assertEqual(sum(kind=='ref' for kind,_ in f.http.server.mutations),1)
        self.assertIsNone(f.clock()['open'])

    def test_initial_saved_intent_after_expiry_admits_only_first_attempt(self):
        self.recover('intent')

    def test_initial_descriptor_without_declaration_after_expiry(self):
        self.recover('descriptor')

    def test_observed_unadmitted_after_refusal_can_obtain_current_proposal(self):
        self.recover('refused')

    def test_prepared_unadmitted_after_interruption_can_obtain_current_proposal(self):
        self.recover('prepared')

    def test_direct_publish_rejects_native_claim_before_unadmitted_physical_admission(self):
        f=self.f; pub,row,action=self.retained('refused')
        f.now+=10000; f.reopen(); self.h.current_authority()
        approval=self.h.proposal()['approval']; pub=f.reopen()
        before=deepcopy(f.c.memory.observation()['state'])
        workers=deepcopy(f.c.workers.records()); run=deepcopy(f.c.record()); sha=f.c.revision()
        claim=pub.port._claim_path(row['action_id'])
        native=encode(pub.port._claim(row['action_id'],action))
        atomic(claim,native,replace=False)  # Contradict the proven unadmitted seed after approval.
        with patch.object(f.runtime,'dispatch',side_effect=AssertionError('Retain completed Workers')) as dispatch:
            result,code=f.invoke(approval)  # Direct execution; no new preview can supply this fence.
        self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
        dispatch.assert_not_called()
        pub=f.reopen(); after=f.c.memory.observation()['state']
        self.assertEqual(after['execution']['actions'],before['execution']['actions'])
        self.assertEqual(after['progress_guard'],before['progress_guard'])
        self.assertIsNone(pub.journal.effect_row(row['action_id'])['effect']['permit'])
        self.assertEqual(pub.record(),row); self.assertEqual(claim.read_bytes(),native)
        self.assertEqual(f.c.workers.records(),workers); self.assertEqual(f.c.record(),run)
        self.assertEqual(f.c.revision(),sha); self.assertFalse(f.http.server.mutations)

    def test_initial_intent_rejects_bad_binding_recorded_permit_and_native_claim(self):
        f=self.f; pub,row,_=self.retained('intent'); before=f.c.memory.observation(); f.now+=10000
        for field,value in (('action_id','f'*64),('approval','publish3.'+'f'*64),
                ('reservation',{'permit':{'token':'f'*64}})):
            with self.subTest(field=field):
                pub.save({**row,field:value})  # Deliberately contradictory disposable input.
                result,code=self.h.command('status','--for-operation','resume','--seconds','3600')
                self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
                f.reopen(); self.assertEqual(f.c.memory.observation(),before)
                pub=f.reopen(); pub.save(row)  # Restore only this fixture's exact original bytes.
        claim=pub.port._claim_path(row['action_id']); claim.symlink_to(f.base/'missing-claim')
        result,code=self.h.command('status','--for-operation','resume','--seconds','3600')
        self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
        claim.unlink()
        owner=pub.service.effect_path(row['action_id']); owner.mkdir(parents=True)
        result,code=self.h.command('status','--for-operation','resume','--seconds','3600')
        self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
        f.reopen(); self.assertEqual(f.c.memory.observation(),before)
        self.assertFalse(f.http.server.mutations)

    def test_initial_root_cannot_hide_other_publication_history(self):
        f=self.f; pub,row,_=self.retained('intent')
        published,code=f.invoke(row['approval'])
        self.assertEqual((code,published['status']),(0,'PUBLISHED_UNACCEPTED'),published)
        pub=f.reopen(); before=f.c.memory.observation(); original=deepcopy(pub.record())
        view={**row['view'],'nonce':'e'*32}
        token='.'.join(('publish1',str(view['issued_at']),str(view['expires_at']),view['nonce'],
            digest({'view':view,'private_credential':row['credential_binding']})))
        # A mathematically valid different private root is not the original task history.
        pub.save({**row,'view':view,'approval':token,'action_id':digest({'personal-publication':view})})
        f.now+=10000
        result,code=self.h.command('status','--for-operation','resume','--seconds','3600')
        self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
        f.reopen(); self.assertEqual(f.c.memory.observation(),before)
        pub=f.reopen(); pub.save(original)
        self.assertEqual(sum(kind=='ref' for kind,_ in f.http.server.mutations),1)

    def test_admitted_unbound_seed_cannot_borrow_unadmitted_recovery(self):
        f=self.f; pub=f.ready(); proposal=self.h.proposal(); begin=ProgressGuard.begin
        def admitted(g,*args,**kwargs):
            begin(g,*args,**kwargs); raise ADPError('Controlled after actual admission before journal binding')
        with patch.object(ProgressGuard,'begin',admitted):result,code=f.invoke(proposal['approval'])
        self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
        pub=f.reopen(); row=pub.record(); old=deepcopy(pub.journal.effect_row(row['action_id']))
        self.assertIsNone(old['effect']['permit'])
        _,_,guard=pub.guard._snapshot(f.c.task_id,row['requirement']); active=deepcopy(guard['active'])
        self.assertEqual(active['lineage']['ordinal'],1)
        f.now+=10000
        with patch.object(f.http,'request',side_effect=AssertionError('No new request under an active reservation')):
            result,code=self.h.command('status','--for-operation','resume','--seconds','3600')
            self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
            result,code=self.h.command('publication-preview')
            self.assertEqual(code,4,result); self.assertIsNone(result['approval'])
        self.assertEqual(pub.journal.effect_row(row['action_id']),old)
        self.assertEqual(pub.guard._snapshot(f.c.task_id,row['requirement'])[2]['active'],active)
        result,code=f.invoke(row['approval'],reconcile=True)
        self.assertEqual((code,result['status']),(4,'NETWORK_ATTEMPT_STOPPED'),result)
        _,_,guard=pub.guard._snapshot(f.c.task_id,row['requirement'])
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'],1)
        self.assertFalse(f.http.server.mutations)

    def test_unadmitted_fact_survives_owner_release_without_execution_authority(self):
        f=self.f; pub,row,action=self.retained('prepared')
        f.c.memory.handoff()
        observed=f.c.memory.observation(); self.assertFalse(observed['local_owner'])
        self.assertTrue(ProgressGuard(f.c.memory).settled_action(action))
        result,code=self.h.command('status','--for-operation','resume','--seconds','3600')
        self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
        self.assertEqual(f.c.memory.observation(),observed)
        self.assertEqual(pub.journal.effect_row(row['action_id']),action)
        self.assertFalse(f.http.server.mutations)
