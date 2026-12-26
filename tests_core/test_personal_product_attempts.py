"""Product consumer recovery through real native participants and existing owners."""
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

from adp.codex_runtime import CodexExecRuntime
from adp.discovery_schema import typed
from adp.guard_types import Attestation, Observation, Permit
from adp.personal_enrollment import apply_personal
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import PersonalBlocked, approval
from adp.schema import key
from personal_product_fixtures import ProductFixture
import test_personal_attempt_recovery as native_fixtures


class PersonalProductAttemptTests(ProductFixture):
    def enroll(self, ci_transport=None):
        self.choices=replace(self.choices,github_ci=False,recoverable_execution=True,seconds=3600)
        plan,original,docs=self.plan(ci_transport=ci_transport)
        self.personal=apply_personal(plan,original,docs,approved=approval(plan),authorized=True,
            transport=self.transport,ci_transport=ci_transport,clock=lambda:self.now)
        self.command=self.base/'native-product-participant'
        native_fixtures.PersonalAttemptRecoveryTests.participant(self)
        self.runtime=CodexExecRuntime(self.personal.state/'runtime',executable=str(self.command))
        self.requests=[]
        dispatch=self.runtime.dispatch
        def actual(request,**kw):
            self.requests.append(request)
            return dispatch(request,**kw)
        wrapped=patch.object(self.runtime,'dispatch',side_effect=actual)
        wrapped.start();self.addCleanup(wrapped.stop)
        self.c=PersonalCoordinator(self.personal,self.transport,ci_transport,runtime=self.runtime,clock=lambda:self.now)

    def publish(self, *args, **kwargs):
        from test_hotfix_composed_qualification import ProductReadTrace
        setup = ProductReadTrace(self.http)
        setup.request_ms = 50
        with setup.capture(self.runtime):
            return super().publish(*args, **kwargs)

    def test_native_stopped_product_failure_resumes_one_physical_successor_with_current_consent(self):
        from test_hotfix_composed_qualification import ProductReadTrace

        self.product_ready()
        setup = ProductReadTrace(self.http)
        setup.request_ms = 50
        with setup.capture(self.runtime):
            self.create_pr()
        setup.request_ms = ProductReadTrace.request_ms
        with setup.capture(self.runtime):
            self.stopped_product_successor()

    def stopped_product_successor(self):
        proposal=self.product.execution_preview('REVIEW')
        original=self.command.read_text()
        self.command.write_text(original.replace("root=Path(sys.argv[sys.argv.index('-C')+1])\n",
            "root=Path(sys.argv[sys.argv.index('-C')+1])\nif purpose=='product':sys.exit(7)\n"))
        with self.assertRaises(PersonalBlocked) as failed:
            self.product.execute('REVIEW',reviewed=proposal['approval'],authorized=True)
        self.assertEqual(failed.exception.reason,'WORKER_INFRASTRUCTURE_SETTLED')
        before={r['request']['id']:deepcopy(r) for r in self.c.workers.records()}
        predecessor=next(r for r in before.values() if r['purpose']=='product')
        self.assertEqual((predecessor['phase'],predecessor['attempt']['facts']['stop']),('SETTLED','STOPPED'))
        self.assertIsNone(self.product.record()['correction'])
        self.assertEqual(self.product.record()['execution'][-1]['phase'],'PREPARED')
        # The operation's genuine consent window remains binding. A refusal
        # outside it must retain the predecessor and allocate no successor.
        from adp.errors import ADPError
        with patch.object(self.product,'clock',return_value=proposal['result']['expires_at']+1):
            with self.assertRaisesRegex(ADPError,'Original execution consent expired'):
                self.product.execute('REVIEW',reviewed=proposal['approval'],authorized=True)
        self.assertEqual(len(self.c.workers.records()),len(before))
        self.now+=1
        self.command.write_text(original)
        result=self.product.execute('REVIEW',reviewed=proposal['approval'],authorized=True)
        self.assertEqual(result['status'],'PRODUCT_REVIEWED')
        rows={r['request']['id']:r for r in self.c.workers.records()}
        for rid,row in before.items():self.assertEqual(rows[rid],row)
        product=[r for r in rows.values() if r['purpose']=='product']
        self.assertEqual(len(product),2)
        successor=next(r for r in product if r['phase']=='ACCOUNTED')
        self.assertEqual(successor['attempt']['predecessor'],predecessor['request']['id'])
        self.assertEqual(successor['request']['revision'],predecessor['request']['revision'])
        self.assertEqual(successor['attempt']['logical_step'],predecessor['attempt']['logical_step'])
        self.assertEqual(len(self.requests),6)
        self.assertEqual([r['purpose'] for r in rows.values()].count('develop'),1)
        self.assertEqual([r['purpose'] for r in rows.values()].count('code'),1)
        self.assertEqual(len(self.product.record()['execution']),1)
        self.assertEqual(self.product.record()['execution'][-1]['reservation'],self.product.review_binding(successor))
        task=self.c.memory.observation()['tasks'][key(self.c.task_id)]
        self.assertEqual(task['assignments'][predecessor['assignment']['assignment_id']]['status'],'incomplete')
        _,_,item=self.c.guard._snapshot(self.c.task_id,successor['requirement'])
        saved=deepcopy(item['last'])
        self.assertTrue(saved['settlement']['accepted'])
        self.assertEqual(saved['settlement']['lineage']['ordinal'],2)
        checkpoint=self.c.memory.observation()['checkpoint']
        # Replay the genuine saved acceptance, not a freshly constructed PASS
        # or authority grant. It cannot append a checkpoint or spend an attempt.
        self.c.guard.accept_settled(self.c.task_id,successor['requirement'],typed(Permit,successor['permit']),
            typed(Observation,saved['observation']),evidence=typed(Attestation,saved['settlement']['acceptance']['evidence']))
        self.assertEqual(self.c.memory.observation()['checkpoint'],checkpoint)
        self.assertEqual(self.c.workers.records(),list(rows.values()))
        self.assertEqual(len(self.requests),6)
        repeated=self.product.execute('REVIEW',reviewed=proposal['approval'],authorized=True)
        self.assertEqual(repeated['execution'],'NOT_REPEATED')
        self.assertEqual(len(self.requests),6)
