"""Explicit Code replanning over disposable M1/M2 and synthetic stopped files.

No live enrollment, model process, network effect or historical pilot is used.
"""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.extend((str(Path(__file__).resolve().parents[1] / 'tests'),
                 str(Path(__file__).resolve().parents[1] / 'tests_m7')))
from adp.cli import parser
from adp.codex_runtime import CodexExecRuntime
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.personal_cli import run as cli_run
from adp.personal_product_review import ProductCoordinator
from adp.personal_runner import AdvanceSelection, PersonalCoordinator
from adp.personal_storage import PersonalBlocked
from adp.schema import encode, key
from adp.storage import atomic, temporary_slot
from test_config import run, snapshot
import test_general_unlaunched as unlaunched
import test_personal_advance as finite
import test_personal_execution as execution

NATIVE_OBSERVE = CodexExecRuntime.observe


def delivery_claim(worker):
    return {'schema_version': 1, **worker['assignment'], 'result': {
        'outcome': 'PASS', 'summary': 'Controlled conflicting child delivery', 'evidence': ['fixture:conflict']}}


def retire_code(test, fixture, invoke):
    authorize = fixture.c.authorize_worker
    held = {}

    def timeout(worker):
        if worker['purpose'] == 'code':
            held['id'] = worker['request']['id']
            raise PersonalBlocked('REQUEST_DEADLINE_EXHAUSTED', 'Controlled admission read timeout')
        return authorize(worker)

    with patch.object(fixture.c, 'authorize_worker', side_effect=timeout), test.assertRaises(PersonalBlocked) as refused:
        invoke()
    test.assertEqual(refused.exception.reason, 'REQUEST_DEADLINE_EXHAUSTED')
    worker = fixture.c.worker(held['id'])
    test.assertEqual((worker['phase'], worker['observation']), ('RETIRED', None))
    test.assertTrue(fixture.c.workers.settled(worker))
    test.assertFalse(any(request.id == held['id'] for request in fixture.requests))
    return worker


