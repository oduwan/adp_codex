"""Current Product nonapproval is a real failed judgment, never an approval."""
from dataclasses import replace
from copy import deepcopy
from unittest.mock import patch
from adp.errors import ADPError
import json

from adp.guard_types import Outcome
from adp.personal_product import PersonalProduct
from personal_product_fixtures import ProductFixture


class NonapprovalTests(ProductFixture):
    def setUp(self):
        super().setUp()
        self.choices=replace(self.choices,github_ci=False,seconds=3600)

    def dispatch(self,request):
        observed=super().dispatch(request)
        if json.loads(request.prompt.split('\n',1)[1])['purpose']=='product':
            observed=replace(observed,result=replace(observed.result,outcome=Outcome.PASS,approved=False,criteria=(),
                summary='Concrete independent Product requirement rejection'))
            self.observed[request.id]=observed
        return observed

    def test_actual_current_product_nonapproval_retains_raw_result_and_correction_finding(self):
        self.product_ready();self.create_pr()
        preview=self.product.execution_preview('REVIEW')
        result=self.product.execute('REVIEW',reviewed=preview['approval'],authorized=True)
        self.assertEqual((result['status'],result['verdict']['outcome'],result['verdict']['approved']),('UNKNOWN','PASS',False))
        worker=self.c.worker(self.product.record()['review'])
        self.assertEqual(worker['phase'],'ACCOUNTED')
        item=self.c.guard._snapshot(self.c.task_id,worker['requirement'])[2]
        self.assertEqual(item['last']['observation']['outcome'],'FAIL')
        # Literal stage status is retained, independently of whether a real
        # accounted failure justifies a current explicit correction.
        self.assertEqual(self.product.correction_feedback(),worker['observation']['result'])
        self.assertEqual(result['permission_to_continue'],'NOT_GRANTED_BY_RESULT')
        count,state=len(self.requests),self.c.memory.inspect()
        self.product.review_status()
        self.assertEqual((len(self.requests),self.c.memory.inspect()),(count,state))
        # Older literal stage projections keep their own interpretation; no
        # historical operation result is silently rewritten by this release.
        old={**worker,'context':{**worker['context'],'prompt_version':9}}
        self.assertEqual(PersonalProduct.review_result(old)['status'],'UNKNOWN')
        changed=deepcopy(self.product.record())
        newer=deepcopy(changed['execution'][-1])
        newer.update(phase='PREPARED',reservation={'request_id':'newer-unsettled-original'})
        changed['execution'].append(newer)
        with patch.object(self.product,'record',return_value=changed),self.assertRaisesRegex(ADPError,'latest Product finding'):
            self.product.correction_feedback()
        self.assertEqual((len(self.requests),self.c.memory.inspect()),(count,state))

