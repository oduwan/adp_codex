"""F consumers over actual clocks, receipts, disposable Git and controlled providers."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from adp.codex_runtime import CodexExecRuntime
from adp.errors import ADPError
from adp.memory import Memory
from adp.personal_enrollment import apply_personal
from adp.personal_storage import approval, load_state
from adp.schema import key
import personal_fixtures
from personal_track_fixtures import TrackFixture
import test_personal_product_attempts


class SetupConsumers(unittest.TestCase):
    def test_expired_unstarted_cancel_cli_is_factual_and_status_remains_observation_only(self):
        from adp.cli import parser
        from adp.personal_cli import run
        from adp.personal_runner import PersonalCoordinator
        f = personal_fixtures.PersonalFixture('runTest');f.setUp();self.addCleanup(f.doCleanups)
        plan,original,docs = f.plan(choices=replace(f.choices,recoverable_execution=True))
        personal = apply_personal(plan,original,docs,approved=approval(plan),authorized=True,
            transport=f.transport,clock=lambda:f.now)
        c = PersonalCoordinator(personal,f.transport,None,clock=lambda:f.now)
        f.now = plan['window']['expires_at'] + 1000
        _,token = c.invocation('cancel')
        args = parser().parse_args(['personal','cancel','--personal','--repo',str(f.a),'--remote','forge',
            '--directory',str(personal.directory),'--reviewed',token,'--authorize-execution'])
        result,code = run(args,transport=f.transport,clock=lambda:f.now)
        self.assertEqual((code,result['status']),(0,'CANCELLED'),result)
        self.assertEqual(c.workers.records(),[])
        before = c.memory.observation()
        status = c.status()
        self.assertEqual(status['status'],'CANCELLED')
        self.assertEqual(status['disposition']['kind'],'CANCELLED')
        self.assertEqual(status['permission']['status'],'NOT_GRANTED_BY_STATUS')
        self.assertEqual(c.memory.observation(),before)
        self.assertNotIn('execution_clock',before['tasks'][key(c.task_id)])

    def test_exact_admitted_setup_resumes_each_boundary_after_expiry_without_execution(self):
        import adp.personal_enrollment as enrollment
        import adp.personal_storage as storage
        for boundary in ('marker', 'intent', 'initialization', 'initialization-applied', 'claim', 'claim-applied', 'owner-secret', 'enrolled'):
            with self.subTest(boundary=boundary):
                f = personal_fixtures.PersonalFixture('runTest');f.setUp()
                try:
                    plan, original, docs = f.plan(choices=replace(f.choices, recoverable_execution=True))
                    apply = lambda: apply_personal(plan, original, docs, approved=approval(plan), authorized=True,
                        transport=f.transport, clock=lambda:f.now)
                    finish, checkpoint, atomic = Memory._finish, Memory._checkpoint, storage.atomic
                    def lost_finish(memory, pending, previous, state, **kw):
                        if boundary == ('initialization' if previous is None else 'claim'):
                            raise OSError('Controlled setup checkpoint interruption')
                        result = finish(memory, pending, previous, state, **kw)
                        if boundary == ('initialization-applied' if previous is None else 'claim-applied'):
                            raise OSError('Controlled lost applied setup reply')
                        return result
                    def lost_checkpoint(memory, head, state, tasks, **kw):
                        if state['generation'] == 1:raise OSError('Controlled owner credential checkpoint gap')
                        return checkpoint(memory, head, state, tasks, **kw)
                    def lost_projection(path, content, **kw):
                        if path.name == storage.INTENT and json.loads(content)['phase'] == 'ENROLLED':
                            raise OSError('Controlled enrollment projection interruption')
                        return atomic(path, content, **kw)
                    target = (patch.object(enrollment, 'persist_intent', side_effect=OSError('Controlled marker gap')) if boundary == 'marker'
                        else patch.object(enrollment, 'complete_setup', side_effect=OSError('Controlled intent gap')) if boundary == 'intent'
                        else patch.object(Memory, '_checkpoint', lost_checkpoint) if boundary == 'owner-secret'
                        else patch.object(storage, 'atomic', lost_projection) if boundary == 'enrolled'
                        else patch.object(Memory, '_finish', lost_finish))
                    with target, self.assertRaises(OSError):apply()
                    pointer = Path(plan['effects']['marker']).read_bytes()
                    credential = Path(plan['effects']['control']) / 'owner.json'
                    prior_owner = credential.read_bytes() if credential.exists() else None
                    f.now = plan['window']['expires_at'] + 10000
                    personal = apply()
                    state = personal.memory().observation()
                    self.assertEqual(personal.intent['phase'], 'ENROLLED')
                    self.assertEqual(personal.admission_plan, plan)
                    self.assertEqual(Path(plan['effects']['marker']).read_bytes(), pointer)
                    if prior_owner is not None:self.assertEqual(credential.read_bytes(), prior_owner)
                    self.assertEqual((state['state']['generation'], state['state']['revision']), (1, 2))
                    self.assertFalse(state['tasks']);self.assertFalse(state['state']['execution']['actions'])
                    self.assertEqual(apply().memory().observation(), state)
                    with self.assertRaisesRegex(ADPError, 'expired'):personal.live(f.now, owner=True)
                finally:f.doCleanups()


class LocalHistoryConsumers(unittest.TestCase):
    def test_safely_absent_pr_can_release_owner_without_repeating_completed_work(self):
        from test_general_effect_corrections import nonlaunch
        f = TrackHistoryConsumers('runTest');f.setUp();self.addCleanup(f.doCleanups)
        f.native_track();f.local_and_publish()
        request = f.http.request
        def absent(method,path,body,**kw):
            if method == 'POST' and path.endswith('/pulls'):nonlaunch()
            return request(method,path,body,**kw)
        proposal = f.product.proposed('PR',title='Original task implementation',body='Implement the admitted task. Refs #1')
        with patch.object(f.http,'request',absent),self.assertRaises((ADPError,OSError)):
            f.product.intent('PR',reviewed=proposal['approval'],authorized=True,authorize_memory=True,
                assume_quiescence=True,confirm_rules=True,title=proposal['result']['title'],body=proposal['result']['body'])
        workers = deepcopy(f.c.workers.records())
        actions = deepcopy(f.c.memory.observation()['state']['execution']['actions'])
        self.assertTrue(f.c.quiescent())
        _,token = f.c.invocation('handoff')
        interrupted = f.c.memory.observation()['tasks'][key(f.c.task_id)]['execution_clock']
        with patch('adp.runtime_limits.clock_domain',return_value='e' * 64):
            result = f.c.run(reviewed=token,authorized=True,operation='handoff')
        self.assertEqual(result['status'],'HANDED_OFF')
        self.assertIsNone(f.c.memory.observation()['state']['owner'])
        self.assertEqual(f.c.workers.records(),workers)
        self.assertEqual(f.c.memory.observation()['state']['execution']['actions'],actions)
        stopped = f.c.memory.observation()['tasks'][key(f.c.task_id)]['execution_clock']
        self.assertIsNone(stopped['open'])
        self.assertEqual(stopped['charged_ms'],interrupted['charged_ms']
            + interrupted['open']['observed_ms'] + interrupted['open']['recovery_ms'])
        self.assertEqual(stopped['last']['basis'],'INTERRUPTED_BOUND')
        self.assertLess(stopped['charged_ms'],stopped['allowance_ms'])
        f.now += 10000
        self.assertEqual(f.c.status()['remaining']['task_ms'],max(0,stopped['allowance_ms'] - stopped['charged_ms']))
        self.assertEqual(f.c.memory.observation()['tasks'][key(f.c.task_id)]['execution_clock'],stopped)
        self.assertEqual(len(f.all_pulls),0);self.assertEqual(len(f.requests),4)

    def test_safe_local_predecessor_survives_wait_status_and_expired_cancel(self):
        import subprocess
        from adp.personal_continuation import preview
        from adp.personal_runner import PersonalCoordinator
        from test_personal_attempt_recovery import PersonalAttemptRecoveryTests
        f = PersonalAttemptRecoveryTests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        c = f.c
        launch = subprocess.Popen;lost = []
        def nonlaunch(argv, *args, **kw):
            if '--execute-local' in argv and '--request-digest' in argv and not lost:
                lost.append(True);raise OSError('Controlled local nonlaunch')
            return launch(argv, *args, **kw)
        with patch('adp.execution_ports.subprocess.Popen', nonlaunch), self.assertRaises(ADPError):f.run_personal()
        self.assertEqual(f.run_personal()['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        predecessors = [a for a in c.record()['actions'].values() if a['status'] == 'SETTLED']
        self.assertEqual(len(predecessors), 1)
        original = deepcopy(predecessors[0]);workers = deepcopy(c.workers.records())
        self.assertTrue(c.quiescent())
        decision = preview(c, seconds=300)
        self.assertEqual(decision['status'], 'CONTINUATION_PROPOSED')
        self.assertIsNone(c.memory.observation()['tasks'][key(c.task_id)]['execution_clock']['open'])
        f.f.now = c.personal.plan['window']['expires_at'] + 10000
        c = PersonalCoordinator(load_state(c.personal.directory), f.f.transport, None, runtime=f.runtime, clock=lambda:f.f.now)
        before = c.memory.observation()['checkpoint']
        report = c.status()
        self.assertEqual(c.memory.observation()['checkpoint'], before)
        self.assertEqual(report['code_review'], 'RETAINED_EXACT_SOURCE')
        _, token = c.invocation('cancel')
        result = c.run(reviewed=token, authorized=True, operation='cancel')
        self.assertEqual((result['status'], result['completion']), ('CANCELLED', 'NOT_ACCEPTED'))
        self.assertEqual(c.workers.records(), workers)
        self.assertIn(original, c.record()['actions'].values())


class TrackHistoryConsumers(TrackFixture):
    enroll = test_personal_product_attempts.PersonalProductAttemptTests.enroll

    def native_track(self):
        native_observe = CodexExecRuntime.observe
        self.choices = replace(self.choices, github_ci=False, checks=(), accept_native_job_records=False)
        self.enroll_track(numbers=(1, 2))
        restored = patch.object(CodexExecRuntime, 'observe', native_observe)
        restored.start();self.addCleanup(restored.stop)

    def test_authentic_unsuccessful_roster_survives_acceptance_history_and_interrupted_next(self):
        from adp.personal_storage import PersonalBlocked, read_private
        from adp.personal_report import PersonalReport
        from adp.personal_track import PersonalTrack
        from test_general_effect_corrections import nonlaunch
        import adp.personal_track as track_module
        self.native_track()
        prepare = self.runtime.prepare_dispatch;nonlaunches = {};prepares = {}
        def interrupted(request, bound, **kw):
            result = prepare(request, bound, **kw)
            purpose = json.loads(request.prompt.split('\n',1)[1])['purpose']
            count = prepares.get(purpose,0);prepares[purpose] = count + 1
            if purpose == 'develop':
                from test_personal_attempt_recovery import PersonalAttemptRecoveryTests
                PersonalAttemptRecoveryTests.participant(self,fail_developer=count == 1)
            if count < (1 if purpose == 'develop' else 2):
                nonlaunches[purpose] = nonlaunches.get(purpose,0) + 1
                raise OSError('Controlled original durable preparation interruption')
            return result
        import subprocess
        from adp.execution_ports import LocalGitExecution
        from adp.schema import decode
        local_run = LocalGitExecution.run;popen = subprocess.Popen;operation = [None];local_losses = set()
        def local(execution,argv,environment,packet,limit):
            operation[0] = decode(packet)['action']['operation'] if '--execute-local' in argv else None
            try:return local_run(execution,argv,environment,packet,limit)
            finally:operation[0] = None
        def local_nonlaunch(argv,*a,**kw):
            if '--execute-local' in argv and operation[0] in ('STAGE','COMMIT') and operation[0] not in local_losses:
                local_losses.add(operation[0]);raise OSError('Controlled original native local nonlaunch')
            return popen(argv,*a,**kw)
        with patch.object(self.runtime, 'prepare_dispatch', interrupted),patch.object(LocalGitExecution,'run',local),patch('subprocess.Popen',local_nonlaunch):
            for _ in range(25):
                try:self.local_and_publish();break
                except PersonalBlocked as error:self.assertIn(error.reason, ('WORKER_NONLAUNCH_SETTLED','WORKER_INFRASTRUCTURE_SETTLED'))
                except ADPError as error:self.assertIn('local',str(error).lower())
                except OSError:pass
            else:self.fail('Original finite Worker attempts did not complete')
            request = self.http.request;refused = []
            def no_pr(method, path, body, **kw):
                if method == 'POST' and path.endswith('/pulls') and not refused:
                    self.assertTrue(self.http.authorize_write());refused.append(path);nonlaunch()
                return request(method,path,body,**kw)
            proposal = self.product.proposed('PR',title='Original task implementation',body='Implement the admitted task. Refs #1')
            original_pr = lambda: self.product.intent('PR',reviewed=proposal['approval'],authorized=True,authorize_memory=True,
                assume_quiescence=True,confirm_rules=True,title=proposal['result']['title'],body=proposal['result']['body'])
            with patch.object(self.http, 'request', no_pr), self.assertRaises((ADPError, OSError)):original_pr()
            negative = {i:deepcopy(a) for i,a in self.c.memory.observation()['state']['execution']['actions'].items()
                if a['operation'] == 'PR'}
            self.assertEqual(len(negative),1)
            self.assertEqual(original_pr()['status'], 'PR_PRESENT')
            self.assertEqual(self.execute_product('CI')['status'], 'NOT_REQUIRED')
            proposal = self.product.execution_preview('REVIEW')
            for _ in range(7):
                try:
                    result = self.product.execute('REVIEW', reviewed=proposal['approval'], authorized=True)
                    self.assertEqual(result['status'],'PRODUCT_REVIEWED');break
                except PersonalBlocked as error:self.assertEqual(error.reason,'WORKER_NONLAUNCH_SETTLED')
                except OSError:pass
            else:self.fail('Original Product judgment did not complete')
        workers = deepcopy(self.c.workers.records())
        self.assertEqual(len(workers),15)
        self.assertEqual(len(self.requests),6)
        self.assertEqual(local_losses,{'STAGE','COMMIT'})
        self.assertEqual(self.c.workers.role_usage(), {'scope_reviewers':1,'developers':2,'candidate_reviewers':1,'code_reviewers':2})
        self.assertEqual(sum(w['phase']=='SETTLED' for w in workers),10)
        self.assertEqual(sum(w['attempt']['facts']['dispatch']=='NOT_DISPATCHED' for w in workers),9)
        self.all_pulls[0]['draft'] = False
        proposed_merge = self.product.proposed('MERGE', method='merge', delegate=True)
        request = self.http.request;merge_losses = []
        def no_merge(method,path,body,**kw):
            if method == 'PUT' and path.endswith('/merge') and not merge_losses:
                merge_losses.append(path);self.assertTrue(self.http.authorize_write());nonlaunch()
            return request(method,path,body,**kw)
        with patch.object(self.http,'request',no_merge),self.assertRaises((ADPError,OSError)):self.merge_product(proposed_merge)
        self.merge_product(proposed_merge)
        preview = self.c.track.completion_preview(self.product)
        accepted = self.c.track.complete(self.product, reviewed=preview['approval'], authorized=True, confirm_acceptance=True)
        identity = next(i for i,o in self.c.track.originals.items() if o.issue.number == 1)
        receipt = self.c.track.accepted(identity, transport=self.http, runtime=self.runtime)
        self.assertEqual(len(receipt['workers']),15)
        self.assertTrue(all(self.c.memory.observation()['state']['execution']['actions'][i] == a for i,a in negative.items()))
        self.assertEqual(self.c.workers.records(), workers)
        report = PersonalReport(self.c, transport=self.http);self.http.authorize_write = report.write_authorized
        proposed = report.report_preview()
        original_report = lambda: report.report(reviewed=proposed['approval'], authorized=True, authorize_memory=True,
            assume_quiescence=True, confirm_rules=True)
        request = self.http.request;report_losses = []
        def no_report(method,path,body,**kw):
            if method == 'POST' and path.endswith('/comments') and not report_losses:
                report_losses.append(path);self.assertTrue(self.http.authorize_write());nonlaunch()
            return request(method,path,body,**kw)
        with patch.object(self.http,'request',no_report):
            self.assertEqual(original_report()['status'],'NETWORK_ATTEMPT_STOPPED')
        self.assertEqual(len(self.all_comments),0)
        self.assertEqual(original_report()['status'],'REPORTED')
        from adp.personal_storage import atomic, LIMIT
        from adp.schema import encode
        # COMPLETE remains an immutable fact. Explicit audit and the read-only
        # REPORT guard must both reject damage to the subsequent effect.
        def damaged_report():
            self.assertEqual(self.c.track.accepted(identity), receipt)
            for verify in (lambda: self.c.track.audit_accepted(identity, transport=self.http, runtime=self.runtime),
                           report.require_settled):
                with self.assertRaises(PersonalBlocked) as refused:
                    verify()
                self.assertEqual(refused.exception.reason, 'REPORT_RECEIPT_UNVERIFIED')
            self.assertTrue(self.c.memory.observation()['local_owner'])
            self.assertIsNone(self.c.track.next_record())

        original_bytes = report.report_path.read_bytes()
        incomplete = json.loads(original_bytes);incomplete['after'] = None
        atomic(report.report_path,encode(incomplete,LIMIT))
        try:
            damaged_report()
        finally:atomic(report.report_path,original_bytes)
        response_path = report.journal._response_path(report.report_record()['action'])
        response_bytes = response_path.read_bytes();bad = json.loads(response_bytes)
        bad['stop'].update(confirmed=False,request_timely=False,operation_timely=False)
        atomic(response_path,encode(bad,LIMIT))
        unchanged = self.c.memory.observation()['checkpoint'];effects = deepcopy(self.http.effects)
        try:
            damaged_report()
            self.assertEqual(self.c.memory.observation()['checkpoint'],unchanged)
        finally:atomic(response_path,response_bytes)
        # A real canonical change outside the clock is not covered by REPORT.
        with self.c.memory.transaction():
            head,state,tasks = self.c.memory._start()
            tasks[key(self.c.task_id)]['blockers'] = ['Controlled changed non-clock task material']
            changed = self.c.memory._checkpoint(head,state,tasks)['checkpoint']
        try:
            with self.assertRaisesRegex(ADPError,'Accepted task changed outside exact REPORT clock accounting'):
                self.c.track.audit_accepted(identity,transport=self.http,runtime=self.runtime)
            self.assertEqual(self.c.memory.observation()['checkpoint'],changed)
        finally:
            with self.c.memory.transaction():
                head,state,tasks = self.c.memory._start()
                tasks[key(self.c.task_id)]['blockers'] = []
                self.c.memory._checkpoint(head,state,tasks)
        self.assertEqual(self.http.effects,effects);self.assertEqual(self.c.workers.records(),workers)
        self.synchronize(receipt['merge'])
        choices = replace(self.next_choices(2),github_ci=False,checks=(),accept_native_job_records=False)
        proposed = self.c.track.next_preview(report, choices)
        original_next = lambda: self.c.track.next(report, choices, reviewed=proposed['approval'],
            setup_approval=proposed['setup_approval'], authorized=True)
        with patch.object(track_module,'apply_personal',side_effect=OSError('Controlled after parent release')), self.assertRaises(OSError):original_next()
        retained = read_private(self.personal.state/'next-intent.json')
        self.now = retained['view']['plan']['window']['expires_at'] + 1000
        local = choices.directory/'private'/track_module.LINK
        self.assertFalse(local.exists())
        immutable = track_module.immutable
        attempted = []
        def before_local(path, value):
            if path == local:
                self.assertFalse(path.exists())
                attempted.append(value)
                raise OSError('Interrupted first local link')
            return immutable(path,value)
        with patch.object(track_module,'immutable',before_local),self.assertRaisesRegex(OSError,'Interrupted first local link'):
            original_next()
        self.assertEqual(len(attempted),1)
        self.assertEqual(load_state(choices.directory).intent['phase'],'PREPARED')
        self.assertFalse(local.exists())
        with patch('adp.personal_enrollment.complete_setup',side_effect=OSError('Controlled child PREPARED')), self.assertRaises(OSError):original_next()
        child = load_state(choices.directory)
        self.assertEqual(child.intent['phase'],'PREPARED')
        self.assertEqual(child.admission_plan,retained['view']['plan'])
        # PREPARED retries check the existing local link. ENROLLED retries
        # resume only the missing shared admission and link, in that order.
        original_local = local.read_bytes()
        self.assertEqual(read_private(local),attempted[0])
        name = track_module.digest(read_private(local)['identity']) + '.json'
        admission = self.c.track.root/'admissions'/name
        shared = self.c.track.root/'links'/name
        for boundary in (admission, shared):
            reached = []
            def lost_attachment(path, value):
                if path == local:
                    self.assertEqual((path.read_bytes(),value),(original_local,attempted[0]))
                if path == boundary:
                    reached.append(path.exists())
                    raise OSError('Controlled original attachment boundary')
                return immutable(path,value)
            with patch.object(track_module,'immutable',lost_attachment),self.assertRaisesRegex(OSError,'Controlled original attachment boundary'):
                original_next()
            self.assertEqual(reached,[False])
            self.assertEqual(local.read_bytes(),original_local)
            self.assertEqual(load_state(choices.directory).intent['phase'],'ENROLLED')
            self.assertEqual(admission.exists(),boundary == shared)
            self.assertFalse(shared.exists())
            self.assertIsNone(self.c.memory.observation()['state']['owner'])
        child = load_state(choices.directory);child_state = child.memory().observation()
        self.assertEqual(child.intent['phase'],'ENROLLED')
        self.assertEqual(child.plan['execution_semantics']['version'],self.personal.plan['execution_semantics']['version'])
        self.assertEqual(child.plan['execution_semantics']['task_ms'],choices.seconds * 1000)
        from adp.personal_runner import PersonalCoordinator
        inspector = PersonalCoordinator(child,self.transport,None,clock=lambda:self.now)
        with self.assertRaises(ADPError):inspector.track.require_attachment()
        result = original_next()
        self.assertEqual(result['status'],'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
        self.assertEqual(original_next()['status'],'NEXT_ALREADY_ENROLLED')
        self.assertEqual(child.memory().observation(),child_state)
        self.assertEqual(read_private(self.personal.state/'next-intent.json'),retained)
        self.assertEqual(len(self.c.track.links()),2)
        inspector.track.status(transport=self.http)
        self.assertEqual(len(self.requests),6)
        self.assertEqual((len(self.all_pulls),len(self.all_comments)),(1,1))


class CorrectionConsumers(unittest.TestCase):
    def test_nonlaunch_does_not_spend_role_in_direct_and_finite_correction(self):
        from adp.personal_runner import AdvanceSelection
        from adp.personal_storage import PersonalBlocked
        for finite in (False, True):
            with self.subTest(finite=finite):
                f = TrackHistoryConsumers('runTest');f.setUp()
                try:
                    f.native_track()
                    prepare = f.runtime.prepare_dispatch;lost = []
                    def nonlaunch(request,bound,**kw):
                        result = prepare(request,bound,**kw)
                        if json.loads(request.prompt.split('\n',1)[1])['purpose'] == 'develop' and not lost:
                            lost.append(request.id);raise OSError('Controlled Developer nonlaunch')
                        return result
                    with patch.object(f.runtime,'prepare_dispatch',nonlaunch):
                        with self.assertRaises(OSError):f.local_and_publish()
                        with self.assertRaises(PersonalBlocked):f.local_and_publish()
                        f.local_and_publish()
                    predecessor = deepcopy(f.c.worker(lost[0]))
                    f.create_pr();f.execute_product('CI')
                    participant = f.command.read_text()
                    marker = "print(json.dumps({'type':'item.completed'"
                    f.command.write_text(participant.replace(marker,
                        "if purpose=='product':result.update(outcome='FAIL',approved=False,summary='Controlled genuine product finding')\n" + marker))
                    self.assertEqual(f.execute_product('REVIEW')['status'],'REQUIRES_CORRECTION')
                    self.assertIsNotNone(f.product.correction_feedback())
                    finding = f.product.record()['review']
                    self.assertEqual(f.product.reassessment(finding,proposing=True)['request_id'],finding)
                    self.assertEqual(f.c.workers.role_usage()['developers'],1)
                    f.command.write_text(participant.replace('original ticket implemented', 'corrected original ticket'))
                    before = f.c.revision()
                    if finite:
                        choices = AdvanceSelection(operations=('REVIEW','CORRECT'),stop_after='REVIEW')
                        proposal = f.c.advance_preview(choices,transport=f.http)
                        result = f.c.advance(choices,reviewed=proposal['approval'],authorized=True,transport=f.http)
                    else:result = f.execute_product('CORRECT')
                    if finite:
                        self.assertEqual(result['status'],'NOT_DELEGATED',result)
                        self.assertEqual(result['result'],'PUSH')
                        self.assertTrue(any(s['stage'] == 'CORRECT' and s['status'] == 'CORRECTED_REQUIRES_NEW_PUBLICATION'
                            for s in result['stages']),result)
                    else:self.assertEqual(result['status'],'CORRECTED_REQUIRES_NEW_PUBLICATION',result)
                    self.assertNotEqual(f.c.revision(),before)
                    self.assertEqual(f.c.workers.role_usage()['developers'],2)
                    self.assertEqual(f.c.worker(lost[0]),predecessor)
                    self.assertEqual(len(f.requests),8)
                    self.assertEqual(len(f.c.workers.records()),9)
                    self.assertEqual(len(f.all_pulls),1)
                    checkpoint = f.c.memory.observation()['checkpoint']
                    with self.assertRaises(PersonalBlocked) as exhausted:
                        f.c.workers.execute('develop',f.c.context('develop'),f.personal.feature)
                    self.assertEqual(exhausted.exception.reason,'PERSONAL_ROLE_BUDGET_EXHAUSTED')
                    self.assertEqual(exhausted.exception.subreason,'ROLE_BUDGET_EXHAUSTED')
                    self.assertEqual(f.c.memory.observation()['checkpoint'],checkpoint)
                    self.assertEqual(len(f.requests),8);self.assertEqual(len(f.c.workers.records()),9)
                finally:f.doCleanups()


class CIConsumers(TrackFixture):
    native_track = TrackHistoryConsumers.native_track

    def enroll(self, ci_transport=None):
        plan = self.plan
        def required(*a, **kw):
            self.choices = replace(self.choices,github_ci=True,checks=('unit',),accept_native_job_records=True)
            return plan(*a, **kw)
        with patch.object(self,'plan',side_effect=required):
            test_personal_product_attempts.PersonalProductAttemptTests.enroll(self,ci_transport)

    def reviewed(self):
        self.native_track();self.local_and_publish();self.create_pr()
        self.assertEqual(self.execute_product('CI',accept_native=True)['status'],'PASS')
        self.assertEqual(self.execute_product('REVIEW')['status'],'PRODUCT_REVIEWED')
        return deepcopy(self.c.workers.records()), self.product.record()['review']

    def test_current_review_pointer_can_be_cleared_by_later_ci_failure(self):
        """Use a genuine CI invalidation without reviving the earlier Product PASS."""
        workers, review = self.reviewed()
        self.http.conclusion = 'failure'
        result = self.execute_product('CI', accept_native=True)
        self.assertEqual(result['status'], 'FAIL')
        product = self.product.record()
        self.assertIsNone(product['review'])
        self.assertEqual(product['execution'][-2]['result']['request_id'], review)
        self.assertEqual(product['execution'][-1]['result'], product['gates'][-1])
        preview, _ = self.c.invocation('resume')
        self.assertNotIn('retained_product', preview)
        self.assertEqual(self.c.workers.records(), workers)

    def test_native_ci_failure_threshold_retains_complete_observation_and_allows_factual_cancel(self):
        self.native_track();self.local_and_publish();self.create_pr()
        workers = deepcopy(self.c.workers.records());self.http.conclusion = 'failure'
        count = self.c.record()['observations']
        for ordinal in range(3):
            proposal = self.product.execution_preview('CI',accept_native=True)
            if ordinal < 2:
                result = self.product.execute('CI', reviewed=proposal['approval'], authorized=True, accept_native=True)
                self.assertEqual((result['status'], result.get('next_decision')), ('FAIL', None))
            else:
                with self.assertRaises(ADPError):self.product.execute('CI',reviewed=proposal['approval'],authorized=True,accept_native=True)
            self.assertEqual(self.product.record()['execution'][-1]['phase'],'COMPLETE')
        self.assertEqual(self.c.record()['observations'],count + 3)
        with patch.object(self.http,'request',side_effect=AssertionError('Original completed observation must not query again')):
            replay = self.product.execute('CI',reviewed=proposal['approval'],authorized=True,accept_native=True)
        self.assertEqual((replay['status'],replay['execution']),('RETAINED_OBSERVATION','NOT_REPEATED'))
        self.assertEqual(replay['observation']['status'],'FAIL')
        self.assertEqual(self.c.record()['observations'],count + 3)
        _,token = self.c.invocation('cancel')
        result = self.c.run(reviewed=token,authorized=True,operation='cancel')
        self.assertEqual((result['status'],result['completion']),('CANCELLED','NOT_ACCEPTED'))
        self.assertEqual(self.c.workers.records(),workers)
        self.assertIsNone(self.c.memory.observation()['tasks'][key(self.c.task_id)]['execution_clock']['open'])

    def test_interrupted_local_check_reconciles_original_charge_without_another_query(self):
        from adp.personal_runner import PersonalCoordinator
        from adp.personal_storage import atomic, LIMIT
        from adp.schema import encode
        self.native_track()
        original = self.c.observe_checks
        def lost(permit):
            original(permit);raise OSError('Controlled original local CI delivery loss')
        with patch.object(self.c,'observe_checks',lost),self.assertRaises(OSError):self.local_and_publish()
        row = self.c.record();workers = deepcopy(self.c.workers.records())
        self.assertEqual(row['observations'],1)
        # Literal pre-F projection: native #21 and the actual policy proof exist,
        # but old local coordination did not persist observation_before.
        row['coordination'].pop('observation_before')
        atomic(self.c.path,encode(row,LIMIT))
        self.now = self.personal.plan['window']['expires_at'] + 1000
        cold = PersonalCoordinator(load_state(self.personal.directory),self.transport,self.c.ci_transport,
            runtime=self.runtime,clock=lambda:self.now)
        _,token = cold.invocation('resume')
        from adp.discovery_schema import digest
        receipt_path = next((self.personal.state/'checks').glob('*.json'))
        receipt_bytes = receipt_path.read_bytes()
        before = cold.memory.observation();run_bytes = cold.path.read_bytes()
        for field in ('generation','source_ref'):
            bad = json.loads(receipt_bytes)
            bad['original_request'][field] = (bad['original_request'][field] + 1 if field == 'generation' else 'refs/heads/foreign')
            bad['request'] = digest(bad['original_request'])
            other = receipt_path.parent/(bad['request'] + '.json')
            receipt_path.unlink();atomic(other,encode(bad,LIMIT))
            try:
                with self.assertRaises(ADPError):cold.run(reviewed=token,authorized=True,operation='resume')
                self.assertEqual(cold.memory.observation(),before)
                self.assertEqual(cold.path.read_bytes(),run_bytes)
            finally:other.unlink();atomic(receipt_path,receipt_bytes)
        proof_path = next(path for path in cold.authority.directory.glob('*.json')
            if json.loads(path.read_bytes()).get('kind') == 'check-policy')
        proof_bytes = proof_path.read_bytes();bad = json.loads(proof_bytes)
        bad['payload']['plan']['task']['requirement_id'] = 'foreign-requirement'
        other = proof_path.parent/(digest(bad) + '.json')
        proof_path.unlink();atomic(other,encode(bad,LIMIT))
        try:
            with self.assertRaises(ADPError):cold.run(reviewed=token,authorized=True,operation='resume')
            self.assertEqual(cold.memory.observation(),before);self.assertEqual(cold.path.read_bytes(),run_bytes)
        finally:other.unlink();atomic(proof_path,proof_bytes)
        with patch.object(cold,'observe_checks',side_effect=AssertionError('Original reconciliation must not query again')):
            result = cold.run(reviewed=token,authorized=True,operation='resume')
        self.assertEqual(result['accounting'],'RECONCILED_ORIGINAL_CHECK')
        self.assertEqual(cold.record()['observations'],1)
        self.assertIsNone(cold.record()['coordination'])
        self.assertEqual(cold.record()['gates'][-1]['status'],'UNKNOWN')
        self.assertEqual(cold.workers.records(),workers)
        stopped = cold.memory.observation()['tasks'][key(cold.task_id)]['execution_clock']
        self.assertIsNone(stopped['open'])
        self.now += 10000
        self.assertEqual(cold.status()['remaining']['task_ms'],max(0,stopped['allowance_ms'] - stopped['charged_ms']))
        self.assertEqual(cold.memory.observation()['tasks'][key(cold.task_id)]['execution_clock'],stopped)

    def test_ordinary_ci_cli_wait_is_durable_and_late_unchanged_answer_reuses_reviews(self):
        import time
        from adp.cli import parser
        from adp.personal_cli import run
        from adp.personal_continuation import preview, apply
        from adp.personal_product_review import ProductCoordinator
        from adp.personal_product import PersonalProduct
        workers, review = self.reviewed()
        decision = preview(self.c,seconds=300)
        apply(self.c,reviewed=decision['approval'],authorized=True,seconds=300)
        self.personal = load_state(self.personal.directory)
        at = [time.monotonic() + 1]
        def command(verb, *extra):
            args = parser().parse_args(['codex',verb,'--personal','--repo',str(self.a),'--remote','forge',
                '--directory',str(self.personal.directory),'--accept-native-job-records',*extra])
            return run(args,transport=self.transport,runtime=self.runtime,clock=lambda:self.now,publication_transport=self.http)
        with patch('time.monotonic',side_effect=lambda:at[0]):
            proposed, code = command('ci-preview')
            self.assertEqual((code,proposed['status'],proposed['mode']),(0,'ADVANCE_PROPOSED','MUTATING'),proposed)
            state = self.personal.memory().observation()
            task = state['tasks'][key(self.c.task_id)]
            before = deepcopy(task['execution_clock'])
            self.assertIsNotNone(before['waiting']);self.assertIsNone(before['open'])
            self.now += 10000;at[0] += 20000
            result, code = command('check-ci','--reviewed',proposed['approval'],'--authorize-execution')
            self.assertEqual((code,result['status']),(0,'PASS'),result)
            current = self.personal.memory().observation()['tasks'][key(self.c.task_id)]['execution_clock']
            self.assertEqual(current['allowance_ms'],before['allowance_ms'])
            self.assertEqual(current['charged_ms'],before['charged_ms'])
            self.assertIsNotNone(current['waiting']);self.assertIsNone(current['open'])
        self.personal = load_state(self.personal.directory)
        self.c = ProductCoordinator(self.personal,self.transport,None,runtime=self.runtime,clock=lambda:self.now)
        self.product = PersonalProduct(self.c,transport=self.http)
        self.assertEqual(self.product.verify_review()['request']['id'],review)
        self.assertEqual(self.c.workers.records(),workers)


    def test_unavailable_ci_retains_review_and_fresh_same_material_reuses_it_until_finite_exhaustion(self):
        from adp.discovery_schema import digest
        workers, review = self.reviewed()
        before = deepcopy(self.c.memory.observation()['state']['progress_guard'])
        count = self.c.record()['observations']
        self.http.denial = lambda method,path: method == 'GET' and ('/check-runs' in path or '/check-suites' in path)
        result = self.execute_product('CI',accept_native=True)
        self.assertEqual((result['status'],result['qualified']),('UNKNOWN',False))
        self.assertIsNone(result.get('next_decision'))
        self.assertEqual(self.product.record()['review'],review)
        self.assertIsNone(self.product.correction_feedback())
        self.assertEqual(self.c.workers.records(),workers)
        self.assertEqual(self.c.record()['observations'],count + 1)
        with self.assertRaises(ADPError):self.product.verify_review()
        self.http.denial = None
        result = self.execute_product('CI',accept_native=True)
        self.assertEqual(result['status'],'PASS')
        self.assertEqual(self.product.verify_review()['request']['id'],review)
        self.assertEqual(self.c.workers.records(),workers)
        self.assertEqual(self.c.record()['observations'],count + 2)
        current = self.c.memory.observation()['state']['progress_guard']
        for identifier,item in before['requirements'].items():
            self.assertEqual(current['requirements'][identifier]['counters'],item['counters'])
        with self.assertRaisesRegex(ADPError,'allowance exhausted'):
            self.execute_product('CI',accept_native=True)
        self.assertEqual(self.product.record()['review'],review)
        self.assertEqual(len(self.requests),5)

    def test_lost_ci_result_projection_reconciles_late_once_without_new_gets_or_semantic_charges(self):
        workers, review = self.reviewed()
        proposal = self.product.execution_preview('CI',accept_native=True)
        retain = self.product.retain_ci
        def lost(entry,result):
            retain(entry,result);raise OSError('Controlled after native CI result, before Guard consumption')
        count = self.c.record()['observations']
        with patch.object(self.product,'retain_ci',lost),self.assertRaises(OSError):
            self.product.execute('CI',reviewed=proposal['approval'],authorized=True,accept_native=True)
        self.now = proposal['result']['expires_at'] + 1000
        calls = deepcopy(self.http.server.requests) if hasattr(self.http.server,'requests') else None
        read = self.http.request
        with patch.object(self.http,'request',wraps=read) as http:
            result = self.product.execute('CI',reviewed=proposal['approval'],authorized=True,accept_native=True)
            http.assert_not_called()
        self.assertEqual(result['status'],'PASS')  # Authentic historical result, not fresh qualification.
        self.assertIsNone(result.get('next_decision'))
        self.assertEqual(self.product.record()['review'],review)
        self.assertEqual(self.c.record()['observations'],count + 1)
        entry = self.product.record()['execution'][-1]
        item = self.c.guard._snapshot(self.c.task_id,entry['reservation']['requirement'])[2]
        self.assertIsNone(item['active']);self.assertEqual(set(item['counters'].values()),{0})
        self.assertEqual(self.product.execute('CI',reviewed=proposal['approval'],authorized=True,accept_native=True)['execution'],'NOT_REPEATED')
        with self.assertRaises(ADPError):self.product.qualified()
        self.assertEqual(self.c.workers.records(),workers)



class GeneralConsumers(unittest.TestCase):
    def test_seed_and_lost_admission_reply_handoff_recovers_only_original_token(self):
        from types import SimpleNamespace
        from test_general_attempts import GeneralAttemptTests
        from adp.execution_types import Role
        from adp.git import git
        class Interrupted(BaseException):pass
        helper = GeneralAttemptTests('runTest');self.addCleanup(helper.doCleanups)
        for role in (Role.DEVELOPER,Role.COORDINATION):
            for admitted in (False,True):
                with self.subTest(role=role,admitted=admitted):
                    f = helper.fixture(task_ms=300000)
                    begin = f.guard.begin
                    def lost(*a,**kw):
                        begin(*a,**kw);raise Interrupted('Controlled lost original admission reply')
                    target = patch.object(f.guard,'begin',lost) if admitted else patch.object(f.conductor,'_reserve_seed',side_effect=Interrupted('Controlled retained seed gap'))
                    with target,self.assertRaises(Interrupted):f.conductor._job(f.admission,role,f.generation)
                    assignment,job = next(iter(f.conductor._task(f.admission)['jobs'].items()))
                    item = f.guard._snapshot(f.admission.task_id,f.identifier)[2]
                    token = item['active']['id'] if admitted else None
                    self.assertIsNone(job['permit'])
                    project = f.projects['one']
                    git(project.root,'push',project.git_port.config.remote,job['revision'] + ':' + job['source_ref'])
                    f.projects['one'] = replace(project,lifecycle=SimpleNamespace(_admission=f.admission,before_handoff=lambda:None))
                    f.conductor.projects = f.projects;f.now += 1000
                    f.conductor.handoff(authorized=True)
                    current = f.memory.observation()
                    retained = current['state']['execution']['tasks'][key(f.admission.task_id)]['jobs'][assignment]
                    self.assertIn(retained['status'],('COMPLETE','CANCELLED'));self.assertIsNone(retained['result'])
                    self.assertEqual(retained['permit']['token'] if retained['permit'] else None,token)
                    self.assertEqual(current['tasks'][key(f.admission.task_id)]['assignments'][assignment]['status'],'incomplete')
                    self.assertIsNone(current['tasks'][key(f.admission.task_id)]['execution_clock']['open'])
                    self.assertEqual(f.runtime.dispatch_count,0)
                    self.assertIsNone(current['state']['owner'])

    def test_exhausted_stopped_worker_history_can_handoff_without_success_or_refill(self):
        from types import SimpleNamespace
        from test_general_attempts import GeneralAttemptTests, InterruptedRuntime
        from adp.execution_types import Role
        from adp.git import git
        helper = GeneralAttemptTests('runTest');self.addCleanup(helper.doCleanups)
        f = helper.fixture(runtime=InterruptedRuntime(failures=3),task_ms=300000)
        for _ in range(3):
            with self.assertRaises(ADPError):helper.execute(f,Role.DEVELOPER)
        before = deepcopy(f.conductor._task(f.admission)['jobs'])
        self.assertEqual(len(before),3)
        self.assertTrue(all(j['result'] is None for j in before.values()))
        with self.assertRaises(ADPError):f.conductor._job(f.admission,Role.DEVELOPER,f.generation)
        retained = deepcopy(f.conductor._task(f.admission)['jobs'])
        self.assertEqual(len(retained),4)  # Existing durable declaration; its admission was refused.
        self.assertEqual(sum(j['permit'] is not None for j in retained.values()),3)
        for identifier,job in before.items():self.assertEqual(retained[identifier],job)
        unadmitted = next(j for j in retained.values() if j['permit'] is None)
        self.assertEqual(unadmitted['status'],'COMPLETE');self.assertIsNone(unadmitted['result'])
        self.assertIsNone(unadmitted['facts_checkpoint'])
        project = f.projects['one'];source = f.conductor._task(f.admission)
        git(project.root,'push',project.git_port.config.remote,source['revision'] + ':' + source['source_ref'])
        f.projects['one'] = replace(project,lifecycle=SimpleNamespace(_admission=f.admission,before_handoff=lambda:None))
        f.conductor.projects = f.projects
        f.conductor.handoff(authorized=True)
        self.assertEqual(f.conductor._task(f.admission)['jobs'],retained)
        self.assertIsNone(f.memory.observation()['state']['owner'])
        self.assertEqual(f.runtime.dispatch_count,3)
        self.assertEqual(f.guard._snapshot(f.admission.task_id,f.identifier)[2]['last']['settlement']['lineage']['ordinal'],3)

    def test_pure_coordination_handoff_settles_nonexecution_and_original_clock(self):
        from types import SimpleNamespace
        from test_general_attempts import GeneralAttemptTests
        from adp.execution_types import Role
        from adp.git import git
        helper = GeneralAttemptTests('runTest');self.addCleanup(helper.doCleanups)
        f = helper.fixture(task_ms=300000)
        assignment,job = f.conductor._job(f.admission,Role.COORDINATION,f.generation)
        with self.assertRaises(ADPError):f.memory.handoff()
        project = f.projects['one']
        git(project.root,'push',project.git_port.config.remote,job['revision'] + ':' + job['source_ref'])
        f.projects['one'] = replace(project,lifecycle=SimpleNamespace(_admission=f.admission,before_handoff=lambda:None))
        f.conductor.projects = f.projects
        f.conductor.handoff(authorized=True)
        current = f.memory.observation()
        retained = current['state']['execution']['tasks'][key(f.admission.task_id)]['jobs'][assignment]
        self.assertEqual(retained['status'],'COMPLETE');self.assertIsNone(retained['result'])
        self.assertEqual(retained['dispatch_state'],'PREPARED')
        self.assertIsNotNone(retained['facts_checkpoint'])
        self.assertEqual(current['tasks'][key(f.admission.task_id)]['assignments'][assignment]['status'],'incomplete')
        self.assertIsNone(current['tasks'][key(f.admission.task_id)]['execution_clock']['open'])
        self.assertIsNone(current['state']['owner'])
        self.assertEqual(f.runtime.dispatch_count,0)

    def test_accepted_review_survives_bounded_availability_polls_without_semantic_stalls(self):
        from test_github_product_flow import ProductFlowTests
        from adp.execution_types import Role
        from adp.project_validation_types import Phase, ResultStatus
        from adp.guard_types import Permit
        from adp.discovery_schema import typed
        from adp.policy_types import Request, Operation
        f = ProductFlowTests('runTest');f.setUp();self.addCleanup(f.doCleanups)
        f.phases = (Phase.BEFORE_PR, Phase.AFTER_PR)
        f.accepted()
        review = deepcopy(f.conductor._task(f.admission)['review'])
        workers = f.runtime.dispatch_count
        before = deepcopy(f.guard_state()['counters'])
        f.check_status = ResultStatus.PENDING
        for _ in range(3):
            self.assertEqual(f.flow.advance(f.admission,f.generation),'PENDING_VALIDATION')
            self.assertEqual(f.conductor._task(f.admission)['review'],review)
            self.assertEqual(f.guard_state()['counters'],before)
        f.check_status = ResultStatus.PASS
        _, job = f.conductor._job(f.admission,Role.COORDINATION,f.generation)
        self.assertTrue(f.flow.checks(f.admission,job,f.generation,Phase.BEFORE_PR).qualified)
        self.assertTrue(f.flow.checks(f.admission,job,f.generation,Phase.AFTER_PR).qualified)
        provider, context = f.conductor._policy(f.admission,typed(Permit,job['permit']))
        plan = provider.plan(context,Request(Operation.REPORT,report_target='https://github.com/demo/project/issues/1',report_body='Product'))
        self.assertIsNotNone(f.flow.qualifications(f.admission,provider,plan))
        self.assertEqual(f.conductor._task(f.admission)['review'],review)
        self.assertEqual(f.runtime.dispatch_count,workers)
        # A newer consumed observation cannot be hidden behind its older PASS.
        from adp.project_validation import ProjectValidation
        class Interrupted(BaseException):pass
        write = ProjectValidation._write
        def lost(validation,request,state):
            write(validation,request,state)
            if state['inflight']:raise Interrupted('Controlled consumed observation projection gap')
        with patch.object(ProjectValidation,'_write',lost),self.assertRaises(Interrupted):
            f.flow.checks(f.admission,job,f.generation,Phase.AFTER_PR)
        with self.assertRaises(ADPError):f.flow.qualifications(f.admission,provider,plan)
        self.assertEqual(f.conductor._task(f.admission)['review'],review)
        self.assertEqual(f.runtime.dispatch_count,workers)

    def test_existing_productflow_settled_parents_and_all_effect_predecessors_complete_once(self):
        import os
        from adp.discovery_schema import digest
        from adp.policy_types import Operation
        from test_general_effect_corrections import GeneralReportCorrection, nonlaunch
        f = GeneralReportCorrection('runTest');f.setUp();self.addCleanup(f.doCleanups)
        original_factory = f.projects['one'].policy_factory
        def merge_capable(admission,safety):
            provider = original_factory(admission,safety)
            snapshot = provider.adapter.inspect()
            protections = []
            for old in provider.protections:
                current = replace(old,merge_allowed=True,merge_methods=('merge','squash'),
                    mergeable_methods=('merge','squash'),evidence=None)
                current = replace(current,evidence=f.authority.grant(purpose='policy/protection',
                    subject=provider.protection_subject(current,snapshot)))
                protections.append(current)
            provider.protections = tuple(protections)
            return provider
        f.projects['one'] = replace(f.projects['one'],product_flow=f.flow,policy_factory=merge_capable)
        f.conductor.projects = f.projects
        with patch.dict(os.environ,{'TZ':'UTC'}):f.review()
        workers = f.runtime.dispatch_count
        negative = {}
        request = f.server.request;refused = set()
        object_request = f.objects.request
        def complete_native_commit(method,path,body=None,**kw):
            if (method == 'GET' and '/git/commits/' in path
                    and any(p.get('merge_commit_sha') == path.rsplit('/',1)[1] for p in f.server.pulls)):
                return request(method,path,body,**kw)
            return object_request(method,path,body,**kw)
        native_reads = patch.object(f.objects,'request',complete_native_commit)
        native_reads.start();self.addCleanup(native_reads.stop)
        def nonexecuted(method,path,body=None,**kw):
            operation = 'PR' if method == 'POST' and path.endswith('/pulls') else 'MERGE' if method == 'PUT' else 'REPORT' if method == 'POST' and path.endswith('/comments') else None
            if operation is not None and operation not in refused:
                refused.add(operation);nonlaunch()
            response = request(method,path,body,**kw)
            if method == 'PUT' and response.status == 200:f.server.pulls[0]['merged_by'] = {'id':91}
            return response
        with patch.object(f.server,'request',nonexecuted):
            with self.assertRaises((ADPError,OSError)):f.flow.draft(f.admission,f.job,f.generation)
            negative.update({i:deepcopy(a) for i,a in f.conductor.journal.inspect()['state']['execution']['actions'].items()
                if a['operation'] == 'PR'})
            self.assertIsNotNone(f.flow.draft(f.admission,f.job,f.generation))
            f.server.pulls[0]['draft'] = False
            self.assertTrue(f.flow.qualify_review(f.admission,f.job,f.generation))
            _, f.job = f.conductor._job(f.admission,'COORDINATION',f.generation)
            review = deepcopy(f.conductor._task(f.admission)['review'])
            with self.assertRaises((ADPError,OSError)):f.flow.merge(f.admission,f.job,f.generation)
            negative.update({i:deepcopy(a) for i,a in f.conductor.journal.inspect()['state']['execution']['actions'].items()
                if a['operation'] == 'MERGE'})
            self.assertEqual(f.flow.merge(f.admission,f.job,f.generation),'MERGED')
            with self.assertRaises((ADPError,OSError)):f.flow.report(f.admission,f.job,f.generation)
            negative.update({i:deepcopy(a) for i,a in f.conductor.journal.inspect()['state']['execution']['actions'].items()
                if a['operation'] == 'REPORT'})
            returned = f.conductor._effect_return
            def lost_parent(admission,job,generation):
                if any(a['operation']=='REPORT' and a['status']=='OBSERVED' for a in f.conductor.journal.inspect()['state']['execution']['actions'].values()):
                    return  # Controlled original final-effect/coordination projection gap.
                return returned(admission,job,generation)
            with patch.object(f.conductor,'_effect_return',lost_parent):
                f.flow.report(f.admission,f.job,f.generation)
        original_parent = deepcopy(f.job)
        self.assertIsNotNone(original_parent['facts_checkpoint']);self.assertIsNone(original_parent['result'])
        self.assertEqual(f.flow.advance(f.admission,f.generation),'COMPLETE')
        task = f.conductor._task(f.admission)
        selected_parent = next(j for j in task['jobs'].values() if j['request_id']==original_parent['request_id'])
        self.assertEqual(selected_parent['facts_checkpoint'],original_parent['facts_checkpoint'])
        self.assertIsNone(selected_parent['result'])
        self.assertEqual(task['review'],review)
        actions = f.conductor.journal.inspect()['state']['execution']['actions']
        for i,a in negative.items():self.assertEqual(actions[i],a)
        self.assertEqual(refused,{'PR','MERGE','REPORT'})
        self.assertEqual((len(f.server.pulls),len(f.server.comments)),(1,1))
        self.assertEqual(len([c for c in f.server.calls if c[0]=='PUT']),1)
        self.assertEqual(sum(kind=='ref' for kind,_ in f.objects.mutations),1)
        self.assertEqual(f.runtime.dispatch_count,workers)
        f.flow.reobserve_completed(f.admission)
        f.conductor._close_clock(f.admission)
        before = f.memory.observation()['checkpoint']
        status = f.conductor.status()
        self.assertEqual(f.memory.observation()['checkpoint'],before)
        self.assertEqual(status['remaining'][f.admission.task_id]['permission'],'NOT_GRANTED_BY_STATUS')
        f.conductor.handoff(authorized=True)
        self.assertIsNone(f.memory.observation()['state']['owner'])

