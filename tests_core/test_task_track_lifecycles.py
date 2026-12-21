"""R11 composed tasks and H10 consent compatibility; disposable native fixtures.

All providers and Worker captures are synthetic. No pilot/model/live forge use.
"""
from contextlib import contextmanager, ExitStack
from copy import deepcopy
from dataclasses import replace
import json
import time
from urllib.parse import parse_qs
from pathlib import Path
import unittest
from types import MethodType
from unittest.mock import patch

from adp.codex_runtime import CodexExecRuntime
from adp.discovery import DependencyPlanner
from adp.discovery_schema import digest, typed
from adp.discovery_types import Identity
from adp.errors import ADPError
from adp.personal_product import PersonalProduct
from adp.personal_report import PersonalReport
from adp.network_git import GitHubTarget
from personal_track_fixtures import TrackTransport
from adp.personal_product_review import ProductCoordinator
from adp.personal_publication import PersonalPublication, read_originals
from adp.personal_storage import load_state, read_private
from adp.personal_track import PersonalTrack
from adp.schema import key
from network_fixtures import gv
from test_personal_hotfix_lifecycle import LifecycleCLI
from test_publication_prerequisite_transport import dependent_fixture


def fixture(method):
    f = dependent_fixture(method)
    enroll = f.enroll_track
    def three(*args, **kwargs):
        kwargs['numbers'] = (1, 2, 3)
        return enroll(*args, **kwargs)
    f.enroll_track = three
    return f


