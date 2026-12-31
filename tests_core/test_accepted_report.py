"""REPORT publishes terminal COMPLETE through the actual CLI and effect owners."""
from contextlib import ExitStack, contextmanager
from copy import deepcopy
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.extend((str(Path(__file__).resolve().parents[1] / 'tests'),
                 str(Path(__file__).resolve().parents[1] / 'tests_m7')))

from adp.codex_runtime import CodexExecRuntime
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.guard_types import data
from adp.network_http import NetworkTransportError, native_request_facts
from adp.personal_product import PersonalProduct
from adp.personal_report import PersonalReport, PersonalReportTransport
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import LIMIT, PersonalBlocked, load_state
from adp.personal_track import PersonalTrack
from adp.personal_workers import PersonalWorkers
from adp.runtime_limits import current_budget, current_request
from adp.schema import encode, key
from adp.storage import atomic
from network_fixtures import gv
from test_general_effect_corrections import nonlaunch
from test_personal_hotfix_diagnostics import controlled_request_deadline
from test_personal_hotfix_lifecycle import LifecycleCLI


@contextmanager
def withheld(path):
    held = path.with_suffix('.f4-held')
    original = path.read_bytes()
    path.rename(held)
    try:
        yield
        if path.exists() or held.read_bytes() != original:
            raise AssertionError(f'Withheld evidence changed: {path.name}')
    finally:
        held.rename(path)


