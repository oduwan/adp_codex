"""Finite physical Forensic attempts under one original semantic request."""
from copy import deepcopy
from dataclasses import replace
import unittest

from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_policy import ReservedSafety
from adp.guard_schema import record
from adp.guard_types import Action, ActionKind, Classification, DecisionKind, ForensicPlan, ForensicReport
from adp.policy_types import Operation, Request, Task
from adp.policy import PolicyProvider
from adp.guard import GuardRefusal
import test_attempt_settlement as fixtures


class ForensicAttemptTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.AttemptSettlementTests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        for index in range(3):
            self.f.settle(self.f.facts(dispatch='DISPATCHED', stop='STOPPED', effect='NONE', outcome='FAIL', verdict='FAIL',
                result='fixture:failed-evaluation-' + str(index), evidence=['fixture:genuine-evaluation-' + str(index)]))
            if index < 2:self.f.permit = self.f.new_semantic_attempt(self.f, index)
        self.g, self.a, self.identifier = self.f.guard, self.f.authority, self.f.identifier
        self.request = self.g.request_forensic('task', self.identifier)
        self.action = Action('conductor:independent-observation', ActionKind.REVIEW, 'forensic:' + self.request['id'],
            'One authentic independent forensic report', seconds=5, samples=1, payload_bytes=10)

    def begin(self, *, predecessor=None, action=None, request=None):
        action, request = action or self.action, request or self.request['id']
        subject = self.g.forensic_attempt_subject('task', self.identifier, request, action, predecessor=predecessor)
        evidence = self.a.attest(subject, 'forensic-attempt')
        return self.g.begin_forensic('task', self.identifier, request, action, evidence, predecessor=predecessor)

    def task(self):
        state, task, _ = self.g._snapshot('task', self.identifier)
        return Task(self.f.memory.repository_id, 'task', 'task', task['source_revision'], 'refs/heads/task', self.identifier,
            state['generation'], state['progress_guard']['task_epochs'][task['key']], task['iteration'], ('fixture:coordinator',))

    def test_initial_physical_review_and_one_successor_preserve_semantic_round_and_charges(self):
        before = self.f.item()
        first = self.begin();self.f.bind(first)
        active = self.f.item()['active']
        self.assertFalse(active['bounded']);self.assertEqual(active['forensic_request'], self.request['id'])
        self.assertEqual(self.f.item()['mode'], 'forensic')
        self.f.settle(self.f.facts(first, dispatch='DISPATCHED', stop='STOPPED', outcome='TIMEOUT', elapsed_ms=5000), first)
        settled = self.f.item()
        self.assertEqual(settled['request'], self.request);self.assertEqual(settled['forensic_round'], 1)
        self.assertEqual(settled['counters'], before['counters'])
        self.assertEqual(self.g.request_forensic('task', self.identifier), self.request)
        second = self.begin(predecessor=first.token)
        self.assertEqual(self.f.item()['active']['lineage']['predecessor'], first.token)
        self.assertEqual(self.f.item()['active']['lineage']['ordinal'], 2)
        self.assertEqual(len(self.f.item()['resources']['roots']), 4)
        with self.assertRaises(ADPError):self.begin(predecessor=first.token)
        self.assertEqual(self.f.item()['active']['id'], second.token)

    def test_report_requires_physical_settlement_and_separate_current_independent_acceptance(self):
        permit = self.begin();self.f.bind(permit)
        plan = ForensicPlan('one bounded product proof', 'assertion verified', 'failure persists', 'unknown remains',
            ('safety', 'deadline'), seconds=5, samples=2, payload_bytes=20)
        report = ForensicReport(self.request['id'], Classification.UNCLASSIFIED, ('fixture:independent-report',), 'Independent finding', plan)
        proof = self.a.attest(self.g.forensic_subject('task', self.identifier, report), 'forensic')
        before = self.f.memory.observation()
        with self.assertRaisesRegex(ADPError, 'must be factually settled'):
            self.g.accept_forensic('task', self.identifier, report, proof)
        self.assertEqual(self.f.memory.observation(), before)
        self.f.f.now = 10000
        self.f.settle(self.f.facts(permit, dispatch='DISPATCHED', stop='STOPPED', outcome='PASS',
            result='fixture:authentic-forensic-report', observed_at=10000), permit)
        self.assertEqual(self.f.item()['mode'], 'forensic');self.assertIsNone(self.f.item()['plan'])
        self.assertTrue(self.f.item()['last']['settlement']['accounting_after_reservation_utc'])
        proof = self.a.attest(self.g.forensic_subject('task', self.identifier, report), 'forensic')
        self.g.accept_forensic('task', self.identifier, report, proof)
        self.assertEqual(self.f.item()['mode'], 'ready')
        self.assertEqual(self.f.ordinal(), 1)
        self.assertNotIn(proof.reviewer, self.f.item()['authors'])

    def test_unknown_stop_refuses_successor_and_safety_without_spending_another_semantic_round(self):
        permit = self.begin();self.f.bind(permit)
        self.f.settle(self.f.facts(permit, dispatch='UNKNOWN', stop='UNKNOWN', outcome='UNKNOWN'), permit)
        before = self.f.memory.observation()
        with self.assertRaises(ADPError):self.begin(predecessor=permit.token)
        with self.assertRaisesRegex(ADPError, 'absent or unsettled'):
            ReservedSafety(self.g, permit, forensic_request=self.request['id']).observe(self.task())
        self.assertEqual(self.f.memory.observation(), before)
        self.assertEqual(self.f.item()['forensic_round'], 1)

    def test_wrong_request_author_or_operation_cannot_use_the_forensic_admission(self):
        before = self.f.memory.observation()
        for action, request in ((replace(self.action, actor='worker:self-approval'), self.request['id']),
                (replace(self.action, kind=ActionKind.CORRECTION), self.request['id']), (self.action, 'a' * 64)):
            with self.assertRaisesRegex(ADPError, 'exact current read-only request'):self.begin(action=action, request=request)
        self.assertEqual(self.f.memory.observation(), before)
        permit = self.begin();self.f.bind(permit)
        safety = ReservedSafety(self.g, permit, forensic_request=self.request['id'])
        self.assertEqual(safety.observe(self.task()).guard.kind, DecisionKind.ALLOW)
        safety.operation(Operation.INSPECT)
        for operation in (Operation.EDIT, Operation.STAGE, Operation.COMMIT, Operation.VALIDATE, Operation.PUSH):
            with self.assertRaisesRegex(ADPError, 'only read-only inspection'):safety.operation(operation)
            class NoInspection:
                def inspect(self):raise AssertionError('Forbidden Forensic operation cannot reach repository policy inspection')
            with self.assertRaisesRegex(ADPError, 'only read-only inspection'):
                PolicyProvider(NoInspection(), safety=safety).plan(self.task(), Request(operation, paths=('product',)))
        with self.assertRaisesRegex(ADPError, 'needs its original permit'):
            ReservedSafety(self.g, forensic_request=self.request['id']).observe(self.task())

    def test_forensic_facts_cannot_claim_product_verdict_or_effect_and_schema_binds_request(self):
        permit = self.begin();self.f.bind(permit)
        before = self.f.memory.observation()
        for changes in (dict(dispatch='DISPATCHED', stop='STOPPED', outcome='PASS', verdict='PASS', result='fixture:not-product-approval'),
                dict(effect='PRESENT', dispatch='DISPATCHED', stop='STOPPED')):
            with self.assertRaisesRegex(ADPError, 'cannot substitute for a product judgment'):
                self.f.settle(self.f.facts(permit, **changes), permit)
        self.assertEqual(self.f.memory.observation(), before)
        for mutate in ('forensic_request', 'logical', 'clock'):
            wrong = deepcopy(self.f.item())
            if mutate == 'forensic_request':wrong['active']['forensic_request'] = 'a' * 64
            elif mutate == 'logical':wrong['active']['lineage']['logical_step'] = 'a' * 64
            else:wrong['active']['dispatch_clock']['kind'] = 'LOCAL'
            with self.assertRaises(ADPError):record(wrong, self.identifier, self.f.memory.repository_id)

    def test_physical_exhaustion_cannot_remint_the_request_or_refill_semantic_round(self):
        predecessor = None
        for ordinal in range(1, 4):
            permit = self.begin(predecessor=predecessor);self.f.bind(permit)
            self.assertEqual(self.f.ordinal(), ordinal)
            self.f.settle(self.f.facts(permit, dispatch='DISPATCHED', stop='STOPPED', outcome='ERROR'), permit)
            predecessor = permit.token
        before = self.f.memory.observation()
        with self.assertRaises(GuardRefusal) as exhausted:self.begin(predecessor=predecessor)
        self.assertEqual(exhausted.exception.decision.kind, DecisionKind.OPERATOR_DECISION_REQUIRED)
        self.assertEqual(self.f.memory.observation(), before)
        self.assertEqual(self.g.request_forensic('task', self.identifier), self.request)
        self.assertEqual(self.f.item()['forensic_round'], 1)

    def test_unknown_stop_with_real_risk_refines_factually_and_keeps_unsafe_fence(self):
        permit = self.begin();self.f.bind(permit)
        self.f.settle(self.f.facts(permit, dispatch='UNKNOWN', stop='UNKNOWN', outcome='UNKNOWN', risk='containment'), permit)
        self.assertEqual(self.f.item()['mode'], 'unsafe')
        self.assertEqual(self.f.item()['active']['forensic_request'], self.request['id'])
        self.f.settle(self.f.facts(permit, dispatch='DISPATCHED', stop='STOPPED', outcome='ERROR', risk='containment'), permit)
        self.assertIsNone(self.f.item()['active']);self.assertEqual(self.f.item()['mode'], 'unsafe')
        before = self.f.memory.observation()
        with self.assertRaises(ADPError):self.begin(predecessor=permit.token)
        self.assertEqual(self.f.memory.observation(), before)

    def test_product_author_can_authorize_physical_review_but_cannot_supply_its_semantic_judgment(self):
        subject = self.g.forensic_attempt_subject('task', self.identifier, self.request['id'], self.action)
        permission = self.a.attest(subject, 'forensic-attempt', reviewer='fixture:coordinator')
        permit = self.g.begin_forensic('task', self.identifier, self.request['id'], self.action, permission)
        self.f.bind(permit)
        self.f.settle(self.f.facts(permit, dispatch='DISPATCHED', stop='STOPPED', outcome='PASS',
            result='fixture:independent-forensic-report'), permit)
        plan = ForensicPlan('one bounded product proof', 'assertion verified', 'failure persists', 'unknown remains',
            ('safety', 'deadline'), seconds=5, samples=2, payload_bytes=20)
        report = ForensicReport(self.request['id'], Classification.UNCLASSIFIED, ('fixture:independent-report',), 'Independent finding', plan)
        subject = self.g.forensic_subject('task', self.identifier, report)
        author = self.a.attest(subject, 'forensic', reviewer='fixture:coordinator')
        before = self.f.memory.observation()
        with self.assertRaisesRegex(ADPError, 'author cannot act as the independent reviewer'):
            self.g.accept_forensic('task', self.identifier, report, author)
        self.assertEqual(self.f.memory.observation(), before)
        independent = self.a.attest(subject, 'forensic')
        self.g.accept_forensic('task', self.identifier, report, independent)
        self.assertEqual(self.f.item()['mode'], 'ready')
