"""E checkpoint controls using actual M1/Guard and controlled provider."""
from copy import deepcopy
from unittest.mock import patch
from adp.errors import ADPError
import test_autonomous_lifecycle as ticket_fixtures


class TicketBoundaryTests(ticket_fixtures.Cases):
    publication=ticket_fixtures.TicketPublicationTests.publication

    def test_assignment_and_effect_declaration_are_one_original_m1_checkpoint(self):
        f=self.fixture();publisher,inputs,track=self.publication(f)
        assign=f.memory._assign
        def interrupted(state,tasks,task,worker):
            value=assign(state,tasks,task,worker)
            if worker.startswith('ticket:'):raise OSError('Controlled assignment/declaration boundary')
            return value
        with patch.object(f.memory,'_assign',side_effect=interrupted),self.assertRaises(OSError):
            publisher.publish(inputs,track=track,preparer=f.scope.preparer)
        state=f.memory.observation()
        self.assertEqual(state['state']['execution']['ticket_effects'],{})
        self.assertFalse(any(a['worker'].startswith('ticket:') for t in state['tasks'].values() for a in t['assignments'].values()))
        self.assertEqual(publisher.publish(inputs,track=track,preparer=f.scope.preparer),'PREPARING')
        self.assertEqual(sum(m=='PATCH' for m,_,_ in f.server.calls),1)

    def test_ticket_three_admitted_nonlaunches_keep_predecessors_and_exhaust(self):
        from adp.runtime_limits import authorization_require,AuthorizationPredicate
        from adp.network_http import RequestNotLaunched
        f=self.fixture();publisher,inputs,track=self.publication(f);request=f.server.request
        def refused(method,path,body=None,**kw):
            if method == 'PATCH':
                try:authorization_require(False,'Controlled completed refusal','CALLBACK_DENIED')
                except AuthorizationPredicate as predicate:raise RequestNotLaunched(predicate)
            return request(method,path,body,**kw)
        saved=[]
        with patch.object(f.server,'request',side_effect=refused):
            for ordinal in range(1,4):
                self.assertEqual(publisher.publish(inputs,track=track,preparer=f.scope.preparer),'UNKNOWN')
                rows=f.memory.observation()['state']['execution']['ticket_effects']
                self.assertEqual(len([v for v in rows.values() if v['effect']['permit'] is not None]),ordinal)
                for identifier,row in saved:self.assertEqual(rows[identifier],row)
                identifier,row=next((i,r) for i,r in rows.items() if i not in {i for i,_ in saved})
                previous = saved[-1][1]["effect"]["permit"]["token"] if saved else None
                facts = f.conductor.journal.effect_prior(identifier, f.guard)
                self.assertEqual(facts["predecessor"], previous)
                self.assertEqual(facts["attempt"], row["effect"]["permit"]["token"])
                self.assertEqual((facts["stop"], facts["effect"]), ("STOPPED", "ABSENT"))
                item = f.memory.observation()["state"]["progress_guard"]["requirements"][row["requirement"]]
                self.assertEqual(item["last"]["settlement"]["lineage"]["ordinal"], ordinal)
                saved.append((identifier,deepcopy(row)))
            with self.assertRaisesRegex(ADPError,'Three physical attempts exhausted'):
                publisher.publish(inputs,track=track,preparer=f.scope.preparer)
        self.assertEqual(f.runtime.dispatch_count,0)
        self.assertFalse(any(m=='PATCH' for m,_,_ in f.server.calls))
        state=f.memory.observation()
        f.guard._clock_quiescent(state['state'],state['tasks'][next(iter(state['tasks']))])

    def test_legacy_read_projection_does_not_break_current_ticket_completion(self):
        # Structural mixed-version control; the legacy projection supplies no
        # authority, source result or receipt used by the current effect.
        from adp.execution_schema import execution_schema
        f=self.fixture();publisher,inputs,track=self.publication(f)
        inspect=f.conductor.journal.inspect;seen=[]
        def mixed():
            observed=inspect();rows=observed['state']['execution']['ticket_effects']
            if rows and next(iter(rows.values()))['effect']['permit'] is not None:
                legacy=deepcopy(next(iter(rows.values())))
                legacy['permit']=legacy.pop('effect')['permit']
                observed['state']['execution']['ticket_effects']={'0'*64:legacy,**rows}
                execution_schema(observed['state']['execution'],f.memory.repository_id)
                seen.append(deepcopy(legacy))
            return observed
        with patch.object(f.conductor.journal,'inspect',side_effect=mixed):
            self.assertEqual(publisher.publish(inputs,track=track,preparer=f.scope.preparer),'PREPARING')
        self.assertTrue(seen);self.assertNotIn('effect',seen[-1])
        self.assertEqual(len(inspect()['state']['execution']['ticket_effects']),1)
        self.assertEqual(sum(m=='PATCH' for m,_,_ in f.server.calls),1)


from product_flow_fixtures import ProductFixture
import test_github_product_flow as product_fixtures