class CodeReplanTests(unittest.TestCase):
    def fixture(self):
        f = execution.PersonalExecutionTests('runTest')
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.choices = replace(f.choices, github_ci=False, seconds=3600)
        f.enroll()
        unlaunched.GeneralUnlaunchedTests.native_results(self, f)
        return f

    @staticmethod
    def invoke(f, predecessor=None, *, token=None):
        options = {} if predecessor is None else {'replan_code': predecessor}
        if token is None:
            _, token = f.c.invocation(**options)
        return f.c.run(reviewed=token, authorized=True, **options)

    def retired(self):
        f = self.fixture()
        worker = retire_code(self, f, lambda: self.invoke(f))
        self.assertEqual(len(f.requests), 3)
        self.assertEqual(f.c.record()['phase'], 'CODE')
        return f, worker

    def test_routine_resume_requires_explicit_code_replan(self):
        f, worker = self.retired()
        before, count = f.c.memory.inspect(), len(f.requests)
        with self.assertRaises(ADPError) as refused:
            self.invoke(f)
        self.assertEqual(getattr(refused.exception, 'reason', None), 'CODE_REPLAN_REQUIRED')
        self.assertIn(worker['request']['id'], str(refused.exception))
        self.assertEqual((f.c.memory.inspect(), len(f.requests)), (before, count))

    def test_explicit_replan_preserves_retirement_exact_sha_and_cold_review(self):
        f, worker = self.retired()
        identifier = worker['request']['id']
        before, files = f.c.memory.inspect(), snapshot(f.base)
        view, token = f.c.invocation(replan_code=identifier)
        self.assertEqual(view['replan_code'], {'request': identifier, 'worker': digest(worker),
            'settlement': worker['retirement']['settlement']})
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(snapshot(f.base), files)
        result = self.invoke(f, identifier, token=token)
        self.assertEqual(result['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(result['product_acceptance'], 'NOT_ACCEPTED')
        self.assertEqual(f.requests[-1].revision, worker['request']['revision'])
        self.assertNotEqual(f.requests[-1].id, identifier)
        self.assertEqual(len(f.requests), 4)
        self.assertEqual(len(f.c.workers.records()), 5)
        self.assertEqual(f.c.worker(identifier), worker)
        task = f.c.memory.inspect()['tasks'][key(f.c.task_id)]
        self.assertEqual(task['assignments'][worker['assignment']['assignment_id']]['status'], 'incomplete')
        self.assertEqual(task['assignments'][worker['assignment']['assignment_id']]['result'], None)
        f.c = PersonalCoordinator(f.personal, f.transport, None, runtime=f.runtime, clock=lambda: f.now)
        f.c.verify_draft()
        self.invoke(f)
        self.assertEqual(len(f.requests), 4)
        self.assertTrue(f.c.workers.settled(worker))

    def test_replan_requires_new_exact_consent(self):
        f, worker = self.retired()
        before = f.c.memory.inspect()
        _, ordinary = f.c.invocation()
        with self.assertRaises(ADPError):
            self.invoke(f, worker['request']['id'], token=ordinary)
        _, reviewed = f.c.invocation(replan_code=worker['request']['id'])
        with self.assertRaises(ADPError):
            self.invoke(f, token=reviewed)
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(len(f.requests), 3)

    def test_interrupted_replan_allocation_recovers_one_request_and_permit(self):
        f, worker = self.retired()
        identifier = worker['request']['id']
        save = f.c.workers.save

        def interrupted(row):
            if row['purpose'] == 'code' and 'code_replan' in row['context'] and row['phase'] == 'PREPARED':
                raise OSError('Controlled interruption after canonical permit allocation')
            return save(row)

        with patch.object(f.c.workers, 'save', side_effect=interrupted), self.assertRaises(OSError):
            self.invoke(f, identifier)
        child = next(w for w in f.c.workers.records() if 'code_replan' in w['context'])
        self.assertEqual((child['phase'], child['permit']), ('SEED', None))
        _, _, guard = f.c.guard._snapshot(f.c.task_id, child['requirement'])
        permit = deepcopy(guard['active'])
        self.assertEqual(permit['action']['hypothesis'], 'worker:' + child['request']['id'])
        f.c = PersonalCoordinator(f.personal, f.transport, None, runtime=f.runtime, clock=lambda: f.now)
        with patch.object(f.c.guard, 'begin', side_effect=AssertionError('Never allocate another permit')):
            result = self.invoke(f, identifier)
        self.assertEqual(result['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(len(f.requests), 4)
        self.assertEqual(f.requests[-1].id, child['request']['id'])
        self.assertEqual(len(f.c.workers.records()), 5)
        self.assertEqual(f.c.worker(child['request']['id'])['permit']['token'], permit['id'])
        self.assertEqual(f.c.worker(identifier), worker)

    def child_delivery_at_admission(self, interrupted):
        f, predecessor = self.retired()
        authorize = f.c.authorize_worker
        held = {}

        def claim(worker):
            if worker['purpose'] == 'code' and 'code_replan' in worker['context']:
                held['worker'] = deepcopy(worker)
                held['state'] = f.c.memory.inspect()
                path = f.c.memory.inbox / (key(worker['assignment']['assignment_id']) + '.json')
                if interrupted:
                    path = temporary_slot(path)
                    path.write_bytes(encode(delivery_claim(worker)))
                    path.chmod(0o600)
                else:
                    path = f.c.memory.deliver(delivery_claim(worker))
                held['path'], held['bytes'] = path, path.read_bytes()
            return authorize(worker)

        with patch.object(f.c, 'authorize_worker', side_effect=claim), self.assertRaises(ADPError):
            self.invoke(f, predecessor['request']['id'])
        self.assertEqual(len(f.requests), 3)  # No child dispatch despite native absence.
        child = held['worker']
        self.assertEqual(f.c.worker(child['request']['id']), child)
        self.assertEqual(f.c.memory.inspect()['checkpoint'], held['state']['checkpoint'])
        self.assertEqual(held['path'].read_bytes(), held['bytes'])
        self.assertFalse(f.runtime._path(child['request']['id']).exists())
        self.assertEqual(f.c.worker(predecessor['request']['id']), predecessor)

    def test_child_delivery_at_late_admission_blocks_dispatch(self):
        self.child_delivery_at_admission(False)

    def test_child_interrupted_delivery_at_late_admission_blocks_dispatch(self):
        self.child_delivery_at_admission(True)

    def test_source_contract_and_administration_drift_refuse(self):
        f, worker = self.retired()
        identifier = worker['request']['id']
        before = f.c.memory.inspect()
        product = f.personal.feature / 'product'
        original = product.read_text()
        product.write_text(original + 'unadmitted change')
        with self.assertRaises(ADPError):
            f.c.invocation(replan_code=identifier)
        product.write_text(original)
        current = deepcopy(f.c.record())
        changed = deepcopy(current)
        changed['contract']['body'] += ' Different current requirements.'
        # A controlled current-contract journal, never a changed retired record.
        f.c.save(changed)
        with self.assertRaises(ADPError):
            f.c.invocation(replan_code=identifier)
        f.c.save(current)
        run(f.personal.feature, 'config', 'user.name', 'Changed fixture identity')
        with self.assertRaises(ADPError):
            f.c.invocation(replan_code=identifier)
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(len(f.requests), 3)

    def test_native_unknown_or_conflicting_delivery_cannot_be_replanned(self):
        f, worker = self.retired()
        identifier = worker['request']['id']
        before = f.c.memory.inspect()
        f.runtime._save(identifier, {'host': f.runtime.host, 'request_digest': digest(worker['request']),
            'status': 'STARTING', 'pid': None, 'context': None, 'result': None, 'elapsed': 0, 'stopped': None})
        with self.assertRaises(ADPError):
            f.c.invocation(replan_code=identifier)
        f.runtime._path(identifier).unlink()  # Remove only this disposable injected receipt.
        path = f.c.memory.inbox / (key(worker['assignment']['assignment_id']) + '.json')
        claim = {'schema_version': 1, **worker['assignment'], 'result': {
            'outcome': 'PASS', 'summary': 'Controlled contradictory delivery', 'evidence': ['fixture:conflict']}}
        atomic(path, encode(claim), replace=False)
        with self.assertRaises(PersonalBlocked) as conflict:
            f.c.invocation(replan_code=identifier)
        self.assertEqual(conflict.exception.reason, 'WORKER_DELIVERY_RECONCILIATION_REQUIRED')
        self.assertEqual(path.read_bytes(), encode(claim))
        self.assertEqual(f.c.memory.inspect()['checkpoint'], before['checkpoint'])
        self.assertEqual(len(f.requests), 3)

    def test_shared_code_product_role_capacity_is_not_refilled(self):
        f, worker = self.retired()
        before = f.c.memory.inspect()
        # Isolate the shared-count consumer with a fully consumed decoded row
        # inventory. Authentic predecessor/source/settlement still use M1/M2;
        # these extra count operands are explicitly synthetic, not new requests.
        records = f.c.workers.records() + [{'purpose': 'product'} for _ in range(3)]
        with patch.object(f.c.workers, 'records', return_value=records), self.assertRaises(PersonalBlocked) as exhausted:
            f.c.invocation(replan_code=worker['request']['id'])
        self.assertEqual(exhausted.exception.reason, 'PERSONAL_ROLE_BUDGET_EXHAUSTED')
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(len(f.requests), 3)

    def test_original_guard_stops_further_infrastructure_replans(self):
        f, worker = self.retired()
        for _ in range(2):  # Fixed proof of the existing three-stall threshold.
            worker = retire_code(self, f, lambda: self.invoke(f, worker['request']['id']))
        before = f.c.memory.inspect()
        item = before['state']['progress_guard']['requirements'][worker['requirement']]
        self.assertEqual(item['counters']['stalls'], 3)
        self.assertIsNone(item['active'])
        with self.assertRaises(PersonalBlocked):
            f.c.invocation(replan_code=worker['request']['id'])
        self.assertEqual(f.c.memory.inspect(), before)
        self.assertEqual(len(f.requests), 3)

    def test_expired_or_foreign_owner_cannot_replan(self):
        f, worker = self.retired()
        before = f.c.memory.inspect()
        f.now = f.personal.plan['window']['expires_at'] + 1
        with self.assertRaises(ADPError):
            f.c.invocation(replan_code=worker['request']['id'])
        f.now = 1000
        owner = f.c.memory.control / 'owner.json'
        original = owner.read_bytes()
        import json
        changed = json.loads(original)
        changed['secret'] = 'f' * 64
        owner.write_text(json.dumps(changed))
        with self.assertRaises(ADPError):
            f.c.invocation(replan_code=worker['request']['id'])
        self.assertEqual(f.c.memory.inspect()['checkpoint'], before['checkpoint'])
        self.assertEqual(len(f.requests), 3)


class FiniteCodeReplanTests(finite.AdvanceFixture):
    def test_replanned_code_review_hands_off_to_exact_publication(self):
        self.choices = replace(self.choices, github_ci=False)
        selection = replace(self.start(), operations=('RUN', 'PUSH'), stop_after='PUSH', accept_native=False)
        patch.object(CodexExecRuntime, 'observe', NATIVE_OBSERVE).start()
        unlaunched.GeneralUnlaunchedTests.native_results(self, self)
        predecessor = retire_code(self, self, lambda: self.advance(selection))
        source = self.c.revision()
        selection = replace(selection, replan_code=predecessor['request']['id'])
        result = self.advance(selection)
        self.assertEqual(result['status'], 'PUBLISHED_UNACCEPTED')
        self.assertEqual([stage['stage'] for stage in result['stages']], ['RUN', 'PUSH'])
        self.assertEqual(self.c.revision(), source)
        self.assertEqual(self.c.worker(predecessor['request']['id']), predecessor)
        children = [w for w in self.c.workers.records() if 'code_replan' in w['context']]
        self.assertEqual(len(children), 1)
        self.assertEqual(children[0]['phase'], 'ACCOUNTED')
        self.assertTrue(children[0]['observation']['result']['approved'])
        self.assertEqual(len(self.requests), 4)
        published = self.personal.state / 'publication.json'
        import json
        self.assertEqual(json.loads(published.read_text())['view']['revision'], source)
        feature_ref = 'refs/heads/' + self.personal.plan['feature']['branch']
        self.assertEqual(self.http.server.refs()[feature_ref], source)
        updates = [row for kind, row in self.http.server.mutations if kind == 'ref']
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0]['beforeOid'], '0' * 40)

    def test_conflicting_child_delivery_blocks_finite_recovery(self):
        self.choices = replace(self.choices, github_ci=False)
        selection = replace(self.start(), operations=('RUN',), stop_after='RUN', accept_native=False)
        patch.object(CodexExecRuntime, 'observe', NATIVE_OBSERVE).start()
        unlaunched.GeneralUnlaunchedTests.native_results(self, self)
        predecessor = retire_code(self, self, lambda: self.advance(selection))
        selection = AdvanceSelection(('RUN',), stop_after='RUN', replan_code=predecessor['request']['id'])
        proposal = self.c.advance_preview(selection, transport=self.http)
        save = self.c.workers.save

        def interrupted(row):
            if row['purpose'] == 'code' and 'code_replan' in row['context'] and row['phase'] == 'PREPARED':
                raise OSError('Controlled interruption after child permit allocation')
            return save(row)

        with patch.object(self.c.workers, 'save', side_effect=interrupted), self.assertRaises(OSError):
            self.c.advance(selection, reviewed=proposal['approval'], authorized=True, transport=self.http)
        child = next(w for w in self.c.workers.records() if 'code_replan' in w['context'])
        self.assertEqual(child['phase'], 'SEED')
        before = self.c.memory.inspect()
        path = self.c.memory.deliver(delivery_claim(child))
        raw = path.read_bytes()
        self.c = ProductCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        with self.assertRaises(ADPError):
            proposal = self.c.advance_preview(selection, transport=self.http)
            self.c.advance(selection, reviewed=proposal['approval'], authorized=True, transport=self.http)
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(self.c.worker(child['request']['id']), child)
        self.assertEqual(self.c.worker(predecessor['request']['id']), predecessor)
        self.assertEqual(self.c.memory.inspect()['checkpoint'], before['checkpoint'])
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(self.http.effects, [])

    def test_both_cli_routes_bind_replan_and_stop_after_run(self):
        self.choices = replace(self.choices, github_ci=False)
        selection = replace(self.start(), operations=('RUN',), stop_after='RUN', accept_native=False)
        patch.object(CodexExecRuntime, 'observe', NATIVE_OBSERVE).start()
        unlaunched.GeneralUnlaunchedTests.native_results(self, self)
        worker = retire_code(self, self, lambda: self.advance(selection))
        before = self.c.memory.inspect()
        identifier = worker['request']['id']
        proposals = []
        for family in ('personal', 'codex'):
            words = [family, 'advance-preview', *(['--personal'] if family == 'codex' else []),
                '--repo', str(self.a), '--remote', 'forge', '--directory', str(self.personal.directory),
                '--allow-operation', 'RUN', '--stop-after', 'RUN', '--replan-code', identifier]
            report, status = cli_run(parser().parse_args(words), transport=self.transport,
                ci_transport=None, runtime=self.runtime, clock=lambda: self.now, publication_transport=self.http)
            self.assertEqual((status, report['status']), (0, 'ADVANCE_PROPOSED'))
            self.assertEqual(report['result']['selection']['replan_code'], identifier)
            self.assertEqual(report['result']['invocation']['replan_code']['request'], identifier)
            proposals.append(report)
        self.assertEqual(self.c.memory.inspect(), before)
        self.assertEqual(len(self.requests), 3)
        selected = AdvanceSelection(('RUN',), stop_after='RUN', replan_code=identifier)
        save = self.c.workers.save

        def interrupted(row):
            if row['purpose'] == 'code' and 'code_replan' in row['context'] and row['phase'] == 'PREPARED':
                raise OSError('Controlled interruption after original replan allocation')
            return save(row)

        with patch.object(self.c.workers, 'save', side_effect=interrupted), self.assertRaises(OSError):
            self.c.advance(selected, reviewed=proposals[-1]['approval'], authorized=True, transport=self.http)
        child = next(w for w in self.c.workers.records() if 'code_replan' in w['context'])
        self.assertEqual(child['phase'], 'SEED')
        self.c = ProductCoordinator(self.personal, self.transport, None, runtime=self.runtime, clock=lambda: self.now)
        proposal = self.c.advance_preview(selected, transport=self.http)
        with patch.object(self.c.guard, 'begin', side_effect=AssertionError('Never allocate another permit')):
            result = self.c.advance(selected, reviewed=proposal['approval'], authorized=True, transport=self.http)
        self.assertEqual(result['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertIsNone(result['result'])
        self.assertEqual(result['next_decision'], 'REVIEW_PUBLICATION_PREVIEW')
        self.assertEqual([stage['stage'] for stage in result['stages']], ['RUN'])
        self.assertEqual(len(self.requests), 4)
        self.assertEqual(self.requests[-1].id, child['request']['id'])
        self.assertEqual(len(self.c.workers.records()), 5)
        self.assertEqual(self.http.effects, [])
        self.assertEqual(self.c.worker(identifier), worker)
        for bad in (replace(selected, operations=('REVIEW',)), replace(selected, replan_code='unbounded')):
            with self.assertRaises(ADPError):
                bad.values()
