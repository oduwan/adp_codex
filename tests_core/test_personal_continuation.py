"""Same-Issue grants: real local Git/M1/M2, explicitly synthetic remote/Workers."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend((str(ROOT / 'tests'), str(ROOT / 'tests_m7')))
from adp.errors import ADPError
from adp.personal_continuation import apply, preview, identity
from adp.personal_enrollment import apply_personal
from adp.personal_product_review import ProductCoordinator
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import approval, load_state
from adp.schema import key
from personal_fixtures import PersonalFixture, NativePersonalReads
from test_personal_advance import AdvanceFixture


class GrantTests(PersonalFixture):
    def setUp(self):
        super().setUp()
        p, original, docs = self.plan()
        self.personal = apply_personal(p, original, docs, approved=approval(p), authorized=True,
            transport=self.transport, clock=lambda:self.now)
        self.c = PersonalCoordinator(self.personal, self.transport, NativePersonalReads(self), clock=lambda:self.now)
        if self._testMethodName != "test_expiry_before_first_run_preserves_enrollment_and_can_initialize":
            self.c.initialize_run()

    def grant(self, **choices):
        proposed = preview(self.c, **choices)
        result = apply(self.c, reviewed=proposed['approval'], authorized=True, **choices)
        self.assertEqual(result['status'], 'CONTINUATION_AUTHORIZED')
        return proposed

    def reopen(self):
        self.personal = load_state(self.directory)
        self.c = PersonalCoordinator(self.personal, self.transport, NativePersonalReads(self), clock=lambda:self.now)

    def test_live_continuation_needs_no_new_grant_or_checkpoint(self):
        before = self.c.memory.inspect()
        self.assertIsNone(preview(self.c))
        view, token = self.c.invocation('resume')
        self.assertEqual(view['expires_at'], self.personal.plan['window']['expires_at'])
        self.assertTrue(token.startswith('personal-run:'))
        self.assertEqual(self.c.memory.inspect(), before)

    def test_expired_explicit_grant_preserves_admission_owner_accounting_and_limits(self):
        old = deepcopy(self.personal.intent); before = self.c.memory.inspect()
        self.now = self.personal.plan['window']['expires_at'] + 1
        with self.assertRaises(ADPError): self.c.live()
        proposed = preview(self.c, seconds=3600, github_ci=False)
        self.assertEqual(self.c.memory.inspect(), before)
        for token, authorized in ((proposed['approval'], False), (proposed['approval'][:-1]+'x', True)):
            with self.assertRaises(ADPError): apply(self.c, reviewed=token, authorized=authorized, seconds=3600, github_ci=False)
        apply(self.c, reviewed=proposed['approval'], authorized=True, seconds=3600, github_ci=False)
        after = self.c.memory.inspect(); self.reopen(); self.c.live()
        self.assertEqual(self.personal.intent, old)
        self.assertEqual(after['state']['owner'], before['state']['owner'])
        self.assertEqual(after['state']['generation'], before['state']['generation'])
        self.assertEqual(after['state']['progress_guard'], before['state']['progress_guard'])
        self.assertEqual(after['tasks'], before['tasks'])
        self.assertEqual(self.personal.plan['window']['expires_at'], self.now+3600)
        for name,value in old['plan']['window'].items():
            if name not in ('issued_at','expires_at','nonce'): self.assertEqual(self.personal.plan['window'][name],value)
        self.assertEqual(self.personal.plan['check_requirements'],'NOT_REQUIRED')
        self.assertEqual(self.personal.memory()._read_ref(before['checkpoint'])[0]['execution'].get('personal_grant'), None)

    def test_supersession_stale_approval_repeat_and_policy_amendment_do_not_renew(self):
        first = self.grant(seconds=600, github_ci=False); stale = self.c
        self.reopen(); old_id=identity(self.personal); before=self.c.memory.inspect()
        retained_setup=apply_personal(self.personal.admission_plan,self.personal.intent['original'],self.personal.intent['governance'],
            approved=self.personal.intent['approval'],authorized=True,transport=self.transport,clock=lambda:self.now)
        self.assertEqual(retained_setup.grant,self.personal.grant)
        self.assertEqual(self.c.memory.inspect(),before)  # Idempotent setup does not overwrite active consent.
        repeated=apply(self.c,reviewed=first['approval'],authorized=True,seconds=600,github_ci=False)
        self.assertEqual(repeated['status'],'CONTINUATION_RETAINED')
        self.assertEqual(self.c.memory.inspect(),before)
        with self.assertRaises(ADPError): stale.live()
        second=preview(self.c,seconds=300,github_ci=True)
        with self.assertRaises(ADPError): apply(self.c,reviewed=second['approval'],authorized=True,seconds=300,github_ci=False)
        apply(self.c,reviewed=second['approval'],authorized=True,seconds=300,github_ci=True)
        self.reopen();self.assertNotEqual(identity(self.personal),old_id)
        self.assertEqual(self.personal.grant['previous'],old_id)
        self.assertEqual(self.personal.plan['check_requirements'],'PRESENT')
        with self.assertRaises(ADPError): apply(self.c,reviewed=first['approval'],authorized=True,seconds=600,github_ci=False)

    def test_changed_checkpoint_source_and_unsettled_execution_refuse_without_grant(self):
        proposed=preview(self.c,seconds=300)
        self.c.memory.add_task('unrelated','a'*40)
        with self.assertRaises(ADPError): apply(self.c,reviewed=proposed['approval'],authorized=True,seconds=300)
        self.assertNotIn('personal_grant',self.c.memory.inspect()['state']['execution'])
        permit=self.c.reserve('develop')
        with self.assertRaisesRegex(ADPError,'active reservations'):preview(self.c,seconds=300)
        state=self.c.memory.inspect()
        self.assertIsNotNone(state['state']['progress_guard']['requirements'][permit.decision.baseline.requirement_id]['active'])

    def test_real_cli_preview_apply_and_reconnect_protocol(self):
        from adp.cli import parser
        from adp.personal_cli import run
        self.assertFalse((self.personal.state / 'track-link.json').exists())
        self.now=self.personal.plan['window']['expires_at']+1
        selectors=['--repo',str(self.a),'--remote','forge','--directory',str(self.directory)]
        def command(verb, extra):
            args=parser().parse_args(['codex',verb,'--personal',*selectors,*extra])
            return run(args,transport=self.transport,ci_transport=NativePersonalReads(self),clock=lambda:self.now)
        proposed,code=command('status',['--for-operation','resume','--seconds','600','--no-github-ci'])
        self.assertEqual((code,proposed['status']),(0,'CONTINUATION_PROPOSED'))
        flags=['--reviewed',proposed['approval'],'--seconds','600','--no-github-ci','--authorize-execution']
        applied,code=command('resume',flags)
        self.assertEqual((code,applied['status']),(0,'CONTINUATION_AUTHORIZED'))
        retained,code=command('resume',flags)
        self.assertEqual((code,retained['status']),(0,'CONTINUATION_RETAINED'))
        connected,code=command('reconnect',[])
        self.assertEqual((code,connected['status']),(0,'RECONNECTED'))
        self.assertEqual(self.c.workers.records(),[])

    def test_expiry_before_first_run_preserves_enrollment_and_can_initialize(self):
        self.assertIsNone(self.c.record())
        self.now=self.personal.plan['window']['expires_at']+1
        self.grant(seconds=600,github_ci=False)
        self.reopen(); self.c.initialize_run()
        self.assertEqual(self.c.record()['phase'],'SCOPE')
        self.assertEqual(self.c.workers.records(),[])

    def test_genuine_unsafe_guard_refuses_without_counter_reset(self):
        permit=self.c.reserve('develop')
        identifier=permit.decision.baseline.requirement_id
        active=self.c.memory.inspect()['state']['progress_guard']['requirements'][identifier]['active']
        self.now=active['deadline']+1
        self.c.guard.abandon(self.c.task_id,identifier,evidence_reference='fixture:confirmed-no-worker-dispatched')
        before=self.c.memory.inspect()
        self.assertEqual(before['state']['progress_guard']['requirements'][identifier]['mode'],'unsafe')
        with self.assertRaises(ADPError):preview(self.c,seconds=300)
        self.assertEqual(self.c.memory.inspect(),before)

    def test_wrong_ref_and_current_source_refuse_without_grant(self):
        from test_config import run
        run(self.a,'checkout','-b','unapproved-ref')
        before=self.c.memory.inspect()
        with self.assertRaises(ADPError):preview(self.c,seconds=300)
        self.assertEqual(self.c.memory.inspect(),before)
        run(self.a,'commit','--allow-empty','-m','unexpected source')
        with self.assertRaises(ADPError):preview(self.c,seconds=300)
        self.assertEqual(self.c.memory.inspect(),before)

    def test_interruption_after_actual_cas_recovers_without_second_cas(self):
        proposed=preview(self.c,seconds=300)
        real=self.c.memory._write_git
        def interrupted(*args,**kwargs):
            result=real(*args,**kwargs)
            if args[0]=='update-ref':raise RuntimeError('Interrupted after actual ref CAS')
            return result
        with patch.object(self.c.memory,'_write_git',side_effect=interrupted):
            with self.assertRaisesRegex(RuntimeError,'actual ref CAS'):
                apply(self.c,reviewed=proposed['approval'],authorized=True,seconds=300)
        with patch.object(self.c.memory,'_write_git',wraps=real) as calls:
            self.c.memory.recover()
        self.assertFalse(any(c.args[0]=='update-ref' for c in calls.call_args_list))
        self.reopen(); before=self.c.memory.inspect()
        self.assertEqual(apply(self.c,reviewed=proposed['approval'],authorized=True,seconds=300)['status'],'CONTINUATION_RETAINED')
        self.assertEqual(self.c.memory.inspect(),before)

    def test_unmapped_worker_and_unsubmitted_local_effect_refuse(self):
        row=self.c.record()
        row['actions']['unsubmitted']={'operation':'BRANCH','revision':row['revision'],
            'source_ref':self.personal.plan['checkout']['ref'],'target':'refs/heads/'+self.personal.plan['feature']['branch'],
            'expected_target':None,'payload':{'start_revision':row['revision']},'status':'PREPARED','observation':None}
        self.c.save(row)  # Negative fixture: interrupted intent, no effect submitted.
        before=self.c.memory.inspect()
        with self.assertRaisesRegex(ADPError,'original effects'):preview(self.c,seconds=300)
        self.assertEqual(self.c.memory.inspect(),before)
        self.c.memory.assign(self.c.task_id,'worker:'+'a'*64)  # Real unmatched canonical assignment, no process.
        before=self.c.memory.inspect()
        with self.assertRaisesRegex(ADPError,'unmapped M1 assignment'):preview(self.c,seconds=300)
        self.assertEqual(self.c.memory.inspect(),before)

    def test_interrupted_checkpoint_recovers_exact_candidate_without_second_grant(self):
        proposed=preview(self.c,seconds=300)
        with patch.object(self.c.memory,'_finish',side_effect=RuntimeError('Interrupted after pending, before ref')):
            with self.assertRaisesRegex(RuntimeError,'Interrupted'):apply(self.c,reviewed=proposed['approval'],authorized=True,seconds=300)
        stopped=self.c.memory.inspect(); self.assertEqual(stopped['health'],'RECOVERY_REQUIRED')
        self.c.memory.recover()
        self.reopen();before=self.c.memory.inspect()
        self.assertEqual(apply(self.c,reviewed=proposed['approval'],authorized=True,seconds=300)['status'],'CONTINUATION_RETAINED')
        self.assertEqual(self.c.memory.inspect(),before)
        self.now=self.personal.plan['window']['expires_at']
        with self.assertRaises(ADPError):self.c.live()


class RetainedPilotTests(AdvanceFixture):
    def retained_cli(self):
        from adp.cli import parser
        from adp.discovery_github import Response
        from adp.personal_cli import run

        selected = self.start()
        self.http.conclusion = 'stale'
        stopped = self.advance(replace(selected, stop_after='CI'))
        self.assertEqual(stopped['status'], 'UNKNOWN', stopped)
        workers = deepcopy(self.c.workers.records())
        self.assertEqual(len(workers), 4)
        self.assertTrue(all(w['phase'] == 'ACCOUNTED' and w['observation']['stopped'] for w in workers))
        original = deepcopy(self.personal.intent)
        gate = deepcopy(self.c.product.record()['gates'][-1])
        self.assertFalse(gate['qualified'])
        # A real native cross-reference appears only after our actual PR exists.
        pull = self.all_pulls[0]
        self.transport.api.responses[self.prefix + '/issues/1/timeline?per_page=100&page=1'] = Response(200, [
            {'event': 'cross-referenced', 'source': {'issue': {
                'id': pull['id'], 'node_id': pull['node_id'], 'number': pull['number'],
                'url': pull['url'], 'pull_request': {}}}}])
        selectors = ['--repo', str(self.a), '--remote', 'forge', '--directory', str(self.personal.directory)]
        def command(verb, extra=(), *, family='codex'):
            prefix = [family, verb] + (['--personal'] if family == 'codex' else [])
            args = parser().parse_args([*prefix, *selectors, *extra])
            return run(args, transport=self.transport, ci_transport=NativePersonalReads(self),
                runtime=self.runtime, clock=lambda: self.now, publication_transport=self.http)

        before_grant = self.c.memory.inspect()
        self.now = self.personal.plan['window']['expires_at'] + 1
        proposed, code = command('status', ['--for-operation', 'resume', '--seconds', '3600', '--no-github-ci'])
        self.assertEqual((code, proposed['status']), (0, 'CONTINUATION_PROPOSED'))
        applied, code = command('resume', ['--seconds', '3600', '--no-github-ci',
            '--reviewed', proposed['approval'], '--authorize-execution'])
        self.assertEqual((code, applied['status']), (0, 'CONTINUATION_AUTHORIZED'))
        self.personal = load_state(self.personal.directory)
        self.assertEqual(self.personal.intent, original)
        self.assertEqual(self.personal.plan['check_requirements'], 'NOT_REQUIRED')
        self.assertEqual(self.c.memory.inspect()['state']['progress_guard'], before_grant['state']['progress_guard'])
        self.assertEqual(self.c.memory.inspect()['tasks'], before_grant['tasks'])
        return command, pull, workers, gate

    def test_actual_cli_post_pr_reconnect_doctor_and_preview_preserve_continuation(self):
        """Changed Issue requirements and unavailable Issue or linked PR are different observations."""
        from adp.discovery_github import Response
        command, pull, workers, gate = self.retained_cli()
        before = self.c.memory.inspect()
        effects, requests = deepcopy(self.http.effects), len(self.requests)
        retained = {path: path.read_bytes() for path in (
            self.personal.directory / 'personal.json', self.c.path, self.c.product.path,
            *(self.personal.state / 'workers').glob('*.json'), *(self.personal.state / 'runtime').glob('*.json'))}
        def unchanged():
            self.assertEqual(self.c.memory.inspect(), before)
            self.assertEqual(self.c.workers.records(), workers)
            self.assertEqual(len(self.requests), requests)
            self.assertEqual(self.http.effects, effects)
            for path, body in retained.items():
                self.assertEqual(path.read_bytes(), body)

        with patch('adp.personal_product.native_inventory', side_effect=AssertionError('No CI reobservation')):
            for verb, family, status in (('reconnect', 'codex', 'RECONNECTED'), ('doctor', 'personal', 'ENROLLED')):
                result, code = command(verb, family=family)
                self.assertEqual((code, result['status']), (0, status), result)
                self.assertEqual(result['result']['memory_checkpoint'], before['checkpoint'])
                self.assertEqual(result['result']['revision'], self.c.revision())
                unchanged()
            extra = ['--allow-operation', 'REVIEW', '--stop-after', 'REVIEW']
            result, code = command('advance-preview', extra)
            self.assertEqual((code, result['status']), (0, 'ADVANCE_PROPOSED'), result)
            self.assertEqual(result['result']['selection']['operations'], ['REVIEW'])
            unchanged()
            route = self.prefix + '/issues/1'
            responses = self.transport.api.responses
            original = responses[route]
            for change, reconnect, preview in (
                    (patch.dict(original.body, body='Unapproved unrelated requirement'),
                     'WORK_CONTRACT_CHANGED', 'WORK_CONTRACT_CHANGED'),
                    (patch.dict(responses, {route: Response(404, {})}),
                     'REQUIRED_TASK_OBSERVATION_INCOMPLETE', 'REQUIRED_ISSUE_OBSERVATION_UNVERIFIED')):
                with change:
                    for verb, operands, blocker in (('reconnect', (), reconnect), ('doctor', (), reconnect),
                            ('advance-preview', extra, preview)):
                        with self.subTest(verb=verb, blocker=blocker):
                            refused, code = command(verb, operands)
                            self.assertEqual((code, refused['status']), (4, 'BLOCKED'), refused)
                            self.assertEqual(refused['blockers'][0]['code'], blocker)
                            self.assertIsNone(refused.get('approval'))
                            unchanged()
            with patch.dict(pull, node_id='PR_UNVERIFIED_OTHER_IDENTITY'):
                for verb in ('reconnect', 'doctor'):
                    refused, code = command(verb)
                    self.assertEqual((code, refused['status']), (4, 'BLOCKED'), refused)
                    self.assertEqual(refused['blockers'][0]['code'], 'REQUIRED_TASK_OBSERVATION_INCOMPLETE')
                    self.assertIsNone(refused['approval'])
                    unchanged()
                self.review_only(command, extra, changed=True)
        self.assertEqual(self.c.product.record()['gates'], [gate])
        self.assertEqual(self.c.record()['observations'], 2)

    def review_only(self, command, extra, *, changed):
        """The selected REVIEW observes PR detail at apply and may dispatch only with exact evidence."""
        request = self.http.request
        workers, effects = len(self.requests), deepcopy(self.http.effects)
        with patch.object(self.http, 'request', wraps=request) as transport, \
                patch.object(self.transport, 'get', wraps=self.transport.get) as discovery:
            proposal, code = command('advance-preview', extra)
            self.assertEqual((code, proposal['status']), (0, 'ADVANCE_PROPOSED'), proposal)
            self.assertEqual(transport.call_count, 13)
            pr_details = lambda: sum(c.args[1] == self.prefix + '/pulls/' + str(self.all_pulls[0]['number'])
                and c.args[0] == 'GET' for c in transport.call_args_list)
            self.assertEqual(pr_details(), 0)
            preview_discovery = discovery.call_count
            transport.reset_mock()
            discovery.reset_mock()
            result, code = command('advance', [*extra, '--reviewed', proposal['approval'], '--authorize-execution'])
            if changed:
                self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                self.assertEqual(result['blockers'][0]['code'], 'REQUIRED_PR_OBSERVATION_UNVERIFIED')
                self.assertEqual(result['controller']['next_step'], 'VERIFY_ORIGINAL_PULL_REQUEST')
                self.assertIsNone(result['approval'])
                self.assertEqual((transport.call_count, pr_details()), (26, 1))
            else:
                self.assertEqual((code, result['status']), (0, 'PRODUCT_REVIEWED'), result)
                self.assertEqual(transport.call_count, 68)
            self.assertEqual(len(self.requests) - workers, 0 if changed else 1)
            self.assertEqual(self.http.effects, effects)
            print('REVIEW_APPLY', result['status'], code, transport.call_count, pr_details(), len(self.requests) - workers,
                'DISCOVERY_READS', preview_discovery, discovery.call_count)

    def test_stable_retained_review_dispatches_once_after_matching_preview(self):
        command, _, _, _ = self.retained_cli()
        self.review_only(command, ['--allow-operation', 'REVIEW', '--stop-after', 'REVIEW'], changed=False)

    def test_first_original_reviewer_after_expiry_uses_current_grant_and_original_admission(self):
        self.start();self.assertIsNone(self.c.record())
        self.now=self.personal.plan['window']['expires_at']+1
        proposed=preview(self.c,seconds=3600,github_ci=False)
        apply(self.c,reviewed=proposed['approval'],authorized=True,seconds=3600,github_ci=False)
        self.personal=load_state(self.personal.directory)
        self.c=ProductCoordinator(self.personal,self.transport,NativePersonalReads(self),runtime=self.runtime,clock=lambda:self.now)
        self.track=self.c.track
        packet=self.scope_only()
        self.assertEqual(packet.checks,tuple(self.personal.admission_plan['required_check_names']))
        self.assertEqual(len(self.requests),1)
        worker=self.c.worker(self.c.record()['original_review'])
        self.assertEqual(worker['phase'],'ACCOUNTED')
        self.assertGreater(worker['request']['deadline'],self.personal.admission_plan['window']['expires_at'])
        self.assertIn('grant_checkpoint',worker)
        self.assertEqual(worker['context']['check_knowledge'],'NOT_REQUIRED')

    def test_expired_original_reviewer_before_packet_retains_actual_judgment(self):
        self.start()
        with patch('personal_track_fixtures.prepare',side_effect=RuntimeError('Interrupted before packet creation')):
            with self.assertRaisesRegex(RuntimeError,'before packet'):self.scope_only()
        self.assertEqual(len(self.requests),1)
        self.assertFalse((self.personal.state/'prepared-track.json').exists())
        original=self.c.record()['original_review']; self.now=self.personal.plan['window']['expires_at']+1
        proposed=preview(self.c,seconds=3600,github_ci=False)
        apply(self.c,reviewed=proposed['approval'],authorized=True,seconds=3600,github_ci=False)
        self.personal=load_state(self.personal.directory)
        self.c=ProductCoordinator(self.personal,self.transport,NativePersonalReads(self),runtime=self.runtime,clock=lambda:self.now)
        self.track=self.c.track
        from adp.personal_track_preparation import prepare
        packet=prepare(self.c.track)
        self.assertEqual(packet.checks,tuple(self.personal.admission_plan['required_check_names']))
        self.assertEqual(self.c.record()['original_review'],original)
        self.assertEqual(len(self.requests),1)
        self.assertEqual(prepare(self.c.track),packet)
        from adp.personal_storage import read_private
        from adp.schema import encode
        from adp.storage import atomic
        path=self.personal.state/'prepared-track.json'; retained=read_private(path)
        before=self.c.memory.inspect()
        for changed in (replace(packet,goal='unreviewed goal'),replace(packet,instructions=('unreviewed instruction',)),
                        replace(packet,policy_digest='a'*64),replace(packet,exit_conditions=('unreviewed exit',))):
            pointer=self.c.track.archive.save_packet(changed)
            atomic(path,encode({**retained,'packet':pointer}))  # Negative content-addressed substitution, disposable only.
            with self.assertRaises(ADPError):prepare(self.c.track)
            self.assertEqual(self.c.memory.inspect(),before)
        self.assertEqual(len(self.requests),1)

    def test_retained_failed_ci_is_visible_but_not_automatic_correction_after_explicit_amendment(self):
        selected=self.start();self.http.conclusion='failure'
        failed=self.advance(replace(selected,stop_after='CI'))
        self.assertEqual(failed['status'],'FAIL',failed)
        gate=deepcopy(self.c.product.record()['gates'][-1]);self.assertEqual(len(self.requests),4)
        observations=self.c.record()['observations']; effects=deepcopy(self.http.effects)
        self.now=self.personal.plan['window']['expires_at']+1
        proposed=preview(self.c,seconds=3600,github_ci=False)
        apply(self.c,reviewed=proposed['approval'],authorized=True,seconds=3600,github_ci=False)
        self.personal=load_state(self.personal.directory)
        self.c=ProductCoordinator(self.personal,self.transport,NativePersonalReads(self),runtime=self.runtime,clock=lambda:self.now)
        self.track=self.c.track
        with patch('adp.personal_product.native_inventory',side_effect=AssertionError('No CI reobservation')):
            reviewed=self.advance(replace(selected,operations=('REVIEW',)))
        self.assertEqual(reviewed['status'],'PRODUCT_REVIEWED',reviewed)
        self.assertEqual(len(self.requests),5)
        self.assertEqual(self.c.record()['observations'],observations)
        self.assertEqual(self.c.product.record()['gates'],[gate]);self.assertEqual(self.http.effects,effects)
        worker=self.c.worker(self.c.product.record()['review'])
        self.assertIn(gate,worker['context']['feedback'])
        from adp.personal_workers import model_context
        self.assertIn(gate,model_context('product',worker['context'])['feedback'])
        self.assertIsNone(self.c.product.correction_feedback())

    def test_original_mandatory_unknown_expiry_new_optional_grant_review_merge_report_next(self):
        selected=self.start();self.http.conclusion='stale'
        stopped=self.advance(replace(selected,stop_after='CI'))
        self.assertEqual(stopped['status'],'UNKNOWN',stopped)
        self.assertEqual(len(self.requests),4)
        original=deepcopy(self.personal.intent);workers=deepcopy(self.c.workers.records())
        gate=deepcopy(self.c.product.record()['gates'][-1]);self.assertFalse(gate['qualified'])
        counters=deepcopy(self.c.memory.inspect()['state']['progress_guard'])
        observations=self.c.record()['observations'];effects=deepcopy(self.http.effects)
        self.now=self.personal.plan['window']['expires_at']+1
        proposed=preview(self.c,seconds=3600,github_ci=False)
        apply(self.c,reviewed=proposed['approval'],authorized=True,seconds=3600,github_ci=False)
        self.personal=load_state(self.personal.directory)
        self.c=ProductCoordinator(self.personal,self.transport,NativePersonalReads(self),runtime=self.runtime,clock=lambda:self.now)
        self.track=self.c.track
        self.assertEqual(self.personal.intent,original)
        self.assertEqual(self.c.workers.records(),workers)
        self.assertEqual(self.c.memory.inspect()['state']['progress_guard'],counters)
        with patch('adp.personal_product.native_inventory',side_effect=AssertionError('No CI identity observation')):
            reviewed=self.advance(replace(selected,operations=('REVIEW',)))
            self.assertEqual(reviewed['status'],'PRODUCT_REVIEWED',reviewed)
            self.assertEqual(len(self.requests),5)
            self.assertEqual(self.http.effects,effects)
            self.assertEqual(self.c.product.record()['gates'],[gate])
            self.assertEqual(self.c.record()['observations'],observations)
            self.assertEqual(self.c.product.qualified()['status'],'NOT_REQUIRED')
            old_review=self.c.product.record()['review']
            old_binding=self.c.product.validation_binding()
            renewal=preview(self.c,seconds=600)
            apply(self.c,reviewed=renewal['approval'],authorized=True,seconds=600)
            self.personal=load_state(self.personal.directory)
            self.c=ProductCoordinator(self.personal,self.transport,NativePersonalReads(self),runtime=self.runtime,clock=lambda:self.now)
            self.track=self.c.track
            from adp.personal_product import PersonalProduct
            current=PersonalProduct(self.c,transport=self.http)
            self.assertEqual(current.validation_binding(),old_binding)
            self.assertEqual(current.verify_review()['request']['id'],old_review)
            self.assertEqual(len(self.requests),5)
            self.all_pulls[0]['draft']=False  # Separate synthetic project-owner action.
            later=replace(selected,operations=('MERGE','COMPLETE','REPORT'),stop_after='REPORT',delegate_merge=True,accept_envelope=True)
            merged=self.advance(later);self.assertEqual(merged['status'],'AWAITING_ACCEPTANCE',merged)
            actual=replace(later,completion_reviewed=merged['result']['approval'],confirm_acceptance=True)
            completed=self.advance(actual);self.assertEqual(completed['status'],'REPORTED',completed)
            identity_=next(i for i,o in self.c.track.originals.items() if o.issue.number==1)
            receipt=self.c.track.accepted(identity_,transport=self.http,runtime=self.runtime)
            self.assertGreater(receipt['accepted_at'],original['plan']['window']['expires_at'])
            self.synchronize(receipt['merge'])
            successor=replace(self.next_choices(2),checks=(),accept_native_job_records=False)
            follow=replace(actual,operations=('NEXT',),stop_after='NEXT',confirm_acceptance=False,completion_reviewed=None,next_choices=successor)
            next_=self.advance(follow);self.assertEqual(next_['status'],'NEXT_PROPOSED',next_)
            approved=replace(follow,next_reviewed=next_['result']['approval'],setup_approved=next_['result']['setup_approval'])
            result=self.advance(approved)
            self.assertEqual(result['status'],'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED',result)
            child=load_state(Path(result['directory']))
            self.assertEqual(child.plan['check_requirements'],'NOT_REQUIRED')
            self.assertFalse((child.state/'run.json').exists())
            self.assertEqual(len(self.requests),5)
            self.assertEqual(self.c.product.record()['gates'],[gate])


if __name__ == '__main__':unittest.main()