class GeneralBoundaryTests(ProductFixture):
    def test_run_recovers_original_settlement_projection_before_current_readiness(self):
        product_fixtures.ProductFlowTests.review(self)
        self.journal=self.conductor.journal
        persist=self.journal.set_effect
        lost=[]
        def projection_gap(identifier,**values):
            if ('facts_checkpoint' in values and self.journal.effect_row(identifier)['operation']=='PR' and not lost):
                lost.append(True);raise OSError('Controlled original Guard/projection gap')
            return persist(identifier,**values)
        with patch.object(self.journal,'set_effect',side_effect=projection_gap),self.assertRaises(OSError):
            self.flow.draft(self.admission,self.job,self.generation)
        identifier,row=next((i,r) for i,r in self.journal.inspect()['state']['execution']['actions'].items() if r['operation']=='PR')
        self.assertIsNone(row['effect']['facts_checkpoint'])
        checkpoint=self.memory.observation()['checkpoint']
        self.assertEqual(self.journal.effect_prior(identifier,self.guard)['effect'],'PRESENT')
        from adp.discovery_schema import typed
        from adp.guard_types import Permit
        self.assertEqual(self.journal.effect_accounting(identifier,self.guard,typed(Permit,row['effect']['permit']),
            row['observation']['reference'])[0],'RECORDED')
        self.assertEqual(self.memory.observation()['checkpoint'],checkpoint)
        self.assertIsNone(self.journal.effect_row(identifier)['effect']['facts_checkpoint'])
        with patch.object(self.readiness,'observe',side_effect=ADPError('Current readiness unavailable')):
            with self.assertRaisesRegex(ADPError,'Current readiness unavailable'):
                self.conductor.run((self.admission,),maximum_parallel=1,authorized=True)
        row=self.journal.effect_row(identifier)
        self.assertIsNotNone(row['effect']['facts_checkpoint'])
        self.assertEqual(self.journal.effect_prior(identifier,self.guard)['effect'],'PRESENT')
        self.assertEqual(len(self.server.pulls),1)
        self.assertEqual(sum(m=='POST' for m,_,_ in self.server.calls),1)

    def test_original_unknown_read_is_visible_to_actual_quiescence_and_task_clock(self):
        import base64,json,sys
        from adp.discovery_github import GitHubHTTPTransport
        from adp.execution_ports import UnconfirmedValidation
        from adp.network_http import native_read_contexts
        client=GitHubHTTPTransport('controlled-private-token')
        client.bind_control(self.memory.control/'network-reads'/'discovery')
        output=json.dumps(dict(status=200,headers=[],body_base64=base64.b64encode(b'{}').decode())).encode()
        argv=(sys.executable,'-I','-B','-c','import sys;sys.stdin.buffer.read();sys.stdout.buffer.write('+repr(output)+')')
        with patch('adp.network_http._child_argv',return_value=argv):client.get('/repos/owned/selected')
        (client.control/'http-stop.json').unlink()  # Original stop evidence is now irreducibly missing.
        contexts=native_read_contexts(self.memory.control);self.assertEqual(len(contexts),1)
        self.assertTrue(set(contexts) <= set(self.conductor._quiesce((self.admission,))))
        state=self.memory.observation();task=state['tasks'][next(iter(state['tasks']))]
        with self.assertRaisesRegex(ADPError,'Unconfirmed native HTTP stop'):
            self.guard._clock_quiescent(state['state'],task)


from personal_publication_fixtures import PublicationFixture


class PersonalReadBoundaryTests(PublicationFixture):
    def test_lost_pre_pr_check_delivery_cannot_conclude_or_pause_without_original_native_stop(self):
        import base64,json,sys
        from adp.execution_ports import UnconfirmedValidation
        from adp.personal_runner import PersonalCoordinator
        from adp.project_validation_github import GitHubValidationHTTP
        from adp.discovery_schema import digest
        output=json.dumps(dict(status=200,headers=[],body_base64=base64.b64encode(b'{}').decode())).encode()
        argv=(sys.executable,'-I','-B','-c','import sys;sys.stdin.buffer.read();sys.stdout.buffer.write('+repr(output)+')')
        original=self.enroll
        def enrolled(*a,**k):
            original(*a,**k)
            client=GitHubValidationHTTP('controlled-private-token');self.c.ci_transport=client
            owner=self.c.memory.control/'network-reads'/digest({'validation':str(self.personal.state/'checks')})
            client.bind_control(owner)
            def unknown(permit):
                with patch('adp.network_http._child_argv',return_value=argv):client.get(self.prefix,seconds=2)
                stop=client.control/'http-stop.json';stop.unlink()
                raise UnconfirmedValidation('network:original-read',str(stop))
            failure=patch.object(self.c,'observe_checks',side_effect=unknown)
            failure.start();self.addCleanup(failure.stop)
        with patch.object(self,'enroll',side_effect=enrolled),self.assertRaises(UnconfirmedValidation):self.ready()
        original=self.c.record();self.assertEqual(original['phase'],'CHECKS')
        self.assertEqual(original['coordination']['check_state'],'SUBMITTED')
        # The cold coordinator has an authentic stopped metadata slot too;
        # that unrelated stop must never clear the original CI ownership.
        metadata=GitHubValidationHTTP('controlled-private-token')
        metadata.bind_control(self.c.memory.control/'network-reads'/'personal')
        with patch('adp.network_http._child_argv',return_value=argv):metadata.get(self.prefix,seconds=2)
        cold=PersonalCoordinator(self.personal,self.transport,GitHubValidationHTTP('controlled-private-token'),
            runtime=self.runtime,clock=lambda:self.now)
        state=deepcopy(cold.memory.observation()['state']['progress_guard'])
        with patch('adp.network_http.supervised_output',side_effect=AssertionError('No new CI observation')):
            with self.assertRaises(UnconfirmedValidation):cold.check_stage()
        self.assertEqual(cold.record(),original)
        self.assertEqual(cold.memory.observation()['state']['progress_guard'],state)