class AcceptedReportTests(LifecycleCLI, unittest.TestCase):
    def assert_terminal_refusal_without_work(self, command, *requests):
        f = self.f
        before = f.c.memory.observation()
        effects, workers = deepcopy(f.http.effects), len(f.requests)
        with (self.forbid_requalification(),
              patch.object(PersonalProduct, 'resume_reviewed') as product,
              patch.object(PersonalCoordinator, '_run') as engineering,
              patch.object(f.runtime, 'dispatch') as dispatch,
              patch.object(f.http, 'request', wraps=f.http.request) as native,
              patch.object(f.transport, 'get', wraps=f.transport.get) as discovery):
            for verb, operands in requests:
                result, code = command(verb, *operands)
                self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                self.assertEqual(result['blockers'][0]['code'], 'ACCEPTED_COMPLETION_UNVERIFIED', result)
                self.assertIsNone(result.get('approval'))
                self.assertEqual(f.c.memory.observation(), before)
            for port in (product, engineering, dispatch, native, discovery):
                port.assert_not_called()
        self.assertEqual((f.http.effects, len(f.requests)), (effects, workers))

    def test_bound_terminal_resume_keeps_its_decision_when_track_link_is_missing(self):
        from adp.cli import parser
        from adp.personal_cli import run

        self.accepted()
        f = self.f
        receipt = self.receipt()
        original = receipt.read_bytes()
        accepted = json.loads(original)
        completion = digest(accepted)
        link = f.personal.state / 'track-link.json'
        link_bytes = link.read_bytes()
        preparation = f.personal.state / 'prepared-track.json'
        preparation_bytes = preparation.read_bytes()
        self.assertEqual(json.loads(preparation_bytes)['packet'], accepted['packet'])
        execution = f.c.memory.observation()['state']['execution']
        self.assertNotIn('completion', execution['personal_grant']['subject'])
        self.assertFalse(any(action['task_key'] == key(f.c.task_id) and action['operation'] == 'REPORT'
            for action in execution['actions'].values()))
        self.assertFalse((f.personal.state / 'report.json').exists())
        effect_history, workers = deepcopy(f.http.effects), deepcopy(f.c.workers.records())
        other_task = 'personal:' + digest({'other': f.c.task_id})
        resume = ('--for-operation', 'resume')
        duration = (*resume, '--seconds', '3600')
        composed = ('--allow-operation', 'REPORT', '--stop-after', 'REPORT', *self.effect)

        def personal(verb, *operands):
            args = parser().parse_args(['personal', verb, '--repo', str(f.a), '--remote', 'forge',
                '--directory', str(f.personal.directory), *operands])
            return run(args, transport=f.transport, runtime=f.runtime, clock=lambda: f.now, publication_transport=f.http)

        def answer(approval):
            return ('--reviewed', approval, '--authorize-execution')

        f.now = f.personal.plan['window']['expires_at'] + 1
        with withheld(link):
            self.assertFalse(PersonalReport.has_terminal_evidence(f.personal, task_id=other_task))
            for command in (self.command, personal):
                self.assert_terminal_refusal_without_work(command, ('status', resume), ('status', duration),
                    ('report-status', ()), ('advance-preview', composed))
        self.reopen()
        consent = self.ok('status', *duration, status='CONTINUATION_PROPOSED')
        with withheld(link):
            for command in (self.command, personal):
                self.assert_terminal_refusal_without_work(command, ('resume', answer(consent['approval'])))
        self.reopen()
        authorized = self.ok('resume', *answer(consent['approval']), status='CONTINUATION_AUTHORIZED')
        first_report = self.ok('resume', *answer(authorized['result']['execution_preview']['approval']), status='REPORT_PROPOSED')
        self.assertEqual(first_report['result']['completion'], completion)
        self.reopen()
        self.assertEqual(f.personal.grant['subject']['completion'], completion)
        original_report = self.ok('report-preview', status='REPORT_PROPOSED')
        self.assertEqual(first_report['approval'], original_report['approval'])
        advance = self.ok('advance-preview', *composed, status='ADVANCE_PROPOSED')
        ordinary = self.ok('status', *resume, status='PREVIEW')
        self.assertFalse((f.personal.state / 'report.json').exists())

        # Isolate the bound grant from the preparation evidence.
        with withheld(preparation), withheld(link):
            self.assertFalse(PersonalReport.has_terminal_evidence(f.personal, task_id=other_task))
            for command in (self.command, personal):
                self.assert_terminal_refusal_without_work(command, ('status', resume), ('status', duration),
                    ('resume', answer(ordinary['approval'])), ('report-status', ()), ('report-preview', ()),
                    ('report', ('--reviewed', original_report['approval'], '--authorize-report', *self.effect)),
                    ('advance-preview', composed), ('advance', (*composed, *answer(advance['approval']))))
        self.reopen()
        restored = self.ok('resume', *answer(ordinary['approval']), status='REPORT_PROPOSED')
        self.assertEqual(restored['approval'], original_report['approval'])
        self.assertEqual(restored['result']['completion'], completion)
        self.assertIn(accepted['pull']['url'], restored['result']['body'])

        f.now = f.personal.plan['window']['expires_at'] + 1
        renewal = self.ok('status', *duration, status='CONTINUATION_PROPOSED')
        for path in (receipt, link):
            with self.subTest(withheld=path.name), withheld(path):
                for command in (self.command, personal):
                    # The intact Track link locates a separately missing receipt.
                    self.assert_terminal_refusal_without_work(command, ('status', resume), ('status', duration),
                        ('resume', answer(renewal['approval'])))
        self.reopen()
        renewed = self.ok('resume', *answer(renewal['approval']), status='CONTINUATION_AUTHORIZED')
        recovered = self.ok('resume', *answer(renewed['result']['execution_preview']['approval']), status='REPORT_PROPOSED')
        self.assertEqual(recovered['approval'], original_report['approval'])
        self.assertEqual(recovered['result']['completion'], completion)
        self.assertEqual(recovered['result']['body'], original_report['result']['body'])
        self.reopen()
        self.assertEqual(f.personal.grant['subject']['completion'], completion)
        self.assertEqual((receipt.read_bytes(), link.read_bytes(), preparation.read_bytes()),
                         (original, link_bytes, preparation_bytes))
        self.assertEqual((f.http.effects, f.c.workers.records()), (effect_history, workers))
        self.assertFalse(f.all_comments)
        self.assertFalse((f.personal.state / 'report.json').exists())

    def test_delayed_report_answer_checks_exact_expiry_at_transport_write(self):
        """A delayed durable answer can authorize REPORT and an expired admitted permit cannot send it."""
        from adp.network_http import RequestNotLaunched
        from adp.runtime_limits import AuthorizationPredicate
        self.accepted()
        f = self.f
        accepted = self.receipt().read_bytes()
        workers = deepcopy(f.c.workers.records())
        proposal = self.ok('report-preview', status='REPORT_PROPOSED')
        f.now += 8 * 86400
        self.reopen()
        grant = deepcopy(f.personal.grant)
        self.assertGreater(f.now, grant['expires_at'])
        native_request = f.http.request
        calls = []

        def request(method, path, body, **kwargs):
            calls.append(method)
            if method == 'POST':
                report = next(o for o in reversed(self.owners) if isinstance(o, PersonalReport) and o._writing)
                self.assertEqual(report.window()['expires_at'] - f.now, 300)
                f.now = report.window()['expires_at']
            try:
                return native_request(method, path, body, **kwargs)
            except AuthorizationPredicate as predicate:
                raise RequestNotLaunched(predicate) from None

        operands = ('--reviewed', proposal['approval'], '--authorize-report', *self.effect)
        with patch.object(f.http, 'request', request):
            blocked, code = self.command('report', *operands)
        self.assertEqual(code, 4)
        self.assertIn('GET', calls)
        self.assertEqual(calls.count('POST'), 1)
        self.assertEqual(f.all_comments, [])
        self.assertEqual(blocked['runtime_diagnostics']['permit_checks']['product_write']['remaining_seconds'], 0)
        self.reopen()
        report = PersonalReport(f.c, transport=f.http)
        row = report.report_record()
        original = report.journal.effect_row(row['action'])
        facts = report.journal.effect_prior(row['action'], report.guard)
        self.assertEqual((facts['dispatch'], facts['stop'], facts['effect']), ('DISPATCHED', 'STOPPED', 'ABSENT'))
        self.assertEqual(report.service._effect_record(row['action'])['final_request']['status'], 'NOT_LAUNCHED')
        self.assertIsNone(self.clock()['open'])

        self.ok('report', *operands, status='REPORTED')
        self.reopen()
        report = PersonalReport(f.c, transport=f.http)
        successor = report.journal.effect_row(report.report_record()['action'])
        self.assertEqual(successor['effect']['predecessor'], original['effect']['permit']['token'])
        self.assertEqual(report.journal.effect_row(row['action']), original)
        self.assertEqual(len(f.all_comments), 1)
        self.assertEqual(self.receipt().read_bytes(), accepted)
        self.assertEqual(f.c.workers.records(), workers)
        self.assertEqual(f.personal.grant, grant)

    def delayed_next_child(self, *, delay=8 * 86400):
        self.accepted()
        f = self.f
        report = self.ok('report-preview', status='REPORT_PROPOSED')
        self.ok('report', '--reviewed', report['approval'], '--authorize-report', *self.effect, status='REPORTED')
        self.reopen()
        f.synchronize(f.all_pulls[0]['merge_commit_sha'])
        options = ('--next-issue', '2', '--path', 'product', '--feature-branch', 'work/issue-2', '--no-github-ci',
            '--seconds', '3600')
        setup = self.ok('next-preview', *options, status='NEXT_PROPOSED')
        f.now += delay
        self.reopen()
        parent_launches = len(f.requests)
        next_result = self.ok('next', *options, '--reviewed', setup['approval'], '--setup-approved', setup['setup_approval'],
            '--authorize-memory-write', status='NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
        directory = Path(next_result['result']['directory'])
        child = load_state(directory)
        self.assertEqual(child.admission_plan, setup['result']['plan'])
        self.assertEqual(child.plan['window']['expires_at'] - f.now, 3600 - delay)
        self.assertFalse(child.memory().observation()['tasks'])
        self.assertEqual(len(f.requests), parent_launches)

        script = f.command.read_text()
        self.assertEqual(script.count('original ticket implemented'), 1)
        f.command.write_text(script.replace('original ticket implemented', 'controlled Issue 2 change').replace(
            "purpose=context['purpose']", "purpose=context['purpose'];assert context['original']['number']==2"))
        f.personal = child
        f.runtime = CodexExecRuntime(child.state / 'runtime', executable=str(f.command))
        return setup, directory

    def child_owner(self, directory):
        f = self.f
        f.personal = load_state(directory)
        return PersonalCoordinator(f.personal, f.transport, None, runtime=f.runtime, clock=lambda: f.now)

    def test_next_setup_and_first_run_survive_independent_delays(self):
        """The cold child refuses changed terms and source before executing the exact first RUN."""
        parent, runtime = self.f.personal, self.f.runtime
        setup, directory = self.delayed_next_child()
        f = self.f
        child = f.personal
        terms = ('--seconds', '3600', '--no-github-ci')
        proposal = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
        self.assertEqual(self.ok('preview', '--for-operation', 'run', *terms, status='PREVIEW')['approval'],
            proposal['approval'])
        self.assertFalse(child.memory().observation()['tasks'])
        self.assertIsNone(load_state(directory).grant)
        f.now += 86400
        f.personal = load_state(directory)
        f.runtime = CodexExecRuntime(child.state / 'runtime', executable=str(f.command))
        command = ('--reviewed', proposal['approval'], '--authorize-execution')
        for override in (('--seconds', '60'), ('--github-ci',)):
            with self.subTest(override=override), patch.object(f.runtime, 'dispatch', wraps=f.runtime.dispatch) as launches:
                for verb, options in (('preview', ('--for-operation', 'run')), ('run', command)):
                    denied, code = self.command(verb, *options, *override)
                    self.assertEqual((code, denied['blockers'][0]['code']), (4, 'FIRST_RUN_TERMS_CHANGED'), denied)
                launches.assert_not_called()
            self.assertFalse(load_state(directory).memory().observation()['tasks'])
            self.assertIsNone(load_state(directory).grant)
        from adp.discovery_github import Response
        responses = f.transport.api.responses
        current = responses[f.prefix + '/issues/2'].body
        base = responses[f.prefix + '/branches/trunk'].body
        blocker = f.prefix + '/issues/2/dependencies/blocked_by?per_page=100&page=1'
        extras = [*responses[blocker].body, responses[f.prefix + '/issues/3'].body]
        for label, change, reasons, message in (
                ('account', patch.dict(f.transport.account.body, id=92), ('PERSONAL_OWNER_REQUIRED',), None),
                ('permission', patch.dict(responses[f.prefix].body['permissions'], push=False),
                    ('CURRENT_OWNER_OR_ACCESS_CHANGED',), None),
                ('base', patch.dict(base, commit={'sha': '1' * 40}), (), 'native base differs'),
                ('issue', patch.dict(current, body=current['body'] + '\nChanged while waiting'), ('WORK_CONTRACT_CHANGED',), None),
                ('closed', patch.dict(current, state='closed'), ('CURRENT_TASK_CLOSED', 'CURRENT_TASK_REMOVED_FROM_SELECTION'), None),
                ('policy', patch.dict(responses, {f.prefix + '/rules/branches/trunk': Response(200, [{'type': 'deletion'}])}),
                    (), 'Branch requirements changed'),
                ('direct blocker', patch.dict(responses, {blocker: Response(200, extras)}), ('WORK_CONTRACT_CHANGED',), None)):
            with self.subTest(drift=label), change, patch.object(f.runtime, 'dispatch', wraps=f.runtime.dispatch) as launches:
                denied, code = self.command('run', *command)
                self.assertEqual(code, 4, denied)
                if message is None:
                    self.assertIn(denied['blockers'][0]['code'], reasons, denied)
                else:
                    self.assertIn(message, self.rejections[-1][2], denied)
                launches.assert_not_called()
                child_owner = self.child_owner(directory)
                task = child_owner.memory.observation()['tasks'][key(child_owner.task_id)]
                self.assertIsNone(child_owner.personal.grant)
                self.assertIsNone(task['execution_clock']['open'])
                self.assertFalse(task['assignments'])
        self.assertFalse(list(f.runtime.directory.glob('*.stop.json')))
        root = child.feature if child.feature.exists() else Path(child.plan['checkout']['path'])
        product = root / 'product'
        material = product.read_bytes()
        try:
            product.write_bytes(material + b'Changed after first RUN preview\n')
            with patch.object(f.runtime, 'dispatch', wraps=f.runtime.dispatch) as launches:
                denied, code = self.command('run', *command)
            launches.assert_not_called()
            self.assertEqual((code, denied['blockers'][0]['code']), (4, 'PERSONAL_INVOCATION_CHANGED'), denied)
            self.assertIsNone(load_state(directory).grant)
        finally:
            product.write_bytes(material)

        f.personal = load_state(directory)
        with patch.object(f.runtime, 'dispatch', wraps=f.runtime.dispatch) as launches:
            self.ok('run', *command, *terms, status='LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(launches.call_count, 4)
        child = load_state(directory)
        owner = PersonalCoordinator(child, f.transport, None, runtime=f.runtime, clock=lambda: f.now)
        clock = child.memory().observation()['tasks'][key(owner.task_id)]['execution_clock']
        self.assertEqual(clock['allowance_ms'], 3600000)
        self.assertLess(clock['charged_ms'], clock['allowance_ms'])
        self.assertIsNone(clock['open'])
        self.assertIsNone(clock['waiting'])
        self.assertEqual(child.admission_plan, setup['result']['plan'])
        self.assertEqual((child.grant['issued_at'], child.grant['expires_at']), (f.now, f.now + 3600))
        self.assertEqual((child.feature / 'product').read_text(), 'controlled Issue 2 change\n')
        self.assertEqual({w['purpose'] for w in owner.workers.records()}, {'original', 'develop', 'candidate', 'code'})
        self.assertTrue(all(w['phase'] == 'ACCOUNTED' and w['attempt']['facts']['stop'] == 'STOPPED'
            for w in owner.workers.records()))
        self.assertEqual(len(f.all_comments), 1)

        # A fully attached child can have real work and a grant. Reconnect without
        # reapplying the unstarted-child condition or repeating any of that work.
        started = child.memory().inspect()
        calls, effects, requests = len(f.transport.calls), deepcopy(f.http.effects), len(f.requests)
        f.personal, f.runtime = parent, runtime
        self.reopen()
        # A later grant and real work must neither hide a changed admission nor
        # replace the original setup policy when its exact evidence is restored.
        admission = owner.track.admission_path()
        original = admission.read_bytes()
        saved = json.loads(original)
        self.assertTrue(saved['completions'])
        apply = ('--next-issue', '2', '--path', 'product', '--feature-branch', 'work/issue-2',
            *terms, '--reviewed', setup['approval'], '--setup-approved', setup['setup_approval'],
            '--authorize-memory-write')
        # A full archive after RUN must not turn reconnect into another pending freeze.
        from test_ticket_capacity import fill_archive
        fill_archive(f.c.track, 64)
        with patch.object(PersonalTrack, 'current', side_effect=AssertionError('No attached replanning')), \
                patch.object(type(owner.track.archive), 'require_freezable', side_effect=AssertionError('No pending ticket')):
            disputed = encode({**saved, 'completions': []}, LIMIT)
            atomic(admission, disputed)
            denied, code = self.command('next', *apply)
            self.assertEqual((code, denied['status'], admission.read_bytes()), (4, 'BLOCKED', disputed))
            self.assertEqual(child.memory().inspect(), started)
            atomic(admission, original)
            result = self.ok('next', *apply, status='NEXT_ALREADY_ENROLLED')
        self.assertEqual(result['result']['directory'], str(directory))
        self.assertEqual(child.memory().inspect(), started)
        self.assertEqual((len(f.transport.calls), f.http.effects, len(f.requests)), (calls, effects, requests))

    def test_next_first_scope_expiry_before_joint_admission(self):
        """At the joint candidate fence expiry consumes neither M1 assignment nor Guard ordinal."""
        self.first_scope_expiry(admitted=False)

    def test_next_first_scope_expiry_after_joint_admission(self):
        """After commitment expiry retains ordinal 1 and allows just its linked SCOPE successor."""
        self.first_scope_expiry(admitted=True)

    def test_next_scope_nonlaunch_retries_through_shorter_ordinary_authority(self):
        """An explicit continuation duration keeps the existing SCOPE lineage."""
        self.first_scope_expiry(admitted=True, ordinary=True)

    def first_scope_expiry(self, *, admitted, ordinary=False):
        from adp.memory import Memory

        _, directory = self.delayed_next_child()
        f = self.f
        proposed = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
        f.now += 86400
        child = self.child_owner(directory)
        candidate, checkpoint = Memory._candidate, Memory._checkpoint
        committed = []
        assignment_only = []

        def expire(memory, state, tasks):
            if committed or memory.control != child.memory.control or state['assignment_sequence'] != 1:
                return
            task = tasks[key(child.task_id)]
            pending = [a for a in task['assignments'].values() if a['status'] == 'pending']
            if len(pending) != 1 or child.workers.record(pending[0]['worker'].removeprefix('worker:'))['purpose'] != 'original':
                return
            requirements = state['progress_guard']['requirements']
            active = [g['active'] for g in requirements.values() if g['active'] is not None]
            if not active:
                assignment_only.append(True)
                return
            permit, = [a for a in active if a['action']['hypothesis'] == pending[0]['worker']]
            self.assertEqual(permit['lineage']['ordinal'], 1)
            self.assertGreater(task['execution_clock']['open']['limit_ms'], 0)
            f.now = state['execution']['personal_grant']['expires_at']
            committed.append(True)

        def before_commit(memory, base, state, tasks, *args, **kwargs):
            prepared = candidate(memory, base, state, tasks, *args, **kwargs)
            expire(memory, state, tasks)
            return prepared

        def after_commit(memory, base, state, tasks, **kwargs):
            saved = checkpoint(memory, base, state, tasks, **kwargs)
            if saved is not None:
                expire(memory, state, tasks)
            return saved

        fault = patch.object(Memory, '_checkpoint', after_commit) if admitted else patch.object(Memory, '_candidate', before_commit)
        command = ('--reviewed', proposed['approval'], '--authorize-execution')
        with fault, patch.object(f.runtime, 'dispatch', wraps=f.runtime.dispatch) as launches:
            blocked, code = self.command('run', *command)
        self.assertEqual((code, blocked['blockers'][0]['code']), (4, 'CONSENT_EXPIRED'), blocked)
        self.assertEqual(committed, [True])
        self.assertFalse(assignment_only)
        launches.assert_not_called()
        boundary = 'worker_grant_launch' if admitted else 'worker_grant_allocation'
        self.assertEqual(blocked['runtime_diagnostics']['permit_checks'][boundary]['remaining_seconds'], 0)
        child = self.child_owner(directory)
        observed = child.memory.observation()
        task = observed['tasks'][key(child.task_id)]
        self.assertEqual(task['execution_clock']['allowance_ms'], 3600000)
        self.assertIsNone(task['execution_clock']['open'])
        self.assertGreater(task['execution_clock']['charged_ms'], 0)
        self.assertTrue(child.quiescent())
        self.assertEqual(child.workers.role_usage()['scope_reviewers'], 0)
        self.assertEqual(observed['state']['assignment_sequence'], int(admitted))
        self.assertTrue(all(g['active'] is None for g in observed['state']['progress_guard']['requirements'].values()))
        records = child.workers.records()
        if admitted:
            failed, = records
            self.assertEqual(failed['phase'], 'SETTLED')
            _, _, guard = child.guard._snapshot(child.task_id, failed['requirement'])
            self.assertEqual(guard['last']['settlement']['lineage']['ordinal'], 1)
            self.assertEqual(task['assignments'][failed['assignment']['assignment_id']]['status'], 'incomplete')
            self.assertEqual(child.workers.settled_attempt(failed), dict(dispatch='NOT_DISPATCHED',
                stop='NOT_STARTED', effect='NONE', outcome='NOTRUN', verdict=None))
            self.assertIsNone(f.runtime.observe(failed['request']['id']).request_digest)
        else:
            self.assertEqual((task['assignments'], records), ({}, []))
            self.assertFalse(list(f.runtime.directory.glob('*.json')))
            _, _, guard = child.guard._snapshot(child.task_id, child.requirement('original'))
            self.assertIsNone(guard['last'])
            self.assertFalse(guard.get('resources', {}).get('roots', []))

        f.now += 716  # Reobserve the same selected material at a different native UTC sample.
        child = self.child_owner(directory)
        self.assertEqual(self.ok('preview', '--for-operation', 'run', status='PREVIEW')['approval'], proposed['approval'])
        operation = 'run'
        if ordinary:
            terms = ('--seconds', '60', '--no-github-ci')
            continuation = self.ok('status', '--for-operation', 'resume', *terms, status='CONTINUATION_PROPOSED')
            consent = self.ok('resume', '--reviewed', continuation['approval'], *terms, '--authorize-execution',
                status='CONTINUATION_AUTHORIZED')
            self.child_owner(directory)
            operation = 'resume'
            command = ('--reviewed', consent['result']['execution_preview']['approval'], '--authorize-execution', *terms)
        observed_at = []
        scope_context = PersonalCoordinator.scope_context

        def capture_scope(owner):
            observed_at.append(owner.current_observation.snapshot.observed_at)
            return scope_context(owner)

        with patch.object(f.runtime, 'dispatch', wraps=f.runtime.dispatch) as launches, \
                patch.object(PersonalCoordinator, 'scope_context', capture_scope):
            self.ok(operation, *command, status='LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(launches.call_count, 4)
        child = self.child_owner(directory)
        scope, = [w for w in child.workers.records() if w['purpose'] == 'original' and w['phase'] == 'ACCOUNTED']
        self.assertEqual(scope['attempt']['predecessor'], failed['request']['id'] if admitted else None)
        if admitted:
            fresh_observation, = observed_at
            old_observation = failed['context']['track_preparation']['snapshot']['observed_at']
            self.assertGreater(fresh_observation, old_observation)
            self.assertEqual(scope['context'], failed['context'])
        if ordinary:
            self.assertEqual(child.personal.grant['expires_at'] - child.personal.grant['issued_at'], 60)
        _, _, guard = child.guard._snapshot(child.task_id, scope['requirement'])
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'], 2 if admitted else 1)
        self.assertEqual(scope['attempt']['facts']['stop'], 'STOPPED')

    def interrupted_first_scope(self, boundary):
        from adp.memory import Memory

        _, directory = self.delayed_next_child()
        f = self.f
        answer = self.ok('preview', '--for-operation', 'run', status='PREVIEW')['approval']
        f.now += 86400
        child = self.child_owner(directory)
        save, checkpoint, prepare = PersonalWorkers.save, Memory._checkpoint, CodexExecRuntime.prepare_dispatch
        fired = []

        def lose(request):
            fired.append(request)
            raise OSError('Controlled loss after the first SCOPE write')

        private_phase = {'seed': 'SEED', 'submitted': 'SUBMITTED'}.get(boundary)

        def after_private_write(workers, row):
            save(workers, row)
            if (not fired and workers.c.memory.control == child.memory.control
                    and row['purpose'] == 'original' and row['phase'] == private_phase):
                lose(row['request']['id'])

        def after_admission(memory, base, state, tasks, **kwargs):
            saved = checkpoint(memory, base, state, tasks, **kwargs)
            if not fired and saved is not None and memory.control == child.memory.control and state['assignment_sequence'] == 1:
                active = [g['active'] for g in state['progress_guard']['requirements'].values() if g['active']]
                if active:
                    permit, = active
                    lose(permit['action']['hypothesis'].removeprefix('worker:'))
            return saved

        def after_prepare(runtime, request, bound, **kwargs):
            prepared = prepare(runtime, request, bound, **kwargs)
            if not fired and runtime.directory == f.runtime.directory and prepared is not None:
                lose(request.id)
            return prepared

        faults = {'joint': (Memory, '_checkpoint', after_admission),
            'native': (CodexExecRuntime, 'prepare_dispatch', after_prepare)}
        fault = (PersonalWorkers, 'save', after_private_write) if private_phase else faults[boundary]
        with patch.object(*fault), patch.object(f.runtime, 'dispatch', wraps=f.runtime.dispatch) as launches:
            denied, code = self.command('run', '--reviewed', answer, '--authorize-execution')
        self.assertEqual((code, denied['status'], len(fired)), (4, 'BLOCKED', 1), denied)
        launches.assert_not_called()
        f.runtime = CodexExecRuntime(child.personal.state / 'runtime', executable=str(f.command))
        child = self.child_owner(directory)
        worker, = child.workers.records()
        self.assertEqual((worker['request']['id'], worker['purpose']), (fired[0], 'original'))
        self.assertEqual(worker['phase'], {'native': 'PREPARED', 'submitted': 'SUBMITTED'}.get(boundary, 'SEED'))
        capture = {}
        native = f.runtime.observe(fired[0], _capture=capture)
        prepared = boundary in ('native', 'submitted')
        self.assertEqual((str(native.status), native.stopped, native.request_digest),
            ('NOT_STARTED', True, digest(worker['request'])) if prepared else ('NOT_STARTED', None, None))
        observed = child.memory.observation()
        task = observed['tasks'][key(child.task_id)]
        active = observed['state']['progress_guard']['requirements'][worker['requirement']]['active']
        self.assertEqual([a['status'] for a in task['assignments'].values()], [] if boundary == 'seed' else ['pending'])
        self.assertEqual(active['lineage']['ordinal'] if active else None, None if boundary == 'seed' else 1)
        if prepared:
            bound = worker['attempt']['dispatch_clock']
            self.assertIsNotNone(bound)
            self.assertEqual((capture['record']['status'], capture['record']['dispatch_clock'], active['dispatch_clock']),
                ('PREPARED', bound, bound))
            self.assertEqual(worker['permit']['token'], active['id'])
        self.assertEqual(child.workers.role_usage()['scope_reviewers'], 1)
        clock = task['execution_clock']
        self.assertEqual(clock['open']['decision']['decision'], answer.removeprefix('personal-run:'))
        return directory, answer, worker, clock

    def assert_interrupted_scope_settled(self, directory, original, before, *, admitted):
        child = self.child_owner(directory)
        observed = child.memory.observation()
        task = observed['tasks'][key(child.task_id)]
        clock = task['execution_clock']
        self.assertIsNone(clock['open'])
        self.assertEqual((clock['last']['id'], clock['last']['decision']),
            (before['open']['id'], before['open']['decision']))
        self.assertGreater(clock['last']['elapsed_ms'], 0)
        self.assertEqual(clock['charged_ms'], before['charged_ms'] + clock['last']['elapsed_ms'])
        self.assertEqual(clock['allowance_ms'], before['allowance_ms'])
        self.assertEqual(child.workers.role_usage()['scope_reviewers'], 0)
        self.assertEqual(observed['state']['assignment_sequence'], int(admitted))
        _, _, guard = child.guard._snapshot(child.task_id, original['requirement'])
        self.assertIsNone(guard['active'])
        if not admitted:
            self.assertEqual((task['assignments'], child.workers.records(), guard['last']), ({}, [], None))
            return None
        settled, = child.workers.records()
        self.assertEqual(settled['phase'], 'SETTLED')
        self.assertEqual(settled['request'], original['request'])
        if original['assignment'] is not None:
            self.assertEqual((settled['assignment'], settled['permit']), (original['assignment'], original['permit']))
            self.assertEqual(settled['attempt']['dispatch_clock'], original['attempt']['dispatch_clock'])
        self.assertEqual(child.workers.settled_attempt(settled), dict(dispatch='NOT_DISPATCHED',
            stop='NOT_STARTED', effect='NONE', outcome='NOTRUN', verdict=None))
        self.assertEqual(task['assignments'][settled['assignment']['assignment_id']]['status'], 'incomplete')
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'], 1)
        return settled

    def apply_interrupted_scope_answer(self, directory, original, answer, *, admitted, verb='run', terms=()):
        runtime = self.f.runtime
        with patch.object(runtime, 'dispatch', wraps=runtime.dispatch) as launches:
            self.ok(verb, '--reviewed', answer, '--authorize-execution', *terms, status='LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(launches.call_count, 4)
        self.assertNotIn(original['request']['id'], [call.args[0].id for call in launches.call_args_list])
        child = self.child_owner(directory)
        workers = child.workers.records()
        self.assertCountEqual([w['purpose'] for w in workers if w['phase'] == 'ACCOUNTED'],
            ('original', 'develop', 'candidate', 'code'))
        scope, = [w for w in workers if w['purpose'] == 'original' and w['phase'] == 'ACCOUNTED']
        self.assertEqual(scope['attempt']['predecessor'], original['request']['id'] if admitted else None)
        _, _, guard = child.guard._snapshot(child.task_id, scope['requirement'])
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'], 2 if admitted else 1)
        task = child.memory.observation()['tasks'][key(child.task_id)]
        self.assertIsNone(task['execution_clock']['open'])
        self.assertCountEqual([a['status'] for a in task['assignments'].values()],
            ['accepted'] * 4 + ['incomplete'] * int(admitted))
        return child

    def test_next_first_scope_recovers_unallocated_seed_on_preview(self):
        directory, answer, original, before = self.interrupted_first_scope('seed')
        child = self.child_owner(directory)
        canonical = child.memory.observation()
        runtime = self.f.runtime
        with patch.object(runtime, 'dispatch', wraps=runtime.dispatch) as launches:
            for verb, operands in (('preview', ('--for-operation', 'run')),
                    ('run', ('--reviewed', answer, '--authorize-execution'))):
                denied, code = self.command(verb, *operands, '--seconds', '60')
                self.assertEqual((code, denied['blockers'][0]['code']), (4, 'FIRST_RUN_TERMS_CHANGED'), denied)
                self.assertEqual(child.memory.observation(), canonical)
                self.assertEqual(child.workers.records(), [original])

            close = PersonalCoordinator.close_task_clock

            def close_and_lose(owner):
                close(owner)
                raise OSError('Controlled loss before removing the proved seed')

            with patch.object(PersonalCoordinator, 'close_task_clock', close_and_lose):
                denied, code = self.command('preview', '--for-operation', 'run')
            self.assertEqual((code, denied['status'], denied['mode']), (4, 'BLOCKED', 'MUTATING'), denied)
            child = self.child_owner(directory)
            clock = child.memory.observation()['tasks'][key(child.task_id)]['execution_clock']
            self.assertIsNone(clock['open'])
            self.assertEqual(child.workers.records(), [original])
            proposal = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
            self.assertEqual((proposal['approval'], proposal['mode']), (answer, 'MUTATING'))
            self.assert_interrupted_scope_settled(directory, original, before, admitted=False)
            child = self.child_owner(directory)
            snapshot = child.memory.observation()
            self.assertEqual(snapshot['tasks'][key(child.task_id)]['execution_clock'], clock)
            self.assertEqual(self.ok('preview', '--for-operation', 'run', status='PREVIEW')['approval'], answer)
            self.assertEqual(child.memory.observation(), snapshot)
        launches.assert_not_called()
        self.f.now = child.personal.grant['expires_at'] + 1
        self.apply_interrupted_scope_answer(directory, original, answer, admitted=False)

    def test_next_first_scope_recovers_joint_admission_on_run(self):
        """Expired first RUN can settle a joint admission and use one linked successor."""
        self.recover_interrupted_scope_on_run('joint')

    def test_next_first_scope_recovers_submitted_on_run(self):
        """An unchanged RUN after expiry can settle the submitted native nonlaunch."""
        self.recover_interrupted_scope_on_run('submitted')

    def test_next_first_scope_recovers_submitted_native_exec_failure(self):
        """A matching native exec-failure receipt preserves the original nonlaunch."""
        self.recover_interrupted_scope_on_run('submitted', native_nonlaunch='NATIVE_EXEC_FAILED')

    def test_next_first_scope_recovers_submitted_prelaunch_refusal(self):
        """A matching native prelaunch refusal still allows one linked successor."""
        self.recover_interrupted_scope_on_run('submitted', native_nonlaunch='PRELAUNCH_REFUSAL')

    def recover_interrupted_scope_on_run(self, boundary, *, native_nonlaunch=None):
        directory, answer, original, before = self.interrupted_first_scope(boundary)
        self.f.now = self.f.personal.grant['expires_at'] + 1
        request = original['request']['id']
        if native_nonlaunch is not None:
            runtime = self.f.runtime
            record = runtime._read(request)
            runtime._save(request, dict(record, status='NOT_STARTED', stopped=True, nonlaunch=native_nonlaunch))
            self.reload_scope_runtime(directory)
        runtime = self.f.runtime
        capture = {}
        native = runtime.observe(request, _capture=capture)
        if native_nonlaunch is not None:
            self.assertEqual((native.status, native.stopped, capture['record']['nonlaunch']),
                ('NOT_STARTED', True, native_nonlaunch))
        close = PersonalCoordinator.close_task_clock
        recovered = []

        def capture(owner):
            interval = owner.memory.observation()['tasks'][key(owner.task_id)]['execution_clock']['open']
            close(owner)
            if interval is not None and interval['id'] == before['open']['id']:
                recovered.append(self.assert_interrupted_scope_settled(directory, original, before, admitted=True))

        with patch.object(PersonalCoordinator, 'close_task_clock', capture):
            child = self.apply_interrupted_scope_answer(directory, original, answer, admitted=True)
        settled, = recovered
        self.assertEqual(child.workers.record(original['request']['id']), settled)
        self.assertEqual(runtime.observe(original['request']['id']), native)
        observed = child.memory.observation()
        with patch.object(self.f.runtime, 'dispatch', wraps=self.f.runtime.dispatch) as launches:
            denied, code = self.command('run', '--reviewed', answer, '--authorize-execution')
        self.assertEqual((code, denied['status']), (4, 'BLOCKED'), denied)
        launches.assert_not_called()
        self.assertEqual(child.memory.observation(), observed)

    def test_next_first_scope_recovers_native_prepare_on_ordinary_resume(self):
        self.recover_interrupted_scope_on_ordinary_resume('native')

    def test_next_first_scope_recovers_submitted_on_ordinary_resume(self):
        """Omitted terms can propose and execute RESUME after this submitted cut."""
        self.recover_interrupted_scope_on_ordinary_resume('submitted')

    def recover_interrupted_scope_on_ordinary_resume(self, boundary):
        directory, _, original, before = self.interrupted_first_scope(boundary)
        grant = self.f.personal.grant
        runtime = self.f.runtime
        with patch.object(runtime, 'dispatch', wraps=runtime.dispatch) as launches:
            proposal = self.ok('status', '--for-operation', 'resume', status='PREVIEW')
            settled = self.assert_interrupted_scope_settled(directory, original, before, admitted=True)
            self.assertEqual(self.f.personal.grant, grant)
        launches.assert_not_called()
        child = self.apply_interrupted_scope_answer(directory, original, proposal['approval'], admitted=True, verb='resume')
        self.assertEqual(child.workers.record(original['request']['id']), settled)

    def test_next_first_scope_recovers_native_prepare_on_explicit_resume(self):
        self.recover_interrupted_scope_on_explicit_resume('native', seconds=60)

    def test_next_first_scope_recovers_submitted_on_explicit_resume(self):
        """Explicit continuation can settle the submitted attempt after grant expiry."""
        self.recover_interrupted_scope_on_explicit_resume('submitted', seconds=3600)

    def recover_interrupted_scope_on_explicit_resume(self, boundary, *, seconds):
        directory, _, original, before = self.interrupted_first_scope(boundary)
        grant = self.f.personal.grant
        self.f.now = grant['expires_at'] + 1
        runtime = self.f.runtime
        terms = ('--seconds', str(seconds), '--no-github-ci')
        with patch.object(runtime, 'dispatch', wraps=runtime.dispatch) as launches:
            proposal = self.ok('status', '--for-operation', 'resume', *terms, status='CONTINUATION_PROPOSED')
            settled = self.assert_interrupted_scope_settled(directory, original, before, admitted=True)
            self.assertEqual(self.f.personal.grant, grant)
            consent = self.ok('resume', '--reviewed', proposal['approval'], '--authorize-execution', *terms,
                status='CONTINUATION_AUTHORIZED')
        launches.assert_not_called()
        answer = consent['result']['execution_preview']['approval']
        child = self.apply_interrupted_scope_answer(directory, original, answer, admitted=True, verb='resume', terms=terms)
        self.assertEqual(child.workers.record(original['request']['id']), settled)
        self.assertEqual(child.personal.grant['expires_at'] - child.personal.grant['issued_at'], seconds)

    def test_next_first_scope_replays_submitted_after_guard_settlement(self):
        """A committed Guard settlement survives losing the assignment update."""
        self.replay_submitted_scope_settlement('guard')

    def test_next_first_scope_replays_submitted_after_assignment_completion(self):
        """The existing incomplete assignment survives losing the private SETTLED save."""
        self.replay_submitted_scope_settlement('assignment')

    def replay_submitted_scope_settlement(self, boundary):
        from adp.guard import ProgressGuard
        from adp.memory import Memory

        directory, answer, original, before = self.interrupted_first_scope('submitted')
        f = self.f
        child = self.child_owner(directory)
        task_key = key(child.task_id)
        assignment = original['assignment']['assignment_id']
        requirement = original['requirement']
        settle, checkpoint = ProgressGuard.settle, Memory._checkpoint
        interrupted = []

        def lose():
            interrupted.append(True)
            raise OSError('Controlled loss after original SCOPE accounting')

        def after_settlement(guard, task, identifier, permit, facts, attestation):
            result = settle(guard, task, identifier, permit, facts, attestation)
            if (not interrupted and guard.memory.control == child.memory.control
                    and identifier == requirement and facts['attempt'] == original['permit']['token']):
                lose()
            return result

        def after_completion(memory, base, state, tasks, **kwargs):
            result = checkpoint(memory, base, state, tasks, **kwargs)
            if (not interrupted and result is not None and memory.control == child.memory.control
                    and tasks[task_key]['assignments'][assignment]['status'] == 'incomplete'):
                lose()
            return result

        fault = (patch.object(ProgressGuard, 'settle', after_settlement) if boundary == 'guard'
            else patch.object(Memory, '_checkpoint', after_completion))
        with fault, patch.object(f.runtime, 'dispatch', wraps=f.runtime.dispatch) as launches:
            denied, code = self.command('preview', '--for-operation', 'run')
        self.assertEqual((code, denied['status'], denied['mode'], denied['approval'], interrupted),
            (4, 'BLOCKED', 'MUTATING', None, [True]), denied)
        launches.assert_not_called()

        f.now = child.personal.grant['expires_at'] + 1
        f.runtime = CodexExecRuntime(child.personal.state / 'runtime', executable=str(f.command))
        child = self.child_owner(directory)
        partial = child.memory.observation()
        task = partial['tasks'][task_key]
        guard = partial['state']['progress_guard']['requirements'][requirement]
        settled_guard = guard['last']
        worker, = child.workers.records()
        self.assertEqual(worker['phase'], 'SUBMITTED')
        self.assertIsNone(worker['attempt']['checkpoint'])
        self.assertIsNone(guard['active'])
        self.assertEqual(settled_guard['settlement']['facts'], worker['attempt']['facts'])
        self.assertEqual(settled_guard['settlement']['lineage']['ordinal'], 1)
        self.assertEqual(task['assignments'][assignment]['status'], 'pending' if boundary == 'guard' else 'incomplete')
        clock = task['execution_clock']
        self.assertEqual((clock['open']['id'], clock['open']['decision'], clock['charged_ms']),
            (before['open']['id'], before['open']['decision'], before['charged_ms']))

        with patch.object(f.runtime, 'dispatch', wraps=f.runtime.dispatch) as launches:
            first = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
            self.assertEqual((first['approval'], first['mode']), (answer, 'MUTATING'))
            settled = self.assert_interrupted_scope_settled(directory, original, before, admitted=True)
            self.assertEqual(settled['attempt']['facts'], worker['attempt']['facts'])
            child = self.child_owner(directory)
            snapshot = child.memory.observation()
            self.assertEqual(snapshot['state']['progress_guard']['requirements'][requirement]['last'], settled_guard)
            again = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
            self.assertEqual((again['approval'], again['mode']), (answer, 'READ_ONLY'))
            self.assertEqual(child.memory.observation(), snapshot)
            self.assertEqual(child.workers.records(), [settled])
        launches.assert_not_called()

    def assert_interrupted_scope_fenced(self, directory, answer, canonical, worker_file, worker_bytes):
        child = self.child_owner(directory)
        routes = (('preview', ('--for-operation', 'run')), ('run', ('--reviewed', answer, '--authorize-execution')),
            ('status', ('--for-operation', 'resume')),
            ('status', ('--for-operation', 'resume', '--seconds', '3600', '--no-github-ci')))
        with patch.object(self.f.runtime, 'dispatch', wraps=self.f.runtime.dispatch) as launches:
            for verb, operands in routes:
                with self.subTest(verb=verb, terms=len(operands)):
                    self.child_owner(directory)
                    denied, code = self.command(verb, *operands)
                    self.assertEqual((code, denied['status'], denied['approval']), (4, 'BLOCKED', None), denied)
                    observed = child.memory.observation()
                    self.assertEqual((observed['checkpoint'], observed['tasks']), (canonical['checkpoint'], canonical['tasks']))
                    self.assertEqual(worker_file.read_bytes(), worker_bytes)
        launches.assert_not_called()

    def test_next_first_scope_keeps_native_and_delivery_fences(self):
        from adp.storage import temporary_slot

        directory, answer, original, _ = self.interrupted_first_scope('native')
        child = self.child_owner(directory)
        canonical = child.memory.observation()
        runtime = self.f.runtime
        request = original['request']['id']
        native = runtime._path(request)
        missing = native.with_suffix('.held')
        worker_file = child.workers.directory / (request + '.json')
        original_bytes = worker_file.read_bytes()
        delivery = child.memory.inbox / (key(original['assignment']['assignment_id']) + '.json')
        scratch = temporary_slot(delivery)
        native.rename(missing)
        with self.subTest(obstruction='missing receipt'):
            self.assert_interrupted_scope_fenced(directory, answer, canonical, worker_file, original_bytes)
        missing.rename(native)
        scratch.write_bytes(b'Original interrupted delivery')
        scratch.chmod(0o600)
        with self.subTest(obstruction='interrupted delivery'):
            self.assert_interrupted_scope_fenced(directory, answer, canonical, worker_file, original_bytes)
        self.assertEqual(scratch.read_bytes(), b'Original interrupted delivery')

    def test_next_first_scope_keeps_submitted_native_and_delivery_fences(self):
        """Only matching positive evidence permits settlement of a submitted attempt."""
        from adp.storage import atomic, temporary_slot

        directory, answer, original, _ = self.interrupted_first_scope('submitted')
        child = self.child_owner(directory)
        canonical = child.memory.observation()
        runtime = self.f.runtime
        request = original['request']['id']
        native = runtime._path(request)
        native_bytes = native.read_bytes()
        record = runtime._read(request)
        worker_file = child.workers.directory / (request + '.json')
        worker_bytes = worker_file.read_bytes()
        scratch = temporary_slot(child.memory.inbox / (key(original['assignment']['assignment_id']) + '.json'))
        output = runtime.directory / (request + '.output')

        def fenced(obstruction):
            with self.subTest(obstruction=obstruction):
                self.assert_interrupted_scope_fenced(directory, answer, canonical, worker_file, worker_bytes)

        held = native.with_suffix('.held')
        native.rename(held)
        self.assertIsNone(runtime.observe(request).request_digest)
        fenced('missing receipt')
        held.rename(native)

        different_bound = dict(record['dispatch_clock'], started_ms=record['dispatch_clock']['started_ms'] + 1)
        for field, value in (('request_digest', '0' * 64), ('dispatch_clock', different_bound), ('status', 'STARTING'),
                ('start_time', '1'), ('elapsed', 1), ('stopped', False)):
            runtime._save(request, {**record, field: value})
            observed = runtime.observe(request)
            if field == 'status':
                self.assertEqual(observed.status, 'UNKNOWN')
                self.assertIsNot(observed.stopped, True)
            altered = native.read_bytes()
            fenced(field)
            self.assertEqual(native.read_bytes(), altered)
        atomic(native, native_bytes)

        unbound = deepcopy(original)
        unbound['attempt']['dispatch_clock'] = None
        child.workers.save(unbound)
        with self.subTest(obstruction='missing private dispatch clock'):
            self.assert_interrupted_scope_fenced(directory, answer, canonical, worker_file, worker_file.read_bytes())
        atomic(worker_file, worker_bytes)

        output.write_bytes(b'Contradictory runtime output')
        output.chmod(0o600)
        fenced('contradictory output')
        self.assertEqual(output.read_bytes(), b'Contradictory runtime output')
        output.unlink()

        scratch.write_bytes(b'Original interrupted delivery')
        scratch.chmod(0o600)
        fenced('interrupted delivery')
        self.assertEqual(scratch.read_bytes(), b'Original interrupted delivery')
        self.assertEqual(native.read_bytes(), native_bytes)

    def reload_scope_runtime(self, directory):
        f = self.f
        f.runtime = CodexExecRuntime(f.runtime.directory, executable=str(f.command))
        return self.child_owner(directory)

    def apply_restored_scope_answer(self, directory, answer, original, before, *, retained_clock=None, retained_worker=None):
        child = self.reload_scope_runtime(directory)
        self.f.now = child.personal.grant['expires_at'] + 1
        runtime = self.f.runtime
        with patch.object(runtime, 'dispatch', wraps=runtime.dispatch) as launches:
            preview = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
            self.assertEqual(preview['approval'], answer)
            settled = self.assert_interrupted_scope_settled(directory, original, before, admitted=True)
            child = self.child_owner(directory)
            snapshot = child.memory.observation()
            if retained_worker is not None:
                self.assertEqual(settled, retained_worker)
            if retained_clock is not None and retained_clock['open'] is None:
                self.assertEqual(snapshot['tasks'][key(child.task_id)]['execution_clock'], retained_clock)
            again = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
            self.assertEqual((again['approval'], again['mode']), (answer, 'READ_ONLY'))
            self.assertEqual(child.memory.observation(), snapshot)
            self.assertEqual(child.workers.records(), [settled])
        launches.assert_not_called()
        child = self.apply_interrupted_scope_answer(directory, original, answer, admitted=True)
        self.assertEqual(child.workers.record(original['request']['id']), settled)

    def test_next_first_scope_checks_submitted_preparation_operands(self):
        """Mismatched native paths or limits preserve the original pending reservation."""
        from adp.storage import atomic

        directory, answer, original, before = self.interrupted_first_scope('submitted')
        child = self.child_owner(directory)
        runtime = self.f.runtime
        request = original['request']['id']
        record = runtime._read(request)
        native = runtime._path(request)
        native_bytes = native.read_bytes()
        receipt = runtime.observe(request).receipt
        worker_file = child.workers.directory / (request + '.json')
        worker_bytes = worker_file.read_bytes()
        canonical = child.memory.observation()
        for field in ('owned_paths', 'samples', 'payload_bytes'):
            with self.subTest(field=field):
                if field == 'owned_paths':
                    altered = dict(record, owned_paths=['product'])
                else:
                    limits = record['output_limits']
                    altered = dict(record, output_limits={**limits, field: limits[field] + 1})
                self.f.runtime._save(request, altered)
                self.reload_scope_runtime(directory)
                capture = {}
                observed = self.f.runtime.observe(request, _capture=capture)
                self.assertEqual(capture['record'], altered)
                self.assertNotEqual(observed.receipt, receipt)
                altered_bytes = native.read_bytes()
                self.assert_interrupted_scope_fenced(directory, answer, canonical, worker_file, worker_bytes)
                self.assertEqual(native.read_bytes(), altered_bytes)
        atomic(native, native_bytes)
        self.apply_restored_scope_answer(directory, answer, original, before)

    def test_next_first_scope_revalidates_parked_resume_nonlaunch(self):
        """A parked execution answer cannot reopen a clock on contradictory evidence."""
        from adp.storage import atomic

        directory, _, original, before = self.interrupted_first_scope('submitted')
        runtime = self.f.runtime
        request = original['request']['id']
        native = runtime._path(request)
        native_bytes = native.read_bytes()
        record = runtime._read(request)
        with patch.object(runtime, 'dispatch', wraps=runtime.dispatch) as launches:
            proposal = self.ok('status', '--for-operation', 'resume', status='PREVIEW')
        launches.assert_not_called()
        settled = self.assert_interrupted_scope_settled(directory, original, before, admitted=True)
        child = self.child_owner(directory)
        canonical = child.memory.observation()
        clock = canonical['tasks'][key(child.task_id)]['execution_clock']
        answer = proposal['approval']
        self.assertEqual(clock['waiting']['decision'], answer.removeprefix('personal-run:'))

        altered = dict(record, stopped=False)
        runtime._save(request, altered)
        child = self.reload_scope_runtime(directory)
        runtime = self.f.runtime
        with patch.object(runtime, 'dispatch', wraps=runtime.dispatch) as launches:
            denied, code = self.command('resume', '--reviewed', answer, '--authorize-execution')
        self.assertEqual((code, denied['status'], denied['approval']), (4, 'BLOCKED', None), denied)
        launches.assert_not_called()
        self.assertEqual(child.memory.observation(), canonical)
        self.assertEqual(child.workers.records(), [settled])
        self.assertEqual(runtime._read(request), altered)

        atomic(native, native_bytes)
        child = self.reload_scope_runtime(directory)
        self.assertEqual(child.memory.observation(), canonical)
        self.f.now = child.personal.grant['expires_at'] + 1
        child = self.apply_interrupted_scope_answer(directory, original, answer, admitted=True, verb='resume')
        self.assertEqual(child.workers.record(request), settled)

    def test_next_first_scope_revalidates_settled_nonlaunch_with_closed_interval(self):
        """Contradictory raw stop evidence cannot reopen an already charged interval."""
        self.revalidate_settled_scope_nonlaunch(interrupted=False)

    def test_next_first_scope_revalidates_settled_nonlaunch_with_open_interval(self):
        """Contradictory raw stop evidence keeps an interrupted interval uncharged."""
        self.revalidate_settled_scope_nonlaunch(interrupted=True)

    def revalidate_settled_scope_nonlaunch(self, *, interrupted):
        from adp.storage import atomic

        directory, answer, original, before = self.interrupted_first_scope('submitted')
        child = self.child_owner(directory)
        runtime = self.f.runtime
        request = original['request']['id']
        native = runtime._path(request)
        native_bytes = native.read_bytes()
        record = runtime._read(request)
        observed = runtime.observe(request)
        save = PersonalWorkers.save
        cuts = []

        def lose_after_settlement(workers, row):
            save(workers, row)
            if (not cuts and workers.c.memory.control == child.memory.control
                    and row['phase'] == 'SETTLED' and row['request']['id'] == request):
                cuts.append(True)
                raise OSError('Controlled loss after the private SCOPE settlement')

        with patch.object(runtime, 'dispatch', wraps=runtime.dispatch) as launches:
            if interrupted:
                with patch.object(PersonalWorkers, 'save', lose_after_settlement):
                    denied, code = self.command('preview', '--for-operation', 'run')
                self.assertEqual((denied['status'], code, denied['approval'], cuts), ('BLOCKED', 4, None, [True]))
            else:
                self.assertEqual(self.ok('preview', '--for-operation', 'run', status='PREVIEW')['approval'], answer)
                self.assert_interrupted_scope_settled(directory, original, before, admitted=True)
        launches.assert_not_called()

        child = self.child_owner(directory)
        canonical = child.memory.observation()
        task = canonical['tasks'][key(child.task_id)]
        clock = task['execution_clock']
        self.assertEqual(clock['open'] is not None, interrupted)
        if interrupted:
            self.assertEqual((clock['open']['id'], clock['open']['decision'], clock['charged_ms']),
                (before['open']['id'], before['open']['decision'], before['charged_ms']))
        worker, = child.workers.records()
        self.assertEqual(worker['phase'], 'SETTLED')
        self.assertEqual(task['assignments'][original['assignment']['assignment_id']]['status'], 'incomplete')
        guard = canonical['state']['progress_guard']['requirements'][original['requirement']]
        self.assertIsNone(guard['active'])
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'], 1)
        self.assertEqual(guard['last']['settlement']['facts'], worker['attempt']['facts'])
        worker_file = child.workers.directory / (request + '.json')
        worker_bytes = worker_file.read_bytes()

        altered = dict(record, stopped=False)
        runtime._save(request, altered)
        self.reload_scope_runtime(directory)
        capture = {}
        self.assertEqual(self.f.runtime.observe(request, _capture=capture), observed)
        self.assertEqual(capture['record'], altered)
        self.assertIs(capture['record']['stopped'], False)
        self.assert_interrupted_scope_fenced(directory, answer, canonical, worker_file, worker_bytes)
        self.assertEqual(self.f.runtime._read(request), altered)

        atomic(native, native_bytes)
        self.apply_restored_scope_answer(directory, answer, original, before, retained_clock=clock, retained_worker=worker)

    def ordinary_next_child(self):
        _, directory = self.delayed_next_child()
        f = self.f
        initial = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
        f.now += 86400
        self.child_owner(directory)
        current = f.transport.api.responses[f.prefix + '/issues/2'].body
        with patch.dict(current, body=current['body'] + '\nChanged before the first approval'), \
                patch.object(f.runtime, 'dispatch', wraps=f.runtime.dispatch) as launches:
            denied, code = self.command('run', '--reviewed', initial['approval'], '--authorize-execution')
        self.assertEqual((code, denied['blockers'][0]['code']), (4, 'WORK_CONTRACT_CHANGED'), denied)
        launches.assert_not_called()
        terms = ('--seconds', '3600', '--no-github-ci')
        consent = self.ok('status', '--for-operation', 'resume', *terms, status='CONTINUATION_PROPOSED')
        authorized = self.ok('resume', '--reviewed', consent['approval'], '--authorize-execution', *terms,
            status='CONTINUATION_AUTHORIZED')
        child = self.child_owner(directory)
        pending = child.memory.observation()['tasks'][key(child.task_id)]['execution_clock']
        self.assertEqual(pending['waiting']['choice'], {'operation': 'resume', 'seconds': 3600, 'github_ci': False})
        self.assertIsNone(pending['open'])
        self.assertFalse(child.workers.records())
        ordinary = authorized['result']['execution_preview']['approval']
        self.assertNotEqual(ordinary, initial['approval'])
        return directory, initial['approval'], ordinary, terms

    def assert_ordinary_terms_refused(self, directory, verb, *operands):
        child = self.child_owner(directory)
        original = child.memory.observation()
        workers = child.workers.records()
        runtime = self.f.runtime
        for override in (('--seconds', '60'), ('--github-ci',)):
            with self.subTest(verb=verb, override=override), patch.object(runtime, 'dispatch', wraps=runtime.dispatch) as launches:
                denied, code = self.command(verb, *operands, *override)
                self.assertEqual((code, denied['blockers'][0]['code']), (4, 'EXECUTION_TERMS_CHANGED'), denied)
                self.assertIsNone(denied['approval'])
                launches.assert_not_called()
                child = self.child_owner(directory)
                self.assertEqual(child.memory.observation(), original)
                self.assertEqual(child.workers.records(), workers)

    def test_next_ordinary_continuation_preserves_its_run_route(self):
        """Conflicting previews cannot replace a parked RESUME or change an ordinary RUN."""
        directory, initial, _, terms = self.ordinary_next_child()
        self.assert_ordinary_terms_refused(directory, 'preview', '--for-operation', 'run')
        ordinary = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
        child = self.child_owner(directory)
        self.assertEqual(ordinary['result']['continuation'], child.personal.grant['approval'])
        self.assertNotEqual(ordinary['approval'], initial)
        waiting = child.memory.observation()['tasks'][key(child.task_id)]['execution_clock']['waiting']
        self.assertEqual(waiting['choice'], {'operation': 'run', 'seconds': 3600, 'github_ci': False})
        self.assertEqual(self.ok('preview', '--for-operation', 'run', *terms, status='PREVIEW')['approval'], ordinary['approval'])
        self.assert_ordinary_terms_refused(directory, 'preview', '--for-operation', 'run')
        operands = ('--reviewed', ordinary['approval'], '--authorize-execution')
        self.assert_ordinary_terms_refused(directory, 'run', *operands)
        with patch.object(self.f.runtime, 'dispatch', wraps=self.f.runtime.dispatch) as launches:
            self.ok('run', *operands, status='LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(launches.call_count, 4)
        self.assert_ordinary_execution(directory)

    def test_next_ordinary_resume_preserves_its_reviewed_terms(self):
        """The parked ordinary execution answer keeps its own duration and CI choices."""
        directory, _, answer, terms = self.ordinary_next_child()
        operands = ('--reviewed', answer, '--authorize-execution')
        self.assert_ordinary_terms_refused(directory, 'resume', *operands)
        with patch.object(self.f.runtime, 'dispatch', wraps=self.f.runtime.dispatch) as launches:
            self.ok('resume', *operands, *terms, status='LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(launches.call_count, 4)
        self.assert_ordinary_execution(directory)

    def assert_ordinary_execution(self, directory):
        child = self.child_owner(directory)
        grant = child.personal.grant
        self.assertEqual((grant['expires_at'] - grant['issued_at'], grant['ci']), (3600, False))
        workers = child.workers.records()
        self.assertCountEqual([(w['purpose'], w['phase']) for w in workers],
            [(purpose, 'ACCOUNTED') for purpose in ('original', 'develop', 'candidate', 'code')])

    def test_next_first_run_preserves_exhaustion_and_cancellation(self):
        """Cold refusal reports the exhausted interval and then the explicit disposition."""
        from adp.cli import parser
        from adp.execution_memory import invocation_lock
        from adp.personal_cli import run

        _, directory = self.delayed_next_child()
        f = self.f
        proposed = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
        f.now += 86400
        child = self.child_owner(directory)
        at = time.monotonic()
        with invocation_lock(child.memory.control, memory=child.memory), patch('time.monotonic', return_value=at) as now:
            child.initialize_run(_factual=True)
            child.open_task_clock()
            now.return_value = at + 3601
            child.close_task_clock()
        child = self.child_owner(directory)
        clock = child.memory.observation()['tasks'][key(child.task_id)]['execution_clock']
        self.assertEqual((clock['charged_ms'], clock['allowance_ms']), (3601000, 3600000))
        self.assertIsNone(clock['open'])
        command = ('--reviewed', proposed['approval'], '--authorize-execution')

        def cancellation(verb, *operands):
            args = parser().parse_args(['personal', verb, '--repo', str(f.a), '--remote', 'forge',
                '--directory', str(directory), *operands])
            return run(args, transport=f.transport, runtime=f.runtime, clock=lambda: f.now, publication_transport=f.http)

        with patch.object(f.runtime, 'dispatch', wraps=f.runtime.dispatch) as launches:
            for verb, operands in (('preview', ('--for-operation', 'run')), ('run', command)):
                denied, code = self.command(verb, *operands)
                self.assertEqual((code, denied['blockers'][0]['code']), (4, 'TASK_TIME_EXHAUSTED'), denied)
            cancel, code = cancellation('preview', '--for-operation', 'cancel')
            self.assertEqual((code, cancel['status']), (0, 'PREVIEW'), cancel)
            result, code = cancellation('cancel', '--reviewed', cancel['approval'], '--authorize-execution')
            self.assertEqual((code, result['status']), (0, 'CANCELLED'), result)
            denied, code = self.command('run', *command)
            self.assertEqual((code, denied['blockers'][0]['code']), (4, 'CANCELLED'), denied)
        launches.assert_not_called()
        child = self.child_owner(directory)
        self.assertIsNone(child.personal.grant)
        self.assertEqual(child.memory.observation()['tasks'][key(child.task_id)]['execution_clock'], clock)

    def test_next_retains_timed_run_with_an_existing_scope_attempt(self):
        """The genuine older RUN projection keeps its prepared SCOPE and absolute deadline."""
        _, directory = self.delayed_next_child(delay=0)
        f = self.f
        child = self.child_owner(directory)
        _, timed = child.invocation('run')
        prepare = CodexExecRuntime.prepare_dispatch

        def lose_after_preparation(runtime, request, bound, **kwargs):
            self.assertIsNotNone(prepare(runtime, request, bound, **kwargs))
            raise OSError('Controlled interruption after historical SCOPE preparation')

        with patch.object(CodexExecRuntime, 'prepare_dispatch', lose_after_preparation), \
                patch.object(f.runtime, 'dispatch', wraps=f.runtime.dispatch) as launches:
            result, code = self.command('run', '--reviewed', timed, '--authorize-execution')
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        launches.assert_not_called()
        child = self.child_owner(directory)
        worker, = child.workers.records()
        self.assertEqual((worker['purpose'], worker['phase']), ('original', 'PREPARED'))
        self.assertIsNone(child.personal.grant)
        current = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
        deadline = child.personal.plan['window']['expires_at']
        self.assertEqual(current['result']['expires_at'], deadline)
        f.now = deadline
        with patch.object(f.runtime, 'dispatch', wraps=f.runtime.dispatch) as launches:
            denied, code = self.command('run', '--reviewed', current['approval'], '--authorize-execution')
        self.assertEqual((code, denied['blockers'][0]['code']), (4, 'CONSENT_EXPIRED'), denied)
        launches.assert_not_called()
        self.assertEqual(self.child_owner(directory).workers.records(), [worker])

    def forbid_requalification(self):
        stack = ExitStack()
        for owner, names in ((PersonalTrack, ('__init__', 'accepted')),
                (PersonalProduct, ('__init__', 'original', 'facts', 'local', 'provider', 'qualifications')),
                (PersonalWorkers, ('actual', 'fence')),
                (CodexExecRuntime, ('observe', 'dispatch'))):
            for name in names:
                stack.enter_context(patch.object(owner, name,
                    side_effect=AssertionError('REPORT must not requalify ' + name)))
        return stack

    def receipt(self):
        identity = next(i for i, original in self.f.c.track.originals.items() if original.issue.number == 1)
        return self.f.c.track.completion_path(identity)

    def test_expired_short_window_refuses_both_cli_routes_without_report_action(self):
        """A historical timed approval keeps its original deadline on both CLI routes."""
        self.enterContext(patch.object(self, 'current_authority',
            lambda: LifecycleCLI.current_authority(self, seconds=600)))
        self.accepted()
        f = self.f
        window = f.personal.plan['window']
        self.assertEqual(window['expires_at'] - window['issued_at'], 600)
        accepted = self.receipt().read_bytes()
        workers = deepcopy(f.c.workers.records())
        actions = deepcopy(f.c.memory.observation()['state']['execution']['actions'])
        options = ('--allow-operation', 'REPORT', '--stop-after', 'REPORT', *self.effect)
        with patch.object(PersonalCoordinator, 'recoverable', return_value=False), self.forbid_requalification(), \
                patch.object(f.http, 'request', wraps=f.http.request) as calls:
            direct = self.ok('report-preview', status='REPORT_PROPOSED')
            composed = self.ok('advance-preview', *options, status='ADVANCE_PROPOSED')
            absent = self.ok('report-status', status='NOT_DELEGATED')
            self.assertEqual(absent['result']['report'], 'NOT_DELEGATED')
            self.assertIsNone(absent['approval'])
            f.now = window['expires_at']
            for verb, extra in (('report-preview', ()), ('advance-preview', options)):
                with self.subTest(command=verb):
                    self.assert_window_refusal(window, verb, *extra)
            f.now = window['issued_at'] + 902
            self.assert_window_refusal(window, 'report', '--reviewed', direct['approval'],
                '--authorize-report', *self.effect)
            self.assert_window_refusal(window, 'advance', *options, '--reviewed', composed['approval'],
                '--authorize-execution')
            calls.assert_not_called()
        self.assertEqual(self.receipt().read_bytes(), accepted)
        self.assertEqual(f.c.workers.records(), workers)
        self.assertEqual(f.c.memory.observation()['state']['execution']['actions'], actions)
        self.assertFalse((f.personal.state / 'report.json').exists())
        self.assertEqual(f.all_comments, [])

    def test_retained_timed_report_answer_keeps_its_inner_deadline(self):
        """The real recoverable owner still authenticates and enforces a timed REPORT answer."""
        from adp.execution_memory import invocation_lock

        self.accepted()
        f = self.f
        report = PersonalReport(f.c, transport=f.http)
        with invocation_lock(f.c.memory.control, memory=f.c.memory) as lease, f.c.task_clock_boundary(lease):
            proposed = report.report_preview(_lease=lease)
            timed = report.token(proposed['result'], proposed['binding'])
            self.assertEqual(report.report_preview(approved=timed, _lease=lease)['approval'], timed)
            report.save_report({'view': proposed['result'], 'approval': timed, 'binding': proposed['binding'],
                'action': report.report_key(), 'before': data(f.c.contract_issue()), 'requirement': None,
                'reservation': None, 'observation': None, 'after': None, 'comment': None})
        options = ('--allow-operation', 'REPORT', '--stop-after', 'REPORT', *self.effect)
        composed = self.ok('advance-preview', *options, status='ADVANCE_PROPOSED')
        self.assertEqual(composed['result']['report'], proposed['result'])
        self.assertGreater(f.personal.plan['window']['expires_at'], proposed['result']['expires_at'])
        f.now = proposed['result']['expires_at']
        self.reopen()
        actions = deepcopy(f.c.memory.observation()['state']['execution']['actions'])
        with patch.object(f.http, 'request', wraps=f.http.request) as calls:
            for operation, operands, token in (('report', ('--authorize-report', *self.effect), timed),
                    ('advance', (*options, '--authorize-execution'), composed['approval'])):
                result, code = self.command(operation, *operands, '--reviewed', token)
                self.assertEqual((code, result['blockers'][0]['code']), (4, 'CONSENT_EXPIRED'), result)
                self.assertEqual(result['blockers'][0]['cause']['expires_at_utc'], proposed['result']['expires_at'])
            calls.assert_not_called()
        self.assertEqual(f.c.memory.observation()['state']['execution']['actions'], actions)
        self.assertEqual(f.all_comments, [])
        self.assertIsNone(self.clock()['open'])

    def assert_window_refusal(self, window, verb, *extra):
        report, code = self.command(verb, *extra)
        self.assertEqual((code, report['status']), (4, 'BLOCKED'), report)
        self.assertIn('cause', report['blockers'][0], (report, self.rejections[-3:]))
        cause = report['blockers'][0]['cause']
        self.assertEqual((cause['reason'], cause['phase'], cause['causal_clock'], cause['expires_at_utc']),
            ('CONSENT_EXPIRED', 'ADMISSION', 'CONSENT_UTC', window['expires_at']))
        self.assertIsNone(cause['request_ordinal'])
        self.assertEqual(report['runtime_diagnostics']['last_operation']['terminal_cause'], cause)

    def test_report_expiry_does_not_explain_changed_authority_or_unknown_error(self):
        """Malformed or future approvals, foreign owner/receipt and unknown failures stay distinct."""
        self.accepted()
        f = self.f
        receipt = self.receipt()
        accepted = receipt.read_bytes()
        workers = deepcopy(f.c.workers.records())
        window = f.personal.plan['window']
        with (patch.object(PersonalCoordinator, 'recoverable', return_value=False),
              patch.object(f.http, 'request', wraps=f.http.request) as calls):
            def validate(approval):
                report, code = self.command('report', '--reviewed', approval, '--authorize-report', *self.effect)
                self.assertEqual(code, 4)
                cause = report['blockers'][0]['cause']
                self.assertEqual((cause['reason'], cause['invariant']),
                    ('AUTHORIZATION_UNVERIFIED', 'CONSENT_VALIDITY'))
                self.assertNotIn('expires_at_utc', cause)
            validate('private-malformed-approval')
            for issued, expires in ((f.now + 1, f.now + 60), (f.now - 301, f.now + 1),
                                    (f.now, f.now), (f.now - 60, f.now - 1)):
                validate(f'product1.{issued}.{expires}.' + 'a' * 32 + '.' + 'b' * 64)
            f.now = window['expires_at']
            changed = json.loads(accepted)
            changed['setup'] = 'private-other-setup'
            try:
                receipt.write_text(json.dumps(changed))
                report, code = self.command('report-preview')
                self.assertEqual(code, 4)
                self.assertEqual(report['blockers'][0]['cause']['invariant'], 'HISTORY_IDENTITY')
                self.assertNotIn('private-other-setup', json.dumps(report))
            finally:
                receipt.write_bytes(accepted)
            owner = f.c.memory.control / 'owner.json'
            owner.rename(owner.with_suffix('.held'))
            try:
                report, code = self.command('report-preview')
                self.assertEqual(code, 4)
                self.assertEqual(report['blockers'][0]['cause']['invariant'], 'CANONICAL_OWNER')
            finally:
                owner.with_suffix('.held').rename(owner)
            with patch.object(PersonalReport, 'accepted_result',
                    side_effect=ADPError('CONSENT_EXPIRED private-unclassified-failure')):
                report, code = self.command('report-preview')
            self.assertEqual((code, report['blockers'][0]['subreason']), (4, 'UNKNOWN'))
            self.assertNotIn('private-unclassified-failure', json.dumps(report))
            calls.assert_not_called()
        self.assertFalse((f.personal.state / 'report.json').exists())
        self.assertEqual(f.c.workers.records(), workers)

    def test_terminal_pull_conflict_refuses_before_and_after_first_binding(self):
        self.accepted()
        f = self.f
        path = self.receipt()
        raw = path.read_bytes()
        accepted = json.loads(raw)
        self.assertNotIn('completion', f.personal.grant['subject'])
        f.now = f.personal.plan['window']['expires_at'] + 1
        terms = ('--for-operation', 'resume', '--seconds', '3600')
        options = ('--allow-operation', 'REPORT', '--stop-after', 'REPORT', *self.effect)
        effects, workers = deepcopy(f.http.effects), deepcopy(f.c.workers.records())
        self.assertFalse((f.personal.state / 'report.json').exists())

        def verify_conflicts(routes, *, bound):
            state = f.c.memory.observation()['state']
            execution = state['execution']
            self.assertEqual('completion' in execution['personal_grant']['subject'], bound)
            fields = ('id', 'number', 'repository_id', 'url') + (('accepted_at',) if bound else ())
            for name in fields:
                with self.subTest(field=name, bound=bound):
                    changed = deepcopy(accepted)
                    pull = changed['pull']
                    if name == 'accepted_at':
                        changed[name] += 1  # Pull bindings still agree. Only the prior receipt digest can refuse.
                    else:
                        pull[name] = {'id': '99999', 'number': 999, 'repository_id': '999',
                            'url': pull['url'].rsplit('/', 1)[0] + '/999'}[name]
                    self.assertEqual(changed['merge_payload']['pull'], accepted['merge_payload']['pull'])
                    tampered = encode(changed, LIMIT)
                    atomic(path, tampered)
                    try:
                        for verb, operands in routes:
                            result, code = self.command(verb, *operands)
                            self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                            self.assertEqual(result['blockers'][0]['code'], 'ACCEPTED_COMPLETION_UNVERIFIED', result)
                            self.assertIsNone(result.get('approval'))
                            self.assertEqual(path.read_bytes(), tampered)
                            current = f.c.memory.observation()['state']
                            self.assertEqual(current['execution']['personal_grant'], execution['personal_grant'])
                            self.assertEqual(current['execution']['actions'], execution['actions'])
                            self.assertEqual(current['progress_guard'], state['progress_guard'])
                            self.assertFalse((f.personal.state / 'report.json').exists())
                    finally:
                        atomic(path, raw)
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(f.http.effects, effects)
            self.assertEqual(f.c.workers.records(), workers)
            self.assertFalse(f.all_comments)

        with (self.forbid_requalification(), patch.object(PersonalCoordinator, '_run',
                side_effect=AssertionError('Terminal resume must stay with REPORT'))):
            consent = self.ok('status', *terms, status='CONTINUATION_PROPOSED')
            admit = ('--reviewed', consent['approval'], '--authorize-execution')
            verify_conflicts((('status', terms), ('resume', admit), ('report-preview', ()),
                              ('advance-preview', options)), bound=False)
            authorized = self.ok('resume', *admit, status='CONTINUATION_AUTHORIZED')
            execution = authorized['result']['execution_preview']['approval']
            original = self.ok('resume', '--reviewed', execution, '--authorize-execution', status='REPORT_PROPOSED')
            direct = self.ok('report-preview', status='REPORT_PROPOSED')
            composed = self.ok('advance-preview', *options, status='ADVANCE_PROPOSED')
            self.assertEqual(original['approval'], direct['approval'])
            pending = self.ok('status', '--for-operation', 'resume', status='PREVIEW')
            verify_conflicts((('status', terms), ('resume', ('--reviewed', pending['approval'], '--authorize-execution')),
                ('report-preview', ()), ('report', ('--reviewed', direct['approval'], '--authorize-report', *self.effect)),
                ('advance-preview', options), ('advance', (*options, '--reviewed', composed['approval'], '--authorize-execution'))),
                bound=True)
        self.reopen()
        completion = ('--allow-operation', 'COMPLETE', '--stop-after', 'COMPLETE')
        identity = next(i for i, original in f.c.track.originals.items() if original.issue.number == 1)
        for field in ('url', 'accepted_at'):
            with self.subTest(field=field, route='COMPLETE re-entry and audit'):
                changed = deepcopy(accepted)
                if field == 'url':
                    changed['pull']['url'] = changed['pull']['url'].rsplit('/', 1)[0] + '/999'
                else:
                    changed['accepted_at'] += 1
                atomic(path, encode(changed, LIMIT))
                try:
                    with patch.object(f.http, 'request', side_effect=AssertionError('Contradictory COMPLETE receipt must refuse locally')):
                        for verb, operands in (('completion-preview', ()), ('advance-preview', completion)):
                            result, code = self.command(verb, *operands)
                            self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                            self.assertEqual(result['blockers'][0]['code'], 'ACCEPTED_COMPLETION_UNVERIFIED', result)
                            self.assertIsNone(result.get('approval'))
                        with self.assertRaises(PersonalBlocked) as refused:
                            f.c.track.audit_accepted(identity, transport=f.http, runtime=f.runtime)
                        self.assertEqual(refused.exception.reason, 'ACCEPTED_COMPLETION_UNVERIFIED')
                finally:
                    atomic(path, raw)
        missing_directory = {k: v for k, v in accepted.items() if k != 'directory'}
        atomic(path, encode(missing_directory, LIMIT))
        try:
            with self.assertRaisesRegex(ADPError, 'Accepted completion owner directory'):
                f.c.track.audit_accepted(identity, transport=f.http, runtime=f.runtime)
        finally:
            atomic(path, raw)
        self.assertEqual(self.ok('completion-preview', status='ACCEPTED_COMPLETION')['result']['evidence'], digest(accepted))
        with (self.forbid_requalification(), patch.object(PersonalCoordinator, '_run',
                side_effect=AssertionError('Restored COMPLETE must stay with REPORT'))):
            restored = self.ok('resume', '--reviewed', pending['approval'], '--authorize-execution', status='REPORT_PROPOSED')
        self.assertEqual(restored['approval'], original['approval'])
        self.assertEqual(restored['result']['completion'], digest(accepted))
        self.assertIn(accepted['pull']['url'], restored['result']['body'])
        self.assertEqual(f.c.memory.observation()['state']['execution']['personal_grant']['subject']['completion'], digest(accepted))
        self.assertEqual((path.read_bytes(), f.http.effects, f.c.workers.records()), (raw, effects, workers))
        self.assertFalse(f.all_comments)

    def test_terminal_result_cli_and_advance_ignore_deleted_feature_and_governance(self):
        self.accepted(); f = self.f
        receipt = self.receipt(); accepted_bytes = receipt.read_bytes()
        workers = deepcopy(f.c.workers.records()); task = deepcopy(f.c.memory.observation()['tasks'][key(f.c.task_id)])
        feature = f.personal.feature; parked = feature.with_name(feature.name + '-retained')
        feature.rename(parked)
        ref = f.product.target.ref; source = gv(f.store, 'rev-parse', ref)
        gv(f.store, 'update-ref', '-d', ref)
        primary_ref = gv(f.a, 'symbolic-ref', 'HEAD')
        gv(f.a, 'checkout', '--detach', 'HEAD')
        governance = f.a / 'AGENTS.md'; old_governance = governance.read_bytes() if governance.exists() else None
        governance.write_text('Changed post-COMPLETE development rules; feature preparation is no longer available.\n')
        calls = []; request = f.http.request
        def counted(method, path, body, **kwargs):
            calls.append((method, path))
            return request(method, path, body, **kwargs)
        options = ('--allow-operation', 'REPORT', '--stop-after', 'REPORT', *self.effect)
        started = time.monotonic()
        try:
            with self.forbid_requalification(), patch.object(f.http, 'request', counted):
                f.now = f.personal.plan['window']['expires_at'] + 1
                consent = self.ok('status', '--for-operation', 'resume', '--seconds', '3600',
                    status='CONTINUATION_PROPOSED')
                authorized = self.ok('resume', '--reviewed', consent['approval'], '--authorize-execution',
                    status='CONTINUATION_AUTHORIZED')
                approval = authorized['result']['execution_preview']['approval']
                self.assertEqual(calls, [])
                receipt.rename(receipt.with_suffix('.missing'))
                try:
                    denied, code = self.command('resume', '--reviewed', approval, '--authorize-execution')
                    self.assertEqual((code, denied['status']), (4, 'BLOCKED'), denied)
                    self.assertEqual(denied['blockers'][0]['code'], 'ACCEPTED_COMPLETION_UNVERIFIED')
                finally:
                    receipt.with_suffix('.missing').rename(receipt)
                with patch.object(PersonalCoordinator, '_run', side_effect=AssertionError('COMPLETE is terminal')) as local:
                    recovered = self.ok('resume', '--reviewed', approval, '--authorize-execution', status='REPORT_PROPOSED')
                local.assert_not_called()
                self.assertTrue(recovered['controller']['proposal'])
                self.assertEqual(recovered['result']['completion'], digest(json.loads(accepted_bytes)))
                self.assertEqual(calls, [])
                first = self.ok('report-preview', status='REPORT_PROPOSED')
                self.assertEqual(recovered['approval'], first['approval'])
                receipt.rename(receipt.with_suffix('.missing'))
                try:
                    result, code = self.command('report-preview')
                    self.assertNotEqual(code, 0, result)
                    result, code = self.command('report', '--reviewed', first['approval'], '--authorize-report', *self.effect)
                    self.assertNotEqual(code, 0, result)
                    self.assertFalse(any(m == 'POST' for m, _ in calls))
                finally:
                    receipt.with_suffix('.missing').rename(receipt)
                calls.clear(); started = time.monotonic()
                proposed = self.ok('report-preview', status='REPORT_PROPOSED')
                self.assertEqual(calls, [])
                binding = f.http.credential_binding
                try:
                    f.http.credential_binding = 'f' * 64
                    refused, code = self.command('report', '--reviewed', proposed['approval'], '--authorize-report', *self.effect)
                    self.assertNotEqual(code, 0, refused)
                    self.assertFalse(any(m == 'POST' for m, _ in calls))
                finally:
                    f.http.credential_binding = binding
                calls.clear(); started = time.monotonic()
                advance = self.ok('advance-preview', *options, status='ADVANCE_PROPOSED')
                window = load_state(f.personal.directory).plan['window']
                self.assertEqual(window['expires_at'] - window['issued_at'], 3600)
                f.now = window['issued_at'] + 902  # Same delay as the expired 600 s control.
                close = PersonalCoordinator.close_task_clock; closure_losses = []
                def interrupted_close(coordinator):
                    owner = getattr(coordinator, 'product', None)
                    row = owner.report_record() if isinstance(owner, PersonalReport) else None
                    if row is not None and row['after'] is not None and not closure_losses:
                        closure_losses.append(coordinator)
                        from adp.errors import ADPError
                        raise ADPError('Controlled closure interruption after settled REPORT')
                    return close(coordinator)
                with patch.object(PersonalCoordinator, 'close_task_clock', interrupted_close):
                    result = self.ok('advance', *options, '--reviewed', advance['approval'],
                        '--authorize-execution', status='REPORTED')
                self.assertEqual(len(closure_losses), 1)
                self.assertEqual((result['controller']['dispatch'], result['controller']['stop']), ('DISPATCHED', 'STOPPED'))
                self.assertEqual(result['effect_evidence']['delivery'], 'PRESENT')
                self.assertEqual(result['native_evidence']['source'], 'GITHUB_COMMENT_READBACK')
                self.assertEqual(result['product_acceptance'], 'OPERATOR_CONFIRMED_CURRENT_PROJECT_ACCEPTANCE')
                self.assertEqual(sum(m == 'POST' for m, _ in calls), 1)
                report_calls = list(calls); report_seconds = time.monotonic() - started
                self.assertEqual([m for m, _ in report_calls], ['GET', 'POST', 'GET', 'GET'])
                self.assertTrue(report_calls[2][1].endswith('/issues/comments/500'))
                self.ok('report-status', status='REPORTED')
                before_replay = len(calls)
                replay = self.ok('report', '--reviewed', proposed['approval'], '--reconcile-only',
                    '--authorize-memory-write', status='REPORTED')
                self.assertEqual(replay['result']['action'], result['action'])
                self.assertEqual(replay['result']['native_evidence']['source'], 'RETAINED_VERIFIED_COMMENT')
                self.assertEqual(replay['result']['accounting'], 'ALREADY_RECONCILED')
                self.assertEqual(len(calls), before_replay)
                print('ACCEPTED_REPORT_HTTP', json.dumps({'calls': report_calls,
                    'total': len(report_calls), 'post': 1, 'wall_seconds': report_seconds}), flush=True)
        finally:
            parked.rename(feature); gv(f.store, 'update-ref', ref, source)
            gv(f.a, 'checkout', primary_ref.removeprefix('refs/heads/'))
            if old_governance is None:governance.unlink()
            else:governance.write_bytes(old_governance)
        self.assertEqual(receipt.read_bytes(), accepted_bytes)
        self.assertEqual(f.c.workers.records(), workers)
        current = f.c.memory.observation()['tasks'][key(f.c.task_id)]
        self.assertEqual({k:v for k,v in current.items() if k != 'execution_clock'},
            {k:v for k,v in task.items() if k != 'execution_clock'})
        self.assertEqual(len(f.all_comments), 1)
        report = PersonalReport(f.c, transport=f.http); row = report.report_record()
        self.assertEqual(row['comment']['id'], 500)
        self.assertEqual(row['observation']['reference'], result['reference'])
        # Ordinary NEXT still performs its existing current-source/policy/acceptance qualification.
        f.synchronize(f.all_pulls[0]['merge_commit_sha'])
        identity = next(i for i, original in f.c.track.originals.items() if original.issue.number == 1)
        self.assertEqual(f.c.track.audit_accepted(identity, transport=f.http, runtime=f.runtime), json.loads(accepted_bytes))
        path = report.report_path
        retained = path.read_bytes()
        response = report.journal._response_path(row['action'])
        response_bytes = response.read_bytes()
        claim = report.forge._claim_path(row['action'])
        claim_bytes = claim.read_bytes()
        conflicting_response = json.loads(response_bytes)
        self.assertTrue(conflicting_response['response']['acknowledged'])
        self.assertTrue(conflicting_response['stop']['confirmed'])
        conflicting_response['stop'].update(confirmed=False, request_timely=False, operation_timely=False)
        conflicting_stop = json.dumps(conflicting_response).encode()
        missing_after = json.dumps({**row, 'after': None}).encode()
        self.assertIsNotNone(row['after'])
        state = f.c.memory.inspect()
        execution = state['state']['execution']
        action = execution['actions'][row['action']]
        self.assertEqual((action['status'], action['observation']['status']), ('OBSERVED', 'PRESENT'))
        self.assertEqual(execution['publications'][row['action']], {'action': row['action'],
            'body_digest': digest(row['view']['body']), 'reference': action['observation']['reference']})
        self.assertIsNone(f.c.track.next_record())
        effects = deepcopy(f.http.effects)
        witnesses = {path: retained, response: response_bytes, claim: claim_bytes, receipt: accepted_bytes}
        next_scope = ('--next-issue', '2', '--path', 'product', '--feature-branch', 'work/issue-2', '--no-github-ci')
        next_previews = (
            ('next-preview', (*next_scope, '--seconds', '3600')),
            ('advance-preview', ('--allow-operation', 'NEXT', '--stop-after', 'NEXT',
                '--authorize-memory-write', *next_scope, '--next-seconds', '3600')),
        )
        handoff = self.ok('status', '--for-operation', 'handoff', status='PREVIEW')
        calls.clear()
        with patch.object(f.http, 'request', counted):
            for label, changes, blocker in (
                    ('missing receipt', {path: None}, 'REPORT_RECEIPT_MISSING'),
                    ('malformed receipt', {path: b'{'}, 'REPORT_RECEIPT_UNVERIFIED'),
                    ('foreign action', {path: json.dumps({**row, 'action': '0' * 64}).encode()}, 'REPORT_RECEIPT_UNVERIFIED'),
                    ('conflicting stop', {response: conflicting_stop}, 'REPORT_RECEIPT_UNVERIFIED'),
                    ('missing target', {path: missing_after}, 'REPORT_RECEIPT_UNVERIFIED'),
                    ('missing target and conflicting stop', {path: missing_after, response: conflicting_stop},
                        'REPORT_RECEIPT_UNVERIFIED')):
                with self.subTest(damage=label):
                    try:
                        for witness, content in changes.items():
                            if content is None:
                                witness.unlink()
                            else:
                                witness.write_bytes(content)
                                witness.chmod(0o600)
                        if response in changes or changes.get(path) == missing_after:
                            # Before canonical publication, the original projection can still be pending.
                            pending = deepcopy(state)
                            del pending['state']['execution']['publications'][row['action']]
                            pending_row = report.report_record(_observed=pending)
                            self.assertEqual(pending_row['action'], row['action'])
                            if changes.get(path) == missing_after:
                                self.assertIsNone(pending_row['after'])
                        discovery_calls = len(f.transport.calls)
                        for verb, operands in (
                                ('report-status', ()), ('report-preview', ()), ('advance-preview', options),
                                ('report', ('--reviewed', proposed['approval'], '--authorize-report', *self.effect)),
                                ('advance', (*options, '--reviewed', advance['approval'], '--authorize-execution')),
                                ('handoff', ('--reviewed', handoff['approval'], '--authorize-execution')),
                                ('advance-preview', ('--allow-operation', 'NEXT', '--stop-after', 'NEXT')),
                                *next_previews):
                            refused, code = self.command(verb, *operands)
                            self.assertEqual((code, refused['status']), (4, 'BLOCKED'), refused)
                            self.assertEqual(refused['blockers'][0]['code'], blocker)
                            self.assertIsNone(refused['approval'])
                            self.assertIsNone(refused.get('setup_approval'))
                            evidence = refused['result']
                            self.assertEqual((evidence['action'], evidence['canonical_status'], evidence['accounting']),
                                (row['action'], 'OBSERVED', 'RECORDED'))
                            self.assertEqual(evidence['effect_evidence']['delivery'], 'PRESENT')
                            self.assertEqual(evidence['publication_recording'], 'RECORDED')
                            self.assertEqual((evidence['retry'], evidence['subsequent_operations']),
                                ('NOT_AUTHORIZED', 'NOT_AUTHORIZED'))
                            self.assertEqual((refused['controller']['dispatch'], refused['controller']['stop']),
                                ('DISPATCHED', 'STOPPED'))
                            self.assertFalse(refused['controller']['proposal'])
                            self.assertEqual(evidence['product_acceptance'], 'OPERATOR_CONFIRMED_CURRENT_PROJECT_ACCEPTANCE')
                            self.assertEqual(evidence['current_verification'], 'UNKNOWN')
                            self.assertEqual(refused['controller']['next_step'], 'RESTORE_EXACT_REPORT_EVIDENCE')
                        self.assertEqual(len(f.transport.calls), discovery_calls)
                        with self.assertRaisesRegex(ADPError, 'Restore the exact'):
                            f.c.track.audit_accepted(identity, transport=f.http, runtime=f.runtime)
                        self.assertIsNone(f.c.track.next_record())
                        for witness, content in {**witnesses, **changes}.items():
                            self.assertEqual(witness.read_bytes() if witness.exists() else None, content)
                    finally:
                        for witness in changes:
                            witness.write_bytes(witnesses[witness])
                            witness.chmod(0o600)
            self.assertEqual(calls, [])
            self.assertEqual(f.c.memory.inspect(), state)
            for witness, conflict in ((claim, b'{}'), (response, json.dumps(
                    {**json.loads(response_bytes), 'owner': '0' * 64}).encode())):
                original_witness = witness.read_bytes()
                try:
                    witness.write_bytes(conflict)
                    blocked, code = self.command('report-status')
                    self.assertEqual((blocked['status'], code), ('BLOCKED', 4))
                    self.assertEqual(blocked['blockers'][0]['code'], 'REPORT_RECEIPT_UNVERIFIED')
                    self.assertEqual(blocked['result']['effect_evidence']['delivery'], 'PRESENT')
                    self.assertEqual(calls, [])
                finally:
                    witness.write_bytes(original_witness)
            response.unlink()
            try:
                self.assertEqual(f.c.track.audit_accepted(identity, transport=f.http, runtime=f.runtime), json.loads(accepted_bytes))
                calls.clear()
                missing = self.ok('report-status', status='REPORTED')['result']
                self.assertEqual(missing['effect_evidence']['attempt_stop'], 'STOPPED')
                self.assertEqual([m for m, _ in calls], ['GET'])
            finally:
                response.write_bytes(response_bytes)
                response.chmod(0o600)
            # Lose proof after directory resolution. Composed NEXT can now refuse
            # before discovery. Direct NEXT checks settlement after its current plan.
            from adp.personal_track_cli import next_choices
            def lost_after_choices(*args, **kwargs):
                choices = next_choices(*args, **kwargs)
                path.unlink()
                return choices
            for verb, operands in next_previews:
                calls.clear()
                discovery_calls = len(f.transport.calls)
                try:
                    with patch('adp.personal_track_cli.next_choices', lost_after_choices):
                        refused, code = self.command(verb, *operands)
                    self.assertEqual((code, refused['blockers'][0]['code']), (4, 'REPORT_RECEIPT_MISSING'))
                    self.assertIsNone(refused['approval'])
                    self.assertFalse(refused['controller']['proposal'])
                    if verb == 'advance-preview':
                        self.assertEqual(len(f.transport.calls), discovery_calls)
                    else:
                        self.assertGreater(len(f.transport.calls), discovery_calls)
                    self.assertEqual(calls, [])
                finally:
                    path.write_bytes(retained)
                    path.chmod(0o600)
            # Composed NEXT also binds the receipt after its subsequent track observation.
            track_status = PersonalTrack.status
            def lost_after_track(track, *args, **kwargs):
                result = track_status(track, *args, **kwargs)
                path.unlink()
                return result
            calls.clear()
            try:
                with patch.object(PersonalTrack, 'status', lost_after_track):
                    verb, operands = next_previews[1]
                    refused, code = self.command(verb, *operands)
                self.assertEqual((code, refused['blockers'][0]['code']), (4, 'REPORT_RECEIPT_MISSING'))
                self.assertIsNone(refused['approval'])
                self.assertEqual([pair for pair in calls if '/issues/comments/' in pair[1]],
                    [('GET', f.prefix + '/issues/comments/500')])
            finally:
                path.write_bytes(retained)
                path.chmod(0o600)
            calls.clear()
            verified = self.ok('report-status', status='REPORTED')['result']
            self.assertEqual(verified['native_evidence']['verification'], 'EXACT')
            self.assertEqual(verified['product_acceptance'], 'OPERATOR_CONFIRMED_CURRENT_PROJECT_ACCEPTANCE')
            self.assertEqual([m for m, _ in calls], ['GET'])
            calls.clear()
            discovery_calls = len(f.transport.calls)
            with patch.dict(f.all_comments[0], body=f.all_comments[0]['body'] + ' extra'):
                mismatch, code = self.command('report-status')
                self.assertEqual((mismatch['status'], code), ('BLOCKED', 4))
                self.assertEqual(mismatch['blockers'][0]['code'], 'REPORT_COMMENT_UNVERIFIED')
                self.assertEqual(mismatch['controller']['next_step'], 'RECONCILE_ORIGINAL_REPORT')
                self.assertFalse(mismatch['controller']['proposal'])
                self.assertIsNone(mismatch['approval'])
                self.assertEqual((mismatch['controller']['dispatch'], mismatch['controller']['stop']), ('DISPATCHED', 'STOPPED'))
                refused = mismatch['result']
                self.assertEqual((refused['action'], refused['accounting'], refused['publication_recording'],
                    refused['current_verification']), (row['action'], 'RECORDED', 'RECORDED', 'UNKNOWN'))
                self.assertEqual(refused['effect_evidence']['delivery'], 'PRESENT')
                self.assertEqual(calls, [('GET', f.prefix + '/issues/comments/500')])
                self.assertEqual(len(f.transport.calls), discovery_calls)
                self.assertEqual({witness: witness.read_bytes() for witness in witnesses}, witnesses)
                self.assertEqual(f.c.memory.inspect(), state)
                for verb, operands in next_previews:
                    calls.clear()
                    refused, code = self.command(verb, *operands)
                    self.assertEqual((code, refused['blockers'][0]['code']), (4, 'REPORT_COMMENT_UNVERIFIED'))
                    self.assertIsNone(refused['approval'])
                    self.assertFalse(refused['controller']['proposal'])
                    self.assertEqual(calls, [('GET', f.prefix + '/issues/comments/500')])
            detail = f.prefix + '/issues/comments/500'
            def withheld(method, target, body, **kwargs):
                if target == detail:
                    calls.append((method, target))
                    raise NetworkTransportError('Controlled stopped request with unavailable native comment')
                return counted(method, target, body, **kwargs)
            with patch.object(f.http, 'request', withheld):
                for verb, operands in (('report-status', ()), *next_previews):
                    calls.clear()
                    refused, code = self.command(verb, *operands)
                    self.assertEqual((code, refused['blockers'][0]['code']), (4, 'REPORT_COMMENT_UNVERIFIED'))
                    self.assertIsNone(refused['approval'])
                    self.assertEqual(calls, [('GET', detail)])
            # Make the original canonical head move after the actual comment read.
            observe = PersonalReport.observed_report
            with ExitStack() as fault:
                def changed_head(owner, *args, **kwargs):
                    native = observe(owner, *args, **kwargs)
                    fault.enter_context(patch.object(owner.c.memory, '_head',
                        return_value=json.loads(accepted_bytes)['checkpoint']))
                    return native
                fault.enter_context(patch.object(PersonalReport, 'observed_report', changed_head))
                calls.clear()
                refused, code = self.command('report-status')
                self.assertEqual((code, refused['blockers'][0]['code']), (4, 'REPORT_OBSERVATION_INCOHERENT'))
                self.assertEqual(refused['result']['current_verification'], 'UNKNOWN')
                self.assertIsNone(refused['approval'])
                self.assertEqual(calls, [('GET', f.prefix + '/issues/comments/500')])
            calls.clear()
            restored = self.ok('report-status', status='REPORTED')['result']
            self.assertEqual(restored, verified)
            self.assertEqual(f.c.memory.inspect(), state)
            restored_preview = self.ok('report-preview', status='REPORT_PROPOSED')
            self.assertEqual(restored_preview['approval'], proposed['approval'])
            self.assertEqual([m for m, _ in calls], ['GET'])
        self.assertEqual({witness: witness.read_bytes() for witness in witnesses}, witnesses)
        # A valid recoverable preview accounts for its own bounded preparation.
        after_preview = f.c.memory.inspect()['state']
        self.assertEqual(after_preview['execution'], execution)
        self.assertEqual(after_preview['progress_guard'], state['state']['progress_guard'])
        self.assertEqual(f.http.effects, effects)
        self.assertIsNone(f.c.track.next_record())
        self.assertEqual(receipt.read_bytes(), accepted_bytes)
        self.assertEqual(len(f.all_comments), 1)
        options = ('--next-issue', '2', '--path', 'product', '--feature-branch', 'work/issue-2',
            '--no-github-ci', '--seconds', '1800')
        next_proposal = self.ok('next-preview', *options, status='NEXT_PROPOSED')
        enrolled = self.ok('next', *options, '--reviewed', next_proposal['approval'],
            '--setup-approved', next_proposal['setup_approval'], '--authorize-memory-write',
            status='NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
        self.assertEqual((enrolled['controller']['proposal'], enrolled['controller']['next_step']),
            (False, 'REVIEW_RUN_PREVIEW'))

    def test_legacy_settled_failed_report_keeps_material_and_admits_one_successor(self):
        self.accepted(); f = self.f
        # Retain the pre-H8 view shape using real accepted Product operands.
        # No Git history dependency: shallow/archived qualification uses the same legacy schema.
        from adp.personal_product import ASSENT, ENVELOPE
        from adp.personal_publication import WARRANT
        product = f.product
        legacy_fields = {'facts': product.facts(), 'method': None, 'title': None,
            'review_binding': product.local(genuine=False), 'original_observation': product.original(),
            'administration': digest(f.c.record()['feature_administration']), 'policy_assent': ASSENT,
            'administrative_quiescence_warrant': WARRANT, 'merge_envelope': ENVELOPE}
        legacy = PersonalReport(f.c, transport=f.http)
        f.http.authorize_write = legacy.write_authorized
        proposal = legacy.report_preview()
        view = {**proposal['result'], **legacy_fields}
        proposal['approval'] = legacy.token(view, f.http.credential_binding, durable=True)
        legacy.save_report({'view': view, 'approval': proposal['approval'], 'binding': f.http.credential_binding,
            'action': legacy.report_key(), 'requirement': None, 'reservation': None, 'observation': None,
            'before': data(f.c.contract_issue()), 'after': None, 'comment': None})
        with patch.object(f.http, 'request', side_effect=AssertionError('Local intent has no native observation')):
            result, code = self.command('report-status')
            self.assertEqual((result['status'], code), ('REPORT_INTENT_UNADMITTED', 4))
            self.assertEqual((result['controller']['dispatch'], result['controller']['stop']), ('NOT_DISPATCHED', 'NOT_STARTED'))
            self.assertEqual(self.ok('report-preview', status='REPORT_PROPOSED')['approval'], proposal['approval'])
        link = f.personal.state / 'track-link.json'
        preparation = f.personal.state / 'prepared-track.json'
        options = ('--allow-operation', 'REPORT', '--stop-after', 'REPORT', *self.effect)
        probes = (('status', ('--for-operation', 'resume')), ('report-status', ()), ('advance-preview', options))
        execution = f.c.memory.observation()['state']['execution']
        self.assertNotIn('completion', (execution.get('personal_grant') or {}).get('subject', {}))
        self.assertFalse(any(action['operation'] == 'REPORT' for action in execution['actions'].values()))
        with withheld(preparation), withheld(link):
            self.assert_terminal_refusal_without_work(self.command, *probes)
        request = f.http.request
        def stopped(method, path, body, **kwargs):
            if method == 'POST' and path.endswith('/comments'):
                nonlaunch()
            return request(method, path, body, **kwargs)
        with patch.object(f.http, 'request', stopped):
            result = legacy.report(reviewed=proposal['approval'], authorized=True,
                authorize_memory=True, assume_quiescence=True, confirm_rules=True)
        self.assertEqual(result['status'], 'NETWORK_ATTEMPT_STOPPED')
        clock_before = deepcopy(self.clock())
        old_intent = deepcopy(legacy.report_record()); old_action = deepcopy(legacy.journal.effect_row(old_intent['action']))
        old_native = {p: p.read_bytes() for p in legacy.service.effect_path(old_intent['action']).rglob('*') if p.is_file()}
        receipt = self.receipt(); accepted_bytes = receipt.read_bytes(); workers = deepcopy(f.c.workers.records())
        self.assertEqual(old_action['status'], 'SUBMITTED')
        self.assertEqual((result['facts']['dispatch'], result['facts']['stop'], result['facts']['effect'], result['facts']['outcome']),
            ('DISPATCHED', 'STOPPED', 'ABSENT', 'ERROR'))
        execution = f.c.memory.observation()['state']['execution']
        self.assertNotIn('completion', (execution.get('personal_grant') or {}).get('subject', {}))
        with withheld(preparation), withheld(legacy.report_path), withheld(link):
            self.assert_terminal_refusal_without_work(self.command, *probes)
        with self.forbid_requalification(), patch.object(f.http, 'request', side_effect=AssertionError('Settled negative replay has no HTTP')):
            for _ in range(2):
                result, code = self.command('report', '--reviewed', proposal['approval'],
                    '--reconcile-only', '--authorize-memory-write')
                self.assertEqual((code, result['status']), (4, 'NETWORK_ATTEMPT_STOPPED'), result)
        with self.forbid_requalification():
            f.http.authorize_write = self.write_authorized
            self.ok('report', '--reviewed', proposal['approval'], '--authorize-report', *self.effect, status='REPORTED')
        report = PersonalReport(f.c, transport=f.http); new = report.report_record()
        self.assertEqual((new['view'], new['approval'], new['binding']),
            (old_intent['view'], old_intent['approval'], old_intent['binding']))
        self.assertEqual(report.journal.effect_row(old_intent['action']), old_action)
        current = report.journal.effect_row(new['action'])
        self.assertEqual(current['effect']['logical_step'], old_action['effect']['logical_step'])
        self.assertEqual(current['effect']['predecessor'], old_intent['reservation']['token'])
        saved = report.journal.inspect()['state']['progress_guard']['requirements'][new['requirement']]['last']
        self.assertEqual(saved['settlement']['lineage']['ordinal'], 2)
        self.assertEqual({p: p.read_bytes() for p in old_native}, old_native)
        self.assertEqual(receipt.read_bytes(), accepted_bytes); self.assertEqual(f.c.workers.records(), workers)
        self.assertEqual(len(f.all_comments), 1)
        clock_after = self.clock()
        self.assertEqual((clock_after['allowance_ms'], clock_after.get('reset')), (clock_before['allowance_ms'], clock_before.get('reset')))
        self.assertGreaterEqual(clock_after['charged_ms'], clock_before['charged_ms'])

    def test_unknown_report_keeps_original_attempt_and_never_blindly_posts_again(self):
        self.accepted(); f = self.f
        receipt = self.receipt(); accepted_bytes = receipt.read_bytes()
        workers = deepcopy(f.c.workers.records()); before = deepcopy(self.clock())
        proposal = self.ok('report-preview', status='REPORT_PROPOSED')
        advance_options = ('--allow-operation', 'REPORT', '--stop-after', 'REPORT', *self.effect)
        advance = self.ok('advance-preview', *advance_options, status='ADVANCE_PROPOSED')
        f.http.report_loss = 'before'
        from adp.network_http import NetworkTransportError
        request = f.http.request
        def lose_response(method, path, body, **kwargs):
            try:
                return request(method, path, body, **kwargs)
            except NetworkTransportError as error:
                self.assertEqual((method, path), ('POST', f.prefix + '/issues/1/comments'))
                error.reason = 'RESPONSE_UNVERIFIED'
                raise
        def report_command(verb, *options):
            with self.forbid_requalification():
                return self.command(verb, *options)
        with patch.object(f.http, 'request', lose_response):
            result, code = report_command('report', '--reviewed', proposal['approval'], '--authorize-report', *self.effect)
            self.assertNotEqual(code, 0, result)
            cause = result['blockers'][0]['cause']
            self.assertEqual((cause['reason'], cause['method'], cause['route_category'], cause['stop_disposition']),
                ('RESPONSE_UNVERIFIED', 'POST', 'COMMENT', 'CONFIRMED'))
            report = PersonalReport(f.c, transport=f.http); row = report.report_record()
            action = deepcopy(report.journal.effect_row(row['action']))
            facts = report.journal.effect_prior(row['action'], report.guard)
            self.assertEqual(action['status'], 'SUBMITTED')
            self.assertIsNone(action['observation'])
            self.assertEqual((facts['dispatch'], facts['stop'], facts['effect']), ('DISPATCHED', 'STOPPED', 'UNKNOWN'))
            observed = f.c.memory.observation()
            task = observed['tasks'][key(f.c.task_id)]
            closed = deepcopy(task['execution_clock'])
            self.assertIsNone(closed['open'])
            self.assertFalse(report.guard.settled_action(action))
            state_with_live_work = deepcopy(observed['state'])
            requirements = state_with_live_work['progress_guard']['requirements']
            other = next(r for rid, r in requirements.items() if rid != row['requirement'] and task['key'] in r['tasks'])
            other['active'] = deepcopy(requirements[row['requirement']]['active'])
            with self.assertRaisesRegex(ADPError, 'Active Guard work'):
                report.guard._clock_quiescent(state_with_live_work, task, stopped_report=row['action'])
            remaining = report.guard.remaining(observed['state'], task)['task_ms']
            with patch('time.monotonic', return_value=time.monotonic() + 2):
                # The first sample follows two idle seconds without a command.
                self.assertEqual(self.clock()['charged_ms'], closed['charged_ms'])
                self.assertEqual(report.guard.remaining(observed['state'], task)['task_ms'], remaining)
                for _ in range(2):
                    self.reopen()
                    status = self.ok('status', status='ENROLLED')
                    self.assertEqual(status['result']['remaining']['task_ms'], remaining)
                    result, code = report_command('report', '--reviewed', proposal['approval'],
                        '--authorize-report', *self.effect)
                    self.assertNotEqual(code, 0, result)
                    current = f.c.memory.observation()
                    self.assertEqual(report.journal.effect_row(row['action']), action)
                    self.assertEqual(report.journal.effect_prior(row['action'], report.guard), facts)
                    self.assertEqual(current['state']['owner'], observed['state']['owner'])
                    self.assertEqual(current['state']['progress_guard'], observed['state']['progress_guard'])
                    self.assertIsNone(self.clock()['open'])
                    self.assertEqual(self.clock()['charged_ms'], closed['charged_ms'])
                refused, code = report_command('advance-preview', *advance_options)
                self.assertEqual((code, refused['blockers'][0]['code']), (4, 'EFFECT_UNRECONCILED'))
                with patch.object(f.http, 'credential_binding', 'f' * 64):
                    denied, code = report_command('advance', *advance_options, '--reviewed', advance['approval'],
                        '--authorize-execution')
                self.assertEqual((code, denied['status']), (4, 'BLOCKED'))
                self.assertIn('Retained REPORT credential changed', self.rejections[-1][2])
                refused, code = report_command('advance', *advance_options, '--reviewed', advance['approval'],
                    '--authorize-execution')
                self.assertEqual((code, refused['blockers'][0]['code']), (4, 'EFFECT_UNRECONCILED'))
                self.assertEqual(report.journal.effect_row(row['action']), action)
                self.assertEqual(self.clock()['charged_ms'], closed['charged_ms'])
            at = [time.monotonic()]
            reads = []
            def timed_read(method, path, body, **kwargs):
                self.assertEqual(method, 'GET')
                self.assertIsNotNone(self.clock()['open'])
                reads.append(path)
                at[0] += 1
                return lose_response(method, path, body, **kwargs)
            with patch('time.monotonic', side_effect=lambda: at[0]), patch.object(f.http, 'request', timed_read):
                result, code = report_command('report', '--reviewed', proposal['approval'], '--reconcile-only',
                    '--authorize-memory-write')
            self.assertNotEqual(code, 0, result)
            self.assertTrue(reads)
            self.assertIsNone(self.clock()['open'])
            self.assertEqual(self.clock()['charged_ms'], closed['charged_ms'] + 1000 * len(reads))
            self.assertEqual(report.journal.effect_prior(row['action'], report.guard), facts)
            handoff = self.ok('status', '--for-operation', 'handoff', status='PREVIEW')
            blocked, code = self.command('handoff', '--reviewed', handoff['approval'], '--authorize-execution')
            self.assertEqual((code, blocked['status']), (4, 'BLOCKED'))
            self.assertIn('Reconcile canonical external effects', self.rejections[-1][2])
            blocked, code = self.command('task-time-preview')
            self.assertEqual((code, blocked['status']), (4, 'BLOCKED'))
            self.assertTrue(f.c.memory.observation()['local_owner'])
        self.assertEqual(len([r for r in f.http.effects if r[0] == 'POST' and r[1].endswith('/comments')]), 1)
        self.assertEqual(f.all_comments, [])
        self.assertEqual(receipt.read_bytes(), accepted_bytes)
        self.assertEqual(f.c.workers.records(), workers)
        f.synchronize(f.all_pulls[0]['merge_commit_sha'])
        result, code = self.command('next-preview', '--next-issue', '2', '--path', 'product',
            '--feature-branch', 'work/issue-2', '--no-github-ci', '--seconds', '1800')
        self.assertNotEqual(code, 0, result)
        self.assertEqual(report.journal.effect_row(row['action']), action)
        f.now = f.personal.plan['window']['expires_at']
        with patch.object(f.http, 'request', wraps=f.http.request) as calls:
            result, code = self.command('report-preview')
            self.assertEqual((code, result['blockers'][0]['code']), (4, 'EFFECT_UNRECONCILED'))
            self.assertEqual(result['result']['effect_evidence']['delivery'], 'UNKNOWN')
            self.assertEqual(result['result']['effect_evidence']['attempt_stop'], 'STOPPED')
            self.assertIsNone(result['approval'])
            calls.assert_not_called()
        after = self.clock()
        self.assertEqual((after['allowance_ms'], after.get('reset')), (before['allowance_ms'], before.get('reset')))
        self.assertGreaterEqual(after['charged_ms'], before['charged_ms'])

    def test_report_keeps_first_timed_out_native_comment_readback(self):
        self.report_readback_deadlines(later_stop_unconfirmed=False)

    def test_report_keeps_delivery_and_first_readback_when_later_stop_is_unconfirmed(self):
        self.report_readback_deadlines(later_stop_unconfirmed=True)

    def report_readback_deadlines(self, *, later_stop_unconfirmed):
        from adp.execution_ports import UnconfirmedValidation
        from adp.network_http import validation_stopped
        self.accepted(); f = self.f
        receipt = self.receipt(); accepted_bytes = receipt.read_bytes()
        workers = deepcopy(f.c.workers.records())
        proposal = self.ok('report-preview', status='REPORT_PROPOSED')
        original = f.http.request
        calls, reads, markers, native_receipts = [], [], [], []

        def verify_stop(path, subject, pid):
            receipt = validation_stopped(path, subject, pid)
            if later_stop_unconfirmed and len(reads) == 2 and path.name == 'http-stop.json':
                # The fixture contains the child and withholds confirmation from this caller.
                raise UnconfirmedValidation('validation:' + subject, str(path.parent))
            return receipt

        def request(method, path, body, **kwargs):
            budget, row = current_budget(), current_request()
            calls.append((method, path, row['ordinal']))
            if method == 'GET' and path.startswith(f.prefix + '/issues/comments/'):
                comment, = f.all_comments
                self.assertEqual(path, f.prefix + '/issues/comments/' + str(comment['id']))
                self.assertLess(budget.started + row['deadline_seconds'], budget.end)
                marker = f.base / ('offline-comment-read-' + str(row['ordinal']))
                reads.append(row); markers.append(marker)
                native = PersonalReportTransport(f.product.target, runtime_settings=f.http.runtime_settings)
                owner = next(o for o in reversed(self.owners) if isinstance(o, PersonalReport))
                directory = owner.service._request_directory
                try:
                    with patch('adp.network_http.validation_stopped', verify_stop):
                        return controlled_request_deadline(native, method, path, body, marker=marker, timeout='http', **kwargs)
                finally:
                    native_receipts.append(native_request_facts(directory))
            return original(method, path, body, **kwargs)

        with self.forbid_requalification(), patch.object(f.http, 'request', request):
            result, code = self.command('report', '--reviewed', proposal['approval'], '--authorize-report', *self.effect)
        report = PersonalReport(f.c, transport=f.http)
        row = report.report_record()
        action = report.journal.effect_row(row['action'])
        facts = report.journal.effect_prior(row['action'], report.guard)
        diagnostic = result['runtime_diagnostics']['last_operation']
        terminal = diagnostic['terminal_cause']
        print('REPORT_READBACK_DEADLINE', json.dumps({'calls': calls, 'readbacks': reads, 'terminal': terminal,
            'blocker': result['blockers'][0], 'stops': diagnostic['stop_observations'],
            'settlement': (result['result'] or {}).get('status'), 'later_stop_unconfirmed': later_stop_unconfirmed,
            'accounting': (result['result'] or {}).get('task_accounting'), 'comments': len(f.all_comments),
            'attempt_stop': facts['stop'], 'delivery': facts['effect']}), flush=True)

        self.assertEqual((code, result['status']), (4, 'BLOCKED'))
        self.assertEqual([m for m, _, _ in calls], ['GET', 'POST', 'GET', 'GET'])
        self.assertEqual(len(f.all_comments), 1)
        first, second = reads
        self.assertLess(calls[1][2], first['ordinal'])
        self.assertLess(first['ordinal'], second['ordinal'])
        self.assertTrue(all(marker.is_file() for marker in markers))
        self.assertEqual(len(native_receipts), 2)
        for intent, stop in native_receipts:
            self.assertGreater(intent['pid'], 0)
            self.assertIs(stop['capture']['cli_started'], True)
        for read in reads:
            self.assertEqual((read['method'], read['route_category'], read['http_stage']),
                ('GET', 'COMMENT', 'http.supervisor_launched'))
        confirmed_reads = [first] if later_stop_unconfirmed else reads
        for read in confirmed_reads:
            self.assertEqual((read['http_client'], read['stop_disposition']), ('STARTED', 'CONFIRMED'))
            self.assertIn('http.stop_confirmed', [event['stage'] for event in read['events']])
            self.assertIn('REQUEST_DEADLINE_EXHAUSTED', [event.get('reason') for event in read['events']])
        cause = result['blockers'][0]['cause']
        self.assertEqual(cause, terminal)
        self.assertEqual((cause['reason'], cause['request_ordinal'], cause['method'], cause['route_category'],
            cause['http_client'], cause['stop_disposition']),
            ('REQUEST_DEADLINE_EXHAUSTED', first['ordinal'], 'GET', 'COMMENT', 'STARTED', 'CONFIRMED'))
        self.assertGreater(cause['operation_remaining_seconds'], 0)
        self.assertLessEqual(cause['request_remaining_seconds'], 0)
        self.assertAlmostEqual(cause['deadline_seconds'], first['deadline_seconds'], places=3)
        self.assertEqual(result['result']['task_accounting'], 'UNCONFIRMED')
        if later_stop_unconfirmed:
            self.assertEqual(second['stop_disposition'], 'UNCONFIRMED')
            self.assertEqual(cause['additional_stop'], 'UNCONFIRMED')
            self.assertTrue(report.service.unconfirmed_contexts())
            self.assertEqual(result['result']['effect_evidence'],
                {'delivery': 'UNKNOWN', 'attempt_stop': 'STOPPED', 'next_decision': 'RECONCILE_ORIGINAL_REPORT'})
        else:
            self.assertEqual((result['result']['status'], result['result']['product_acceptance']),
                ('NETWORK_UNRESOLVED', 'OPERATOR_CONFIRMED_CURRENT_PROJECT_ACCEPTANCE'))
            self.assertEqual(result['result']['facts'], facts)
        self.assertEqual((facts['stop'], facts['effect']), ('STOPPED', 'UNKNOWN'))
        self.assertEqual(action['status'], 'SUBMITTED')
        self.assertIsNone(action['observation'])
        self.assertEqual((row['observation'], row['comment'], row['after']), (None, None, None))
        self.assertEqual(receipt.read_bytes(), accepted_bytes)
        self.assertEqual(f.c.workers.records(), workers)
        self.assertNotIn('PRIVATE_FIXTURE_CREDENTIAL', json.dumps(result))
        f.synchronize(f.all_pulls[0]['merge_commit_sha'])
        blocked, code = self.command('next-preview', '--next-issue', '2', '--path', 'product',
            '--feature-branch', 'work/issue-2', '--no-github-ci', '--seconds', '1800')
        self.assertEqual((code, blocked['approval']), (4, None))
        self.assertEqual(report.journal.effect_row(row['action']), action)
        self.assertEqual(len(f.all_comments), 1)

    def test_exhausted_allowance_retains_factual_failure_without_new_admission(self):
        from adp.execution_memory import invocation_lock
        self.accepted(); f = self.f
        proposal = self.ok('report-preview', status='REPORT_PROPOSED')
        request = f.http.request
        def stopped(method, path, body, **kwargs):
            if method == 'POST' and path.endswith('/comments'):
                nonlaunch()
            return request(method, path, body, **kwargs)
        with patch.object(f.http, 'request', stopped):
            result, code = self.command('report', '--reviewed', proposal['approval'], '--authorize-report', *self.effect)
        self.assertEqual((code, result['status']), (4, 'NETWORK_ATTEMPT_STOPPED'), result)
        report = PersonalReport(f.c, transport=f.http)
        at = [time.monotonic()]
        with patch('time.monotonic', side_effect=lambda: at[0]), invocation_lock(f.c.memory.control, memory=f.c.memory):
            f.c.prepare_task_clock()
            clock = self.clock()
            at[0] = (clock['open']['started_ms'] + clock['allowance_ms'] - clock['charged_ms'] + 1000) / 1000
            f.c.close_task_clock()
        before = deepcopy(self.clock()); actions = deepcopy(f.c.memory.observation()['state']['execution']['actions'])
        retained = report.report_path.read_bytes()
        self.assertGreater(before['charged_ms'], before['allowance_ms'])
        with self.forbid_requalification(), patch.object(f.http, 'request', side_effect=AssertionError('No allowance for HTTP')):
            result, code = self.command('report', '--reviewed', proposal['approval'],
                '--reconcile-only', '--authorize-memory-write')
            self.assertEqual((code, result['status']), (4, 'NETWORK_ATTEMPT_STOPPED'), result)
            result, code = self.command('report', '--reviewed', proposal['approval'], '--authorize-report', *self.effect)
            self.assertNotEqual(code, 0, result)
        self.assertEqual(self.clock(), before)
        self.assertEqual(report.report_path.read_bytes(), retained)
        self.assertEqual(f.c.memory.observation()['state']['execution']['actions'], actions)
        self.assertEqual(f.all_comments, [])
