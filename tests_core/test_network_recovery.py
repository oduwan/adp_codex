"""E owner proof with disposable Git and real controlled-participant receipts.

The provider transport is controlled; no live provider/model or F/G acceptance.
"""
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

from adp.network_http import RequestNotLaunched
from adp.network_objects import closure
from adp.runtime_limits import AuthorizationPredicate, authorization_require
from personal_product_fixtures import ProductFixture
import test_personal_product_attempts as native_fixtures


class NetworkRecoveryTests(ProductFixture):
    enroll = native_fixtures.PersonalProductAttemptTests.enroll

    @staticmethod
    def nonlaunch():
        try:authorization_require(False,'Controlled completed refusal','CALLBACK_DENIED')
        except AuthorizationPredicate as predicate:raise RequestNotLaunched(predicate)

    def seven_object_ready(self):
        original_enroll = self.enroll
        def enroll(*a, **k):
            self.choices = replace(self.choices, paths=("product","part-a","part-b","part-c","part-d"))
            original_enroll(*a, **k)
            text = self.command.read_text().replace("(root/'product').write_text('original ticket implemented\\n')",
                "(root/'product').write_text('original ticket implemented\\n');[(root/('part-'+c)).write_text('controlled '+c) for c in 'abcd']")
            self.command.write_text(text)
        with patch.object(self,'enroll',side_effect=enroll):pub = self.ready()
        objects = closure(self.personal.feature,self.c.revision(),pub.service.known_commit)
        self.assertEqual(len(objects),7)
        return pub, objects

    def test_partial_seven_objects_one_successor_preserves_reviews_and_charges(self):
        pub, objects = self.seven_object_ready()
        approval = pub.preview()['approval']
        before = deepcopy(self.c.workers.records());sha = self.c.revision()
        request = self.http.request;objects_entered = []
        def interrupted(method,path,body,**kw):
            if method == 'POST' and '/git/' in path:
                objects_entered.append(path)
                if len(objects_entered) == 3:
                    self.assertTrue(self.http.authorize_write());self.nonlaunch()
            return request(method,path,body,**kw)
        with patch.object(self.http,'request',side_effect=interrupted):result = self.publish(approval)
        self.assertEqual(result['status'],'NETWORK_ATTEMPT_STOPPED')
        self.assertEqual((result['facts']['stop'],result['facts']['effect']),('STOPPED','ABSENT'))
        first = pub.record()['action_id']
        original = deepcopy(pub.journal.inspect()['state']['execution']['actions'][first])
        self.assertEqual(len(pub.service._effect_record(first)['objects']),2)
        self.assertEqual(len([v for kind,v in self.http.server.mutations if kind == 'ref']),0)
        restarted = self.reconnect_publisher()
        remaining=[];admit=restarted.admit_objects;upload=restarted.service.upload
        def admission(items,budget):
            remaining.append((items,budget,budget.calls))
            self.assertEqual(tuple(o.oid for o in items),tuple(o.oid for o in objects[2:]))
            # Negative-only lower bound, isolated from the real operation budget.
            # Required policy/ref/authorization reads remain separately charged.
            from adp.personal_publication import PersonalPublication
            from adp.runtime_limits import Budget
            from adp.errors import ADPError
            probe=PersonalPublication.__new__(PersonalPublication)
            for left in (6,5):
                decision=Budget(end=budget.end,maximum_calls=budget.maximum_calls,
                    calls=budget.maximum_calls-left,settings=budget.settings,started=budget.started)
                probe._write_basis={'budget':decision}
                if left == 6:
                    self.assertEqual(probe.admit_objects(items,decision),'LOWER_BOUND_FITS')
                    with self.assertRaises(ADPError):probe.admit_objects(objects,decision)
                else:
                    with self.assertRaises(ADPError):probe.admit_objects(items,decision)
                self.assertEqual(decision.calls,budget.maximum_calls-left)
            return admit(items,budget)
        def transferred(items):
            self.assertIs(items,remaining[0][0])
            return upload(items)
        with patch.object(restarted,'admit_objects',side_effect=admission),patch.object(restarted.service,'upload',side_effect=transferred):
            self.assertEqual(self.publish(approval,publisher=restarted)['status'],'PUBLISHED_UNACCEPTED')
        self.assertEqual(len(remaining),1)
        tail=remaining[0][1].calls-remaining[0][2]
        self.assertGreater(tail,6)  # Mandatory reads plus five POSTs and CAS.
        print('R3 successor: acknowledged=2 missing=5 transfer_plus_CAS=6 charged_tail_requests='+str(tail))
        current = restarted.record()['action_id'];self.assertNotEqual(first,current)
        actions = restarted.journal.inspect()['state']['execution']['actions']
        self.assertEqual(actions[first],original)
        self.assertEqual(actions[current]['effect']['predecessor'],original['effect']['permit']['token'])
        self.assertEqual(self.c.workers.records(),before);self.assertEqual(self.c.revision(),sha)
        self.assertEqual(self.http.server.refs()[pub.target.ref],sha)
        self.assertEqual(len([v for kind,v in self.http.server.mutations if kind == 'ref']),1)
        self.assertEqual(len([v for kind,v in self.http.server.mutations if kind != 'ref']),7)
        self.assertEqual(len(restarted.service._effect_record(current)['objects']),7)
        _,_,item = restarted.guard._snapshot(self.c.task_id,restarted.record()['requirement'])
        self.assertEqual(item['last']['settlement']['lineage']['ordinal'],2)
        self.assertEqual(set(item['counters'].values()),{0})

    def test_current_pre_http_deadline_preserves_transfers_and_allows_one_successor(self):
        """The operation fuse expires before final ref launch after seven acknowledgements."""
        from adp.runtime_limits import BudgetRefusal, current_budget, request_remaining
        pub,objects=self.seven_object_ready();approval=pub.preview()['approval']
        workers=deepcopy(self.c.workers.records());sha=self.c.revision();request=self.http.request
        final=[]
        def deadline(method,path,body,**kw):
            from adp.network_http import UPDATE_REFS_MUTATION
            if method == 'POST' and path == '/graphql' and body['query'] == UPDATE_REFS_MUTATION:
                final.append(path);self.assertTrue(self.http.authorize_write())
                budget=current_budget()
                with patch('time.monotonic',return_value=budget.end+1):
                    request_remaining(budget.end,no_transport=True)
            return request(method,path,body,**kw)
        with patch.object(self.http,'request',side_effect=deadline),self.assertRaises(BudgetRefusal) as refused:
            self.publish(approval)
        self.assertEqual(refused.exception.reason,'OPERATION_TIME_EXHAUSTED')
        from adp.runtime_limits import causal_details
        cause = causal_details(refused.exception)
        self.assertEqual((cause['causal_clock'], cause['stop_disposition'], cause['http_client']),
            ('OPERATION_MONOTONIC', 'CONFIRMED', 'NOT_STARTED'))
        self.assertLessEqual(cause['operation_remaining_seconds'], 0)
        first=pub.record()['action_id'];native=pub.service._effect_record(first)
        self.assertEqual(len(native['objects']),7);self.assertEqual(len(final),1)
        self.assertEqual(native['final_request']['status'],'NOT_LAUNCHED')
        self.assertIsNone(native['final_request']['stop_clock'])
        self.assertEqual(len([v for kind,v in self.http.server.mutations if kind=='ref']),0)
        restarted=self.reconnect_publisher()
        result=restarted.reconcile(restarted.record())
        self.assertEqual((result['facts']['stop'],result['facts']['effect']),('STOPPED','ABSENT'))
        original=deepcopy(restarted.journal.effect_row(first))
        self.assertEqual(self.publish(approval,publisher=restarted)['status'],'PUBLISHED_UNACCEPTED')
        successor=restarted.record()['action_id'];self.assertNotEqual(first,successor)
        self.assertEqual(restarted.journal.effect_row(first),original)
        self.assertEqual(restarted.journal.effect_row(successor)['effect']['predecessor'],original['effect']['permit']['token'])
        self.assertEqual(len([v for kind,v in self.http.server.mutations if kind=='ref']),1)
        self.assertEqual(len([v for kind,v in self.http.server.mutations if kind!='ref']),7)
        self.assertEqual(self.c.workers.records(),workers);self.assertEqual(self.c.revision(),sha)
        _,_,item=restarted.guard._snapshot(self.c.task_id,restarted.record()['requirement'])
        self.assertEqual(item['last']['settlement']['lineage']['ordinal'],2)

    def test_later_presence_cannot_overwrite_canonical_negative_after_pointer_gap(self):
        from adp.errors import ADPError
        from network_fixtures import gv
        pub=self.ready();approval=pub.preview()['approval'];request=self.http.request
        def refused(method,path,body,**kw):
            if method == 'POST' and '/git/' in path:
                self.assertTrue(self.http.authorize_write());self.nonlaunch()
            return request(method,path,body,**kw)
        persist=pub.journal.set_effect
        def gap(aid,**values):
            if 'facts_checkpoint' in values:raise OSError('Controlled original negative pointer gap')
            return persist(aid,**values)
        with patch.object(self.http,'request',side_effect=refused),patch.object(pub.journal,'set_effect',side_effect=gap),self.assertRaises(OSError):
            self.publish(approval)
        first=pub.record()['action_id'];original=deepcopy(pub.journal.effect_row(first))
        self.assertIsNone(original['effect']['facts_checkpoint'])
        self.assertEqual(pub.journal.effect_prior(first,pub.guard)['effect'],'ABSENT')
        sha=self.c.revision()
        gv(self.http.server.root,'fetch','--no-tags',str(self.personal.feature),sha)
        gv(self.http.server.root,'update-ref',pub.target.ref,sha)
        workers=deepcopy(self.c.workers.records());mutations=deepcopy(self.http.server.mutations)
        with self.assertRaisesRegex(ADPError,'Later presence contradicts original settled'):
            pub.port.observe(original,on_observation=pub.retain_observation)
        self.assertEqual(pub.journal.effect_row(first),original)
        self.assertEqual(pub.journal.effect_prior(first,pub.guard)['effect'],'ABSENT')
        self.assertEqual(self.http.server.mutations,mutations);self.assertEqual(self.c.workers.records(),workers)
        self.assertIsNone(pub.record()['pending_observation'])

    def test_consumed_prepared_claim_is_settled_then_distinct_successor(self):
        pub = self.ready();approval = pub.preview()['approval']
        prepare = pub.port.prepare_dispatch
        def claimed(*a,**k):
            prepare(*a,**k);raise KeyboardInterrupt('Controlled claim/SUBMITTED gap')
        with patch.object(pub.port,'prepare_dispatch',side_effect=claimed),self.assertRaises(KeyboardInterrupt):self.publish(approval)
        first = pub.record()['action_id'];old_claim = pub.port._claim_path(first).read_bytes()
        self.assertEqual(pub.journal.inspect()['state']['execution']['actions'][first]['status'],'PREPARED')
        restarted = self.reconnect_publisher()
        self.assertEqual(self.publish(approval,publisher=restarted)['status'],'PUBLISHED_UNACCEPTED')
        self.assertEqual(pub.port._claim_path(first).read_bytes(),old_claim)
        facts = restarted.journal.effect_prior(first,restarted.guard)
        self.assertEqual((facts['dispatch'],facts['stop'],facts['effect']),('NOT_DISPATCHED','NOT_STARTED','NONE'))
        self.assertEqual(len(self.c.workers.records()),4)
        self.assertEqual(len([v for kind,v in self.http.server.mutations if kind == 'ref']),1)

    def test_native_publication_and_pr_keep_real_completed_participants(self):
        self.product_ready();before = deepcopy(self.c.workers.records())
        self.create_pr(loss='after')
        self.assertEqual(self.c.workers.records(),before);self.assertEqual(len(before),4)
        self.assertEqual(len(self.http.pulls),1)

    def test_three_admitted_attempts_exhaust_without_refill_or_completed_worker_repetition(self):
        from adp.errors import ADPError
        pub=self.ready();approval=pub.preview()['approval'];before=deepcopy(self.c.workers.records())
        request=self.http.request
        def refused(method,path,body,**kw):
            if method == 'POST' and '/git/' in path:
                self.assertTrue(self.http.authorize_write());self.nonlaunch()
            return request(method,path,body,**kw)
        predecessors=[]
        with patch.object(self.http,'request',side_effect=refused):
            for ordinal in range(1,4):
                pub=self.reconnect_publisher()
                result=self.publish(approval,publisher=pub)
                self.assertEqual(result['status'],'NETWORK_ATTEMPT_STOPPED')
                row=pub.journal.inspect()['state']['execution']['actions'][pub.record()['action_id']]
                predecessors.append((pub.record()['action_id'],deepcopy(row)))
                _,_,item=pub.guard._snapshot(self.c.task_id,pub.record()['requirement'])
                self.assertEqual(item['last']['settlement']['lineage']['ordinal'],ordinal)
            with self.assertRaises(ADPError) as exhausted:self.publish(approval,publisher=self.reconnect_publisher())
        self.assertIn('Three physical attempts exhausted',str(exhausted.exception))
        actions=pub.journal.inspect()['state']['execution']['actions']
        for identifier,row in predecessors:self.assertEqual(actions[identifier],row)
        self.assertEqual(len([row for row in actions.values() if row['effect']['permit'] is not None]),3)
        self.assertEqual(self.c.workers.records(),before);self.assertEqual(self.http.server.mutations,[])
        state=pub.journal.inspect()['state'];task=pub.journal.inspect()['tasks'][next(iter(pub.journal.inspect()['tasks']))]
        pub.guard._clock_quiescent(state,task)

    def test_late_factual_settlement_recovers_stale_unknown_pointer_without_dispatch(self):
        import time
        from adp.discovery_schema import typed
        from adp.guard_types import Permit
        pub=self.ready();approval=pub.preview()['approval'];workers=deepcopy(self.c.workers.records())
        with patch.object(pub,'retain_observation',side_effect=OSError('Controlled lost qualified observation')):
            with self.assertRaises(OSError):self.publish(approval)
        identifier=pub.record()['action_id']
        row=pub.journal.effect_row(identifier)
        self.assertEqual(row['status'],'SUBMITTED')
        self.assertEqual(len([v for kind,v in self.http.server.mutations if kind == 'ref']),1)
        bound=row['effect']['clock'];self.now+=1000
        at=(bound['started_ms']+bound['limit_ms'])/1000+1
        restarted=self.reconnect_publisher();persist=restarted.journal.set_effect;lost=[]
        def projection_gap(aid,**values):
            _,_,item=restarted.guard._snapshot(self.c.task_id,restarted.record()['requirement'])
            if 'facts_checkpoint' in values and (item['last'] or {}).get('settlement',{}).get('facts',{}).get('effect') == 'PRESENT' and not lost:
                lost.append(True);raise OSError('Controlled lost known-facts projection')
            return persist(aid,**values)
        choices=dict(reviewed=approval,authorized=False,assume_quiescence=False,confirm_project_rules=False,
            reconcile_only=True,authorize_memory=True)
        with patch('time.monotonic',return_value=at),patch.object(restarted.journal,'set_effect',side_effect=projection_gap):
            with self.assertRaises(OSError):restarted.publish(**choices)
        checkpoint=restarted.journal.effect_row(identifier)['effect']['facts_checkpoint']
        state,_=self.c.memory._read_ref(checkpoint)
        old=state['progress_guard']['requirements'][restarted.record()['requirement']]
        self.assertEqual(old['active']['facts']['effect'],'UNKNOWN')
        fresh=self.reconnect_publisher()
        with patch('time.monotonic',return_value=at),patch.object(fresh.port,'prepare_dispatch',side_effect=AssertionError('No new execution authority')):
            result=fresh.publish(**choices)
        self.assertEqual((result['status'],result['accounted_outcome'],result['accounted_risk']),('PUBLISHED_UNACCEPTED','PASS',None))
        facts=fresh.journal.effect_prior(identifier,fresh.guard)
        self.assertEqual((facts['stop'],facts['effect']),('STOPPED','PRESENT'))
        _,_,item=fresh.guard._snapshot(self.c.task_id,fresh.record()['requirement'])
        self.assertTrue(item['last']['settlement']['accounting_after_reservation_utc'])
        self.assertEqual(item['last']['settlement']['lineage']['ordinal'],1)
        self.assertEqual(self.c.workers.records(),workers)
        self.assertEqual(len([v for kind,v in self.http.server.mutations if kind == 'ref']),1)

    def test_unadmitted_pr_declaration_can_resume_without_refilling_an_attempt(self):
        from adp.errors import ADPError
        self.product_ready();workers=deepcopy(self.c.workers.records())
        proposal=self.product.proposed('PR',title='Original task implementation',body='Implement the admitted task. Refs #1')
        args=dict(reviewed=proposal['approval'],authorized=True,authorize_memory=True,assume_quiescence=True,
            confirm_rules=True,title=proposal['result']['title'],body=proposal['result']['body'])
        with patch.object(self.product.guard,'begin',side_effect=ADPError('Controlled before admission')):
            with self.assertRaises(ADPError):self.product.intent('PR',**args)
        self.product=self.reconnect_product()
        self.assertEqual(self.product.intent('PR',**args)['status'],'PR_PRESENT')
        self.assertEqual(self.c.workers.records(),workers);self.assertEqual(len(self.http.pulls),1)
        rows=[a for a in self.c.memory.observation()['state']['execution']['actions'].values() if a['operation']=='PR']
        self.assertEqual(len(rows),1);self.assertIsNotNone(rows[0]['effect']['permit'])

    def test_lost_immutable_object_response_retransfers_same_object_without_repeating_reviews(self):
        from adp.network_http import NetworkTransportError
        pub,objects=self.seven_object_ready();approval=pub.preview()['approval']
        workers=deepcopy(self.c.workers.records());sha=self.c.revision();request=self.http.request;objects_entered=[]
        def lost(method,path,body,**kw):
            value=request(method,path,body,**kw)
            if method == 'POST' and '/git/' in path:
                objects_entered.append(path)
                if len(objects_entered)==3:raise NetworkTransportError('Controlled stopped applied immutable response loss')
            return value
        with patch.object(self.http,'request',side_effect=lost):first=self.publish(approval)
        self.assertEqual(first['status'],'NETWORK_ATTEMPT_STOPPED')
        identifier=pub.record()['action_id'];self.assertEqual(len(pub.service._effect_record(identifier)['objects']),2)
        cold=self.reconnect_publisher()
        self.assertEqual(self.publish(approval,publisher=cold)['status'],'PUBLISHED_UNACCEPTED')
        self.assertEqual(self.c.workers.records(),workers);self.assertEqual(self.c.revision(),sha)
        self.assertEqual(sum(kind=='ref' for kind,_ in self.http.server.mutations),1)
        self.assertEqual(sum(kind!='ref' for kind,_ in self.http.server.mutations),8)

    def test_unadmitted_push_declaration_resumes_same_initial_attempt(self):
        from adp.errors import ADPError
        pub=self.ready();approval=pub.preview()['approval'];workers=deepcopy(self.c.workers.records())
        with patch.object(pub.guard,'begin',side_effect=ADPError('Controlled before PUSH admission')):
            with self.assertRaises(ADPError):self.publish(approval)
        identifier=pub.record()['action_id']
        self.assertIsNone(pub.journal.effect_row(identifier)['effect']['permit'])
        cold=self.reconnect_publisher()
        self.assertEqual(self.publish(approval,publisher=cold)['status'],'PUBLISHED_UNACCEPTED')
        self.assertEqual(cold.record()['action_id'],identifier);self.assertEqual(self.c.workers.records(),workers)
        facts=cold.journal.effect_prior(identifier,cold.guard)
        self.assertEqual((facts['predecessor'],facts['effect']),(None,'PRESENT'))
        self.assertEqual(sum(kind=='ref' for kind,_ in self.http.server.mutations),1)
