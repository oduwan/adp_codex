"""Publication clock boundaries through the production personal CLI.

Disposable Git/M1, controlled HTTP and native controlled participants only;
these tests make no live model or GitHub qualification claim.
"""
from copy import deepcopy
import time
from unittest.mock import patch

from adp.cli import parser
from adp.errors import ADPError
from adp.execution_memory import invocation_lock
from adp.personal_cli import run
from adp.personal_publication import PersonalPublication
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import load_state
from adp.schema import key
from personal_publication_fixtures import PublicationFixture
import test_personal_product_attempts as native


class PublicationClockTests(PublicationFixture):
    enroll = native.PersonalProductAttemptTests.enroll

    def setUp(self):
        super().setUp()
        # CLI reconnect constructs the actual dispatch owner. Bind the controlled
        # transport's callback to that owner, as in the composed CLI fixture.
        initialize = PersonalPublication.__init__
        def bind(p, *args, **kwargs):
            initialize(p, *args, **kwargs)
            p.transport.authorize_write = p.write_authorized
        self.enterContext(patch.object(PersonalPublication, '__init__', bind))

    def clock(self):
        return self.c.memory.observation()['tasks'][key(self.c.task_id)]['execution_clock']

    def reopen(self):
        self.personal = load_state(self.directory)
        self.c = PersonalCoordinator(self.personal, None, None, runtime=self.runtime, clock=lambda: self.now)
        return self.reconnect_publisher()

    def invoke(self, approval, *, reconcile=False):
        args = parser().parse_args(['codex', 'publish', '--personal', '--repo', str(self.a),
            '--remote', 'forge', '--directory', str(self.directory), '--reviewed', approval,
            *(['--reconcile-only', '--authorize-memory-write'] if reconcile else
              ['--authorize-publication', '--assume-administrative-quiescence',
               '--confirm-project-publication-rules'])])
        return run(args, runtime=self.runtime, clock=lambda: self.now, publication_transport=self.http)

    def test_success_closes_original_interval_before_return_and_wait_is_free(self):
        pub = self.ready(); approval = pub.preview()['approval']
        original = deepcopy(self.clock())
        self.assertIsNone(original['open'])  # H3 preview closes its actual preparation before human waiting.
        at = [time.monotonic() + 1]; active = []; proposed = PersonalPublication.proposed
        def preparation(p, *args, **kwargs):
            active.append(deepcopy(self.clock()['open'])); at[0] += 2
            return proposed(p, *args, **kwargs)
        with patch('time.monotonic', side_effect=lambda:at[0]), patch.object(PersonalPublication,'proposed',preparation):
            report, code = self.invoke(approval)
        self.assertEqual((code, report['status']), (0, 'PUBLISHED_UNACCEPTED'), report)
        clock = self.clock()
        self.assertIsNone(clock['open'])
        self.assertEqual(len(active),1); self.assertEqual(clock['last']['id'],active[0]['id'])
        self.assertEqual(clock['charged_ms'], original['charged_ms'] + int(at[0] * 1000) - active[0]['started_ms'])
        self.assertEqual(clock['allowance_ms'], original['allowance_ms'])
        state = self.c.memory.observation()
        with patch('time.monotonic', return_value=at[0] + 10000):
            self.now += 10000
            self.assertEqual(self.c.guard.remaining(state['state'], state['tasks'][key(self.c.task_id)])['task_ms'],
                clock['allowance_ms'] - clock['charged_ms'])

    def test_closed_clock_admits_and_charges_preparation_execution_and_cleanup_once(self):
        pub = self.ready()
        with invocation_lock(self.c.memory.control, memory=self.c.memory):self.c.close_task_clock()
        approval = pub.preview()['approval']
        original = deepcopy(self.clock()); workers = deepcopy(self.c.workers.records())
        at = [time.monotonic() + 10000]
        proposed, settle = PersonalPublication.proposed, PersonalPublication.settle
        from adp.network_git import GitHubGitExecutionPort
        submit = GitHubGitExecutionPort.submit
        def preparation(p, *args, **kwargs):
            at[0] += 2
            return proposed(p, *args, **kwargs)
        def execution(p, *args, **kwargs):
            result = submit(p, *args, **kwargs)
            at[0] += 3
            return result
        def cleanup(p, *args, **kwargs):
            result = settle(p, *args, **kwargs)
            at[0] += 5
            return result
        close = PersonalCoordinator.close_task_clock
        def held(c):
            from adp.execution_memory import _INVOCATIONS
            self.assertTrue(any(lease.holds(c.memory.control) for lease in _INVOCATIONS.get()))
            return close(c)
        with patch('time.monotonic', side_effect=lambda: at[0]), \
                patch.object(PersonalPublication, 'proposed', preparation), \
                patch.object(GitHubGitExecutionPort, 'submit', execution), \
                patch.object(PersonalPublication, 'settle', cleanup), \
                patch.object(PersonalCoordinator, 'close_task_clock', held):
            report, code = self.invoke(approval)
        self.assertEqual((code, report['status']), (0, 'PUBLISHED_UNACCEPTED'), report)
        self.reopen()
        self.assertIsNone(self.clock()['open'])
        self.assertEqual(self.clock()['charged_ms'], original['charged_ms'] + 10000)
        self.assertEqual(self.clock()['allowance_ms'], original['allowance_ms'])
        self.assertEqual(self.c.workers.records(), workers)

    def test_permit_attached_clock_unbound_failure_then_cold_nonexecution_reconciliation(self):
        pub = self.ready(); approval = pub.preview()['approval']
        original = deepcopy(self.clock()); workers = deepcopy(self.c.workers.records())
        proof = PersonalPublication.attempt_proof
        def refused(p, purpose, subject, payload):
            if purpose == 'dispatch-clock':raise ADPError('Controlled pre-dispatch proof failure')
            return proof(p, purpose, subject, payload)
        at = time.monotonic() + 1
        with patch('time.monotonic', return_value=at), patch.object(PersonalPublication, 'attempt_proof', refused):
            report, code = self.invoke(approval)
        self.assertEqual((code, report['status']), (4, 'BLOCKED'), report)
        cold = self.reopen(); row = cold.record()
        action = cold.journal.effect_row(row['action_id'])
        self.assertIsNotNone(action['effect']['permit'])
        self.assertIsNone(action['effect']['clock'])
        self.assertIsNone(action['effect']['facts_checkpoint'])
        self.assertIsNotNone(cold.guard._snapshot(self.c.task_id, row['requirement'])[2]['active'])
        self.assertIsNone(original['open'])
        active = deepcopy(self.clock()['open'])
        self.assertEqual(active['started_ms'],int(at*1000))
        self.assertFalse(self.http.server.mutations)
        with patch('time.monotonic', return_value=at + 2):
            report, code = self.invoke(approval, reconcile=True)
        self.assertEqual((code, report['status']), (4, 'NETWORK_ATTEMPT_STOPPED'), report)
        facts = report['result']['facts']
        self.assertEqual(tuple(facts[n] for n in ('dispatch', 'stop', 'effect', 'outcome')),
            ('NOT_DISPATCHED', 'NOT_STARTED', 'NONE', 'NOTRUN'))
        self.assertIsNone(facts['verdict'])
        cold = self.reopen(); clock = deepcopy(self.clock())
        self.assertIsNone(clock['open'])
        self.assertIsNone(clock['waiting'])
        self.assertEqual(clock['last']['id'],active['id'])
        self.assertEqual(clock['charged_ms'], original['charged_ms'] + int((at + 2) * 1000) - active['started_ms'])
        item = cold.guard._snapshot(self.c.task_id, row['requirement'])[2]
        self.assertIsNone(item['active']); self.assertEqual(item['mode'], 'normal')
        self.assertEqual(item['last']['settlement']['lineage']['ordinal'], 1)
        self.assertEqual(cold.journal.effect_row(row['action_id'])['status'], 'PREPARED')
        self.assertEqual(self.c.workers.records(), workers)
        with patch('time.monotonic', return_value=at + 10000):
            self.now += 10000
            self.reopen()
            report, code = self.invoke(approval, reconcile=True)
        self.assertEqual((code, report['status']), (4, 'NETWORK_ATTEMPT_STOPPED'), report)
        self.reopen()
        self.assertEqual(self.clock(), clock)
        self.assertFalse(self.http.server.mutations)
        self.assertEqual(self.c.workers.records(), workers)

    def test_settled_nonlaunch_return_closes_clock_without_claiming_publication(self):
        pub = self.ready(); approval = pub.preview()['approval']; request = self.http.request
        from test_network_recovery import NetworkRecoveryTests
        def nonlaunch(method, path, body, **kwargs):
            if method == 'POST' and '/git/' in path:
                self.assertTrue(self.http.authorize_write())
                NetworkRecoveryTests.nonlaunch()
            return request(method, path, body, **kwargs)
        with patch.object(self.http, 'request', side_effect=nonlaunch):
            report, code = self.invoke(approval)
        self.assertEqual((code, report['status']), (4, 'NETWORK_ATTEMPT_STOPPED'), report)
        self.reopen()
        self.assertIsNone(self.clock()['open'])
        self.assertFalse(self.http.server.mutations)

    def test_quiescent_failure_closes_through_cold_owner_under_original_lease(self):
        pub = self.ready()
        with invocation_lock(self.c.memory.control, memory=self.c.memory):self.c.close_task_clock()
        approval = pub.preview()['approval']
        original = deepcopy(self.clock())
        at = [time.monotonic() + 10000]
        def refused(p, *args, **kwargs):
            at[0] += 2
            with p.c.memory.transaction():raise ADPError('Controlled preparation transaction refusal')
        with patch('time.monotonic', side_effect=lambda: at[0]), patch.object(PersonalPublication, 'proposed', refused):
            report, code = self.invoke(approval)
        self.assertEqual((code, report['status']), (4, 'BLOCKED'), report)
        self.reopen()
        self.assertIsNone(self.clock()['open'])
        self.assertEqual(self.clock()['charged_ms'], original['charged_ms'] + 2000)

    def test_retained_unknown_transport_stop_prevents_clock_closure(self):
        pub = self.ready(); approval = pub.preview()['approval']; original = deepcopy(self.clock())
        from adp.execution_ports import UnconfirmedValidation
        with patch.object(self.http, 'request', side_effect=UnconfirmedValidation('fixture:unknown', str(self.directory))):
            report, code = self.invoke(approval)
        self.assertEqual((code, report['status']), (4, 'BLOCKED'), report)
        self.reopen()
        self.assertTrue(list(self.c.memory.control.glob('network-stop-*.json')))
        active = deepcopy(self.clock())
        self.assertIsNotNone(active['open']); self.assertIsNone(original['open'])
        self.assertEqual(active['charged_ms'],original['charged_ms'])
        self.assertEqual(active['allowance_ms'],original['allowance_ms'])
        with patch.object(self.http,'request',side_effect=AssertionError('Unknown stop forbids another request')):
            report, code = self.invoke(approval)
        self.assertEqual((code,report['status']),(4,'BLOCKED'),report)
        self.reopen(); self.assertEqual(self.clock(),active)
        self.assertFalse(self.http.server.mutations)

    def test_nested_publication_leaves_inclusive_interval_to_outer_owner(self):
        pub = self.ready(); approval = pub.preview()['approval']
        with invocation_lock(self.c.memory.control, memory=self.c.memory) as lease:
            self.c.open_task_clock(); original = deepcopy(self.clock())
            at = time.monotonic() + 1
            with patch('time.monotonic', return_value=at):
                result = pub.publish(reviewed=approval, authorized=True, assume_quiescence=True,
                    confirm_project_rules=True, _lease=lease)
                self.assertEqual(result['status'], 'PUBLISHED_UNACCEPTED')
                self.assertEqual(self.clock()['open']['id'], original['open']['id'])
                self.assertEqual(self.clock()['charged_ms'], original['charged_ms'])
                self.c.close_task_clock()
        self.assertIsNone(self.clock()['open'])
        self.assertEqual(self.clock()['charged_ms'], original['charged_ms'] + int(at * 1000) - original['open']['started_ms'])

    def test_clock_close_failure_is_reported_without_hiding_original_failure(self):
        pub = self.ready(); approval = pub.preview()['approval']
        with patch.object(PersonalCoordinator, 'close_task_clock', side_effect=ADPError('Controlled clock persistence refusal')) as close:
            report, code = self.invoke(approval)
            self.assertEqual((code, report['status']), (4, 'BLOCKED'), report)
            self.assertEqual(close.call_count, 2)  # Original and cold owner, same lease.
            cold = self.reopen()
            action = cold.journal.effect_row(cold.record()['action_id'])
            self.assertEqual(action['status'], 'OBSERVED')
            self.assertEqual(self.http.server.refs()[cold.target.ref], self.c.revision())
            self.assertIsNotNone(self.clock()['open'])
            original = ADPError('Controlled original reconciliation refusal')
            with patch.object(cold, 'reconcile', side_effect=original), self.assertRaises(ADPError) as failed:
                cold.publish(reviewed=approval, authorized=False, assume_quiescence=False,
                    confirm_project_rules=False, reconcile_only=True, authorize_memory=True)
            self.assertIs(failed.exception, original)
        report, code = self.invoke(approval, reconcile=True)
        self.assertEqual((code, report['status']), (0, 'PUBLISHED_UNACCEPTED'), report)
        self.reopen()
        self.assertIsNone(self.clock()['open'])
        self.assertEqual(sum(kind == 'ref' for kind, _ in self.http.server.mutations), 1)
