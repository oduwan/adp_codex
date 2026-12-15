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
    def stopped(request, *, dispatch_clock, prepared, owned_paths):
        observed = dispatch(request)
        record = f.runtime._read(request.id)
        assert record['status'] == 'PREPARED' and record['dispatch_clock'] == dispatch_clock and prepared is not None
        record.update(status='RUNNING', pid=987654321, start_time=None)
        f.runtime._save(request.id, record)
        events = [{'type': 'thread.started', 'thread_id': observed.context_id},
            {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': json.dumps(data(observed.result))}},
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
            'pid': 987654321, 'status': 'EXITED', 'stopped': True, 'cli_exit': 0, 'capture': capture}))
        return f.runtime.observe(request.id)
    f.runtime.dispatch.side_effect = stopped


class DevelopmentEvidenceTests(unittest.TestCase):
    def retained(self):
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
        for role in ('candidate', 'code'):
            worker = next(w for w in records if w['purpose'] == role)
            self.assertEqual(worker['context']['selected_admission'], admission)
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
        f, old = self.retained()
        selected = old['request']['id']
        _, token = f.c.invocation(resolve_development=selected)
        authorize = f.c.authorize_worker
        def late(worker):
            if 'evidence_resolution' in worker['context']:
                (f.personal.state / 'prepared-track.json').unlink()
            return authorize(worker)
        with patch.object(f.c, 'authorize_worker', side_effect=late), self.assertRaises(ADPError):
            f.c.run(reviewed=token, authorized=True, resolve_development=selected)
        self.assertEqual(len(f.requests), 2)
        self.assertEqual(f.c.worker(selected), old)
        child = next(w for w in f.c.workers.records() if 'evidence_resolution' in w['context'])
        self.assertEqual(child['phase'], 'SETTLED')
        self.assertEqual(child['attempt']['facts']['dispatch'], 'NOT_DISPATCHED')
        self.assertEqual(f.c.workers.role_usage()['developers'], 1)  # Existing v3 nonlaunch semantics, no Worker dispatched.
        item = f.c.guard._snapshot(f.c.task_id, old['requirement'])[2]
        self.assertIn(child['attempt']['logical_step'], item['resources']['roots'])  # Physical admission remains charged.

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

    def test_explicit_operand_is_available_on_both_existing_advance_cli_routes(self):
        self.assertNotIn('resolve_development', AdvanceSelection(('RUN',), 'RUN').values())
        for family in ('personal', 'codex'):
            args = parser().parse_args([family, 'advance-preview', '--repo', '/tmp/source', '--remote', 'origin',
                '--directory', '/tmp/private', *(['--personal'] if family == 'codex' else []),
                '--allow-operation', 'RUN', '--stop-after', 'RUN', '--resolve-development-evidence', 'a' * 64])
            self.assertEqual(args.resolve_development_evidence, 'a' * 64)
        for value in ('', 'a', True):
            with self.assertRaises(ADPError): AdvanceSelection(('RUN',), 'RUN', resolve_development=value).values()
