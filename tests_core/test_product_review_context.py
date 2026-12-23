"""Option B: real current entrypoints, disposable Git, synthetic Worker/HTTP."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.extend((str(Path(__file__).resolve().parents[1]/'tests'),
                 str(Path(__file__).resolve().parents[1]/'tests_m7')))
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.guard_types import data, Outcome
from adp.personal_storage import PersonalBlocked
from adp.personal_workers import model_context, prompt
from adp.schema import encode, key
from personal_track_fixtures import TrackFixture
from personal_product_fixtures import ProductFixture
from test_worker_context import context
from test_config import run
from personal_ci_diagnostic import stage1_operations


class ProductProjectionTests(unittest.TestCase):
    def test_complete_acceptance_material_and_actual_source_operands_without_repeated_diff(self):
        full=context('product')
        full.update(prerequisites={'issues':[{'body':'COMPLETE PREREQUISITE','disposition':'UNKNOWN'}]},
            feedback=[{'outcome':'FAIL','summary':'Unresolved actual failure'}],
            source_origin={'acceptance':'UNACCEPTED','revision':full['revision']},
            accounting_episode={'worker_timeliness':'UNKNOWN','historical_terminal':'STOP_UNSAFE'})
        before=deepcopy(full);visible=model_context('product',full)
        self.assertNotIn('diff',visible);self.assertEqual(full,before)
        for name in ('original','governance','prior_code_review','source_base','revision','index_digest',
                     'prerequisites','feedback','developer_local_result','source_origin','accounting_episode',
                     'criterion','pull','validation_binding','actual_post_pr_evidence','original_relation_delta'):
            self.assertEqual(visible[name],full[name],name)
        message=prompt('product',full)
        self.assertIn('Prior code PASS or CI PASS alone is not product acceptance',message)
        self.assertIn('whenever evidence is insufficient or governance requires it',message)
        self.assertIn('criteria=["product"]',message)
        self.assertNotIn(full['diff'],message)
        # Required material still cannot silently disappear to fit the cap.
        full['original']['body']='COMPLETE REQUIRED ACCEPTANCE é\n'*2000
        self.assertGreater(len(prompt('product',full).encode()),32768)
        self.assertEqual(model_context('product',full)['original']['body'],full['original']['body'])


class ProductContextEntryTests(TrackFixture):
    def ready_for_review(self):
        self.enroll_track();self.local_and_publish();self.create_pr()
        if self._testMethodName == 'test_actual_prior_selection_recovery_current_boundaries_and_accepted_completion':
            from personal_ci_diagnostic import initial_ci_diagnostic
            from test_personal_advance import AdvanceFixture
            accounting = AdvanceFixture.capture_ci(self)
            with initial_ci_diagnostic(accounting, authority_errors=True):
                result = self.execute_product('CI',accept_native=True)
        else:
            result = self.execute_product('CI',accept_native=True)
        self.assertEqual(result['status'],'PASS')
        return self.c.worker(self.c.record()['code_review'])

    def no_progress(self, label, action):
        before=self.c.memory.inspect();requests=len(self.requests)
        workers=[r['request']['id'] for r in self.c.workers.records()]
        effects=deepcopy(self.http.effects);product=self.product.path.read_bytes()
        with self.assertRaises(ADPError) as caught:action()
        self.assertEqual(self.c.memory.inspect(),before,label)
        self.assertEqual(len(self.requests),requests,label)
        self.assertEqual(self.http.effects,effects,label)
        self.assertEqual(self.product.path.read_bytes(),product,label)
        # A refused preview must not allocate a Worker or substitute an intent.
        self.assertEqual(sorted(p.stem for p in self.c.workers.directory.glob('*.json')),sorted(workers),label)
        print('ACTUAL_REFUSAL',json.dumps({'control':label,'predicate':str(caught.exception)}),flush=True)
        return str(caught.exception)

    @stage1_operations
    def test_actual_prior_selection_recovery_current_boundaries_and_accepted_completion(self):
        code=self.ready_for_review();original=deepcopy(code)
        full=self.product.review_context();visible=model_context('product',full)
        self.assertEqual(visible['prior_code_review'],{
            'request_id':code['request']['id'],'revision':code['request']['revision'],'purpose':'code',
            'result':code['observation']['result'],'receipt':code['observation']['receipt'],
            'binding':digest({'request':code['request'],'observation':code['observation']})})
        self.assertEqual(full['source_base'],self.personal.plan['checkout']['head'])
        self.assertTrue(full['diff']);self.assertNotIn('diff',visible)
        preview=lambda:self.product.execution_preview('REVIEW')
        path=self.c.workers.directory/(code['request']['id']+'.json');raw=path.read_bytes()
        # Actual typed runtime responses and real private records, not mocked validators.
        observed=self.observed[code['request']['id']]
        changed=deepcopy(code);changed['observation']['result'].update(outcome='FAIL',approved=False,criteria=[])
        path.write_bytes(encode(changed,131072))
        self.observed[code['request']['id']]=replace(observed,result=replace(observed.result,outcome=Outcome.FAIL,approved=False,criteria=()))
        self.assertIn('did not approve',self.no_progress('rejected prior Code',preview))
        path.write_bytes(raw);self.observed[code['request']['id']]=observed
        changed=deepcopy(code);changed['request']['revision']='a'*40
        path.write_bytes(encode(changed,131072))
        self.assertIn('unconfirmed stop',self.no_progress('wrong prior-review SHA with unchanged current source',preview))
        path.write_bytes(raw)
        changed=deepcopy(code);changed['observation']['stopped']=False
        path.write_bytes(encode(changed,131072));self.observed[code['request']['id']]=replace(observed,stopped=False)
        self.assertIn('unconfirmed stop',self.no_progress('unconfirmed prior-review stop',preview))
        path.write_bytes(raw);self.observed[code['request']['id']]=observed
        developer=self.c.worker(self.c.record()['developer'])
        changed=deepcopy(code);changed['observation']['context_id']=developer['observation']['context_id']
        path.write_bytes(encode(changed,131072));self.observed[code['request']['id']]=replace(observed,context_id=developer['observation']['context_id'])
        self.assertIn('not independent',self.no_progress('non-independent prior Code',preview))
        path.write_bytes(raw);self.observed[code['request']['id']]=observed
        # Missing/wrong purpose/SHA cannot be substituted through the selected pointer.
        runrow=self.c.record();saved=self.c.path.read_bytes()
        for label,identifier in (('missing prior Code','f'*64),('wrong-purpose prior',runrow['candidate'])):
            altered=deepcopy(runrow);altered['code_review']=identifier;self.c.path.write_bytes(encode(altered,131072))
            self.no_progress(label,preview)
            self.c.path.write_bytes(saved)
        # Current mutation-independent source/index/ref and remote policy/scope still fence admission.
        root=self.personal.feature;head=self.c.revision();branch=self.personal.plan['feature']['branch']
        # Replace the actual indexed blob with another valid tracked blob identity.
        productfile=root/'product';content=productfile.read_bytes()
        productfile.write_text('changed indexed source\n')
        other=run(root,'hash-object','-w','product')
        productfile.write_bytes(content)
        run(root,'update-index','--cacheinfo','100644,'+other+',product')
        self.no_progress('changed index',preview);run(root,'read-tree',head)
        run(root,'commit','--allow-empty','-m','Controlled source drift')
        new=run(root,'rev-parse','HEAD').strip();self.no_progress('changed source SHA',preview)
        run(root,'update-ref','refs/heads/'+branch,head,new)
        run(root,'update-ref','refs/heads/controlled-other-ref',head)
        run(root,'symbolic-ref','HEAD','refs/heads/controlled-other-ref')
        self.no_progress('changed symbolic ref with unchanged SHA',preview)
        run(root,'symbolic-ref','HEAD','refs/heads/'+branch)
        run(root,'update-ref','-d','refs/heads/controlled-other-ref',head)
        body=self.personal.intent['original']['body'];self.personal.intent['original']['body']='Changed original scope'
        self.no_progress('changed original scope',preview);self.personal.intent['original']['body']=body
        oldrules=self.http.rules;self.http.rules=[{'type':'unrecognized-required-policy'}]
        self.no_progress('changed native policy',preview);self.http.rules=oldrules
        pull=self.all_pulls[0];oldbody=pull['body'];pull['body']='Changed unapproved PR text'
        self.assertIn('PR text',self.no_progress('changed PR',preview));pull['body']=oldbody
        # Current qualified CI facts cannot be changed into Product acceptance.
        record=self.product.record();savedproduct=self.product.path.read_bytes()
        for status in ('FAIL','UNKNOWN'):
            altered=deepcopy(record);altered['gates'][-1]['status']=status;self.product.path.write_bytes(encode(altered,131072))
            self.assertIn('not qualified',self.no_progress('CI '+status,preview))
        self.product.path.write_bytes(savedproduct)
        self.now+=301
        self.assertIn('stale',self.no_progress('stale current CI with valid overall window',preview))
        self.now-=301
        # Stop after the actual independent response and before accounting; recovery must
        # reuse exactly this request/context, not dispatch another Product Worker.
        proposal=preview()
        with patch.object(self.c.workers,'finish',side_effect=OSError('Controlled interruption before original Product accounting')):
            with self.assertRaisesRegex(OSError,'before original Product accounting'):
                self.product.execute('REVIEW',reviewed=proposal['approval'],authorized=True)
        stopped=next(r for r in self.c.workers.records() if r['purpose']=='product')
        self.assertEqual(stopped['phase'],'STOPPED');count=len(self.requests)
        self.assertEqual(stopped['context']['prior_code_review'],visible['prior_code_review'])
        self.assertEqual(self.product.execute('REVIEW',reviewed=proposal['approval'],authorized=True)['status'],'PRODUCT_REVIEWED')
        self.assertEqual(len(self.requests),count)
        before_repeat=self.c.memory.inspect();effects=deepcopy(self.http.effects)
        repeated=self.product.execute('REVIEW',reviewed=proposal['approval'],authorized=True)
        self.assertEqual((repeated['status'],repeated['execution']),('RETAINED_OBSERVATION','NOT_REPEATED'))
        retained=repeated['observation']
        self.assertEqual((retained['request_id'],retained['receipt']),(stopped['request']['id'],stopped['observation']['receipt']))
        self.assertEqual((retained['verdict']['outcome'],retained['accounting'],retained['execution_completion']),('PASS','ACCOUNTED','COMPLETE'))
        self.assertEqual(retained['permission_to_continue'],'NOT_GRANTED_BY_RESULT')
        self.assertEqual(self.c.memory.inspect(),before_repeat);self.assertEqual(len(self.requests),count)
        self.assertEqual(self.http.effects,effects)
        print('ACTUAL_REQUIRED_PRODUCT_REPEAT',json.dumps(repeated,sort_keys=True),flush=True)
        self.assertEqual(self.product.verify_review()['request']['id'],stopped['request']['id'])
        self.assertEqual(self.c.worker(self.c.record()['code_review']),original)
        self.assertEqual([json.loads(r.prompt.split('\n',1)[1])['purpose'] for r in self.requests],['original','develop','candidate','code','product'])
        self.assertEqual(len({o.context_id for o in self.observed.values() if o.context_id}),5)
        # Same-SHA physical evidence substitution changes the actual selected reference.
        # Existing canonical/runtime accounting also rejects this substituted record;
        # no additional allowed Code invocation is fabricated under the shared cap.
        changed=deepcopy(code);changed['observation']['result']['summary']='Substituted same-SHA result'
        path.write_bytes(encode(changed,131072))
        self.assertNotEqual(self.product.review_context()['prior_code_review']['binding'],visible['prior_code_review']['binding'])
        self.assertIn('invalidate independent review',self.no_progress('same-SHA result substitution',self.product.verify_review))
        path.write_bytes(raw)
        # A substituted current observation exercises actual full-context equality,
        # not a claim that arbitrary private bytes authenticate native CI.
        current=self.product.record();currentbytes=self.product.path.read_bytes()
        current['gates'][-1]['gate']['results'][0]['origin']='github-app:999'
        self.product.path.write_bytes(encode(current,131072))
        # V7 authenticates the frozen review-time history before generic context
        # equality. This exact mutation must hit that stricter binding refusal.
        self.assertIn('Original Product gate history changed',self.no_progress('changed current CI provenance binding',self.product.verify_review))
        self.product.path.write_bytes(currentbytes)
        # Distinct project approval remains required even after a valid Product result.
        with self.assertRaisesRegex(ADPError,'approvals missing'):
            self.product.native_reviews(self.all_pulls[0],{'policy':{'native_reviews':1}})
        waiting=self.product.proposed('MERGE',method='merge',delegate=True)
        self.assertEqual(waiting['status'],'WAITING_HUMAN_APPROVAL');self.assertIsNone(waiting['approval'])
        self.all_pulls[0]['draft']=False  # Separate synthetic project actor.
        merged=self.merge_product(self.product.proposed('MERGE',method='merge',delegate=True))
        self.assertEqual(merged['status'],'MERGED_DELEGATED_VERIFIED')
        complete=self.c.track.completion_preview(self.product)
        with self.assertRaises(ADPError):
            self.c.track.complete(self.product,reviewed=complete['approval'],authorized=True,confirm_acceptance=False)
        accepted=self.c.track.complete(self.product,reviewed=complete['approval'],authorized=True,confirm_acceptance=True)
        self.assertEqual(accepted['source'],self.c.revision())
        self.assertIn(self.product.record()['review'],accepted['workers'])
        print('ACTUAL_OPTION_B_BYTES',json.dumps([(json.loads(r.prompt.split('\n',1)[1])['purpose'],len(r.prompt.encode())) for r in self.requests]),flush=True)

    def test_actual_product_rejection_is_not_synthesized_from_code_or_ci_pass(self):
        self.ready_for_review();dispatch=self.runtime.dispatch
        def reject(request):
            result=dispatch(request)
            if json.loads(request.prompt.split('\n',1)[1])['purpose']=='product':
                result=replace(result,result=replace(result.result,outcome=Outcome.FAIL,approved=False,criteria=(),
                    summary='Original acceptance unresolved despite code and CI PASS'))
                self.observed[request.id]=result
            return result
        with patch.object(self.runtime,'dispatch',side_effect=reject):
            result=self.execute_product('REVIEW')
        self.assertEqual(result['status'],'REQUIRES_CORRECTION')
        worker=self.c.worker(self.product.record()['review'])
        self.assertFalse(worker['observation']['result']['approved'])
        guard=self.c.guard._snapshot(self.c.task_id,worker['requirement'])[2]
        self.assertIn(self.personal.plan['criterion'],guard['unresolved'])
        self.no_progress('rejected Product cannot qualify merge',lambda:self.product.proposed('MERGE',method='merge',delegate=True))
        self.no_progress('rejected Product cannot complete',lambda:self.c.track.completion_preview(self.product))
        self.assertFalse(any(m=='PUT' for m,_,_ in self.http.effects))


class ProductCorrectionTests(ProductFixture):
    # This current-format fixture creates a NEW grant. Issue83 expressly
    # releases4/4 for it; the original2/3 refusal remains historical evidence
    # for already granted2/3 windows, never relabeled a successful correction.
    def test_failed_ci_correction_preserves_counters_review_and_one_pr(self):
        self.choices = replace(self.choices, checks=("unit",), accept_native_job_records=True)
        f = self.product_ready()
        self.create_pr()
        old_sha, old_review = self.c.revision(), self.c.record()["code_review"]
        self.http.conclusion = "failure"
        failed = self.execute_product("CI", accept_native=True)
        self.assertEqual(failed["status"], "FAIL")
        self.assertIsNone(f.record()["review"])
        base_dispatch = self.dispatch
        def correction(request):
            observed = base_dispatch(request)
            context = json.loads(request.prompt.split("\n", 1)[1])
            if context["purpose"] == "develop":
                from pathlib import Path
                from adp.execution_containment import source_seal
                (Path(request.workspace) / "product").write_text("corrected original ticket\n")
            return observed
        self.runtime.dispatch.side_effect = correction
        result = self.execute_product("CORRECT")
        self.assertEqual(result["status"], "CORRECTED_REQUIRES_NEW_PUBLICATION")
        self.assertNotEqual(self.c.revision(), old_sha)
        self.assertNotEqual(self.c.record()["code_review"], old_review)
        self.assertEqual(self.c.record()["observations"], 2)
        pub = f.publication_backend(transport=self.http)
        self.http.authorize_write = pub.write_authorized
        proposal = pub.preview()
        published = pub.publish(reviewed=proposal["approval"], authorized=True, assume_quiescence=True, confirm_project_rules=True)
        self.assertEqual(published["status"], "PUBLISHED_UNACCEPTED")
        self.assertEqual(published["next_decision"], "OBSERVE_PRODUCT_AND_CHECK_REQUIREMENTS")
        self.product = f = self.reconnect_product()
        self.http.conclusion = "success"
        self.assertEqual(self.execute_product("CI", accept_native=True)["status"], "PASS")
        self.assertEqual(len(self.http.pulls), 1)
        self.assertEqual(sum(method == "POST" for method, _, _ in self.http.effects), 1)
        self.assertEqual(self.personal.plan["window"]["code_reviewers"], 4)
        self.assertEqual(self.personal.plan["window"]["maximum_check_observations"], 4)
        self.assertEqual(self.execute_product("REVIEW")["status"], "PRODUCT_REVIEWED")
        roles = [r["purpose"] for r in self.c.workers.records()]
        self.assertEqual(roles.count("develop"), 2)
        self.assertEqual(roles.count("code"), 2)
        self.assertEqual(roles.count("product"), 1)
        self.assertEqual(self.c.record()["observations"], 3)
        self.assertEqual(f.record()["gates"][0]["status"], "FAIL")
        self.assertFalse(any(m == "PUT" for m, _, _ in self.http.effects))
