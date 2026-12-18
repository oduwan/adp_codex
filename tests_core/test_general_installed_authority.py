"""Installed signed authority over real native Worker facts, no live target.

Current profile/setup and signed-data fixtures are used; the old #17 fixture
has a superseded memory shape and is not qualification evidence for this path.
"""
from unittest.mock import patch

from current_signed_fixture import CurrentOperatorFixture
from adp.codex_runtime import CodexExecRuntime
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_types import Role
from adp.guard_types import data
from adp.operator_setup import setup
from adp.schema import key


class GeneralInstalledAuthorityTests(CurrentOperatorFixture):
    def controller(self):
        # Controlled provider transport, with the actual signed-document
        # verifier. No socket capability or external service is required.
        self.body['providers']['decision_socket']=str(self.auth/'controlled-decisions.sock')
        self.refresh_profile()
        self.decisions=[]
        def provide(endpoint,challenge):
            self.assertIn(challenge['purpose'],('github-product/scope','track/worker-scope'))
            self.decisions.append(challenge)
            return self.signed('decision',{k:challenge[k] for k in ('repository_id','purpose','subject','context_digest')})
        transport=patch('adp.operator_decisions.exchange',side_effect=provide)
        transport.start();self.addCleanup(transport.stop)
        setup(self.profile,authorized=True)
        controller=self.installed(mutating=True).build()
        controller.track._window(create=True)
        c=controller.conductor
        admission=controller.track._prepare(controller.track.tasks[0],c.readiness.observe())
        self.assertIsNotNone(admission)
        generation=c.memory.observation()['state']['generation']
        c._admit(admission,c.readiness.observe(),generation)
        c._project(admission).lifecycle.bind(admission,generation)
        command=self.base/'controlled-native-developer'
        command.write_text("#!/usr/bin/env python3\nimport sys,json,os\nfrom pathlib import Path\n"
            "if '--version' in sys.argv:print('controlled-native');sys.exit(0)\n"
            "if '--help' in sys.argv:print('--json --output-schema --ephemeral --ignore-user-config --sandbox');sys.exit(0)\n"
            "sys.stdin.read();root=Path(sys.argv[sys.argv.index('-C')+1]);(root/'answer.py').write_text('answer = 42\\n')\n"
            "print(json.dumps({'type':'thread.started','thread_id':'controlled:'+str(os.getpid())}),flush=True)\n"
            "result={'outcome':'PASS','approved':False,'criteria':[],'summary':'Controlled native output','forensic':None}\n"
            "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':json.dumps(result)}}),flush=True)\n"
            "print(json.dumps({'type':'turn.completed'}),flush=True)\n")
        command.chmod(0o700)
        c.runtime=CodexExecRuntime(self.base/'native-runtime',executable=str(command))
        return c,admission,generation

    def test_expired_execution_window_still_records_native_facts_and_cumulative_usage(self):
        def exercise():
            c,admission,generation=self.controller()
            aid,job=c._job(admission,Role.DEVELOPER,generation)
            native_wait=c.runtime.wait
            def expired_after_stop(request_id):
                result=native_wait(request_id)
                self.now+=400
                self.sign_write('revocations',{'repository_id':self.rid,'sequence':1,'revoked':[]})
                return result
            with patch.object(c.runtime,'wait',side_effect=expired_after_stop):
                result,finished=c._worker(admission,aid,job,generation)
            self.assertEqual(result.outcome,'PASS')
            self.assertEqual(finished['status'],'COMPLETE')
            facts=c._worker_facts(admission,finished)
            self.assertEqual((facts['dispatch'],facts['stop'],facts['outcome']),('DISPATCHED','STOPPED','PASS'))
            item=c.guard._snapshot(admission.task_id,c._requirement(admission))[2]
            self.assertTrue(item['last']['settlement']['accounting_after_reservation_utc'])
            c._close_clock(admission)
            clock=c.memory.observation()['tasks'][key(admission.task_id)]['execution_clock']
            self.assertIsNone(clock['open'])
            self.assertGreaterEqual(clock['charged_ms'],facts['elapsed_ms'])
            self.assertLess(clock['charged_ms'],clock['allowance_ms'])
            self.assertEqual(len(list(c.runtime.directory.glob('*.stop.json'))),1)
            request=c.runtime._read(finished['request_id'])
            self.assertEqual(request['request_digest'],finished['request_digest'])
            with self.assertRaises(ADPError):c.authority.grant(purpose='execution/run',subject=digest('expired'),context={'parallel':1,'rounds':1})
            self.sign_write('revocations',{'repository_id':self.rid,'sequence':2,'revoked':[self.body['id']]})
            with self.assertRaises(ADPError):self.profile.factual()
        exercise()
        self.assertTrue(any(q['purpose']=='track/worker-scope' for q in self.decisions))

    def test_machine_transition_subject_cannot_be_substituted(self):
        c,admission,generation=self.controller()
        operands={'allowance_ms':300000}
        with self.assertRaisesRegex(ADPError,'differs from'):
            c.authority.grant(purpose='task-clock/admit',subject='f'*64,context={'task_id':admission.task_id,'operands':operands})
        before=c.memory.observation()
        with self.assertRaises(ADPError):
            c.authority.grant(purpose='task-clock/admit',subject='f'*64,
                context={'task_id':admission.task_id,'operands':{'allowance_ms':3601000}})
        self.assertEqual(c.memory.observation(),before)

    def test_factual_verification_retains_revocation_watermark_and_refuses_rollback(self):
        import time
        from adp.runtime_limits import clock_domain, clock_elapsed
        c,admission,_=self.controller()
        c._active_clock(admission)
        clock=c.memory.observation()['tasks'][key(admission.task_id)]['execution_clock']
        interval=clock['open']
        operands={'identity':interval['id'],'elapsed_ms':clock_elapsed(interval,clock_domain(),int(time.monotonic()*1000))}
        subject=c.guard.clock_subject(admission.task_id,'charge',operands)
        proof=c.authority.grant(purpose='task-clock/charge',subject=subject,
            context={'task_id':admission.task_id,'operands':operands})
        self.assertTrue(c.authority.verify(proof,purpose='task-clock/charge',subject=subject))
        path=self.auth/'revocations.json';original=path.read_bytes()
        self.sign_write('revocations',{'repository_id':self.rid,'sequence':1,'revoked':[self.body['id']]})
        self.assertFalse(c.authority.verify(proof,purpose='task-clock/charge',subject=subject))
        path.write_bytes(original)
        self.assertFalse(c.authority.verify(proof,purpose='task-clock/charge',subject=subject))

    def test_canonical_native_stop_remains_quiescent_when_later_runtime_reader_is_unavailable(self):
        from adp.execution_types import RuntimeObservation, RuntimeStatus
        c,admission,generation=self.controller()
        aid,job=c._job(admission,Role.DEVELOPER,generation)
        _,finished=c._worker(admission,aid,job,generation)
        original=c._worker_facts(admission,finished)
        missing=RuntimeObservation(finished['request_id'],c.runtime.host,RuntimeStatus.NOT_STARTED,
            None,None,'controlled:later-reader-unavailable',0)
        with patch.object(c.runtime,'observe',return_value=missing):
            c._close_clock(admission)
        self.assertIsNone(c.memory.observation()['tasks'][key(admission.task_id)]['execution_clock']['open'])
        self.assertEqual(c._worker_facts(admission,finished),original)
        self.assertEqual(len(list(c.runtime.directory.glob('*.stop.json'))),1)