class TaskTrackLifecycleTests(LifecycleCLI, unittest.TestCase):
    fixture_type = staticmethod(fixture)

    def setUp(self):
        self.rejections = []
        self.f = self.fixture_type('runTest'); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.owners = []
        for cls in (PersonalPublication, PersonalProduct, PersonalReport):
            init = cls.__init__
            def bound(obj, *args, _init=init, **kw):
                _init(obj, *args, **kw); self.owners.append(obj)
                obj.transport.authorize_write = self.write_authorized
            self.enterContext(patch.object(cls, '__init__', bound))
        self.f.native_track()
        p = self.f.personal.plan
        target = GitHubTarget(self.f.rid, p['repository']['node_id'], 17, *self.f.name.split('/'), p['feature']['branch'])
        self.f.http = TrackTransport(self.f, self.f.store, target)
        self.f.http_by_identity[typed(Identity, self.f.personal.intent['original']['identity'])] = self.f.http

    @contextmanager
    def task_only(self, number):
        """Record access BEFORE refusal, including exceptions callers swallow."""
        f = self.f
        accesses, calls = [], []
        request, get = f.http.request, f.transport.get
        def check(method, path):
            calls.append((method, path))
            for n in range(1, number):
                if path == f.prefix+'/issues/'+str(n) or path.startswith(f.prefix+'/issues/'+str(n)+'/'):
                    accesses.append(path)
                    raise AssertionError('Historical Issue access during task execution')
            if '/pulls?' in path and 'head' in parse_qs(path.partition('?')[2]):
                head = parse_qs(path.partition('?')[2])['head']
                if head != [f.name.split('/')[0] + ':' + f.personal.plan['feature']['branch']]:
                    accesses.append(path)
                    raise AssertionError('Historical exact-head inventory during task execution')
            if '/pulls/' in path:
                for pull in f.all_pulls:
                    if pull['head']['ref'] != f.personal.plan['feature']['branch'] and path == f.prefix+'/pulls/'+str(pull['number']):
                        accesses.append(path)
                        raise AssertionError('Historical PR access during task execution')
        def native(method, path, body, **kw):
            check(method, path)
            return request(method, path, body, **kw)
        def discovery(path, **kw):
            check('GET', path)
            return get(path, **kw)
        old_workers = {identifier for identity in f.c.track.originals if identity.issue_id != f.personal.plan['issue_id']
            if (receipt := f.c.track.accepted(identity)) is not None for identifier in receipt['workers']}
        observe = CodexExecRuntime.observe
        observers = {runtime: runtime.observe for runtime in {f.runtime, *f.runtime_by_identity.values()}}
        def current_worker(runtime, identifier, **kw):
            if identifier in old_workers:
                accesses.append(identifier)
                raise AssertionError('Historical Worker replay during task execution')
            return observers[runtime](identifier, **kw) if runtime in observers else observe(runtime, identifier, **kw)
        with ExitStack() as instances, patch.object(f.http, 'request', native), patch.object(f.transport, 'get', discovery), \
                patch.object(CodexExecRuntime, 'observe', current_worker), \
                patch.object(PersonalTrack, 'audit_accepted', side_effect=AssertionError('No historical audit')) as audit, \
                patch.object(DependencyPlanner, 'plan', side_effect=AssertionError('No planning during admitted task')) as planner:
            # Prospective captures bind observe on instances as well as the
            # class. Fence both so no fixture adapter can bypass this assertion.
            for runtime in observers:
                # Preserve native bound-method identity so _runtime requests
                # the original immutable capture, as it does in production.
                instances.enter_context(patch.object(runtime, 'observe', MethodType(current_worker, runtime)))
            yield calls
            audit.assert_not_called(); planner.assert_not_called()
        self.assertEqual(accesses, [])

    def report(self):
        p = self.ok('report-preview', status='REPORT_PROPOSED')
        self.ok('report', '--reviewed', p['approval'], '--authorize-report', *self.effect, status='REPORTED')

    def test_zero_one_several_predecessors_execution_and_next_without_old_workspaces(self):
        f = self.f
        counts, previews = [], []
        # Exercise a newer accepted original than the registration witness.
        f.transport.api.responses[f.prefix + '/issues/1'].body['body'] += ' Accepted parent clarification.'
        f.c.fresh(_reconcile=True)
        # The second successor uses only an inferred edge and a signed
        # confirmation; the first successor also retains its native edge.
        f.transport.api.responses[f.prefix + '/issues/3'].body['body'] += '\nDepends on #2'
        route = f.prefix + '/issues/3/dependencies/blocked_by?per_page=100&page=1'
        f.transport.api.responses[route] = type(f.transport.api.responses[route])(200, [])
        previous = None
        for number in (1, 2, 3):
            if number > 1:
                target = f.http_by_identity[typed(Identity, f.personal.intent['original']['identity'])]
                f.http = target
            self.body = 'Implement the admitted task. Refs #' + str(number)
            with self.task_only(number) as calls:
                preview = PersonalPublication.preview
                def measured(owner, **kw):
                    start, at = len(calls), time.monotonic()
                    result = preview(owner, **kw)
                    previews.append({'predecessors': number-1, 'requests': len(calls)-start,
                        'seconds': time.monotonic()-at})
                    return result
                with patch.object(PersonalPublication, 'preview', measured):f.local_and_publish()
                if previous is not None:
                    packet = f.c.track.archive.packet(read_private(f.personal.state / 'prepared-track.json')['packet'])
                    self.assertEqual(packet.dependencies, (previous,))
                    bundle = f.c.original_approval()['context']['track_preparation']
                    original = next(o for o in bundle['originals'] if o['issue']['identity'] == vars(previous))
                    admitted = next(r for r in f.c.track.admission()['completions'] if r['identity'] == vars(previous))
                    self.assertEqual(digest(original), admitted['original'])
                    if number == 2:
                        self.assertIn('Accepted parent clarification.', original['issue']['body'])
                self.accepted()
                self.report()
                self.reopen()  # Cold source/evidence owners must stay task-local.
                workers = deepcopy(f.c.workers.records())
                self.ok('completion-preview', status='ACCEPTED_COMPLETION')
                self.assertEqual(f.c.workers.records(), workers)
            counts.append((number - 1, len(calls)))
            receipt = f.c.track.accepted(typed(Identity, f.personal.intent['original']['identity']))
            feature = f.personal.feature
            feature.rename(feature.with_name(feature.name + '-historical-unavailable'))
            # Acceptance/status and COMPLETE replay require no historical source.
            self.ok('complete', '--reviewed', 'historical-reentry', '--authorize-memory-write',
                '--confirm-project-acceptance', status='ACCEPTED_COMPLETION')
            if number < 3:
                f.synchronize(receipt['merge'])
                before = deepcopy(f.c.workers.records())
                if number == 1:
                    # Provider signs the actual planning context: accepted #1
                    # is absent even though #2 retains its direct native edge.
                    from types import SimpleNamespace
                    from discovery_fixtures import Authority, assessed
                    from adp.personal_storage import PersonalBlocked
                    authority = Authority()
                    def adverse(snapshots):
                        self.assertNotIn(receipt['identity'], [vars(i.identity) for i in snapshots[0].issues])
                        return tuple(r for r in assessed(snapshots[0], authority,
                            observed_at=f.now, expires_at=f.now + 600,
                            conflicts=('Selected successor conflict',)) if r.identity.issue_id ==
                                f.transport.api.responses[f.prefix + '/issues/2'].body['node_id'])
                    f.c.readiness = SimpleNamespace(reviews=adverse)
                    f.c.readiness_authority = authority
                    effects, links = deepcopy(f.http.effects), f.c.track.links()
                    choices = f.next_choices(2)
                    with self.assertRaises(PersonalBlocked) as refused:
                        f.c.track.next_preview(f.product, choices)
                    self.assertEqual(refused.exception.reason, 'CURRENT_READINESS_REASSESSMENT_REQUIRED')
                    self.assertEqual(f.c.workers.records(), before)
                    self.assertEqual(f.http.effects, effects)
                    self.assertEqual(f.c.track.links(), links)
                    self.assertFalse(choices.directory.exists())
                    self.assertTrue(f.c.memory.observation()['local_owner'])
                    f.c.readiness = None
                    f.c.readiness_authority = None
                from types import SimpleNamespace
                from discovery_fixtures import Authority, assessed
                previous = typed(Identity, receipt['identity'])
                selected = next(i for i, o in f.c.track.originals.items() if o.issue.number == number + 1)
                authority = Authority()
                def positive(snapshots, dependency=previous, successor=selected):
                    self.assertNotIn(dependency, [i.identity for i in snapshots[0].issues])
                    return tuple(r for r in assessed(snapshots[0], authority,
                        observed_at=f.now, expires_at=f.now + 600, confirmed_dependencies=(dependency,))
                        if r.identity == successor)
                f.c.readiness = SimpleNamespace(reviews=positive)
                f.c.readiness_authority = authority
                inventory = f.transport.api.responses[f.prefix + '/issues?state=all&sort=created&direction=asc&per_page=100&page=1'].body
                inventory[:] = [row for row in inventory if row['node_id'] != previous.issue_id]
                status = f.c.track.status(transport=f.http)[0]
                self.assertEqual(status['next_issue'], number + 1)
                self.assertEqual(next(row['m4_status'] for row in status['issues'] if row['issue'] == number + 1), 'READY')
                with patch.object(PersonalTrack, 'audit_accepted', side_effect=AssertionError('No old product audit')) as audit, \
                        patch.object(f.runtime, 'observe', side_effect=AssertionError('No historical NEXT Worker read')) as observe:
                    f.advance(number + 1)
                    audit.assert_not_called(); observe.assert_not_called()

                self.assertEqual(f.c.workers.records(), [])
                self.assertIsNone(f.c.readiness_authority)  # Actual cold child coordinator.
                self.assertNotIn(previous, [i.identity for i in f.c.track.seed().issues])
                own = [r for r in f.c.track.admitted_reviews() if r.identity == selected]
                self.assertEqual(len(own), 1)
                self.assertEqual(own[0].confirmed_dependencies, (previous,))
        self.assertEqual(f.c.track.status(transport=f.http)[0]['status'], 'COMPLETE')
        # The track can finish while the most recent accepted Issue is still open.
        from adp.cli import parser
        from adp.personal_cli import run
        args = parser().parse_args(['personal', 'track-status', '--repo', str(f.a), '--remote', 'forge',
            '--directory', str(f.personal.directory)])
        public, code = run(args, transport=f.transport, clock=lambda: f.now, runtime=f.runtime, publication_transport=f.http)
        self.assertEqual((public['status'], code), ('COMPLETE', 0), public)
        issue = next(row for row in public['result']['issues'] if row['issue'] == f.personal.plan['issue'])
        self.assertEqual(issue['completion'], 'ACCEPTED_COMPLETION_FACT')
        self.assertEqual(issue['native_issue']['state'], 'open')
        self.assertEqual(issue['native_issue']['source'], 'GITHUB_ISSUE_INVENTORY')
        self.assertEqual(public['controller']['next_step'], 'MANUAL_ISSUE_CLOSURE')
        self.assertEqual([n for n, _ in counts], [0, 1, 2])
        self.assertEqual(len({p['requests'] for p in previews}), 1, previews)
        print(json.dumps({'synthetic_publication_preview_cost': previews, 'task_requests': counts}), flush=True)

    def test_h10_frozen_observation_stopped_transfer_keeps_original_logical_step(self):
        f = self.f
        f.local_and_publish(); self.accepted(); self.report()
        parent = f.c.track.accepted(typed(Identity, f.personal.intent['original']['identity']))
        f.synchronize(parent['merge']); f.advance(2)
        _, token = f.c.invocation()
        self.assertEqual(f.c.run(reviewed=token, authorized=True)['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        f.http = f.http_by_identity[typed(Identity, f.personal.intent['original']['identity'])]
        pub = PersonalPublication(f.c, transport=f.http)
        f.http.authorize_write = pub.write_authorized
        # H10's exact persisted representation: selected Issue first, followed
        # by accepted predecessor operands, using the original read helper.
        def h10_original(owner, *, _issues=None, _dispatch=False):
            issues = [] if _issues is None else _issues
            snapshots = []
            result = read_originals(owner.read, f.rid, f.name,
                (f.prefix+'/issues/2', f.prefix+'/issues/1'), clock=owner.clock,
                request_limit=owner.service.limits.request_limit, _issues=issues, _snapshots=snapshots,
                contract_policy=owner.personal.plan['contract_policy'])
            owner.last_original_issues = tuple(issues)
            owner.last_original_snapshot = snapshots[0]
            return result
        dispatch = pub.validate_dispatch
        reached = []
        def stopped(**kw):
            result = dispatch(**kw); reached.append(result)
            if len(reached) == 2:
                raise ADPError('Controlled stopped H10 post-transfer publication')
            return result
        with patch.object(PersonalPublication, 'current_original', h10_original):
            p = pub.preview()
            self.assertEqual(len(p['result']['original_observation']), 2)
            with patch.object(pub, 'validate_dispatch', stopped), self.assertRaises(ADPError):
                pub.publish(reviewed=p['approval'], authorized=True, assume_quiescence=True, confirm_project_rules=True)
        self.assertEqual(len(reached), 2)
        row = deepcopy(pub.record())
        action = deepcopy(pub.journal.effect_row(row['action_id']))
        facts = pub.journal.effect_prior(row['action_id'], pub.guard)
        self.assertEqual(action['status'], 'SUBMITTED')
        self.assertEqual(tuple(facts[n] for n in ('dispatch','stop','effect','outcome')), ('DISPATCHED','STOPPED','ABSENT','ERROR'))
        self.assertTrue(pub.service._effect_record(row['action_id'])['objects'])
        self.assertIsNone(pub.service._effect_record(row['action_id'])['final_request'])
        self.assertEqual(sum(kind=='ref' for kind, _ in f.http.server.mutations), 0)
        workers = deepcopy(f.c.workers.records())
        charged = f.c.memory.observation()['tasks'][key(f.c.task_id)]['execution_clock']['charged_ms']
        f.now = row['view']['expires_at'] + 1
        f.c = ProductCoordinator(load_state(f.personal.directory), f.transport, None, runtime=f.runtime, clock=lambda:f.now)
        pub = PersonalPublication(f.c, transport=f.http); f.http.authorize_write = pub.write_authorized
        with self.task_only(2), patch.object(f.runtime, 'dispatch', side_effect=AssertionError('No Worker replay')):
            observed = pub.publish(reviewed=row['approval'], authorized=False, assume_quiescence=False,
                confirm_project_rules=False, reconcile_only=True, authorize_memory=True)
            self.assertEqual(observed['status'], 'NETWORK_ATTEMPT_STOPPED')
            self.assertEqual(pub.journal.effect_row(row['action_id']), action)
            # Current material remains live even though legacy entries are frozen.
            selected = f.transport.api.responses[f.prefix+'/issues/2'].body
            before_body = selected['body']; selected['body'] += ' Changed current acceptance.'
            with self.assertRaises(ADPError) as changed:pub.preview()
            self.assertEqual(getattr(changed.exception, 'reason', None), 'WORK_CONTRACT_CHANGED')
            selected['body'] = before_body
            product = f.personal.feature/'product'; source_bytes = product.read_bytes()
            product.write_bytes(source_bytes+b'current user edit')
            with self.assertRaisesRegex(ADPError, 'source|clean|dirty'):pub.preview()
            product.write_bytes(source_bytes)
            permissions = f.transport.api.responses[f.prefix].body['permissions']
            previous_push = permissions['push']; permissions['push'] = False
            with self.assertRaisesRegex(ADPError, 'owner|permission|access'):pub.preview()
            permissions['push'] = previous_push
            # Old native material may change without requalifying the acceptance.
            f.transport.api.responses[f.prefix+'/issues/1'].body['body'] += ' Later predecessor work.'
            f.all_pulls[0]['body'] += ' Later historical PR edit.'
            self.assertEqual(pub.journal.effect_row(row['action_id']), action)
            proposal = pub.preview()
            self.assertEqual(proposal['approval'], row['approval'])
            self.assertEqual(pub.record(), row)
            result = pub.publish(reviewed=proposal['approval'], authorized=True, assume_quiescence=True, confirm_project_rules=True)
            self.assertEqual(result['status'], 'PUBLISHED_UNACCEPTED')
            present = pub.publish(reviewed=row['approval'], authorized=False, assume_quiescence=False,
                confirm_project_rules=False, reconcile_only=True, authorize_memory=True)
            self.assertEqual(present['status'], 'PUBLISHED_UNACCEPTED')
        self.assertEqual(pub.journal.effect_row(row['action_id']), action)
        successor = pub.journal.effect_row(pub.record()['action_id'])
        self.assertEqual(successor['effect']['logical_step'], action['effect']['logical_step'])
        self.assertEqual(successor['effect']['predecessor'], action['effect']['permit']['token'])
        self.assertEqual(pub.record()['view'], row['view'])
        self.assertEqual(sum(kind=='ref' for kind, _ in f.http.server.mutations), 1)
        self.assertEqual(f.c.workers.records(), workers)
        self.assertGreaterEqual(f.c.memory.observation()['tasks'][key(f.c.task_id)]['execution_clock']['charged_ms'], charged)
        item = pub.guard._snapshot(f.c.task_id, row['requirement'])[2]
        self.assertEqual(item['last']['settlement']['lineage']['ordinal'], 2)

    def test_outer_next_uses_accepted_facts_with_pilot_ci_not_required(self):
        from adp.personal_runner import AdvanceSelection
        f = self.f
        # This is the retained prospective pilot's admitted CI mode, selected
        # at enrollment. Unknown/constrained current feature policy still refuses PUSH.
        _, token = f.c.invocation()
        self.assertEqual(f.c.run(reviewed=token, authorized=True)['status'], 'LOCAL_DRAFT_CODE_REVIEWED')
        pub = PersonalPublication(f.c, transport=f.http)
        pub.preview()
        rules, effects = deepcopy(f.http.server.rules), deepcopy(f.http.effects)
        f.http.server.rules.append({'type': 'required_status_checks'})
        try:
            with self.assertRaises(ADPError) as policy:pub.preview()
            self.assertEqual(getattr(policy.exception, 'reason', None), 'FEATURE_POLICY_UNVERIFIED')
            self.assertEqual(f.http.effects, effects)
        finally:
            f.http.server.rules[:] = rules
        f.local_and_publish(); self.accepted()
        selected = AdvanceSelection(('NEXT',), 'NEXT', authorize_memory=True, next_choices=f.next_choices(2))
        with self.assertRaisesRegex(ADPError, 'settled original REPORT'):
            f.c.advance_preview(selected, transport=f.http)
        self.report()
        identity = typed(Identity, f.personal.intent['original']['identity'])
        receipt = f.c.track.accepted(identity)
        with self.assertRaisesRegex(ADPError, 'Synchronize'):
            f.c.advance_preview(selected, transport=f.http)
        f.synchronize(receipt['merge'])
        f.personal.feature.rename(f.personal.feature.with_name('unavailable-outer-next-predecessor'))
        f.c = ProductCoordinator(load_state(f.personal.directory), f.transport, None,
            runtime=f.runtime, clock=lambda:f.now)
        parent = f.c.memory
        before, workers, effects = parent.inspect(), deepcopy(f.c.workers.records()), deepcopy(f.http.effects)
        requests = len(f.requests)
        path = f.c.track.completion_path(identity)
        raw = path.read_bytes()
        withheld = path.with_suffix('.missing-fact-fixture')
        def unavailable(owner, *, own=False, conflict=False):
            if conflict:
                broken = deepcopy(receipt); broken['setup'] = 'personal:'+('0'*64)
                path.write_text(json.dumps(broken))
            else:
                path.rename(withheld)
            try:
                with patch.object(f.transport, 'get', side_effect=AssertionError('No native discovery for missing facts')) as discovery, \
                        patch.object(f.http, 'request', side_effect=AssertionError('No native qualification for missing facts')) as native:
                    with self.assertRaisesRegex(ADPError, 'Accepted completion' if conflict else 'Required accepted completion fact'):
                        owner.track.status()
                    if own:
                        with self.assertRaisesRegex(ADPError, 'actual accepted original predecessor'):
                            owner.advance_preview(selected, transport=f.http)
                    discovery.assert_not_called(); native.assert_not_called()
                if not own:
                    # The child was already admitted. Its selected task still
                    # observes its own contract without consulting old facts.
                    get, calls = f.transport.get, []
                    def selected_read(route, **kw):
                        calls.append(route)
                        if route == f.prefix+'/issues/1' or route.startswith(f.prefix+'/issues/1/'):
                            raise AssertionError('No predecessor discovery in admitted child')
                        return get(route, **kw)
                    with patch.object(f.transport, 'get', selected_read), \
                            patch.object(DependencyPlanner, 'plan', side_effect=AssertionError('No planning during admitted child')) as planning:
                        current = owner.fresh()
                        self.assertEqual(next(i.number for i in current.snapshot.issues if i.identity.issue_id == child.plan['issue_id']), 2)
                        with patch.object(owner.track, 'accepted', side_effect=AssertionError('No historical facts during selected observation')) as facts:
                            observed = owner.track.current(task=child.plan['issue'])
                            self.assertEqual(next(i.number for i in observed.snapshot.issues if i.identity.issue_id == child.plan['issue_id']), 2)
                            facts.assert_not_called()
                        planning.assert_not_called()
                    self.assertFalse(any(p == f.prefix+'/issues/1' or p.startswith(f.prefix+'/issues/1/') for p in calls))
            finally:
                if conflict:path.write_bytes(raw)
                else:withheld.rename(path)
        with patch.object(PersonalTrack, 'audit_accepted', side_effect=AssertionError('No old product audit')) as audit, \
                patch.object(f.runtime, 'observe', side_effect=AssertionError('No old Worker observation')) as observe:
            unavailable(f.c, own=True)
            first = f.c.advance_preview(selected, transport=f.http)
            self.assertEqual(first['result']['subject'], 'NEXT')
            f.transport.api.responses[f.prefix+'/issues/1'].body['body'] += ' Later accepted-task work.'
            f.all_pulls[0]['body'] += ' Later historical PR edit.'
            self.assertEqual(f.c.advance_preview(selected, transport=f.http)['approval'], first['approval'])
            successor = f.transport.api.responses[f.prefix+'/issues/2'].body
            body = successor['body']; successor['body'] += ' Changed successor material.'
            self.assertNotEqual(f.c.advance_preview(selected, transport=f.http)['approval'], first['approval'])
            successor['body'] = body
            altered = replace(selected, next_choices=replace(selected.next_choices, paths=('other',)))
            with self.assertRaisesRegex(ADPError, 'changed under the original invocation lease'):
                f.c.advance(altered, reviewed=first['approval'], authorized=True, transport=f.http)
            self.assertEqual(parent.inspect(), before)
            proposal = f.c.advance(selected, reviewed=first['approval'], authorized=True, transport=f.http)
            self.assertEqual(proposal['status'], 'NEXT_PROPOSED')
            wrong = replace(selected, next_reviewed='personal-next:'+('0'*64),
                setup_approved=proposal['result']['setup_approval'])
            wrong_view = f.c.advance_preview(wrong, transport=f.http)
            with self.assertRaisesRegex(ADPError, 'Exact successor approvals changed'):
                f.c.advance(wrong, reviewed=wrong_view['approval'], authorized=True, transport=f.http)
            self.assertEqual(parent.inspect(), before)
            approved = replace(selected, next_reviewed=proposal['result']['approval'],
                setup_approved=proposal['result']['setup_approval'])
            outer = f.c.advance_preview(approved, transport=f.http)
            result = f.c.advance(approved, reviewed=outer['approval'], authorized=True, transport=f.http)
            self.assertEqual(result['status'], 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
            child = load_state(Path(result['directory']))
            self.assertEqual(child.plan['checkout']['head'], receipt['merge'])
            self.assertEqual(child.plan['issue'], 2)
            self.assertIsNone(parent.inspect()['state']['owner'])
            self.assertTrue(child.memory().inspect()['local_owner'])
            self.assertFalse((child.state/'run.json').exists())
            self.assertEqual(list((child.state/'workers').glob('*.json')), [])
            after = parent.inspect()
            intent = (f.personal.state/'next-intent.json').read_bytes()
            replay = f.c.advance(approved, reviewed=outer['approval'], authorized=True, transport=f.http)
            self.assertEqual(replay['status'], 'NEXT_ALREADY_ENROLLED')
            self.assertEqual(parent.inspect(), after)
            self.assertEqual((f.personal.state/'next-intent.json').read_bytes(), intent)
            child_owner = ProductCoordinator(child, f.transport, None, runtime=f.runtime, clock=lambda:f.now)
            unavailable(child_owner)
            unavailable(child_owner, conflict=True)
            self.assertEqual(path.read_bytes(), raw)
            audit.assert_not_called(); observe.assert_not_called()
        self.assertEqual(f.c.workers.records(), workers)
        self.assertEqual(len(f.requests), requests)
        self.assertEqual(f.http.effects, effects)

    def test_new_direct_blocker_before_scope_refuses_without_following_target(self):
        f = self.f
        route = f.prefix+'/issues/1/dependencies/blocked_by?per_page=100&page=1'
        target = f.transport.api.responses[f.prefix+'/issues/2'].body
        f.transport.api.responses[route] = type(f.transport.api.responses[route])(200, [target])
        calls = []
        get = f.transport.get
        def selected(path, **kw):
            calls.append(path)
            if path == f.prefix+'/issues/2' or path.startswith(f.prefix+'/issues/2/'):
                raise AssertionError('Do not recursively follow the new blocker')
            return get(path, **kw)
        with patch.object(f.transport, 'get', selected):
            _, token = f.c.invocation()
            with self.assertRaises(ADPError) as refused:
                f.c.run(reviewed=token, authorized=True)
        self.assertEqual(getattr(refused.exception, 'reason', None), 'WORK_CONTRACT_CHANGED')
        self.assertEqual(f.c.workers.records(), [])
        self.assertFalse(any('/issues/2/' in p or p == f.prefix+'/issues/2' for p in calls))

    def test_next_missing_conflicting_fact_and_unsettled_effect_stay_at_boundary(self):
        f = self.f
        f.local_and_publish(); self.accepted(); self.report()
        identity = typed(Identity, f.personal.intent['original']['identity'])
        receipt = f.c.track.accepted(identity)
        f.synchronize(receipt['merge'])
        choices = f.next_choices(2)
        path = f.c.track.completion_path(identity)
        raw = path.read_bytes()
        path.rename(path.with_suffix('.retained'))
        try:
            with self.assertRaises(ADPError):f.c.track.next_preview(f.product, choices)
        finally:
            path.with_suffix('.retained').rename(path)
        value = read_private(path); value['setup'] = 'personal:'+('0'*64)
        path.write_text(json.dumps(value))
        try:
            with self.assertRaises(ADPError):f.c.track.next_preview(f.product, choices)
        finally:
            path.write_bytes(raw)
        # An actually pending canonical effect is checked independently of the
        # accepted fact; absence of a private native proof cannot bless it.
        from adp.execution_memory import ExecutionJournal
        journal = ExecutionJournal(f.c.memory, clock=f.c.clock)
        action = deepcopy(next(a for a in journal.inspect()['state']['execution']['actions'].values() if a['operation']=='PUSH'))
        action.pop('effect'); action.update(status='SUBMITTED', observation=None)
        identifier = digest({'synthetic-unsettled-effect': action})
        journal.change(lambda execution, state, tasks: execution['actions'].update({identifier: action}))
        try:
            with self.assertRaises(ADPError):f.c.track.next_preview(f.product, choices)
        finally:
            journal.change(lambda execution, state, tasks: execution['actions'].pop(identifier))
        f.personal.feature.rename(f.personal.feature.with_name('unavailable-completed-feature'))
        with patch.object(f.runtime, 'observe', side_effect=AssertionError('No old Worker replay')) as observe, \
                patch.object(PersonalTrack, 'audit_accepted', side_effect=AssertionError('No old qualification')) as audit:
            proposal = f.c.track.next_preview(f.product, choices)
            result = f.c.track.next(f.product, choices, reviewed=proposal['approval'],
                setup_approval=proposal['setup_approval'], authorized=True)
            self.assertEqual(result['status'], 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
            replay = f.c.track.next(f.product, choices, reviewed=proposal['approval'],
                setup_approval=proposal['setup_approval'], authorized=True)
            self.assertEqual(replay['status'], 'NEXT_ALREADY_ENROLLED')
            audit.assert_not_called(); observe.assert_not_called()
        self.assertEqual(path.read_bytes(), raw)


class TaskDiscoveryBoundaryTests(unittest.TestCase):
    def test_other_planning_modes_retain_missing_repository_history(self):
        from discovery_fixtures import discover, issue
        first, _ = discover([issue(1, name='alpha/product')], name='alpha/product', rid='repo-A')
        second, _ = discover([issue(1, name='beta/product')], name='beta/product', rid='repo-B')
        planner = DependencyPlanner(clock=lambda:100)
        previous = planner.plan((first, second))
        refreshed = planner.plan((first,), previous=previous)
        historical = next(c for c in refreshed.candidates if c.identity.repository_id == 'repo-B')
        self.assertEqual(historical.status, 'UNKNOWN')
        self.assertEqual(historical.repository, second.repository)

    def test_task_hydration_is_constant_and_planning_consumes_terminal_facts(self):
        from adp.discovery_github import GitHubDiscoveryAdapter, FixtureTransport, Response
        from adp.discovery_types import Selection
        from discovery_fixtures import issue, pull, responses
        counts = []
        for count in (0, 1, 3):
            rows = [issue(n) for n in range(1, count+2)]
            entries = responses(rows, [pull(10)])
            prefix = '/repos/alpha/product'
            for n in range(2, count+2):
                entries[prefix+'/issues/'+str(n)+'/dependencies/blocked_by?per_page=100&page=1'] = Response(200, [rows[n-2]])
            calls, forbidden = [], []
            native = FixtureTransport(entries)
            class Transport:
                def get(self, path):
                    calls.append(path)
                    if any(path == prefix+'/issues/'+str(n) or path.startswith(prefix+'/issues/'+str(n)+'/') for n in range(1, count+1)):
                        forbidden.append(path)
                        raise AssertionError('Task discovery expanded a predecessor')
                    return native.get(path)
            snapshot = GitHubDiscoveryAdapter('alpha/product', Transport(), task=count+1, clock=lambda:100).discover()
            self.assertEqual(forbidden, [])
            self.assertTrue(any('/issues/'+str(count+1)+'/dependencies/blocked_by' in p for p in calls))
            counts.append(len(calls))
            chosen = next(i for i in snapshot.issues if i.number == count+1)
            self.assertEqual(len([r for r in chosen.relations if r.kind=='BLOCKED_BY']), bool(count))
        self.assertEqual(len(set(counts)), 1, counts)
