"""R1/R2/R4: ordinary general lifecycle consumers over real M1 and native effects."""
from copy import deepcopy
from dataclasses import replace
import json
import os
import unittest
from unittest.mock import patch

from adp.conductor import Conductor
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_memory import EffectReceiptError
from adp.github_product import GitHubProductForge
from adp.guard import ProgressGuard
from adp.guard_types import data
from adp.memory import Memory
from adp.network_git import GitHubCAS, GitHubGitExecutionPort
from adp.network_http import Response
from adp.policy_types import Operation, Request
from adp.product_flow import GitHubProductFlow
from adp.project_validation import ProjectValidation, ReportedEvidence, observation_subject, policy_subject
from adp.project_validation_types import EvidencePolicy, Phase, ProjectObservation, ProjectResult, RequiredCheck, ResultStatus
from adp.schema import key
import test_general_effect_corrections as native_effects


class GeneralLifecycleCorrections(unittest.TestCase):
    def fixture(self, *, post=False, maximum_observations=4, result_maximum_age=None):
        """Existing controlled forge and real Git/CAS, with explicit project reads."""
        f = native_effects.GeneralReportCorrection('runTest');f.setUp();self.addCleanup(f.doCleanups)
        # One original finite task window for this composed fixture. Individual
        # execution and native watchdogs retain their existing settings.
        self.assertNotIn('execution_clock', f.memory.observation()['tasks'][key(f.admission.task_id)])
        operands = {'allowance_ms':3600000}
        proof = f.authority.grant(purpose='task-clock/admit',
            subject=f.guard.clock_subject(f.admission.task_id, 'admit', operands))
        admitted = f.guard.task_clock(f.admission.task_id, 'admit', operands, proof)
        self.assertEqual((admitted['allowance_ms'], admitted['charged_ms'], admitted['open']), (3600000, 0, None))
        factory = f.projects['one'].policy_factory
        policy_at = f.now  # Expire CI observations without renewing exact M3 policy operands.
        def merge_capable(admission, safety):
            provider = factory(admission, safety);snapshot = provider.adapter.inspect()
            sources = []
            for old in provider.sources:
                current = replace(old, observed_at=policy_at, expires_at=policy_at + 300, evidence=None)
                current = replace(current, evidence=f.authority.grant(purpose='policy/operator',
                    subject=provider.source_subject(current, snapshot)))
                sources.append(current)
            provider.sources = tuple(sources)
            protections = []
            for old in provider.protections:
                current = replace(old, merge_allowed=True, merge_methods=('merge', 'squash'),
                    mergeable_methods=('merge', 'squash'), observed_at=policy_at, expires_at=policy_at + 300, evidence=None)
                current = replace(current, evidence=f.authority.grant(purpose='policy/protection',
                    subject=provider.protection_subject(current, snapshot)))
                protections.append(current)
            provider.protections = tuple(protections)
            return provider
        f.phases = (Phase.BEFORE_PR, Phase.AFTER_PR) if post else (Phase.BEFORE_PR,)
        f.native_status = {phase: ResultStatus.PASS for phase in f.phases}
        f.native_run = 'run:unchanged';f.native_unavailable = False
        f.reported_at = f.now;f.observed_queries = []
        def validation(provider, task):
            plan = provider.plan(task, Request(Operation.VALIDATE))
            checks = tuple(RequiredCheck('unit', 'project', 'fixture:project', phase) for phase in f.phases)
            policy = EvidencePolicy(plan.policy_digest, checks, f.now, f.now + 300,
                maximum_age=5, result_maximum_age=result_maximum_age)
            policy = replace(policy, evidence=f.authority.grant(purpose='project-validation/policy',
                subject=policy_subject(plan, policy)))
            def observe(query):
                f.observed_queries.append(data(query))
                if f.native_unavailable:raise OSError('Controlled unavailable native project observation')
                result = ProjectResult('unit', 'project', 'fixture:project', task.repository_id, task.revision,
                    f.native_run + ':' + str(query.request.phase), 'attempt:1', f.native_status[query.request.phase],
                    f.reported_at, provider_status='controlled-native-project')
                observation = ProjectObservation(digest(query), f.now, True, (result,))
                return replace(observation, evidence=f.authority.grant(purpose='project-validation/observation',
                    subject=observation_subject(query, observation)))
            return ProjectValidation(provider, task, policy, ReportedEvidence(observe), directory=f.validation_dir,
                protected_roots=(f.root, f.memory.directory), maximum_observations=maximum_observations,
                clock=lambda:f.now)
        f.validation = validation
        f.flow = GitHubProductFlow(f.conductor, f.scope, validation, f.delegation)
        f.projects['one'] = replace(f.projects['one'], product_flow=f.flow, policy_factory=merge_capable)
        f.conductor.projects = f.projects
        # ObjectServer proves uploads/CAS; ProductServer proves the actual merged
        # tree and ordered parents from that same disposable remote Git store.
        object_request, forge_request = f.objects.request, f.server.request
        def native_commit(method, path, body=None, **kw):
            if (method == 'GET' and '/git/commits/' in path and f.server.pulls
                    and path.endswith('/' + str(f.server.pulls[0].get('merge_commit_sha')))):
                return forge_request(method, path, body, **kw)
            return object_request(method, path, body, **kw)
        self.enterContext(patch.object(f.objects, 'request', native_commit))
        def actor_readback(method, path, body=None, **kw):
            try:return forge_request(method, path, body, **kw)
            finally:
                # The controlled provider attributes the actual merge even if
                # its response is lost after the disposable remote changes.
                if method == 'PUT' and f.server.pulls and f.server.pulls[0].get('merged'):
                    f.server.pulls[0]['merged_by'] = {'id':91}
        self.enterContext(patch.object(f.server, 'request', actor_readback))
        return f

    def ready(self, f):
        with patch.dict(os.environ, {'TZ':'UTC'}):f.review()
        self.assertEqual(f.flow.advance(f.admission, f.generation), 'VALIDATED')
        self.assertEqual(len(f.server.pulls), 1)
        self.assertTrue(f.server.pulls[0]['draft'])
        f.server.pulls[0]['draft'] = False  # Actual supported independent Ready transition.
        return deepcopy(f.conductor._task(f.admission)['review'])

    def cold(self, f):
        old = f.memory
        f.memory = Memory(old.directory, old.repository_id, ref=old.ref, author=old.author)
        f.guard = ProgressGuard(f.memory, authority=f.authority, clock=lambda:f.now)
        c = Conductor(f.memory, f.guard, f.readiness, f.runtime, f.authority, f.projects, clock=lambda:f.now)
        service = GitHubCAS(f.target, f.service.transport, clock=lambda:f.now)
        port = GitHubGitExecutionPort(f.port.config, service, c.journal)
        forge = GitHubProductForge(service, c.journal, f.authority);forge.actor_id = 91
        f.conductor, f.service, f.port, f.forge = c, service, port, forge
        f.flow = GitHubProductFlow(c, f.scope, f.validation, f.delegation)
        f.projects = dict(f.projects, one=replace(f.projects['one'], git_port=port, forge=forge, product_flow=f.flow))
        c.projects = f.projects
        return c

    def effects(self, f, operation):
        return {i:a for i,a in f.conductor.journal.inspect()['state']['execution']['actions'].items()
            if a['operation'] == operation}

    def refuse(self, f, operation, *, count=1):
        request = f.server.request;refused = []
        def denied(method, path, body=None, **kw):
            selected = method == 'PUT' if operation == Operation.MERGE else method == 'POST' and path.endswith('/comments')
            if selected and len(refused) < count:
                refused.append(path);native_effects.nonlaunch()
            return request(method, path, body, **kw)
        return patch.object(f.server, 'request', denied), refused

    def assert_complete(self, f, review, workers, pull, revision):
        self.assertEqual(f.memory.observation()['tasks'][key(f.admission.task_id)]['execution_clock']['allowance_ms'], 3600000)
        self.assertEqual(f.conductor._task(f.admission)['stage'], 'COMPLETE')
        self.assertEqual(f.conductor._task(f.admission)['review'], review)
        self.assertEqual(f.conductor._task(f.admission)['revision'], revision)
        self.assertEqual(f.runtime.dispatch_count, workers)
        self.assertEqual(len(f.server.pulls), 1);self.assertEqual(len(f.server.comments), 1)
        self.assertEqual(f.server.pulls[0]['id'], pull)
        self.assertEqual(f.server.pulls[0]['head']['sha'], revision)
        self.assertEqual(sum(m == 'PUT' for m,_,_ in f.server.calls), 1)
        self.assertEqual(sum(kind == 'ref' for kind,_ in f.objects.mutations), 1)

    def test_ready_pr_cold_resume_recovers_original_merge_nonlaunch_or_applied_lost_observation(self):
        for applied in (False, True):
            with self.subTest(applied=applied):
                f = self.fixture();review = self.ready(f)
                workers, pull, revision = f.runtime.dispatch_count, f.server.pulls[0]['id'], f.conductor._task(f.admission)['revision']
                original_creation = deepcopy(self.effects(f, Operation.PR))
                if applied:
                    retain = f.conductor.journal.retain_response
                    def lost_merge_response(identifier, expected, *args, **kwargs):
                        if expected['operation'] == Operation.MERGE:
                            raise EffectReceiptError('Controlled parent loss before merge response retention')
                        return retain(identifier, expected, *args, **kwargs)
                    with patch.object(f.conductor.journal, 'retain_response', lost_merge_response), self.assertRaises(EffectReceiptError):
                        f.flow.advance(f.admission, f.generation)
                else:
                    target, refused = self.refuse(f, Operation.MERGE)
                    with target, self.assertRaises((ADPError, OSError)):f.flow.advance(f.admission, f.generation)
                    self.assertEqual(len(refused), 1)
                original = deepcopy(self.effects(f, Operation.MERGE));self.assertEqual(len(original), 1)
                aid, row = next(iter(original.items()));token = row['effect']['permit']['token']
                if applied:
                    self.assertEqual(row['status'], 'SUBMITTED')
                    self.assertTrue(f.server.pulls[0]['merged'])
                    self.assertEqual(sum(m == 'PUT' for m,_,_ in f.server.calls), 1)
                    self.assertEqual(f.service._effect_record(aid)['final_request']['status'], 'STOPPED')
                    self.assertFalse(f.conductor.journal._response_path(aid).exists())
                facts = f.conductor.journal.effect_prior(aid, f.guard)
                self.assertEqual(facts['stop'], 'STOPPED')
                self.assertEqual(facts['effect'], 'UNKNOWN' if applied else 'ABSENT')
                if applied:
                    # A later native veto cannot erase this authentic applied
                    # mutation or turn its readback into new MERGE authority.
                    f.server.review_rows = [{'id':1, 'user':{'id':73}, 'state':'CHANGES_REQUESTED', 'commit_id':revision}]
                c = self.cold(f)
                authorize = f.flow.authorize_effect
                def no_merge_dispatch(admission, job, generation, provider, plan):
                    if applied and plan.request.operation == Operation.MERGE:
                        raise AssertionError('Applied MERGE reconciliation requested new dispatch authority')
                    return authorize(admission, job, generation, provider, plan)
                with patch.object(f.flow, 'authorize_effect', no_merge_dispatch):
                    result = c.resume((f.admission,), maximum_parallel=1, authorized=True)
                self.assertEqual(result['status'], 'COMPLETE', result)
                self.assert_complete(f, review, workers, pull, revision)
                self.assertEqual(self.effects(f, Operation.PR), original_creation)
                merged = self.effects(f, Operation.MERGE)
                self.assertEqual(len(merged), 1 if applied else 2)
                if applied:
                    self.assertEqual(merged[aid]['effect']['permit']['token'], token)
                    facts = c.journal.effect_prior(aid, f.guard)
                    self.assertEqual((facts['stop'], facts['effect']), ('STOPPED', 'PRESENT'))
                    self.assertFalse(c.journal._response_path(aid).exists())
                else:
                    self.assertEqual(merged[aid], row)
                    successor = next(a for i,a in merged.items() if i != aid)
                    self.assertEqual(successor['effect']['predecessor'], token)
                    self.assertEqual(successor['effect']['logical_step'], row['effect']['logical_step'])
                for current in merged.values():
                    state, _ = f.memory._read_ref(current['effect']['facts_checkpoint'])
                    settled = state['progress_guard']['requirements'][current['effect']['seed']['requirement']]['last']['settlement']
                    self.assertEqual(settled['lineage']['logical_step'], row['effect']['logical_step'])
                    self.assertEqual(settled['lineage']['ordinal'], 1 if current['effect']['predecessor'] is None else 2)

    def test_current_native_review_fence_on_cold_merge_successor(self):
        for mode in ('changes_requested', 'unavailable', 'incomplete'):
            with self.subTest(mode=mode):
                f = self.fixture();review = self.ready(f)
                workers, pull, revision = f.runtime.dispatch_count, f.server.pulls[0]['id'], f.conductor._task(f.admission)['revision']
                target, refused = self.refuse(f, Operation.MERGE)
                with target, self.assertRaises((ADPError, OSError)):f.flow.advance(f.admission, f.generation)
                self.assertEqual(len(refused), 1)
                first = deepcopy(self.effects(f, Operation.MERGE));self.assertEqual(len(first), 1)
                first_id, predecessor = next(iter(first.items()))
                original_creation = deepcopy(self.effects(f, Operation.PR))
                veto = {'id':1, 'user':{'id':73}, 'state':'CHANGES_REQUESTED', 'commit_id':revision}
                f.server.review_rows = [veto] if mode != 'incomplete' else [veto, deepcopy(veto)]
                request = f.server.request;blocked_reads = []
                def inventory(method, path, body=None, **kw):
                    if method == 'GET' and '/reviews?' in path:
                        blocked_reads.append(path)
                        if mode == 'unavailable':return Response(503, b'{}')
                    return request(method, path, body, **kw)
                c = self.cold(f)
                with patch.object(f.server, 'request', inventory):
                    result = c.resume((f.admission,), maximum_parallel=1, authorized=True)
                self.assertEqual(result['status'], 'STOPPED', result)
                reason = result['tasks'][f.admission.task_id]['reason']
                self.assertIn({'changes_requested':'Current project review requests changes',
                    'unavailable':'Required external observation is unavailable',
                    'incomplete':'Project review inventory incomplete'}[mode], reason)
                self.assertTrue(blocked_reads)
                negative = deepcopy(self.effects(f, Operation.MERGE));self.assertEqual(len(negative), 2)
                self.assertEqual(negative[first_id], predecessor)
                successor_id, successor = next((i,a) for i,a in negative.items() if i != first_id)
                self.assertEqual(successor['effect']['predecessor'], predecessor['effect']['permit']['token'])
                facts = c.journal.effect_prior(successor_id, f.guard)
                self.assertEqual((facts['dispatch'], facts['stop'], facts['effect']), ('NOT_DISPATCHED', 'NOT_STARTED', 'NONE'))
                self.assertEqual(sum(m == 'PUT' for m,_,_ in f.server.calls), 0)
                self.assertEqual(len(f.server.comments), 0)
                self.assertEqual(c._task(f.admission)['review'], review)
                self.assertEqual(f.runtime.dispatch_count, workers)
                self.assertEqual(self.effects(f, Operation.PR), original_creation)
                f.server.review_rows = [veto, {'id':2, 'user':{'id':73}, 'state':'APPROVED', 'commit_id':revision}]
                c = self.cold(f)
                result = c.resume((f.admission,), maximum_parallel=1, authorized=True)
                self.assertEqual(result['status'], 'COMPLETE', result)
                self.assert_complete(f, review, workers, pull, revision)
                rows = self.effects(f, Operation.MERGE);self.assertEqual(len(rows), 3)
                for identifier, original in negative.items():self.assertEqual(rows[identifier], original)
                selected = next(a for i,a in rows.items() if i not in negative)
                self.assertEqual(selected['effect']['predecessor'], successor['effect']['permit']['token'])
                state, _ = f.memory._read_ref(selected['effect']['facts_checkpoint'])
                settled = state['progress_guard']['requirements'][selected['effect']['seed']['requirement']]['last']['settlement']
                self.assertEqual(settled['lineage']['ordinal'], 3)

    def test_native_review_change_after_final_ready_read_blocks_initial_merge(self):
        f = self.fixture();review = self.ready(f)
        workers = f.runtime.dispatch_count
        read = f.forge.pull;changed = [];reviews = f.forge.reviews;inventories = []
        def current_reviews(*args, **kwargs):
            result = reviews(*args, **kwargs);inventories.append(deepcopy(result));return result
        def ready_read(*args, **kwargs):
            item = read(*args, **kwargs)
            if not changed and any(a['status'] == 'SUBMITTED' for a in self.effects(f, Operation.MERGE).values()):
                self.assertTrue(inventories, 'The first mutation validation must already have qualified native reviews')
                changed.append(True)
                f.server.review_rows = [{'id':1, 'user':{'id':73}, 'state':'CHANGES_REQUESTED',
                    'commit_id':f.conductor._task(f.admission)['revision']}]
            return item
        with patch.object(f.forge, 'pull', ready_read), patch.object(f.forge, 'reviews', current_reviews):
            with self.assertRaisesRegex(ADPError, 'Current project review requests changes'):
                f.flow.advance(f.admission, f.generation)
        self.assertEqual(changed, [True]);self.assertEqual(inventories[0], ())
        self.assertEqual(inventories[-1][0]['state'], 'CHANGES_REQUESTED')
        self.assertEqual(sum(m == 'PUT' for m,_,_ in f.server.calls), 0)
        self.assertEqual(len(f.server.comments), 0)
        self.assertEqual(f.runtime.dispatch_count, workers)
        self.assertEqual(f.conductor._task(f.admission)['review'], review)

    def test_bound_ready_pr_requires_original_claim_before_merge(self):
        f = self.fixture();review = self.ready(f)
        workers = f.runtime.dispatch_count
        creation = deepcopy(self.effects(f, Operation.PR))
        identifier = next(iter(creation))
        claim = f.forge._claim_path(identifier);original = claim.read_bytes()
        for missing in (True, False):
            if missing:claim.unlink()
            else:claim.write_bytes(b'{}')
            try:
                with self.assertRaises((ADPError, OSError)):f.flow.advance(f.admission, f.generation)
                self.assertEqual(self.effects(f, Operation.PR), creation)
                self.assertEqual(self.effects(f, Operation.MERGE), {})
                self.assertEqual(sum(m == 'PUT' for m,_,_ in f.server.calls), 0)
                self.assertEqual(f.runtime.dispatch_count, workers)
            finally:
                claim.write_bytes(original);claim.chmod(0o600)
        self.assertEqual(f.flow.advance(f.admission, f.generation), 'COMPLETE')
        self.assertEqual(f.conductor._task(f.admission)['review'], review)
        self.assertEqual((len(f.server.pulls), len(f.server.comments)), (1, 1))

    def test_report_unavailable_refresh_preserves_merge_then_cold_resume_finishes(self):
        f = self.fixture(maximum_observations=5);review = self.ready(f)
        target, refused = self.refuse(f, Operation.REPORT)
        with target, self.assertRaises((ADPError, OSError)):f.flow.advance(f.admission, f.generation)
        self.assertEqual(len(refused), 1)
        merged = f.flow._flow(f.admission)['merge_result']
        workers, pull, revision = f.runtime.dispatch_count, f.server.pulls[0]['id'], f.conductor._task(f.admission)['revision']
        f.now += 6;f.native_unavailable = True
        with self.assertRaises(ADPError):f.flow.advance(f.admission, f.generation)
        self.assertEqual(f.flow._flow(f.admission)['phase'], 'PENDING_VALIDATION')
        self.assertEqual(f.flow._flow(f.admission)['merge_result'], merged)
        self.assertEqual(f.conductor._task(f.admission)['review'], review)
        self.assertEqual(len(f.server.comments), 0)
        negative = deepcopy(self.effects(f, Operation.REPORT))
        self.assertEqual(len(negative), 2)
        f.native_unavailable = False
        c = self.cold(f)
        result = c.resume((f.admission,), maximum_parallel=1, authorized=True)
        self.assertEqual(result['status'], 'COMPLETE', result)
        self.assert_complete(f, review, workers, pull, revision)
        for identifier, original in negative.items():self.assertEqual(self.effects(f, Operation.REPORT)[identifier], original)
        self.assertEqual(len(self.effects(f, Operation.REPORT)), 3)

    def test_stale_same_material_ci_rebinds_final_merge_or_report_on_third_attempt(self):
        for operation in (Operation.MERGE, Operation.REPORT):
            with self.subTest(operation=operation):
                f = self.fixture();review = self.ready(f)
                workers, pull, revision = f.runtime.dispatch_count, f.server.pulls[0]['id'], f.conductor._task(f.admission)['revision']
                target, refused = self.refuse(f, operation, count=2)
                with target:
                    for _ in range(2):
                        with self.assertRaises((ADPError, OSError)):f.flow.advance(f.admission, f.generation)
                self.assertEqual(len(refused), 2)
                negative = deepcopy(self.effects(f, operation));self.assertEqual(len(negative), 2)
                before_queries = len(f.observed_queries);f.now += 6
                authorized = [];authorizer = f.projects['one'].policy_authorizer
                authorize = authorizer.authorize
                def exact_plan(plan, qualifications):
                    if plan.request.operation == operation:
                        self.assertEqual(plan.safety.memory_head, f.memory.observation()['checkpoint'])
                        authorized.append(plan)
                    return authorize(plan, qualifications)
                with patch.object(authorizer, 'authorize', exact_plan):
                    self.assertEqual(f.flow.advance(f.admission, f.generation), 'COMPLETE')
                self.assertTrue(authorized)
                self.assertEqual(len(f.observed_queries), before_queries + 1)
                self.assert_complete(f, review, workers, pull, revision)
                rows = self.effects(f, operation);self.assertEqual(len(rows), 3)
                for aid, old in negative.items():self.assertEqual(rows[aid], old)
                selected = next(a for aid,a in rows.items() if aid not in negative)
                self.assertEqual({a['plan_digest'] for a in rows.values()}, {selected['plan_digest']})
                original, _ = f.memory._read_ref(selected['effect']['facts_checkpoint'])
                item = original['progress_guard']['requirements'][selected['effect']['seed']['requirement']]
                self.assertEqual(item['last']['settlement']['lineage']['ordinal'], 3)
                receipts = [json.loads(p.read_bytes()) for p in f.validation_dir.glob('*.json')]
                self.assertEqual(max(r['observations'] for r in receipts), 4)

    def test_stale_refresh_refuses_changed_failed_unavailable_old_result_and_exhausted_observations(self):
        for mode in ('changed', 'failed', 'unavailable', 'old_result', 'observations'):
            with self.subTest(mode=mode):
                f = self.fixture(maximum_observations=3 if mode == 'observations' else 4,
                    result_maximum_age=5 if mode == 'old_result' else None)
                review = self.ready(f)
                target, refused = self.refuse(f, Operation.MERGE, count=2)
                with target:
                    for _ in range(2):
                        with self.assertRaises((ADPError, OSError)):f.flow.advance(f.admission, f.generation)
                self.assertEqual(len(refused), 2)
                before = deepcopy(self.effects(f, Operation.MERGE));workers = f.runtime.dispatch_count
                queries = len(f.observed_queries);f.now += 6
                if mode == 'changed':f.native_run = 'run:changed'
                if mode == 'failed':f.native_status[Phase.BEFORE_PR] = ResultStatus.FAIL
                if mode == 'unavailable':f.native_unavailable = True
                with self.assertRaises(ADPError):f.flow.advance(f.admission, f.generation)
                self.assertEqual(sum(m == 'PUT' for m,_,_ in f.server.calls), 0)
                self.assertEqual(len(f.server.comments), 0);self.assertEqual(len(f.server.pulls), 1)
                self.assertEqual(f.runtime.dispatch_count, workers)
                for aid, old in before.items():self.assertEqual(self.effects(f, Operation.MERGE)[aid], old)
                self.assertEqual(len(f.observed_queries), queries + (0 if mode == 'observations' else 1))
                if mode in ('unavailable', 'old_result', 'observations'):
                    self.assertEqual(f.conductor._task(f.admission)['review'], review)

    def test_stale_ci_cannot_admit_fourth_merge_attempt_or_consume_last_observation(self):
        f = self.fixture();review = self.ready(f)
        target, refused = self.refuse(f, Operation.MERGE, count=3)
        with target:
            for _ in range(3):
                with self.assertRaises((ADPError, OSError)):f.flow.advance(f.admission, f.generation)
        self.assertEqual(len(refused), 3)
        predecessors = deepcopy(self.effects(f, Operation.MERGE))
        self.assertEqual(len(predecessors), 3)
        tokens = {a['effect']['permit']['token'] for a in predecessors.values()}
        self.assertEqual(len(tokens), 3)
        queries, workers = len(f.observed_queries), f.runtime.dispatch_count
        f.now += 6
        with self.assertRaises(ADPError):f.flow.advance(f.admission, f.generation)
        rows = self.effects(f, Operation.MERGE)
        for aid, old in predecessors.items():self.assertEqual(rows[aid], old)
        admitted = [a for a in rows.values() if a.get('effect', {}).get('permit')]
        self.assertEqual({a['effect']['permit']['token'] for a in admitted}, tokens)
        ordinals = set()
        for action in admitted:
            state, _ = f.memory._read_ref(action['effect']['facts_checkpoint'])
            item = state['progress_guard']['requirements'][action['effect']['seed']['requirement']]
            ordinals.add(item['last']['settlement']['lineage']['ordinal'])
        self.assertEqual(ordinals, {1, 2, 3})
        self.assertEqual(len(f.observed_queries), queries)
        self.assertEqual(f.runtime.dispatch_count, workers)
        self.assertEqual(f.conductor._task(f.admission)['review'], review)
        self.assertEqual(sum(m == 'PUT' for m,_,_ in f.server.calls), 0)
        self.assertEqual((len(f.server.pulls), len(f.server.comments)), (1, 0))

    def test_first_pr_pending_and_unknown_retire_current_coordination_then_cold_poll(self):
        f = self.fixture(post=True, maximum_observations=8)
        f.native_status[Phase.AFTER_PR] = ResultStatus.PENDING
        with patch.dict(os.environ, {'TZ':'UTC'}):f.review()
        workers = f.runtime.dispatch_count
        identifier = f.conductor._requirement(f.admission)
        counters = deepcopy(f.guard._snapshot(f.admission.task_id, identifier)[2]['counters'])
        retired = [];retire = f.conductor.journal.retire_coordination
        parent = f.conductor._effect_parent;parents = []
        def current_parent(admission, job):
            result = parent(admission, job);parents.append(result);return result
        def once(task_id, assignment):
            before = f.conductor._task(f.admission)['jobs'][assignment]
            self.assertNotEqual(before['status'], 'COMPLETE', 'Already retired predecessor was checkpointed again')
            result = retire(task_id, assignment)
            retired.append((assignment, deepcopy(f.conductor._task(f.admission)['jobs'][assignment])))
            return result
        with patch.object(f.conductor, '_effect_parent', current_parent), patch.object(f.conductor.journal, 'retire_coordination', once):
            self.assertEqual(f.flow.advance(f.admission, f.generation), 'PENDING_VALIDATION')
        self.assertEqual(retired[-1][0], parents[-1])
        creation = deepcopy(self.effects(f, Operation.PR));self.assertEqual(len(creation), 1)
        self.assertEqual(len(f.server.pulls), 1)
        for status in (ResultStatus.UNKNOWN, ResultStatus.PENDING):
            c = self.cold(f);f.native_status[Phase.AFTER_PR] = status
            result = c.resume((f.admission,), maximum_parallel=1, authorized=True)
            self.assertEqual(result['tasks'][f.admission.task_id]['status'], 'PENDING_VALIDATION', result)
            observed = f.memory.observation();task = observed['state']['execution']['tasks'][key(f.admission.task_id)]
            self.assertTrue(all(j['status'] == 'COMPLETE' for j in task['jobs'].values()))
            self.assertTrue(all(a['status'] != 'pending' for a in observed['tasks'][key(f.admission.task_id)]['assignments'].values()))
            self.assertEqual(observed['tasks'][key(f.admission.task_id)]['execution_clock']['allowance_ms'], 3600000)
            self.assertIsNone(f.guard._snapshot(f.admission.task_id, identifier)[2]['active'])
            self.assertEqual(f.guard._snapshot(f.admission.task_id, identifier)[2]['counters'], counters)
            for aid, old in retired:self.assertEqual(task['jobs'][aid], old)
            self.assertEqual(self.effects(f, Operation.PR), creation)
            self.assertEqual(f.runtime.dispatch_count, workers)
            self.assertEqual((len(f.server.pulls), len(f.server.comments)), (1, 0))
        f.native_status[Phase.AFTER_PR] = ResultStatus.PASS
        self.assertEqual(f.flow.advance(f.admission, f.generation), 'VALIDATED')
        self.assertEqual(f.runtime.dispatch_count, workers)
