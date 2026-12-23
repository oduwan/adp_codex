"""Explicit delivered-UNKNOWN continuation through real M1/M2/local Git.

Runtime results are controlled protected stopped-file fixtures, never processes
or native/model qualification. The changed admission/attempt gates are real.
"""
from copy import deepcopy
from dataclasses import replace
import json
import hashlib
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from adp.cli import parser
from adp.codex_runtime import CodexExecRuntime
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_types import RuntimeObservation, RuntimeStatus, WorkerResult
from adp.execution_containment import source_seal, admin_seal
from adp.git import value
from adp.guard_types import ActionKind, Outcome, data
from adp.network_git import GitHubTarget
from adp.personal_product_review import ProductCoordinator
from adp.personal_runner import AdvanceSelection
from adp.personal_continuation import preview, apply, execute
from adp.personal_storage import load_state
from adp.schema import key, encode
from adp.storage import atomic
from personal_track_fixtures import TrackTransport
from test_selected_admission import AdmissionFixture

NATIVE_OBSERVE = CodexExecRuntime.observe


def prospective_results(f):
    """Controlled stopped/capture files, parsed by real observe and accounting.

Real prepare_dispatch writes its positive prelaunch record. This dispatch stub
    launches nothing: synthetic output is sealed using that preparation. These
    fixtures exercise prospective engine predicates, not native qualification.
    """
    dispatch = f.dispatch
    f.runtime.observe = NATIVE_OBSERVE.__get__(f.runtime)
    def stopped(request, *, dispatch_clock, prepared, owned_paths, _launch_fence=None):
        record = f.runtime._read(request.id)
        assert record['status'] == 'PREPARED' and record['dispatch_clock'] == dispatch_clock and prepared is not None
        if _launch_fence is not None:
            _launch_fence()
        observed = dispatch(request)
        record.update(status='RUNNING', pid=987654321, start_time=None)
        f.runtime._save(request.id, record)
        events = [{'type': 'thread.started', 'thread_id': observed.context_id}]
        if observed.result is not None:
            events += [{'type': 'item.completed', 'item': {'type': 'agent_message', 'text': json.dumps(data(observed.result))}},
                {'type': 'turn.completed'}]
        raw = b''.join(json.dumps(event).encode() + b'\n' for event in events)
        atomic(f.runtime.directory / (request.id + '.output'), raw)
        root = Path(request.workspace)
        stopped_ms = int(time.monotonic() * 1000)
        capture = {'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw), 'samples': len(events),
            'cli_started': True, 'launch_nonce': record['launch_nonce'], 'domain': dispatch_clock['domain'],
            'started_ms': dispatch_clock['started_ms'], 'stopped_ms': stopped_ms,
            'workspace': {'source': source_seal(root), 'administration': admin_seal(root),
                'revision': value(root, 'rev-parse', 'HEAD'), 'outside': source_seal(root, tuple(owned_paths)),
                'admitted': list(owned_paths)}}
        atomic(f.runtime.directory / (request.id + '.stop.json'), encode({'request_digest': digest(request),
            'pid': 987654321, 'status': 'EXITED', 'stopped': True,
            'cli_exit': 0 if observed.result is not None else 7, 'capture': capture}))
        return f.runtime.observe(request.id)
    f.runtime.dispatch.side_effect = stopped


