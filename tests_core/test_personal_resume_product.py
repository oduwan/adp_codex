"""Post-Product resume through the CLI; disposable Git and controlled native roles."""
from copy import deepcopy
import time
import unittest
from unittest.mock import patch

from adp.cli import parser
from adp.discovery_github import Response
from adp.discovery_schema import digest
from adp.git import git
from adp.network_http import Response as ProductResponse
from adp.personal_cli import run
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import LIMIT
from adp.schema import encode, key
from adp.storage import atomic
import adp.personal_continuation as continuation
from test_personal_hotfix_lifecycle import LifecycleCLI


class PostProductResumeTests(LifecycleCLI, unittest.TestCase):
    def command(self, verb, *extra):
        f = self.f
        family = getattr(self, 'family', 'codex')
        if family == 'codex':
            return super().command(verb, *extra)
        args = parser().parse_args([family, verb, *(['--personal'] if family == 'codex' else []),
            '--repo', str(f.a), '--remote', 'forge', '--directory', str(f.personal.directory), *extra])
        return run(args, transport=f.transport, runtime=f.runtime, clock=lambda: f.now,
            publication_transport=f.http)

    def link(self, pull, *, node_id=None, repository=None):
        f = self.f
        # Both supplied discovery and product GET ports must see the actual PRs.
        # Otherwise the unfixed plain coordinator stops at incomplete discovery
        # before reaching the ownership classification under test.
        f.transport.api.responses[f.prefix + '/pulls?state=all&sort=created&direction=asc&per_page=100&page=1'] = Response(200, f.all_pulls)
        for observed in f.all_pulls:
            f.transport.api.responses[f.prefix + '/pulls/' + str(observed['number'])] = Response(200, observed)
        f.transport.api.responses[f.prefix + '/issues/1/timeline?per_page=100&page=1'] = Response(200, [
            {'event': 'cross-referenced', 'source': {'issue': {
                'id': pull['id'], 'node_id': node_id or pull['node_id'], 'number': pull['number'],
                'url': pull['url'] if repository is None else
                    'https://api.github.com/repos/' + repository + '/pulls/' + str(pull['number']),
                'pull_request': {}}}}])

    def retained_product(self):
        self.reviewed()
        f = self.f
        self.link(f.all_pulls[0])
        product = f.product.record()
        self.assertEqual(len(f.all_pulls), 1)
        self.assertEqual(product['execution'][-1]['phase'], 'COMPLETE')
        self.assertEqual(product['execution'][-1]['result']['verdict']['outcome'], 'PASS')
        self.assertTrue(product['execution'][-1]['result']['verdict']['approved'])
        self.assertEqual(len(f.c.workers.records()), 5)
        self.assertTrue(all(w['phase'] == 'ACCOUNTED' and w['observation']['stopped']
            for w in f.c.workers.records()))
        action = product['intents'][0]['action']
        self.assertEqual(f.c.memory.observation()['state']['execution']['actions'][action]['status'], 'OBSERVED')
        self.assertIsNone(self.clock()['open'])
        return product

    def test_missing_current_review_pointer_refuses_without_local_resume(self):
        product = self.retained_product()
        f = self.f
        path = f.product.path
        original = path.read_bytes()
        workers = deepcopy(f.c.workers.records())
        current = product['execution'][-1]
        self.assertEqual(current['reservation']['request_id'], product['review'])
        self.assertEqual(current['view']['revision'], f.c.revision())
        changed = encode({**product, 'review': None}, LIMIT)
        before = f.c.memory.observation()
        effects, requests = deepcopy(f.http.effects), len(f.requests)
        terms = ('--for-operation', 'resume', '--seconds', '3600')

        def refuse(*commands):
            grant = deepcopy(f.c.memory.observation()['state']['execution']['personal_grant'])
            atomic(path, changed)
            try:
                self.reopen()
                for verb, operands in commands:
                    result, code = self.command(verb, *operands)
                    self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                    self.assertEqual(result['blockers'][0]['code'], 'PRODUCT_REVIEW_UNVERIFIED', result)
                    self.assertIsNone(result.get('approval'))
                    self.assertEqual(path.read_bytes(), changed)
                    self.assertEqual(f.c.memory.observation()['state']['execution']['personal_grant'], grant)
            finally:
                atomic(path, original)
            self.reopen()

        with (patch.object(PersonalCoordinator, '_run', side_effect=AssertionError('No ordinary engineering resume')) as local,
              patch.object(PersonalCoordinator, 'original_approval', side_effect=AssertionError('No local qualification')) as qualification,
              patch.object(f.runtime, 'dispatch', side_effect=AssertionError('No replacement Worker')) as dispatch):
            for family in ('codex', 'personal'):
                with self.subTest(family=family):
                    self.family = family
                    f.now = f.personal.plan['window']['expires_at'] + 1
                    consent = self.ok('status', *terms, status='CONTINUATION_PROPOSED')
                    apply = ('--reviewed', consent['approval'], '--authorize-execution')
                    refuse(('status', terms), ('resume', apply))
                    decision = self.ok('resume', *apply, status='CONTINUATION_AUTHORIZED')
                    execution = ('--reviewed', decision['result']['execution_preview']['approval'], '--authorize-execution')
                    refuse(('resume', execution))
                    charged = self.clock()['charged_ms']
                    restored = self.ok('resume', *execution, status='PR_DRAFT')
                    self.assertEqual(restored['controller']['next_step'], 'ASSESS_EXACT_MERGE')
                    self.reopen()
                    self.assertIsNone(self.clock()['open'])
                    self.assertGreaterEqual(self.clock()['charged_ms'], charged)
        local.assert_not_called()
        qualification.assert_not_called()
        dispatch.assert_not_called()
        after = f.c.memory.observation()
        task = key(f.c.task_id)
        self.assertEqual({k: v for k, v in after['tasks'][task].items() if k != 'execution_clock'},
                         {k: v for k, v in before['tasks'][task].items() if k != 'execution_clock'})
        self.assertEqual(after['state']['progress_guard'], before['state']['progress_guard'])
        self.assertEqual(after['state']['execution']['actions'], before['state']['execution']['actions'])
        self.assertEqual((path.read_bytes(), f.c.workers.records(), len(f.requests), f.http.effects),
                         (original, workers, requests, effects))
        self.assertEqual(len(f.all_pulls), 1)

    def test_expired_consent_after_pr_and_product_pass_resumes_without_repeating_work(self):
        product = self.retained_product()
        f = self.f
        workers = deepcopy(f.c.workers.records())
        before = f.c.memory.observation()
        original_clock = deepcopy(self.clock())
        remaining = original_clock['allowance_ms'] - original_clock['charged_ms']
        old_workers = [w for w in workers if w['purpose'] != 'product']
        self.assertEqual(f.personal.grant['subject']['workers'], digest(old_workers))
        self.assertNotEqual(f.personal.grant['subject']['workers'], digest(workers))
        charged = self.clock()['charged_ms']
        files = {path: path.read_bytes() for path in (
            f.personal.directory / 'personal.json', f.c.path, f.product.path,
            *(f.personal.state / 'workers').glob('*.json'), *(f.personal.state / 'runtime').glob('*'))
            if path.is_file()}
        effects, requests = deepcopy(f.http.effects), len(f.requests)
        with patch.object(f.runtime, 'dispatch', side_effect=AssertionError('Completed Workers must be retained')):
            f.now = f.personal.plan['window']['expires_at'] + 10000
            p = self.ok('status', '--for-operation', 'resume', status='PREVIEW')
            # The retained grant predates Product PASS. Routing must expose the
            # authentic owned PR, then preserve the existing material-change gate.
            with patch.object(continuation, 'require', wraps=continuation.require) as checks:
                result, code = self.command('resume', '--reviewed', p['approval'], '--authorize-execution')
            self.assertEqual((code, result['status']), (4, 'BLOCKED'), result['blockers'])
            self.assertTrue(any(call.args == (False, 'Continuation material changed; obtain the new decision')
                for call in checks.call_args_list), result['blockers'])
            for family in ('codex', 'personal'):
                with self.subTest(family=family):
                    self.family = family
                    f.now = f.personal.plan['window']['expires_at'] + 10000
                    charged = self.clock()['charged_ms']
                    # Closed task timing survives both wall and monotonic idle time.
                    at = time.monotonic() + 20000
                    with patch('time.monotonic', return_value=at):
                        p = self.ok('status', '--for-operation', 'resume', '--seconds', '3600',
                            status='CONTINUATION_PROPOSED')
                        self.assertEqual(self.clock()['charged_ms'], charged)
                    self.assertTrue(p['approval'].startswith('pc2.'))
                    authorized = self.ok('resume', '--reviewed', p['approval'], '--authorize-execution',
                        status='CONTINUATION_AUTHORIZED')
                    grant = f.c.memory.observation()['state']['execution']['personal_grant']
                    self.assertEqual(grant['subject']['workers'], digest(workers))
                    p = authorized['result']['execution_preview']
                    self.assertTrue(p['approval'].startswith('personal-run:'))
                    self.assertIsNotNone(self.clock()['waiting'])
                    refused, code = self.command('resume', '--reviewed', p['approval'])
                    self.assertEqual((code, refused['status']), (4, 'BLOCKED'), refused)
                    with patch.object(PersonalCoordinator, '_run', side_effect=AssertionError('No local runner after Product PASS')) as local:
                        result = self.ok('resume', '--reviewed', p['approval'], '--authorize-execution', status='PR_DRAFT')
                    local.assert_not_called()
                    self.assertEqual(result['controller']['next_step'], 'ASSESS_EXACT_MERGE')
                    self.assertEqual(result['result']['product_acceptance'], 'NOT_ASSESSED')
                    self.reopen()
                    self.assertIsNone(self.clock()['open'])
                    self.assertIsNone(self.clock()['waiting'])
                    self.assertEqual(self.clock()['allowance_ms'], 3600000)
                    self.assertEqual(self.clock().get('reset'), original_clock.get('reset'))
                    self.assertGreaterEqual(self.clock()['charged_ms'], charged)
                    charged = self.clock()['charged_ms']
                    self.assertGreater(f.personal.plan['window']['expires_at'], f.now)
                    status = self.ok('status', status='ENROLLED')
                    self.assertEqual(status['result']['product_review']['execution_completion'], 'COMPLETE')
                    current_remaining = self.clock()['allowance_ms'] - self.clock()['charged_ms']
                    self.assertEqual(status['result']['remaining']['task_ms'], current_remaining)
                    self.assertLessEqual(current_remaining, remaining)
                    remaining = current_remaining
        after = f.c.memory.observation()
        git(f.c.memory.store, 'merge-base', '--is-ancestor', before['checkpoint'], after['checkpoint'])
        self.assertEqual(f.c.memory._read_ref(before['checkpoint']), (before['state'], before['tasks']))
        self.assertEqual(after['state']['owner'], before['state']['owner'])
        self.assertEqual(after['state']['generation'], before['state']['generation'])
        self.assertEqual(after['state']['execution']['actions'], before['state']['execution']['actions'])
        self.assertEqual(after['state']['progress_guard'], before['state']['progress_guard'])
        task = key(f.c.task_id)
        self.assertEqual({k: v for k, v in after['tasks'][task].items() if k != 'execution_clock'},
            {k: v for k, v in before['tasks'][task].items() if k != 'execution_clock'})
        self.assertEqual(f.product.record(), product)
        self.assertEqual(f.c.workers.records(), workers)
        self.assertEqual((f.http.effects, len(f.requests)), (effects, requests))
        self.assertEqual(len(f.all_pulls), 1)
        for path, raw in files.items():
            self.assertEqual(path.read_bytes(), raw, str(path))
        # A native merge claim still needs the actual commit and ancestry.
        original_pull = f.all_pulls[0]
        missing = f.prefix + '/git/commits/' + 'f' * 40
        request = f.http.request
        merge_reads = []
        def absent_commit(method, path, body, **kwargs):
            if method == 'GET' and path == missing:
                merge_reads.append(path)
                return ProductResponse(404, b'{}')
            return request(method, path, body, **kwargs)
        with (
            patch.dict(original_pull, merged=True, state='closed', draft=False, merged_by={'id': 91},
                       merge_commit_sha='f' * 40),
            patch.object(f.http, 'request', absent_commit),
            patch.object(PersonalCoordinator, '_run', side_effect=AssertionError('No local fallback for a merge claim')),
        ):
            proposal = self.ok('status', '--for-operation', 'resume', status='PREVIEW')
            refused, code = self.command('resume', '--reviewed', proposal['approval'], '--authorize-execution')
        self.assertEqual((code, refused['status']), (4, 'BLOCKED'), refused)
        self.assertEqual(merge_reads, [missing])
        self.assertEqual(f.c.memory.observation()['state']['execution']['actions'], before['state']['execution']['actions'])
        self.assertFalse(any(f.c.track.root.joinpath('accepted').glob('*.json')))
        # Reuse the same genuine stopped fixture to challenge admission without
        # repeating its five native participants for each negative condition.
        f.now = f.personal.plan['window']['expires_at'] + 10000
        conflicting = {**deepcopy(original_pull), 'id': 9876, 'node_id': 'PR_other', 'number': 9876,
            'url': 'https://api.github.com' + f.prefix + '/pulls/9876'}
        f.all_pulls.append(conflicting)
        with patch.object(f.runtime, 'dispatch', side_effect=AssertionError('Conflicting admission cannot dispatch')):
            for kind in ('foreign', 'conflicting', 'unverified', 'unobserved'):
                with self.subTest(kind=kind):
                    self.link(conflicting if kind == 'conflicting' else original_pull,
                        node_id='PR_unverified' if kind == 'unverified' else None,
                        repository='foreign/project' if kind == 'foreign' else None)
                    if kind == 'unobserved':
                        # Explicit negative fixture: the original PR is no longer settled.
                        with f.c.memory.transaction():
                            head, state, tasks = f.c.memory._start()
                            action = state['execution']['actions'][f.product.record()['intents'][0]['action']]
                            action.update(status='SUBMITTED', observation=None)
                            f.c.memory._checkpoint(head, state, tasks)
                    grant = deepcopy(f.c.memory.observation()['state']['execution']['personal_grant'])
                    p = self.ok('status', '--for-operation', 'resume', status='PREVIEW')
                    result, code = self.command('resume', '--reviewed', p['approval'], '--authorize-execution')
                    self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
                    if kind == 'conflicting':
                        self.assertEqual(result['blockers'][0]['code'], 'ACTIVE_PR_RECONCILIATION_REQUIRED')
                    self.assertEqual(f.c.memory.observation()['state']['execution']['personal_grant'], grant)
        self.assertEqual(f.c.workers.records(), workers)
        self.assertEqual((f.http.effects, len(f.requests)), (effects, requests))


if __name__ == '__main__':
    unittest.main()