class DevelopmentEvidenceTests(unittest.TestCase):
    def retained(self, *, durable=False):
        f = AdmissionFixture('runTest')
        f.setUp(); self.addCleanup(f.doCleanups)
        dispatch = f.dispatch
        def result(request):
            material = json.loads(request.prompt.split('\n', 1)[1])
            if material['purpose'] == 'develop' and material['prompt_version'] == 8:
                f.requests.append(request)
                observed = RuntimeObservation(request.id, f.runtime.host, RuntimeStatus.COMPLETED,
                    'synthetic-context:' + request.id,
                    WorkerResult(Outcome.UNKNOWN, False, (), 'Selected-task independent readiness is missing; no implementation or tests.'),
                    'runtime:synthetic:' + request.id, 1, digest(request), 1, 100, True)
                f.observed[request.id] = observed
                return observed
            return dispatch(request)
        f.dispatch = result
        f.selected_ready(prospective=True); f.c.prepare_feature()
        worker = f.c.workers.execute('develop', f.c.context('develop', _worker={'context': {'prompt_version': 8}}), f.personal.feature)
        self.assertEqual(worker['phase'], 'ACCOUNTED')
        self.assertEqual(f.c.record()['phase'], 'DEVELOP')
        self.assertEqual(f.c.workers.role_usage()['developers'], 1)
        self.assertEqual(f.c.workers.role_usage()['scope_reviewers'], 1)
        f.c = ProductCoordinator(f.personal, f.transport, None, runtime=f.runtime, clock=lambda: f.now,
            readiness=f.c.readiness, readiness_authority=f.c.readiness_authority)
        f.track = f.c.track
        plan = f.personal.plan
        target = GitHubTarget(f.rid, plan['repository']['node_id'], 17, *f.name.split('/'), plan['feature']['branch'])
        f.http = TrackTransport(f, f.store, target)
        if durable:
            f.now = f.personal.plan['window']['expires_at'] + 1
            continuation = preview(f.c, seconds=300)
            self.assertTrue(continuation['approval'].startswith('pc2.'))
            admission = apply(f.c, reviewed=continuation['approval'], authorized=True, seconds=300)
            f.personal = load_state(f.personal.directory)
            f.c = ProductCoordinator(f.personal, f.transport, None, runtime=f.runtime, clock=lambda: f.now,
                readiness=f.c.readiness, readiness_authority=f.c.readiness_authority)
            f.track = f.c.track
            choices = AdvanceSelection(('RUN',), 'RUN', resolve_development=worker['request']['id'])
            state = f.c.memory.inspect()
            # Neither preview nor apply may replace an unanswered ordinary RUN.
            with self.assertRaisesRegex(ADPError, 'pending ordinary execution'):
                f.c.advance_preview(choices, transport=f.http)
            with self.assertRaisesRegex(ADPError, 'pending ordinary execution'):
                f.c.advance(choices, reviewed='personal-advance:' + '0' * 64, authorized=True, transport=f.http)
            self.assertEqual(f.c.memory.inspect(), state)
            blocked = execute(f.c, reviewed=admission['execution_preview']['approval'], authorized=True, operation='resume')
            self.assertEqual(blocked['status'], 'DEVELOPMENT_EVIDENCE_REQUIRED')
            self.assertEqual(len(f.requests), 2)
            self.assertEqual(f.c.worker(worker['request']['id']), worker)
            f.personal = f.c.personal
            self.assertIsNone(f.c.memory.observation()['tasks'][key(f.c.task_id)]['execution_clock']['open'])
        return f, worker

    def test_explicit_composed_advance_preserves_unknown_and_reaches_existing_code_path(self):
        f, old = self.retained()
        oldfiles = {p.name: p.read_bytes() for p in f.c.workers.directory.glob('*.json')}
        oldactions = deepcopy(f.c.record()['actions'])
        original = deepcopy(f.personal.intent)
        before = f.c.memory.inspect()
        _, token = f.c.invocation()
        result = f.c.run(reviewed=token, authorized=True)
        self.assertEqual(result['status'], 'DEVELOPMENT_EVIDENCE_REQUIRED')
        self.assertEqual(len(f.requests), 2)
        after = f.c.memory.inspect()
        self.assertEqual(after['state']['progress_guard'], before['state']['progress_guard'])
        self.assertEqual(after['state']['execution'], before['state']['execution'])
        task = after['tasks'][key(f.c.task_id)]
        self.assertEqual(task['assignments'], before['tasks'][key(f.c.task_id)]['assignments'])
        self.assertIsNone(task['execution_clock']['open'])
        choices = AdvanceSelection(('RUN',), 'RUN', resolve_development=old['request']['id'])
        proposal = f.c.advance_preview(choices, transport=f.http)
        self.assertEqual(proposal['result']['invocation']['evidence_resolution']['worker'], digest(old))
        with self.assertRaisesRegex(ADPError, 'Separately approve'):
            f.c.advance(choices, reviewed=proposal['approval'], authorized=False, transport=f.http)
        with self.assertRaisesRegex(ADPError, 'changed'):
            f.c.advance(replace(choices, resolve_development=None), reviewed=proposal['approval'], authorized=True, transport=f.http)
        result = f.c.advance(choices, reviewed=proposal['approval'], authorized=True, transport=f.http)
        self.assertEqual(result['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(f.c.record()['phase'], 'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(f.personal.intent, original)
        self.assertEqual(f.c.worker(old['request']['id']), old)
        for name, content in oldfiles.items():
            self.assertEqual((f.c.workers.directory / name).read_bytes(), content)
        records = f.c.workers.records()
        developers = [w for w in records if w['purpose'] == 'develop']
        self.assertCountEqual([w['observation']['result']['outcome'] for w in developers], ['UNKNOWN', 'PASS'])
        fresh = next(w for w in developers if w['request']['id'] != old['request']['id'])
        self.assertIsNone(fresh['attempt']['predecessor'])
        self.assertNotEqual(fresh['attempt']['logical_step'], old['attempt']['logical_step'])
        self.assertEqual(fresh['attempt']['facts']['stop'], 'STOPPED')
        self.assertEqual(fresh['attempt']['facts']['dispatch'], 'DISPATCHED')
        self.assertEqual(f.c.development_kind(fresh), ActionKind.CHECK)
        self.assertEqual(fresh['context']['development_attempt'], {'kind': 'EVIDENCE_RESOLUTION',
            'predecessor': old['request']['id'], 'finding': digest(old['observation']['result'])})
        self.assertEqual(fresh['context']['feedback'], [old['observation']['result']])
        self.assertEqual(fresh['context']['selected_admission']['status'], 'READY')
        self.assertNotEqual(fresh['request']['id'], old['request']['id'])
        self.assertTrue(all(w['phase'] == 'ACCOUNTED' for w in records))
        admission = fresh['context']['selected_admission']
        self.assertEqual(admission['original_issue_revision'], f.packet.original_issue_revision)
        self.assertEqual(admission['work_version'], fresh['context']['work_version'])
        for role in ('candidate', 'code'):
            worker = next(w for w in records if w['purpose'] == role)
            self.assertEqual(worker['context']['selected_admission'], admission)
            self.assertEqual(worker['context']['work_version'], admission['work_version'])
            self.assertEqual(json.loads(worker['request']['prompt'].split('\n', 1)[1])['selected_admission'], admission)
        # Fixed upstream Product/CI facts isolate the real Product builder;
        # no synthetic Product PASS or publication is claimed by this test.
        from adp.personal_product import PersonalProduct
        from adp.personal_workers import model_context
        product = PersonalProduct.__new__(PersonalProduct)
        product.c, product.personal = f.c, f.personal
        product.record = lambda: {'review': None, 'pull': {'number': 10, 'node_id': 'PR_fixture'}, 'gates': []}
        product.validation_binding = lambda **kwargs: 'a' * 64
        product_context = product.review_context(_latest={'status': 'NOT_REQUIRED'},
            _facts={'policy': {'fixture': 'fixed upstream policy'}, 'base_ref': 'refs/heads/trunk', 'base_sha': f.personal.plan['checkout']['head']})
        self.assertEqual(product_context['prompt_version'], 11)
        self.assertEqual(model_context('product', product_context)['selected_admission'], admission)
        self.assertEqual(product_context['work_version'], admission['work_version'])
        self.assertEqual(f.c.workers.role_usage(), {'scope_reviewers': 1, 'developers': 2, 'candidate_reviewers': 1, 'code_reviewers': 1})
        self.assertEqual([json.loads(r.prompt.split('\n', 1)[1])['purpose'] for r in f.requests],
            ['original', 'develop', 'develop', 'candidate', 'code'])
        self.assertEqual(sorted(a['operation'] for a in f.c.record()['actions'].values()), ['BRANCH', 'COMMIT', 'STAGE'])
        for identifier, action in oldactions.items(): self.assertEqual(f.c.record()['actions'][identifier], action)
        task = f.c.memory.inspect()['tasks'][key(f.c.task_id)]
        self.assertEqual(len(task['assignments']), 5)
        self.assertTrue(all(a['status'] == 'accepted' for a in task['assignments'].values()))
        self.assertIsNone(task['execution_clock']['open'])
        original_clock = before['tasks'][key(f.c.task_id)]['execution_clock']
        self.assertEqual(task['execution_clock']['allowance_ms'], original_clock['allowance_ms'])
        self.assertGreaterEqual(task['execution_clock']['charged_ms'], original_clock['charged_ms'])
        # Existing independently proved progress may clear M2 episode counters.
        # The original counters/charges must remain exact canonical history.
        current = f.c.memory.inspect()
        f.c.memory._write_git('merge-base', '--is-ancestor', before['checkpoint'], current['checkpoint'])
        retained_state, retained_tasks = f.c.memory._read_ref(before['checkpoint'])
        self.assertEqual(retained_state['progress_guard'], before['state']['progress_guard'])
        old_assignments = before['tasks'][key(f.c.task_id)]['assignments']
        self.assertEqual(retained_tasks[key(f.c.task_id)]['assignments'], old_assignments)
        for identifier, assignment in old_assignments.items(): self.assertEqual(task['assignments'][identifier], assignment)
        current_guard = f.c.memory.inspect()['state']['progress_guard']
        for requirement, item in before['state']['progress_guard']['requirements'].items():
            if 'resources' in item:
                roots = item['resources']['roots']
                self.assertEqual(current_guard['requirements'][requirement]['resources']['roots'][:len(roots)], roots)
        with self.assertRaises(ADPError): f.c.development_resolution(old['request']['id'])

    def test_missing_changed_admission_or_unresolved_original_stop_refuses(self):
        for fault in ('missing', 'changed', 'stop', 'source', 'contract'):
            with self.subTest(fault=fault):
                f, old = self.retained()
                if fault == 'missing': (f.personal.state / 'prepared-track.json').unlink()
                elif fault == 'changed':
                    path = f.personal.state / 'prepared-track.json'
                    row = json.loads(path.read_bytes()); row['worker'] = 'f' * 64
                    path.write_text(json.dumps(row))
                elif fault == 'stop':
                    (f.runtime.directory / (old['request']['id'] + '.stop.json')).unlink()
                elif fault == 'source': (f.personal.feature / 'product').write_text('Unadmitted source\n')
                else: f.transport.api.responses[f.prefix + '/issues/2'].body['body'] += ' New acceptance.'
                count, state = len(f.requests), f.c.memory.inspect()
                choices = AdvanceSelection(('RUN',), 'RUN', resolve_development=old['request']['id'])
                with self.assertRaises(ADPError): f.c.advance_preview(choices, transport=f.http)
                self.assertEqual(len(f.requests), count)
                self.assertEqual(f.c.memory.inspect(), state)

    def test_second_unknown_is_not_automatically_retried_or_reclassified(self):
        f, old = self.retained()
        selected = old['request']['id']
        # Replace only the controlled result producer, keeping real preparation,
        # prospective capture parsing, native facts and M1/M2 accounting.
        def stopped_unknown(request):
            f.requests.append(request)
            observed = RuntimeObservation(request.id, f.runtime.host, RuntimeStatus.COMPLETED,
                'synthetic-context:' + request.id, WorkerResult(Outcome.UNKNOWN, False, (), 'Another required reference remains unknown.'),
                'runtime:synthetic:' + request.id, 1, digest(request), 1, 100, True)
            f.observed[request.id] = observed
            return observed
        f.dispatch = stopped_unknown
        prospective_results(f)
        _, token = f.c.invocation(resolve_development=selected)
        result = f.c.run(reviewed=token, authorized=True, resolve_development=selected)
        self.assertEqual(result['status'], 'DEVELOPMENT_EVIDENCE_REQUIRED')
        self.assertEqual(len(f.requests), 3)
        self.assertEqual(f.c.workers.role_usage()['developers'], 2)
        fresh = f.c.worker(f.c.record()['developer'])
        self.assertEqual(fresh['observation']['result']['outcome'], 'UNKNOWN')
        with self.assertRaises(ADPError): f.c.invocation(resolve_development=fresh['request']['id'])
        with self.assertRaises(ADPError): f.c.invocation(resolve_development=selected)
        self.assertEqual(f.c.worker(selected), old)

    def test_late_admission_change_refuses_before_new_context_dispatch(self):
        f, old = self.retained(durable=True)
        packet = (f.personal.state / 'prepared-track.json').read_bytes()
        selected = old['request']['id']
        choices = AdvanceSelection(('RUN',), 'RUN', resolve_development=selected)
        self.assertTrue(f.c._durable_advance(choices))
        proposal = f.c.advance_preview(choices, transport=f.http)
        self.assertIn('current_consent', proposal['result'])
        authorize = f.c.authorize_worker
        def late(worker):
            if 'evidence_resolution' in worker['context']:
                (f.personal.state / 'prepared-track.json').unlink()
            return authorize(worker)
        with patch.object(f.c, 'authorize_worker', side_effect=late), self.assertRaises(ADPError):
            f.c.advance(choices, reviewed=proposal['approval'], authorized=True, transport=f.http)
        self.assertEqual(len(f.requests), 2)
        self.assertEqual(f.c.worker(selected), old)
        child = next(w for w in f.c.workers.records() if 'evidence_resolution' in w['context'])
        self.assertEqual(child['phase'], 'SETTLED')
        self.assertEqual(child['attempt']['facts']['dispatch'], 'NOT_DISPATCHED')
        self.assertEqual(f.c.workers.role_usage()['developers'], 1)  # Existing v3 nonlaunch semantics, no Worker dispatched.
        item = f.c.guard._snapshot(f.c.task_id, old['requirement'])[2]
        self.assertIn(child['attempt']['logical_step'], item['resources']['roots'])  # Physical admission remains charged.
        atomic(f.personal.state / 'prepared-track.json', packet)
        proposal = f.c.advance_preview(choices, transport=f.http)
        clock = f.c.memory.observation()['tasks'][key(f.c.task_id)]['execution_clock']
        self.assertEqual(clock['waiting']['decision'], proposal['approval'].removeprefix('personal-advance:'))
        import adp.personal_continuation as continuation
        with patch.object(continuation, 'machine_admission', wraps=continuation.machine_admission) as machine, \
                patch.object(f.c, '_run', wraps=f.c._run) as runner:
            result = f.c.advance(choices, reviewed=proposal['approval'], authorized=True, transport=f.http)
        self.assertEqual(machine.call_count, 1)
        self.assertEqual(runner.call_count, 1)
        self.assertEqual(result['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        successor = f.c.worker(f.c.record()['developer'])
        self.assertEqual(successor['attempt']['predecessor'], child['request']['id'])
        self.assertEqual(successor['attempt']['logical_step'], child['attempt']['logical_step'])
        self.assertEqual(f.c.worker(child['request']['id']), child)
        self.assertEqual(f.c.worker(selected), old)
        self.assertFalse(f.c.guard.retryable(old['attempt']['facts']))
        self.assertEqual(f.c.workers.role_usage()['developers'], 2)
        self.assertEqual(len(f.requests), 5)
        clock_after = f.c.memory.observation()['tasks'][key(f.c.task_id)]['execution_clock']
        self.assertIsNone(clock_after['open'])
        self.assertEqual(clock_after['allowance_ms'], clock['allowance_ms'])
        self.assertGreaterEqual(clock_after['charged_ms'], clock['charged_ms'])

    def test_prepared_resolution_recovers_same_request_and_permit(self):
        f, old = self.retained()
        selected = old['request']['id']
        _, token = f.c.invocation(resolve_development=selected)
        save, captured = f.c.workers.save, {}
        def interrupted(worker):
            if 'evidence_resolution' in worker['context'] and worker['phase'] == 'PREPARED' and not captured:
                captured.update(request=worker['request']['id'], permit=deepcopy(worker['permit']))
                raise OSError('Controlled loss after canonical permit, before private PREPARED save')
            return save(worker)
        with patch.object(f.c.workers, 'save', side_effect=interrupted), self.assertRaises(OSError):
            f.c.run(reviewed=token, authorized=True, resolve_development=selected)
        child = f.c.worker(captured['request'])
        self.assertEqual(child['phase'], 'SEED')
        self.assertEqual(len(f.requests), 2)
        _, token = f.c.invocation(resolve_development=selected)
        with patch.object(f.c.guard, 'retryable', side_effect=AssertionError('Delivered UNKNOWN is never physically retryable')):
            result = f.c.run(reviewed=token, authorized=True, resolve_development=selected)
        self.assertEqual(result['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        child = f.c.worker(captured['request'])
        self.assertEqual(child['phase'], 'ACCOUNTED')
        self.assertEqual(child['permit']['token'], captured['permit']['token'])
        self.assertEqual(f.c.worker(selected), old)
        self.assertEqual(f.c.workers.role_usage()['developers'], 2)

    def test_resolution_physical_chain_and_exhaustion_keep_one_logical_root(self):
        for failures in (2, 3):
            with self.subTest(nonlaunches=failures):
                f, old = self.retained()
                selected = old['request']['id']
                original = deepcopy(f.c.memory.inspect())
                roots = deepcopy(f.c.guard._snapshot(f.c.task_id, old['requirement'])[2]['resources']['roots'])
                history = []
                authorize = f.c.authorize_worker
                def refused(worker):
                    if 'evidence_resolution' in worker['context']:
                        raise ADPError('Controlled final admission nonlaunch')
                    return authorize(worker)
                for ordinal in range(1, failures + 1):
                    _, token = f.c.invocation(resolve_development=selected)
                    with patch.object(f.c, 'authorize_worker', side_effect=refused), self.assertRaises(ADPError):
                        f.c.run(reviewed=token, authorized=True, resolve_development=selected)
                    children = [w for w in f.c.workers.records() if 'evidence_resolution' in w['context']]
                    child = f.c.workers.physical_tail(children)
                    self.assertEqual(child['phase'], 'SETTLED')
                    self.assertEqual(child['attempt']['facts']['dispatch'], 'NOT_DISPATCHED')
                    self.assertEqual(child['attempt']['predecessor'], history[-1]['request']['id'] if history else None)
                    if history:self.assertEqual(child['attempt']['logical_step'], history[0]['attempt']['logical_step'])
                    for prior in history:self.assertEqual(f.c.worker(prior['request']['id']), prior)
                    history.append(child)
                    item = f.c.guard._snapshot(f.c.task_id, old['requirement'])[2]
                    self.assertEqual(item['last']['settlement']['lineage']['ordinal'], ordinal)
                    self.assertEqual(item['resources']['roots'], roots + [child['attempt']['logical_step']])
                    self.assertEqual(f.c.workers.role_usage()['developers'], 1)
                    self.assertEqual(len(f.requests), 2)
                if failures == 3:
                    state = f.c.memory.inspect()
                    with self.assertRaises(ADPError) as exhausted:
                        f.c.invocation(resolve_development=selected)
                    self.assertEqual(exhausted.exception.reason, 'PROGRESS_GUARD_STOPPED')
                    self.assertEqual(exhausted.exception.subreason, 'OPERATOR_DECISION_REQUIRED')
                    self.assertEqual(f.c.guard.remaining(state['state'], state['tasks'][key(f.c.task_id)])['requirements'][old['requirement']]['physical_attempts_remaining'], 0)
                    self.assertEqual(f.c.memory.inspect(), state)
                    self.assertEqual(len(f.c.workers.records()), 5)
                else:
                    _, token = f.c.invocation(resolve_development=selected)
                    accounted, ordinals = f.c.worker_accounted, []
                    def completed(worker):
                        if worker['purpose'] == 'develop' and 'evidence_resolution' in worker['context']:
                            ordinals.append(f.c.guard._snapshot(f.c.task_id, worker['requirement'])[2]['last']['settlement']['lineage']['ordinal'])
                        return accounted(worker)
                    with patch.object(f.c, 'worker_accounted', side_effect=completed):
                        result = f.c.run(reviewed=token, authorized=True, resolve_development=selected)
                    self.assertEqual(result['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
                    developer = f.c.worker(f.c.record()['developer'])
                    self.assertEqual(developer['attempt']['predecessor'], history[-1]['request']['id'])
                    self.assertEqual(developer['attempt']['logical_step'], history[0]['attempt']['logical_step'])
                    self.assertEqual(ordinals[0], 3)
                    self.assertEqual(f.c.workers.role_usage()['developers'], 2)
                    self.assertEqual(len(f.requests), 5)
                self.assertEqual(f.c.worker(selected), old)
                self.assertFalse(f.c.guard.retryable(old['attempt']['facts']))
                current = f.c.memory.inspect()['tasks'][key(f.c.task_id)]
                before = original['tasks'][key(f.c.task_id)]
                self.assertEqual(current['execution_clock']['allowance_ms'], before['execution_clock']['allowance_ms'])
                for identifier, assignment in before['assignments'].items():self.assertEqual(current['assignments'][identifier], assignment)
                for prior in history:
                    self.assertEqual(f.c.worker(prior['request']['id']), prior)
                    self.assertEqual(current['assignments'][prior['assignment']['assignment_id']]['status'], 'incomplete')

    def test_settled_resolution_refuses_changed_context_source_stop_and_conflict(self):
        f, old = self.retained()
        selected = old['request']['id']
        _, token = f.c.invocation(resolve_development=selected)
        authorize = f.c.authorize_worker
        def refused(worker):
            if 'evidence_resolution' in worker['context']: raise ADPError('Controlled admission nonlaunch')
            return authorize(worker)
        with patch.object(f.c, 'authorize_worker', side_effect=refused), self.assertRaises(ADPError):
            f.c.run(reviewed=token, authorized=True, resolve_development=selected)
        child = next(w for w in f.c.workers.records() if 'evidence_resolution' in w['context'])
        path = f.c.workers.directory / (child['request']['id'] + '.json')
        saved = path.read_bytes()
        state = f.c.memory.inspect()
        context = f.c.context
        def changed(purpose, **kwargs):
            value = context(purpose, **kwargs)
            if purpose == 'develop' and kwargs.get('_worker') is None: value['local_validation'] += ' Changed instruction.'
            return value
        with patch.object(f.c, 'context', side_effect=changed), self.assertRaisesRegex(ADPError, 'context changed'):
            f.c.invocation(resolve_development=selected)
        from adp.personal_workers import prompt
        stale = deepcopy(child)
        stale['context']['evidence_resolution']['admission'] = 'f' * 64
        stale['request']['prompt'] = prompt('develop', stale['context'])
        atomic(path, encode(stale))
        with self.assertRaisesRegex(ADPError, 'context changed'): f.c.invocation(resolve_development=selected)
        atomic(path, saved)
        unsafe = deepcopy(child); unsafe['attempt']['facts']['stop'] = 'UNKNOWN'
        atomic(path, encode(unsafe))
        with self.assertRaises(ADPError): f.c.invocation(resolve_development=selected)
        atomic(path, saved)
        product = f.personal.feature / 'product'; source = product.read_bytes()
        product.write_text('Unowned later edit\n')
        with self.assertRaisesRegex(ADPError, 'Retained partial output changed'):
            f.c.invocation(resolve_development=selected)
        product.write_bytes(source)
        foreign = deepcopy(child); foreign['request']['id'] = 'f' * 64
        conflict = path.with_name('f' * 64 + '.json'); atomic(conflict, encode(foreign))
        with self.assertRaisesRegex(ADPError, 'Ambiguous personal request'):
            f.c.invocation(resolve_development=selected)
        conflict.unlink()
        # A nonempty cycle cannot masquerade as absent history/new root.
        a = deepcopy(child); b = deepcopy(foreign)
        a['attempt']['predecessor'] = b['request']['id']; b['attempt']['predecessor'] = a['request']['id']
        with self.assertRaisesRegex(ADPError, 'Ambiguous personal request'): f.c.workers.physical_tail([a, b])
        isolated = deepcopy(child); isolated['request']['id'] = 'e' * 64
        with self.assertRaisesRegex(ADPError, 'Conflicting physical Worker chain'):
            f.c.workers.physical_tail([a, b, isolated])
        orphan = deepcopy(child); orphan['attempt']['predecessor'] = 'e' * 64
        with self.assertRaisesRegex(ADPError, 'Missing physical Worker predecessor'): f.c.workers.physical_tail([orphan])
        self.assertEqual(f.c.memory.inspect(), state)
        self.assertEqual(f.c.worker(selected), old)
        self.assertEqual(f.c.worker(child['request']['id']), child)
        self.assertEqual(len(f.requests), 2)

    def test_infrastructure_tail_keeps_owned_output_and_actual_role_exhaustion(self):
        f, old = self.retained()
        def infrastructure(request):
            f.requests.append(request)
            (Path(request.workspace) / 'product').write_text('Retained owned partial implementation\n')
            return RuntimeObservation(request.id, f.runtime.host, RuntimeStatus.UNKNOWN, 'synthetic-context:' + request.id,
                None, 'fixture:stopped-infrastructure', 1, digest(request), 1, 100, True)
        f.dispatch = infrastructure
        prospective_results(f)
        _, token = f.c.invocation(resolve_development=old['request']['id'])
        with self.assertRaises(ADPError): f.c.run(reviewed=token, authorized=True, resolve_development=old['request']['id'])
        child = next(w for w in f.c.workers.records() if 'evidence_resolution' in w['context'])
        self.assertEqual(child['phase'], 'SETTLED')
        self.assertEqual(child['attempt']['facts']['dispatch'], 'DISPATCHED')
        self.assertTrue(f.c.guard.retryable(child['attempt']['facts']))
        self.assertFalse(f.c.guard.retryable(old['attempt']['facts']))
        self.assertNotEqual(child['source'], child['result_source'])
        self.assertEqual(source_seal(f.personal.feature), child['result_source'])
        with self.assertRaises(ADPError) as exhausted: f.c.invocation(resolve_development=old['request']['id'])
        self.assertEqual(exhausted.exception.reason, 'PERSONAL_ROLE_BUDGET_EXHAUSTED')
        self.assertEqual(f.c.workers.role_usage()['developers'], 2)
        self.assertEqual(len(f.requests), 3)
        self.assertEqual(f.c.worker(old['request']['id']), old)
        self.assertEqual(f.c.worker(child['request']['id']), child)
        self.assertEqual(source_seal(f.personal.feature), child['result_source'])

    def test_explicit_operand_is_available_on_both_existing_advance_cli_routes(self):
        self.assertNotIn('resolve_development', AdvanceSelection(('RUN',), 'RUN').values())
        for family in ('personal', 'codex'):
            args = parser().parse_args([family, 'advance-preview', '--repo', '/tmp/source', '--remote', 'origin',
                '--directory', '/tmp/private', *(['--personal'] if family == 'codex' else []),
                '--allow-operation', 'RUN', '--stop-after', 'RUN', '--resolve-development-evidence', 'a' * 64])
            self.assertEqual(args.resolve_development_evidence, 'a' * 64)
        for value in ('', 'a', True):
            with self.assertRaises(ADPError): AdvanceSelection(('RUN',), 'RUN', resolve_development=value).values()
