"""H6 composed production CLI qualification, controlled native participants only.

No live model, target, pilot, installation or authority is exercised here.
"""
from collections import Counter
from contextlib import contextmanager, nullcontext
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

from adp.codex_runtime import CodexExecRuntime
from adp.discovery_schema import digest
from adp.errors import ADPError
from adp.execution_memory import invocation_lock
from adp.git import value
from adp.network_http import Response
from adp.personal_ci import github_ci_required
from adp.personal_product import PersonalProduct
from adp.personal_product_review import ProductCoordinator
from adp.personal_publication import PersonalPublication
from adp.personal_rules import PERSONAL_REF_QUERY
from adp.personal_storage import PersonalBlocked, load_state
from adp.personal_workers import PersonalWorkers
from adp.runtime_limits import RuntimeLimits, RuntimeSettings, causal_details, current_budget, current_request
from adp.schema import encode, key
from test_personal_hotfix_lifecycle import LifecycleCLI
import test_lifecycle_consumers as consumers
import test_personal_plan_material as private_plan


CONTENT = 'qualified H6 product\n'
TICKET = 'Write product exactly as ' + repr(CONTENT) + '; preserve every other file.'


class ProductReadTrace:
    """Count original transport entries before diagnostics can drop a scope."""
    request_ms = 2600

    def __init__(self, http):
        self.http = http
        self.at_ms = int(time.monotonic() * 1000)
        self.calls = []
        self.proposals = []
        self.decision = None
        self.proposal = None
        self.mutations = 0
        self.scope = 0
        self.budget = None
        self.inside_request = False
        self.discovery_reads = 0
        self.discovery_by_decision = Counter()
        self.review_budget_ms = None
        self.dispatch_clock = None
        self.native_elapsed_ms = None

    @contextmanager
    def capture(self, runtime):
        request = self.http.request
        read_discovery = self.http.f.transport.get
        dispatch = runtime.dispatch
        wait = runtime.wait
        create_name = '_create_pr' if hasattr(PersonalProduct, '_create_pr') else 'create_pr'
        create = getattr(PersonalProduct, create_name)
        pr = PersonalProduct._proposed
        execution = PersonalProduct.execution_preview
        # The real supervisor runs in a child. Give it the same clock origin
        # as the harness so its genuine receipt can bind the physical attempt.
        clock = runtime.directory / 'fixture-clock'
        shim = runtime.directory / 'fixture-supervisor.py'
        shim.write_text('import runpy, time\nfrom pathlib import Path\n'
            f'origin = int(Path({str(clock)!r}).read_text()) / 1000\n'
            'native = time.monotonic\nstarted = native()\n'
            'time.monotonic = lambda: origin + native() - started\n'
            f'runpy.run_path({str(runtime.supervisor)!r}, run_name="__main__")\n')

        def launch(worker, **kwargs):
            clock.write_text(str(self.at_ms))
            self.dispatch_clock = kwargs.get('dispatch_clock')
            with patch.object(runtime, 'supervisor', shim):
                return dispatch(worker, **kwargs)

        def finish(request_id):
            result = wait(request_id)
            receipt = runtime.directory / (request_id + '.stop.json')
            if receipt.exists():
                stopped = json.loads(receipt.read_bytes())['capture']['stopped_ms']
                self.native_elapsed_ms = stopped - self.dispatch_clock['started_ms']
                self.at_ms = max(self.at_ms, stopped)
            return result

        def record(kind, operand):
            budget = current_budget()
            if budget is not self.budget:
                self.scope += 1
                self.budget = budget
            self.calls.append((self.decision, budget.name if budget else 'discovery', self.scope,
                self.proposal, self.mutations, kind, repr(operand)))

        def discovery(path):
            if not self.inside_request:
                route = urlsplit(path)
                record('read', (route.path, sorted(parse_qsl(route.query))))
                self.discovery_reads += 1
                self.discovery_by_decision[self.decision] += 1
            return read_discovery(path)

        def count(method, path, body, **kwargs):
            route = urlsplit(path)
            if route.path == '/graphql':
                operand = (' '.join(body['query'].split()), sorted(body['variables'].items()))
                read = not body['query'].lstrip().startswith('mutation')
            else:
                operand = (route.path, sorted(parse_qsl(route.query)))
                read = method == 'GET'
            record('read' if read else 'write', operand)
            self.inside_request = True
            try:
                return request(method, path, body, **kwargs)
            finally:
                self.inside_request = False
                self.at_ms += self.request_ms
                if not read:
                    self.mutations += 1

        def created(owner, *args, **kwargs):
            result = create(owner, *args, **kwargs)
            task = owner.c.memory.observation()['tasks'][key(owner.c.task_id)]
            self.review_budget_ms = owner.guard._task_remaining(task, require_active=True)
            return result

        def proposal(function):
            def observed(owner, operation, **kwargs):
                earlier = self.proposal
                self.proposal = (operation, 'reconstructed' if kwargs.get('approved') else 'initial')
                start = len(self.calls)
                try:
                    return function(owner, operation, **kwargs)
                finally:
                    self.proposals.append((*self.proposal, len(self.calls) - start))
                    self.proposal = earlier
            return observed

        with patch('time.monotonic', side_effect=lambda: self.at_ms / 1000), \
                patch.object(self.http, 'request', count), \
                patch.object(self.http.f.transport, 'get', discovery), \
                patch.object(runtime, 'dispatch', launch), patch.object(runtime, 'wait', finish), \
                patch.object(PersonalProduct, create_name, created), \
                patch.object(PersonalProduct, '_proposed', proposal(pr)), \
                patch.object(PersonalProduct, 'execution_preview', proposal(execution)):
            yield

    def evidence(self):
        counts = Counter(self.calls)
        return [{'decision': decision, 'operation': operation, 'scope': scope, 'proposal': proposal,
            'preceding_mutations': mutations, 'kind': kind, 'operand': operand, 'count': count}
            for (decision, operation, scope, proposal, mutations, kind, operand), count in counts.items()]


class ComposedReviewFixture(LifecycleCLI):
    class Fixture(private_plan.PlanMaterialCLI.Fixture):
        def setUp(self):
            super().setUp()
            self.transport.api.responses[self.prefix + '/issues/1'].body['body'] = TICKET

        def local_and_publish(self):
            super().local_and_publish()  # Existing port preparation only; no PUSH.
            self.http.runtime_settings = self.http.server.runtime_settings = RuntimeSettings(RuntimeLimits(operation_timeout_seconds=300))
            self.command.write_text('''#!/usr/bin/env python3
import json,os,subprocess,sys
from pathlib import Path
if '--version' in sys.argv:print('controlled-H6-participant');sys.exit(0)
if '--help' in sys.argv:print('--json --output-schema --ephemeral --ignore-user-config --sandbox');sys.exit(0)
context=json.loads(sys.stdin.read().split('\\n',1)[1]);purpose=context['purpose']
root=Path(sys.argv[sys.argv.index('-C')+1])
assert context['original']['body']=='''+repr(TICKET)+'''
assert context['paths']==['product'] and context['development_protocol']==2
print(json.dumps({'type':'thread.started','thread_id':'controlled-H6:'+str(os.getpid())}),flush=True)
def git(*args):return subprocess.check_output(['git','-C',str(root),*args],text=True).strip()
if purpose=='original':assert (root/'product').read_text()=='unchanged\\n'
else:
 if purpose=='develop':(root/'product').write_text('''+repr(CONTENT)+''')
 assert (root/'product').read_text()=='''+repr(CONTENT)+'''
 if purpose=='candidate':assert git('diff','--cached','--name-only')=='product'
 if purpose in ('code','product'):
  assert git('rev-parse','HEAD')==context['revision']
  assert git('diff-tree','--no-commit-id','--name-only','-r','HEAD')=='product'
  assert subprocess.check_output(['git','-C',str(root),'show',context['revision']+':product'],text=True)=='''+repr(CONTENT)+'''
summary='Controlled independent H6 '+purpose+' assertion of original, scope, staged/source bytes'
if purpose=='develop':
 subprocess.check_call([sys.executable,'-I','-c',"from pathlib import Path;assert Path('product').read_text()=="+repr('''+repr(CONTENT)+''')],cwd=root)
 summary=json.dumps({'change':'Exact admitted product edit','checks':[{'command':'controlled native Python assertion of actual product bytes','outcome':'PASS','result':'Exact content matched'}],'limitations':'Controlled fixture participant; no live model qualification'})
result={'outcome':'PASS','approved':purpose!='develop','criteria':[] if purpose=='develop' else [purpose],'summary':summary,'forensic':None}
print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':json.dumps(result)}}),flush=True)
print(json.dumps({'type':'turn.completed'}),flush=True)
''')
            self.command.chmod(0o700)
    fixture_type = Fixture

    def setUp(self):
        # Explicit fixture profile matches the retained pilot; no production
        # default, user configuration or watchdog is changed.
        settings = RuntimeSettings(RuntimeLimits(operation_timeout_seconds=300))
        self.enterContext(patch('adp.runtime_limits.load_runtime_limits', return_value=settings))
        super().setUp()
        self.proofs = []
        self.original_diagnostics = {}
        self.addCleanup(self.retain)

    def reopen(self):
        f = self.f
        f.runtime = CodexExecRuntime(f.personal.state/'runtime', executable=str(f.command))
        dispatch = f.runtime.dispatch
        def launched(request, **kwargs):
            f.requests.append(request)
            return dispatch(request, **kwargs)
        f.runtime.dispatch = launched
        return super().reopen()

    def retain(self):
        destination = os.environ.get('ADP_HOTFIX_EVIDENCE_DIRECTORY')
        if destination:
            path = Path(destination) / self._testMethodName
            path.mkdir(mode=0o700, parents=True)
            (path / 'proof.json').write_text(json.dumps(self.proofs, indent=2) + '\n')
            saved = path / 'original-diagnostics'; saved.mkdir(mode=0o700)
            for sha, raw in self.original_diagnostics.items(): (saved/(sha+'.json')).write_bytes(raw)
            shutil.copytree(self.f.base, path / 'fixture', symlinks=True)

    def emit(self, phase, **facts):
        row = dict(phase=phase, **facts); self.proofs.append(row)
        print('H6_COMPOSED ' + json.dumps(row, sort_keys=True), flush=True)

    def published(self, *, script_publication=False):
        p = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
        self.ok('run', '--reviewed', p['approval'], '--authorize-execution', status='LOCAL_DRAFT_CODE_REVIEWED')
        p = self.ok('publication-preview', status='PUBLICATION_PROPOSED')
        publication_clock = nullcontext()
        if script_publication:
            # Keep setup host latency separate from the measured REVIEW fault.
            publication = ProductReadTrace(self.f.http)
            publication.request_ms = 50
            publication_clock = publication.capture(self.f.runtime)
        with publication_clock:
            self.ok('publish', '--reviewed', p['approval'], '--authorize-publication', '--accept-plan-unavailable',
                '--assume-administrative-quiescence', '--confirm-project-publication-rules', status='PUBLISHED_UNACCEPTED')
        self.current_authority()

    def published_pr(self, *, script_publication=False):
        self.published(script_publication=script_publication)
        p = self.ok('pr-preview', '--title', self.title, '--body', self.body, status='PR_PROPOSED')
        self.ok('pr-create', '--reviewed', p['approval'], '--title', self.title, '--body', self.body,
            '--authorize-pr', '--accept-plan-unavailable', *self.effect, status='PR_PRESENT')
        self.reopen()

    def spend_until(self, trace, remaining_ms):
        with invocation_lock(self.f.c.memory.control, memory=self.f.c.memory):
            self.f.c.open_task_clock()
            interval = self.clock()
            trace.at_ms = interval['open']['started_ms'] + interval['allowance_ms'] - interval['charged_ms'] - remaining_ms
            self.f.c.close_task_clock()

    @contextmanager
    def final_review_inventory(self, trace, *, close=True, change=None, before_save=False):
        """Observe a real REVIEW pull and vary either the external state or only its scoped response."""
        f = self.f
        self.assertFalse(close and change is not None)
        before_entries = len(trace.calls)
        workers = deepcopy(f.c.workers.records())
        launches = len(f.requests)
        roles = f.c.workers.role_usage()
        final = PersonalProduct._execute_selected
        pull = PersonalProduct.pull
        request = f.http.request
        observations = {}
        owner = None
        observing = False
        linked = None

        def snapshot(product):
            observed = product.c.memory.observation()
            return deepcopy({
                'journal': product.record(_observed=observed),
                'workers': product.c.workers.records(),
                'assignments': observed['tasks'][key(product.c.task_id)]['assignments'],
                'guard': observed['state']['progress_guard'],
                'roles': product.c.workers.role_usage(), 'launches': len(f.requests),
                'receipts': {p.name: p.read_bytes() for p in f.runtime.directory.glob('*.stop.json')},
                'forge': (f.http.effects, f.http.server.mutations),
            })

        def selected(product, operation, entry, *args, **kwargs):
            nonlocal owner
            if operation != 'REVIEW':
                return final(product, operation, entry, *args, **kwargs)
            self.assertIsNone(owner)
            owner = product
            try:
                return final(product, operation, entry, *args, **kwargs)
            finally:
                owner = None

        def inspect_pull(product, **kwargs):
            nonlocal observing, linked, owner
            if before_save:
                budget = current_budget()
                if budget is None or budget.name != 'product.review_admission':
                    return pull(product, **kwargs)
                self.assertIsNone(owner)
                owner = product
            elif owner is not product:
                return pull(product, **kwargs)
            self.assertNotIn('before', observations)
            before = snapshot(product)
            entry = before['journal']['execution'][-1]
            self.assertEqual((entry['view']['operation'], entry['phase']),
                ('REVIEW', 'COMPLETE' if before_save else 'PREPARED'))
            self.assertEqual((before['workers'], before['launches'], before['roles']), (workers, launches, roles))
            identity = before['journal']['pull']
            linked, = [item for item in f.all_pulls if str(item['id']) == identity['id']]
            observations['before'] = before
            observing = True
            try:
                return pull(product, **kwargs)
            finally:
                observing = False
                if before_save:
                    owner = None

        def observe(method, path, body, **kwargs):
            response = request(method, path, body, **kwargs)
            if not observing or method != 'GET':
                return response
            before = observations['before']
            identity = before['journal']['pull']
            base = before['journal']['execution'][-1]['view']['facts']
            prefix = f.prefix + '/pulls'
            if path == prefix + '/' + str(identity['number']):
                self.assertNotIn('detail', observations)
                item = json.loads(response.body)
                self.assertEqual((response.status, str(item['id']), item['node_id'], item['state']),
                    (200, identity['id'], identity['node_id'], 'open'))
                self.assertEqual((item['head']['ref'], item['head']['sha']),
                    (owner.target.branch, before['journal']['execution'][-1]['view']['revision']))
                self.assertEqual((item['base']['ref'], item['base']['sha']),
                    (base['base_ref'].removeprefix('refs/heads/'), base['base_sha']))
                self.assertEqual(snapshot(owner), before)
                observations.update(detail=item, detail_at=len(trace.calls) - before_entries,
                    writes_at_detail=trace.mutations)
                if close:
                    linked['state'] = 'closed'
            elif 'detail' in observations:
                route = urlsplit(path)
                head_filter = owner.target.owner + ':' + owner.target.branch
                if route.path == prefix and dict(parse_qsl(route.query)).get('head') == head_filter:
                    self.assertNotIn('inventory_at', observations)
                    item, = json.loads(response.body)
                    state = 'closed' if close else 'open'
                    detail = observations['detail']
                    self.assertEqual((response.status, item['state']), (200, state))
                    for field in ('id', 'node_id', 'head', 'base', 'title', 'body'):
                        self.assertEqual(item[field], detail[field])
                    self.assertEqual(snapshot(owner), before)
                    observations['inventory_at'] = len(trace.calls) - before_entries
                    if change is not None:
                        self.assertEqual(item, detail)
                        self.assertEqual((item['number'], item['head']['repo']['id'], item['base']['repo']['id']),
                            (10, 17, 17))
                        change(item)
                        self.assertNotEqual(encode(item), encode(detail))
                        return Response(200, encode([item]))
            return response

        try:
            with patch.object(f.http, 'request', observe), patch.object(PersonalProduct, '_execute_selected', selected), \
                    patch.object(PersonalProduct, 'pull', inspect_pull):
                yield observations
        finally:
            if linked is not None and close:
                linked['state'] = 'open'
        self.assertIn('detail_at', observations)
        self.assertIn('inventory_at', observations)
        self.assertGreater(observations['inventory_at'], observations['detail_at'])
        observations['transport'] = len(trace.calls) - before_entries
        observations['writes'] = trace.mutations
        self.reopen()
        observations['after'] = snapshot(f.product)

    def assert_final_inventory_refusal(self, trace, observations, *, transport, writes=0, reservation=None):
        self.assertIn('detail_at', observations)
        self.assertEqual((observations['transport'], observations['inventory_at'], observations['writes']),
            (transport, transport, writes))
        self.assertEqual(observations['writes_at_detail'], writes)
        self.assertEqual(observations['after'], observations['before'])
        self.assertEqual(observations['after']['journal']['execution'][-1]['reservation'], reservation)
        self.assertIsNone(trace.dispatch_clock)
        self.assertIsNone(self.clock()['open'])
        self.emit('FINAL_REVIEW_PR_REFUSED', detail=observations['detail_at'], inventory=observations['inventory_at'],
            transport=transport, writes=writes, reason='REQUIRED_PR_OBSERVATION_UNVERIFIED')

    def accounted_unknown_review(self, *, script_publication=False):
        f = self.f
        marker = "print(json.dumps({'type':'item.completed'"
        script = f.command.read_text()
        self.assertEqual(script.count(marker), 1)
        f.command.write_text(script.replace(marker,
            "if purpose=='product' and 'reassessment' not in context:"
            "result.update(approved=False,outcome='UNKNOWN',criteria=[])\n" + marker))
        self.published_pr(script_publication=script_publication)
        options = ('--for-operation', 'review')
        initial = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
        unknown, code = self.command('product-resume', *options, '--reviewed', initial['approval'], '--authorize-execution')
        self.assertEqual((code, unknown['status']), (4, 'UNKNOWN'), unknown)
        self.reopen()
        prior = self.ok('product-status', status='PR_DRAFT')['result']['product_review']
        self.assertEqual((prior['accounting'], prior['verdict']['outcome']), ('ACCOUNTED', 'UNKNOWN'))
        return prior

    def first_review_inventory(self, *, close, change=None):
        self.published_pr(script_publication=True)
        f = self.f
        options = ('--for-operation', 'review')
        proposed = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
        self.reopen()
        trace = ProductReadTrace(f.http)
        args = (*options, '--reviewed', proposed['approval'], '--authorize-execution')
        with trace.capture(f.runtime), self.final_review_inventory(trace, close=close, change=change) as observations:
            result, code = self.command('product-resume', *args)
        if close:
            self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
            self.assertEqual([b['code'] for b in result['blockers']], ['REQUIRED_PR_OBSERVATION_UNVERIFIED'])
            self.assert_final_inventory_refusal(trace, observations, transport=66)
            return
        self.assertEqual((code, result['status'], len(trace.calls), trace.mutations), (0, 'PRODUCT_REVIEWED', 85, 0), result)
        before, after = observations['before'], observations['after']
        self.assertEqual(after['launches'], before['launches'] + 1)
        self.assertEqual(after['roles'], {**before['roles'], 'code_reviewers': before['roles']['code_reviewers'] + 1})
        self.assertEqual(after['forge'], before['forge'])
        new, = [w for w in after['workers'] if w not in before['workers']]
        self.assertEqual((new['phase'], new['attempt']['facts']['stop'], new['observation']['result']['outcome']),
            ('ACCOUNTED', 'STOPPED', 'PASS'))
        self.assertEqual(after['journal']['review'], new['request']['id'])
        self.assertEqual(new['context']['validation_binding'], f.product.validation_binding())
        self.assertEqual(new['context']['actual_post_pr_evidence']['status'],
            'PASS' if github_ci_required(f.personal.plan) else 'NOT_REQUIRED')
        self.assertIsNone(self.clock()['open'])
        replay, code = self.command('product-resume', *args)
        self.assertEqual(code, 4, replay)
        self.reopen()
        self.assertEqual(f.c.workers.records(), after['workers'])
        self.assertEqual(f.product.record(), after['journal'])
        self.assertEqual(len(f.requests), after['launches'])
        self.assertEqual(f.c.workers.role_usage(), after['roles'])
        self.assertEqual((f.http.effects, f.http.server.mutations), after['forge'])
        self.emit('FINAL_REVIEW_PR_MATCHED', detail=observations['detail_at'], inventory=observations['inventory_at'],
            transport=len(trace.calls), writes=trace.mutations, native_stop_ms=trace.native_elapsed_ms)

    def refuse_scoped_change(self, options, proposed, change, *, before_save=False):
        f = self.f
        self.reopen()
        original = deepcopy(f.product.record())
        trace = ProductReadTrace(f.http)
        with trace.capture(f.runtime), self.final_review_inventory(
                trace, close=False, change=change, before_save=before_save) as seen:
            answer, code = self.command('product-resume', *options, '--reviewed', proposed['approval'],
                '--authorize-execution')
        self.assertEqual((code, answer['status']), (4, 'BLOCKED'), answer)
        self.assertEqual([b['code'] for b in answer['blockers']], ['REQUIRED_PR_OBSERVATION_UNVERIFIED'])
        journal = seen['before']['journal']
        if before_save:
            self.assertEqual(journal, original)
        else:
            self.assertEqual({**journal, 'execution': journal['execution'][:-1]}, original)
            self.assertIsNone(journal['execution'][-1]['reservation'])
        self.assert_final_inventory_refusal(trace, seen, transport=seen['inventory_at'],
            reservation=original['execution'][-1]['reservation'] if before_save else None)

    def test_first_review_refuses_conflicting_list_number(self):
        """A new REVIEW retains only its unreserved PREPARED row when the list renumbers the linked PR."""
        self.published_pr(script_publication=True)
        options = ('--for-operation', 'review')
        proposed = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
        self.refuse_scoped_change(options, proposed, lambda row: row.update(number=11))

    def test_reassessment_refuses_list_identity_before_and_after_save(self):
        """A refusal before append permits a fresh decision. A later one preserves the saved attempt."""
        f = self.f
        prior = self.accounted_unknown_review(script_publication=True)['request_id']
        worker = f.c.worker(prior)
        self.assertEqual(worker['attempt']['facts']['stop'], 'STOPPED')
        self.assertEqual(worker['context']['validation_binding'], f.product.validation_binding())
        options = ('--for-operation', 'review', '--reassess-review', prior)
        now = f.now
        proposed = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
        for field, change in (
                ('base repository', lambda row: row['base']['repo'].update(id=18)),
                ('number', lambda row: row.update(number=11)),
                ('URL', lambda row: row.update(html_url=row['html_url'] + '1'))):
            with self.subTest(field=field):
                self.refuse_scoped_change(options, proposed, change, before_save=True)
                fresh = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
                self.assertNotEqual(proposed['approval'], fresh['approval'])
                self.assertEqual(f.now, now)
                proposed = fresh
        self.refuse_scoped_change(options, proposed, lambda row: row.update(merged=True))
        self.assertEqual(f.product.record()['review'], prior)
        self.assertEqual(f.c.worker(prior), worker)


class RequiredReviewInventoryTests(ComposedReviewFixture, unittest.TestCase):
    class Fixture(ComposedReviewFixture.Fixture):
        enroll = consumers.CIConsumers.enroll

    fixture_type = Fixture

    def published_pr(self, *, script_publication=False):
        super().published_pr(script_publication=script_publication)
        f = self.f
        self.assertTrue(github_ci_required(f.personal.plan))
        self.current_authority()
        options = ('--accept-native-job-records',)
        approved = self.ok('ci-preview', *options, status='ADVANCE_PROPOSED')
        setup = ProductReadTrace(f.http)
        setup.request_ms = 50
        with setup.capture(f.runtime):
            self.ok('check-ci', *options, '--reviewed', approved['approval'], '--authorize-execution', status='PASS')
        self.reopen()
        gate = f.product.qualified()
        self.assertEqual((gate['status'], gate['qualified']), ('PASS', True))
        self.assertEqual([(r['name'], r['status']) for r in gate['gate']['results']], [('unit', 'PASS')])

    def test_required_ci_accepts_open_list_without_detail_only_fields(self):
        """A reduced list still permits exactly one stopped Reviewer with the qualified CI binding."""
        def omit(row):
            for name in ('merged', 'mergeable', 'mergeable_state'):
                row.pop(name)
        self.first_review_inventory(close=False, change=omit)


class HotfixComposedQualification(ComposedReviewFixture, unittest.TestCase):
    def test_scoped_review_inventory_schema(self):
        """Compare material fields in real detail/list responses and allow a smaller list projection."""
        self.published_pr(script_publication=True)
        f = self.f
        product = f.product
        detail = product.pull(_match_inventory=True)
        self.assertEqual((detail['number'], detail['state'], detail['base']['repo']['id']), (10, 'open', 17))
        request = f.http.request

        def read(change):
            delivered = []
            def vary(method, path, body, **kwargs):
                result = request(method, path, body, **kwargs)
                route = urlsplit(path)
                if method == 'GET' and route.path == f.prefix + '/pulls':
                    self.assertEqual(dict(parse_qsl(route.query))['head'], product.target.owner + ':' + product.target.branch)
                    rows = json.loads(result.body)
                    self.assertEqual(rows, [detail])
                    change(rows[0])
                    self.assertNotEqual(encode(rows[0]), encode(detail))
                    delivered.append(route.path)
                    return Response(200, encode(rows))
                return result
            with patch.object(f.http, 'request', vary):
                try:
                    return product.pull(_match_inventory=True)
                finally:
                    self.assertEqual(delivered, [f.prefix + '/pulls'])

        for field, change in (
                ('number', lambda r: r.update(number=11)),
                ('numeric type', lambda r: r.update(number=10.0)),
                ('html_url', lambda r: r.update(html_url=r['html_url'] + '1')),
                ('url', lambda r: r.update(url=r['url'] + '1')),
                ('head id type', lambda r: r['head']['repo'].update(id='17')),
                ('head node', lambda r: r['head']['repo'].update(node_id='other')),
                ('base id', lambda r: r['base']['repo'].update(id=18)),
                ('base id type', lambda r: r['base']['repo'].update(id=17.0)),
                ('base node', lambda r: r['base']['repo'].update(node_id='other')),
                ('base name', lambda r: r['base']['repo'].update(full_name='personal/other')),
                ('draft', lambda r: r.update(draft=not r['draft'])),
                ('draft type', lambda r: r.update(draft=int(r['draft']))),
                ('merged', lambda r: r.update(merged=True)),
                ('merged_at', lambda r: r.update(merged_at='2026-11-09T08:00:02Z')),
                ('closed_at', lambda r: r.update(closed_at='2026-11-09T08:00:02Z')),
                ('merged_by', lambda r: r.update(merged_by={'id': 91})),
                ('author', lambda r: r['user'].update(id=92)),
                ('author id type', lambda r: r['user'].update(id=91.0)),
                ('missing number', lambda r: r.pop('number')),
                ('missing URL', lambda r: r.pop('html_url'))):
            with self.subTest(field=field):
                with self.assertRaises(PersonalBlocked) as caught:
                    read(change)
                self.assertEqual(caught.exception.reason, 'REQUIRED_PR_OBSERVATION_UNVERIFIED')
        # GitHubForgeBackend.inventory rejects a foreign head before Product sees a row.
        with self.assertRaisesRegex(ADPError, 'Ambiguous PR inventory'):
            read(lambda r: r['head']['repo'].update(id=18))

        def projection(row):
            for k in ('merged', 'mergeable', 'mergeable_state', 'user', 'draft'):
                row.pop(k)
            row['base']['repo']['full_name'] = row['base']['repo']['full_name'].upper()
            row.update(merged_at=None, closed_at=None, merge_commit_sha='a' * 40)
        self.assertEqual(read(projection), detail)

        # A provisional SHA can become available between observations in either order.
        for earlier, later in ((None, 'a' * 40), ('a' * 40, None), ('a' * 40, 'b' * 40)):
            with self.subTest(earlier=earlier, later=later), patch.dict(f.all_pulls[0], merge_commit_sha=earlier):
                detail = product.pull(_match_inventory=True)
                self.assertEqual(detail['merge_commit_sha'], earlier)
                def change(row):
                    row['merge_commit_sha'] = later
                if earlier is None or later is None:
                    self.assertEqual(read(change), detail)
                else:
                    with self.assertRaises(PersonalBlocked) as caught:
                        read(change)
                    self.assertEqual(caught.exception.reason, 'REQUIRED_PR_OBSERVATION_UNVERIFIED')

    def test_composed_review_refuses_closed_final_pr_inventory(self):
        self.composed_inventory_refusal()

    def test_composed_review_refuses_conflicting_list_base_repository(self):
        """The one PR creation stands. The changed listed base must prevent REVIEW allocation."""
        self.composed_inventory_refusal(lambda row: row['base']['repo'].update(id=18))

    def composed_inventory_refusal(self, change=None):
        self.published(script_publication=True)
        f = self.f
        trace = ProductReadTrace(f.http)
        options = ('--allow-operation', 'PR', '--allow-operation', 'REVIEW', '--stop-after', 'REVIEW',
            '--title', self.title, '--body', self.body, '--accept-plan-unavailable', *self.effect)
        with trace.capture(f.runtime):
            self.spend_until(trace, 79 * trace.request_ms + 171657)
            proposed = self.ok('advance-preview', *options, status='ADVANCE_PROPOSED')
            self.assertEqual((len(trace.calls), trace.mutations), (17, 0))
            with self.final_review_inventory(trace, close=change is None, change=change) as observations:
                result, code = self.command('advance', *options, '--reviewed', proposed['approval'], '--authorize-execution')
        self.assertEqual((code, result['status']), (4, 'BLOCKED'), result)
        self.assertEqual([b['code'] for b in result['blockers']], ['REQUIRED_PR_OBSERVATION_UNVERIFIED'])
        self.assertEqual(trace.proposals, [('PR', 'initial', 18), ('REVIEW', 'initial', 20)])
        self.assert_final_inventory_refusal(trace, observations, transport=111, writes=1)

    def test_first_review_refuses_closed_final_pr_inventory(self):
        self.first_review_inventory(close=True)

    def test_first_review_accepts_matching_final_pr_inventory(self):
        self.first_review_inventory(close=False)

    def test_cold_review_refuses_closed_final_pr_inventory(self):
        self.cold_inventory_refusal()

    def test_cold_review_refuses_conflicting_list_draft(self):
        """The reconstructed proposal cannot override a newer Draft disposition."""
        self.cold_inventory_refusal(lambda row: row.update(draft=not row['draft']))

    def cold_inventory_refusal(self, change=None):
        self.published_pr(script_publication=True)
        f = self.f
        proposed = f.product.execution_preview('REVIEW')
        self.reopen()
        trace = ProductReadTrace(f.http)
        with trace.capture(f.runtime), self.final_review_inventory(
                trace, close=change is None, change=change) as observations, self.assertRaises(PersonalBlocked) as refused:
            f.product.execute('REVIEW', reviewed=proposed['approval'], authorized=True)
        self.assertEqual(refused.exception.reason, 'REQUIRED_PR_OBSERVATION_UNVERIFIED')
        self.assertEqual(trace.proposals, [('REVIEW', 'reconstructed', 20)])
        self.assert_final_inventory_refusal(trace, observations, transport=30)

    def test_submitted_review_accounts_with_closed_final_pr_inventory(self):
        self.account_stopped_review('SUBMITTED')

    def test_stopped_review_accounts_with_closed_final_pr_inventory(self):
        self.account_stopped_review('STOPPED')

    def account_stopped_review(self, phase):
        self.published_pr(script_publication=True)
        f = self.f
        proposed = f.product.execution_preview('REVIEW')
        options = dict(reviewed=proposed['approval'], authorized=True)
        self.reopen()
        save_worker = f.c.workers.save
        interrupted = 'Controlled Product stop before accounting'

        def prevent_stop_save(worker):
            if worker['purpose'] == 'product' and worker['phase'] == 'STOPPED':
                raise OSError(interrupted)
            return save_worker(worker)

        if phase == 'SUBMITTED':
            fault = patch.object(f.c.workers, 'save', side_effect=prevent_stop_save)
        else:
            fault = patch.object(f.c.workers, 'finish', side_effect=OSError(interrupted))
        initial = ProductReadTrace(f.http)
        with initial.capture(f.runtime), fault, self.assertRaisesRegex(OSError, interrupted):
            f.product.execute('REVIEW', **options)
        self.assertEqual(initial.mutations, 0)
        self.assertIsNotNone(initial.native_elapsed_ms)
        original_clock = self.clock()
        self.assertIsNotNone(original_clock['open'])
        journal = f.product.record()
        entry = journal['execution'][-1]
        identifier = entry['reservation']['request_id']
        worker = f.c.worker(identifier)
        self.assertEqual((entry['phase'], journal['review'], worker['phase']), ('PREPARED', None, phase))
        self.assertEqual(worker['observation'] is None, phase == 'SUBMITTED')
        self.assertEqual(f.c.workers.role_usage()['code_reviewers'], 2)
        self.reopen()
        self.assertEqual(self.clock(), original_clock)

        trace = ProductReadTrace(f.http)
        trace.at_ms = max(trace.at_ms, initial.at_ms)
        with trace.capture(f.runtime), self.final_review_inventory(trace) as observations:
            stopped = f.runtime.observe(identifier)
            self.assertTrue(stopped.stopped)
            self.assertEqual(stopped.result.outcome, 'PASS')
            result = f.product.execute('REVIEW', **options)
        before, after = observations['before'], observations['after']
        self.assertEqual(before['journal'], journal)
        self.assertIn(identifier + '.stop.json', before['receipts'])
        for field in ('launches', 'roles', 'receipts', 'forge'):
            self.assertEqual(after[field], before[field])
        accounted = f.c.worker(identifier)
        self.assertEqual(tuple(accounted[field] for field in ('request', 'permit', 'assignment')),
            tuple(worker[field] for field in ('request', 'permit', 'assignment')))
        self.assertEqual((accounted['phase'], accounted['attempt']['facts']['stop']), ('ACCOUNTED', 'STOPPED'))
        self.assertEqual(after['workers'], [accounted if row == worker else row for row in before['workers']])
        assignment = worker['assignment']['assignment_id']
        self.assertEqual((before['assignments'][assignment]['status'], after['assignments'][assignment]['status']),
            ('pending', 'accepted'))
        self.assertEqual((after['journal']['review'], after['journal']['execution'][:-1]),
            (identifier, journal['execution'][:-1]))
        settled = after['journal']['execution'][-1]
        self.assertEqual((settled['phase'], settled['reservation']), ('COMPLETE', entry['reservation']))
        self.assertEqual((result['status'], result['accounting'], result['receipt'], result['permission_to_continue']),
            ('PRODUCT_REVIEWED', 'ACCOUNTED', stopped.receipt, 'NOT_GRANTED_BY_RESULT'))
        self.assertIsNone(trace.dispatch_clock)
        self.assertEqual(trace.mutations, 0)
        closed_clock = self.clock()
        self.assertIsNone(closed_clock['open'])
        self.assertGreater(closed_clock['charged_ms'], original_clock['charged_ms'])
        observed = f.c.memory.inspect()
        replay = f.product.execute('REVIEW', **options)
        self.assertEqual((replay['execution'], replay['observation']['receipt']), ('NOT_REPEATED', stopped.receipt))
        self.assertEqual((f.c.memory.inspect(), f.product.record(), len(f.requests), f.http.effects, f.http.server.mutations),
            (observed, after['journal'], after['launches'], *after['forge']))
        self.emit('FINAL_REVIEW_STOP_ACCOUNTED', retained_phase=phase, transport=observations['transport'],
            detail=observations['detail_at'], inventory=observations['inventory_at'])

    def test_composed_pr_review_read_counts(self):
        self.published(script_publication=True)
        f = self.f
        earlier = deepcopy(f.c.workers.records())
        trace = ProductReadTrace(f.http)
        options = ('--allow-operation', 'PR', '--allow-operation', 'REVIEW', '--stop-after', 'REVIEW',
            '--title', self.title, '--body', self.body, '--accept-plan-unavailable', *self.effect)
        with trace.capture(f.runtime):
            # H12 uses 79 timed calls through PR accounting in this script.
            # Leave the same 171.657 s as the pilot at the REVIEW boundary.
            self.spend_until(trace, 79 * trace.request_ms + 171657)
            before = self.clock()['charged_ms']
            trace.decision = 'preview'
            p = self.ok('advance-preview', *options, status='ADVANCE_PROPOSED')
            trace.decision = 'apply'
            result, code = self.command('advance', *options, '--reviewed', p['approval'], '--authorize-execution')
        self.reopen()
        self.emit('PR_REVIEW_COUNTS', proposals=trace.proposals, transport=len(trace.calls),
            instant_discovery_reads=trace.discovery_reads, review_budget_ms=trace.review_budget_ms,
            charged_ms=self.clock()['charged_ms'] - before, groups=trace.evidence(), result=result['status'])
        self.assertEqual((code, result['status']), (0, 'PRODUCT_REVIEWED'), (result, self.rejections[-3:]))
        self.assertAlmostEqual(trace.review_budget_ms, 171657, delta=1)
        self.assertEqual([p for p in trace.proposals if p[0] == 'REVIEW'], [('REVIEW', 'initial', 20)])
        self.assertEqual([p for p in trace.proposals if p[0] == 'PR'], [('PR', 'initial', 18)])
        self.assertEqual(len(trace.calls), 147)
        self.assertEqual(Counter((decision, kind) for decision, _, _, _, _, kind, _ in trace.calls),
            {('preview', 'read'): 17, ('apply', 'read'): 129, ('apply', 'write'): 1})
        self.assertEqual(trace.discovery_reads, 19)
        measured = {}
        for decision, receipt, total in (('preview', p, 17), ('apply', result, 130)):
            digest = receipt['runtime_diagnostics']['sha256']
            path = f.personal.state / 'runtime-diagnostics' / (digest + '.json')
            raw = path.read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)
            accounting = json.loads(raw)['request_accounting']
            budget_entries = accounting['completed']['transport_calls']
            additional_entries = accounting['completed']['adapter_only_records']
            measured[decision] = (budget_entries, additional_entries, trace.discovery_by_decision[decision])
            self.assertEqual(additional_entries, trace.discovery_by_decision[decision], measured)
            self.assertEqual(budget_entries, total - additional_entries, measured)
        self.emit('PR_REVIEW_DIAGNOSTIC_COVERAGE', entries=measured)
        self.assertTrue(any(row['operation'] == 'personal.worker_admission' for row in trace.evidence()))
        self.assertEqual([stage['stage'] for stage in result['stages']], ['PR', 'REVIEW'])
        records = f.c.workers.records()
        self.assertEqual([w for w in records if w['purpose'] != 'product'], earlier)
        product, = [w for w in records if w['purpose'] == 'product']
        self.assertEqual((product['purpose'], product['phase']), ('product', 'ACCOUNTED'))
        self.assertTrue(product['observation']['stopped'])
        self.assertEqual(f.requests[-1].id, product['request']['id'])
        self.assertEqual(len(f.all_pulls), 1)
        self.assertIsNone(self.clock()['open'])

    def test_separate_review_approval_cold_apply_reobserves_changed_operands(self):
        self.published_pr(script_publication=True)
        f = self.f
        preview = f.product.execution_preview('REVIEW')
        self.reopen()
        workers = deepcopy(f.c.workers.records())
        apply = lambda **kwargs: f.product.execute('REVIEW', reviewed=preview['approval'], **kwargs)
        with self.assertRaisesRegex(ADPError, 'Separately authorize'):
            apply(authorized=False)
        with patch.object(f, 'now', preview['result']['expires_at']), self.assertRaises(ADPError):
            apply(authorized=True)
        pull = f.all_pulls[0]
        api = f.transport.api.responses
        issue = api[f.prefix + '/issues/1'].body
        repo = api[f.prefix].body
        branch = api[f.prefix + '/branches/trunk'].body
        for label, item, changes in (
            ('contract', issue, {'body': issue['body'] + ' Changed acceptance.'}),
            ('PR state', pull, {'state': 'closed'}),
            ('PR identity', pull, {'node_id': 'PR-replacement'}),
            ('policy', branch, {'fixture_policy_operand': True}),
            ('permissions', repo['permissions'], {'push': False}),
            ('owner', f.transport.account.body, {'id': 92}),
        ):
            preview = f.product.execution_preview('REVIEW')
            with self.subTest(drift=label), patch.dict(item, changes), self.assertRaises(ADPError):
                apply(authorized=True)
            self.assertEqual(f.c.workers.records(), workers)
        remote = f.product.target.ref
        base = 'refs/heads/trunk'
        for ref, replacement in ((remote, value(f.store, 'rev-parse', base)), (base, f.c.revision())):
            preview = f.product.execution_preview('REVIEW')
            original = value(f.store, 'rev-parse', ref)
            value(f.store, 'update-ref', ref, replacement, original)
            try:
                with self.subTest(ref=ref), self.assertRaises(ADPError):
                    apply(authorized=True)
            finally:
                value(f.store, 'update-ref', ref, original, replacement)
            self.assertEqual(f.c.workers.records(), workers)
        trace = ProductReadTrace(f.http)
        # A separate legacy approval binds its checkpoint. The failed real
        # invocations above closed their own accounting intervals.
        preview = f.product.execution_preview('REVIEW')
        self.reopen()
        with trace.capture(f.runtime):
            result = apply(authorized=True)
        self.assertEqual(result['status'], 'PRODUCT_REVIEWED')
        self.assertEqual([p[:2] for p in trace.proposals], [('REVIEW', 'reconstructed')])
        self.assertEqual([w for w in f.c.workers.records() if w['purpose'] != 'product'], workers)
        self.assertEqual((len(trace.calls), trace.mutations), (49, 0))
        records = f.c.workers.records()
        launches, roles = len(f.requests), f.c.workers.role_usage()
        forge = deepcopy((f.http.effects, f.http.server.mutations))
        self.reopen()
        replay = apply(authorized=True)
        self.assertEqual((replay['status'], replay['execution']), ('RETAINED_OBSERVATION', 'NOT_REPEATED'))
        self.assertEqual(f.c.workers.records(), records)
        self.assertEqual((len(f.requests), f.c.workers.role_usage()), (launches, roles))
        self.assertEqual((f.http.effects, f.http.server.mutations), forge)

    def test_composed_review_checks_late_conflicting_pr_and_direct_blocker(self):
        self.published_pr()
        f = self.f
        admission = ProductCoordinator.observe_work_contract
        observed = []
        conflict_observations = []

        def late_blocker(coordinator, worker):
            from adp.discovery_github import Response
            self.assertEqual(worker['purpose'], 'product')
            responses = f.transport.api.responses
            timeline = f.prefix + '/issues/1/timeline?per_page=100&page=1'
            other = deepcopy(f.all_pulls[0])
            other.update(id=2042, number=42, node_id='PR-conflicting',
                url='https://api.github.com' + f.prefix + '/pulls/42',
                html_url='https://github.com/' + f.name + '/pull/42')
            event = {'event': 'cross-referenced', 'source': {'issue': {**other, 'pull_request': {}}}}
            f.all_pulls.append(other)
            try:
                with patch.dict(responses, {timeline: Response(200, [event])}), self.assertRaises(PersonalBlocked) as conflict:
                    admission(coordinator, worker)
                conflict_observations.append(conflict.exception.reason)
            finally:
                f.all_pulls.pop()
            route = f.prefix + '/issues/1/dependencies/blocked_by?per_page=100&page=1'
            observed.append(worker['request']['id'])
            with patch.dict(responses, {route: Response(200, [responses[f.prefix + '/issues/2'].body])}):
                try:
                    return admission(coordinator, worker)
                except PersonalBlocked as blocked:
                    conflict_observations.append(blocked.reason)
                    raise

        p = self.ok('product-preview', '--for-operation', 'review', status='ADVANCE_PROPOSED')
        before = len(f.requests)
        with patch.object(ProductCoordinator, 'observe_work_contract', late_blocker):
            denied, code = self.command('product-resume', '--for-operation', 'review', '--reviewed', p['approval'],
                '--authorize-execution')
        self.assertEqual((code, denied['status']), (4, 'BLOCKED'), denied)
        self.assertEqual(conflict_observations, ['ACTIVE_PR_RECONCILIATION_REQUIRED', 'WORK_CONTRACT_CHANGED'])
        self.assertEqual(len(observed), 1)
        self.assertEqual(len(f.requests), before)

    def test_composed_review_time_exhaustion_preserves_attempt_for_explicit_recovery(self):
        self.recover_first_review(expire_recovery=False)

    def test_fresh_composed_review_expiry_precedes_seed_allocation(self):
        """Exact REVIEW expiry while the outer grant is live allocates no Worker."""
        self.fresh_review_expiry(reassess=False, after_preparation=False)

    def test_fresh_composed_review_expiry_settles_after_native_preparation(self):
        """A consumed REVIEW ordinal is settled as nonlaunch before a native start."""
        self.fresh_review_expiry(reassess=False, after_preparation=True)

    def test_fresh_composed_review_expiry_at_native_starting_save(self):
        """After native STARTING is durable, the last UTC fence still prevents Popen."""
        self.fresh_review_expiry(reassess=False, after_preparation=True, at_launch=True)

    def test_fresh_explicit_reassessment_expiry_precedes_seed_allocation(self):
        """Selecting the exact accounted UNKNOWN still requires a current permit to allocate."""
        self.fresh_review_expiry(reassess=True, after_preparation=False)

    def test_fresh_explicit_reassessment_expiry_settles_after_native_preparation(self):
        """Expiry after preparation retains the original UNKNOWN and permits one linked successor."""
        self.fresh_review_expiry(reassess=True, after_preparation=True)

    def test_fresh_composed_review_expiry_at_guard_allocation(self):
        """Expiry during Guard proof preparation leaves the journal and M1 unallocated."""
        self.fresh_review_expiry(reassess=False, after_preparation=False, during_guard=True)

    def test_expired_review_seed_discard_recovers_before_unlink(self):
        """Cold REVIEW can unlink the exact proved nonadmission from its recorded discard."""
        self.fresh_review_expiry(reassess=False, after_preparation=False, during_guard=True, discard_gap='before')

    def test_expired_review_seed_discard_recovers_after_unlink(self):
        """Cold REVIEW can finish the recorded discard after the seed is already absent."""
        self.fresh_review_expiry(reassess=False, after_preparation=False, during_guard=True, discard_gap='after')

    def test_ordinary_resume_preserves_product_nonlaunch_until_separately_approved_recovery(self):
        self.fresh_review_expiry(reassess=False, after_preparation=True, ordinary_resume=True)

    def test_explicit_reassessment_admits_the_validated_proposal_once(self):
        """Cold advance approval yields one inner proposal and preserves the stopped predecessor."""
        f = self.f
        prior_id = self.accounted_unknown_review()['request_id']
        options = ('--for-operation', 'review', '--reassess-review', prior_id)
        proposal = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
        self.reopen()
        journal = deepcopy(f.product.record()['execution'])
        workers = deepcopy(f.c.workers.records())
        stop = f.runtime.directory / (prior_id + '.stop.json')
        receipt = stop.read_bytes()
        launches = len(f.requests)
        roles = f.c.workers.role_usage()
        forge = deepcopy((f.http.effects, f.http.server.mutations))
        validated = []
        advance_stage = ProductCoordinator._advance_stage

        def capture_stage(owner, view, *args):
            advance_stage(owner, view, *args)
            validated.append(deepcopy(view))

        delayed = []
        trace = ProductReadTrace(f.http)
        request = f.http.request

        def delay_closing_issue(method, path, body, **kwargs):
            observation = current_request() or {}
            if (validated and not delayed and method == 'GET' and path == f.prefix + '/issues/1'
                    and observation.get('purpose') == 'ISSUE_STABILITY_CHECK'):
                seconds = kwargs['seconds']
                self.assertGreater(current_budget().end - time.monotonic(), seconds + trace.request_ms / 1000)
                trace.at_ms += int(seconds * 1000) + 1
                delayed.append(observation['ordinal'])
            return request(method, path, body, **kwargs)

        with patch.object(f.http, 'request', delay_closing_issue), trace.capture(f.runtime), \
                patch.object(ProductCoordinator, '_advance_stage', capture_stage):
            denied, code = self.command('product-resume', *options, '--reviewed', proposal['approval'], '--authorize-execution')
        self.assertEqual(len(delayed), 1)
        self.assertEqual((code, denied['status'], denied['blockers'][0]['code']),
            (4, 'BLOCKED', 'REQUEST_DEADLINE_EXHAUSTED'), denied)
        cause = denied['blockers'][0]['cause']
        self.assertEqual((cause['request_ordinal'], cause['method'], cause['route_category']), (delayed[0], 'GET', 'ISSUE'))
        self.reopen()
        self.assertEqual(f.product.record()['execution'], journal)
        self.assertEqual(f.c.workers.records(), workers)
        self.assertEqual((len(f.requests), f.c.workers.role_usage()), (launches, roles))
        self.assertEqual((f.http.effects, f.http.server.mutations), forge)

        proposal = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
        self.reopen()
        validated.clear()
        trace = ProductReadTrace(f.http)
        args = (*options, '--reviewed', proposal['approval'], '--authorize-execution')
        with trace.capture(f.runtime), patch.object(ProductCoordinator, '_advance_stage', capture_stage):
            result = self.ok('product-resume', *args, status='PRODUCT_REVIEWED')
        self.reopen()
        self.assertEqual(trace.proposals, [('REVIEW', 'initial', 20)])
        self.assertEqual((len(trace.calls), trace.discovery_reads, trace.mutations), (105, 0, 0))
        report_sha = result['runtime_diagnostics']['sha256']
        diagnostics = json.loads((f.personal.state / 'runtime-diagnostics' / (report_sha + '.json')).read_bytes())
        accounting = diagnostics['request_accounting']
        self.assertEqual(accounting['completed']['transport_calls'], len(trace.calls))
        self.assertEqual(accounting['completed']['adapter_only_records'], trace.discovery_reads)
        self.assertEqual(sum(accounting['detail'][part]['transport_calls']
            for part in ('outside', 'omitted_inside', 'retained')), len(trace.calls))
        self.assertTrue(any(row[1] == 'personal.worker_admission' for row in trace.calls))
        execution = f.product.record()['execution']
        self.assertEqual(validated, [execution[-1]['view']])
        self.assertEqual(execution[:-1], journal)
        self.assertEqual(stop.read_bytes(), receipt)
        current = f.c.workers.records()
        new, = [w for w in current if w not in workers]
        self.assertCountEqual(current, [*workers, new])
        self.assertEqual((new['purpose'], new['phase'], new['attempt']['predecessor']), ('product', 'ACCOUNTED', None))
        self.assertEqual(new['context']['reassessment']['request_id'], prior_id)
        self.assertEqual((new['attempt']['facts']['stop'], new['observation']['result']['outcome']), ('STOPPED', 'PASS'))
        self.assertEqual(f.c.workers.role_usage(), {**roles, 'code_reviewers': roles['code_reviewers'] + 1})
        self.assertEqual(len(f.requests), launches + 1)
        closed = self.clock()
        self.assertIsNone(closed['open'])
        denied, code = self.command('product-resume', *args)
        self.assertEqual((code, denied['status']), (4, 'BLOCKED'), denied)
        self.reopen()
        self.assertEqual(f.c.workers.records(), current)
        self.assertEqual(f.product.record()['execution'], execution)
        self.assertEqual(len(f.requests), launches + 1)
        self.assertEqual((f.http.effects, f.http.server.mutations), forge)
        replayed = self.clock()
        self.assertIsNone(replayed['open'])
        # Fresh advance parks the exact outer response across success and refusal.
        decision = proposal['approval'].removeprefix('personal-advance:')
        self.assertEqual([(clock['waiting'] or {}).get('decision') for clock in (closed, replayed)], [decision, decision])

    def test_explicit_reassessment_account_deadline_allows_immediate_new_decision(self):
        """A request-only account timeout leaves the prior review ready for a new decision."""
        self.reassessment_admission_refusal('account')

    def test_explicit_reassessment_closed_pr_allows_immediate_new_decision(self):
        """A closed PR at admission refuses before the Product journal changes."""
        self.reassessment_admission_refusal('pr')

    def test_reassessment_refuses_closed_pr_in_inventory(self):
        """A newer closed inventory contradicts healthy PR detail before the save."""
        self.reassessment_admission_refusal('pr', timing='inventory')

    def test_reassessment_refuses_superseded_tip_in_inventory(self):
        """A newer head SHA contradicts healthy PR detail before the save."""
        self.reassessment_admission_refusal('head', timing='inventory')

    def test_reassessment_refuses_closed_pr_after_journal_save(self):
        """A closure after the real journal save must refuse before allocating a Worker."""
        self.reassessment_admission_refusal('pr', timing='save')

    def test_reassessment_refuses_superseded_tip_after_journal_save(self):
        """The final Product facts must see a published-ref change across the save."""
        self.reassessment_admission_refusal('head', timing='save')

    def test_explicit_reassessment_ref_deadline_allows_immediate_new_decision(self):
        """A stopped exact-ref request refuses before recording the reassessment."""
        self.reassessment_admission_refusal('ref')

    def test_explicit_reassessment_policy_deadline_allows_immediate_new_decision(self):
        """A stopped policy request refuses before recording the reassessment."""
        self.reassessment_admission_refusal('policy')

    def test_reassessment_refuses_changed_pr_title_after_journal_save(self):
        """A new inventory title contradicts the qualified detail after the save."""
        self.reassessment_admission_refusal('title', timing='saved_inventory')

    def test_reassessment_refuses_changed_pr_body_after_journal_save(self):
        """Changing only PR prose invalidates the last observation before allocation."""
        self.reassessment_admission_refusal('body', timing='saved_inventory')

    def test_reassessment_pre_save_reads_share_one_budget(self):
        """Individually timely reads exhaust the single bounded operation before the save."""
        self.reassessment_pre_save_budget(expire=False)

    def test_reassessment_expires_on_final_pre_save_read(self):
        """Expiry after the last network response leaves no admission or ordinal."""
        self.reassessment_pre_save_budget(expire=True)

    def reassessment_state(self, prior_id):
        f = self.f
        observed = f.c.memory.observation()
        return deepcopy({
            'product': f.product.record(_observed=observed),
            'stop': (f.runtime.directory / (prior_id + '.stop.json')).read_bytes(),
            'workers': f.c.workers.records(), 'roles': f.c.workers.role_usage(), 'launches': len(f.requests),
            'assignments': observed['tasks'][key(f.c.task_id)]['assignments'],
            'guard': observed['state']['progress_guard'], 'forge': (f.http.effects, f.http.server.mutations),
        })

    def reassessment_pre_save_budget(self, *, expire):
        f = self.f
        prior_id = self.accounted_unknown_review()['request_id']
        options = ('--for-operation', 'review', '--reassess-review', prior_id)
        settings = RuntimeSettings(RuntimeLimits(operation_timeout_seconds=60, request_timeout_seconds=10))
        self.enterContext(patch('adp.runtime_limits.load_runtime_limits', return_value=settings))
        f.http.runtime_settings = f.http.server.runtime_settings = settings
        proposed = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
        self.reopen()
        before = self.reassessment_state(prior_id)
        now = f.now
        parked = deepcopy(self.clock())
        self.assertIsNone(parked['open'])
        head_filter = f.product.target.owner + ':' + f.product.target.branch
        advance_stage = ProductCoordinator._advance_stage
        save = PersonalProduct.save
        validation_binding = PersonalProduct.validation_binding
        request = f.http.request

        def apply(approval, *, healthy=False):
            trace = ProductReadTrace(f.http)
            trace.request_ms = 250 if healthy or expire else 0
            validated, pre, post, writes, expiries, bindings = [], [], [], [], [], []

            def validate(owner, view, *args):
                advance_stage(owner, view, *args)
                self.assertIsNone(current_budget(), 'No outer operation on the ordinary pc2 REVIEW')
                self.assertEqual(view['reassessment']['request_id'], prior_id)
                self.assertEqual(view['runtime_limits'], settings.limits.values())
                validated.append(deepcopy(view))

            def persist(owner, row):
                save(owner, row)
                if validated and not writes and len(row['execution']) == len(before['product']['execution']) + 1:
                    self.assertIsNone(current_budget())
                    self.assertEqual(owner.record(), row)
                    self.assertEqual(row['execution'][:-1], before['product']['execution'])
                    self.assertEqual((row['execution'][-1]['phase'], row['execution'][-1]['reservation']), ('PREPARED', None))
                    writes.append(len(trace.calls))

            def observe_binding(owner, **kwargs):
                if validated and pre and not writes:
                    bindings.append(current_budget())
                return validation_binding(owner, **kwargs)

            def observation(method, path, body, **kwargs):
                response = request(method, path, body, **kwargs)
                if not validated:
                    return response
                active, req = current_budget(), current_request()
                (post if writes else pre).append((active, active.started, active.end, req['ordinal'],
                    req.get('purpose'), len(trace.calls)))
                if healthy or writes:
                    return response
                if not expire:
                    self.assertGreater(kwargs['seconds'], 0)
                    self.assertLessEqual(kwargs['seconds'], 10)
                    trace.at_ms += 5000
                else:
                    route = urlsplit(path)
                    if method == 'GET' and route.path == f.prefix + '/pulls' and dict(parse_qsl(route.query)).get('head') == head_filter:
                        pull, = json.loads(response.body)
                        self.assertEqual((response.status, str(pull['id']), pull['state']),
                            (200, before['product']['pull']['id'], 'open'))
                        self.assertEqual(f.product.record(), before['product'])
                        self.assertGreater(active.end - time.monotonic(), 0)
                        self.assertGreater(f.c.guard._task_remaining(
                            f.c.memory.observation()['tasks'][key(f.c.task_id)], require_active=True), 60_000)
                        self.assertGreater(f.personal.grant['expires_at'], validated[0]['expires_at'])
                        f.now = validated[0]['expires_at']
                        expiries.append(len(trace.calls))
                return response

            with patch.object(f.http, 'request', observation), trace.capture(f.runtime), \
                    patch.object(ProductCoordinator, '_advance_stage', validate), patch.object(PersonalProduct, 'save', persist), \
                    patch.object(PersonalProduct, 'validation_binding', observe_binding):
                result, code = self.command('product-resume', *options, '--reviewed', approval, '--authorize-execution')
            self.assertEqual(len(validated), 1)
            self.assertTrue(pre)
            root = pre[0][0]
            self.assertTrue(all(budget is root and (start, end) == (root.started, root.end)
                for budget, start, end, _, _, _ in pre))
            self.assertEqual([ordinal for _, _, _, ordinal, _, _ in pre], list(range(1, len(pre) + 1)))
            self.assertEqual(root.end - root.started, 60)
            self.assertIn('ISSUE_STABILITY_CHECK', [purpose for _, _, _, _, purpose, _ in pre])
            if healthy or expire:
                self.assertTrue(bindings)
                self.assertTrue(all(budget is root for budget in bindings))
            else:
                self.assertEqual(bindings, [])
            if healthy:
                self.assertEqual((code, result['status'], writes, expiries), (0, 'PRODUCT_REVIEWED', [pre[-1][-1]], []))
                self.assertEqual(len(pre), 20)
                self.assertEqual(len(post), 29)
                live = next(b for b, _, _, _, purpose, _ in post if purpose == 'PRODUCT_SOURCE_BASE')
                worker = next(b for b, _, _, _, _, _ in post if b.name == 'personal.worker_admission')
                self.assertIsNot(live, root)
                self.assertIsNot(worker, root)
                self.assertIsNot(worker, live)
                self.assertEqual((len(trace.calls), trace.proposals, trace.mutations), (105, [('REVIEW', 'initial', 20)], 0))
            else:
                self.assertEqual((code, result['status'], writes, post), (4, 'BLOCKED', [], []))
                self.assertIsNone(trace.dispatch_clock)
                expected = 'CONSENT_EXPIRED' if expire else 'OPERATION_TIME_EXHAUSTED'
                self.assertEqual(result['blockers'][0]['code'], expected, result)
                cause = result['blockers'][0]['cause']
                if expire:
                    self.assertEqual(len(pre), 20)
                    self.assertEqual(expiries, [pre[-1][-1]])
                    self.assertEqual((cause['phase'], cause['causal_clock'], cause['expires_at_utc']),
                        ('ADMISSION', 'CONSENT_UTC', f.now))
                    checks = result['runtime_diagnostics']['permit_checks']
                    self.assertEqual(checks['review_admission']['remaining_seconds'], 0)
                    self.assertNotIn('review_allocation', checks)
                else:
                    self.assertEqual(expiries, [])
                    self.assertEqual(f.now, now)
                    self.assertEqual((cause['request_ordinal'], cause['stop_disposition']), (pre[-1][3], 'CONFIRMED'))
                    self.assertLessEqual(cause['operation_remaining_seconds'], 0)
                    self.assertEqual(len(pre), 12)
                self.assertEqual(trace.mutations, 0)
                self.emit('REASSESSMENT_ADMISSION_LIMIT', reason=expected, preflight_reads=len(pre),
                    operation_seconds=root.end - root.started, transport=len(trace.calls))
            return result

        apply(proposed['approval'])
        self.reopen()
        self.assertEqual(self.reassessment_state(prior_id), before)
        clock = self.clock()
        self.assertIsNone(clock['open'])
        self.assertGreater(clock['charged_ms'], parked['charged_ms'])
        if expire:
            return

        self.assertEqual(clock['waiting']['decision'], parked['waiting']['decision'])
        fresh = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
        self.assertNotEqual(proposed['approval'], fresh['approval'])
        self.reopen()
        apply(fresh['approval'], healthy=True)
        self.reopen()
        after = self.reassessment_state(prior_id)
        self.assertEqual(after['product']['execution'][:-1], before['product']['execution'])
        self.assertEqual(after['stop'], before['stop'])
        self.assertEqual(after['forge'], before['forge'])
        self.assertEqual(after['launches'], before['launches'] + 1)
        self.assertEqual(after['roles'], {**before['roles'], 'code_reviewers': before['roles']['code_reviewers'] + 1})
        new, = [w for w in after['workers'] if w not in before['workers']]
        self.assertEqual((new['phase'], new['attempt']['facts']['stop']), ('ACCOUNTED', 'STOPPED'))
        self.assertIsNone(self.clock()['open'])
        replay, code = self.command('product-resume', *options, '--reviewed', fresh['approval'], '--authorize-execution')
        self.assertEqual((code, replay['status']), (4, 'BLOCKED'), replay)
        self.reopen()
        self.assertEqual(self.reassessment_state(prior_id), after)

    def reassessment_admission_refusal(self, operand, *, timing='stage'):
        f = self.f
        prior = self.accounted_unknown_review(script_publication=timing in ('save', 'saved_inventory'))
        prior_id = prior['request_id']
        options = ('--for-operation', 'review', '--reassess-review', prior_id)
        proposed = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
        self.reopen()
        now = f.now
        def snapshot():
            return self.reassessment_state(prior_id)

        before = snapshot()
        first_clock = deepcopy(self.clock())
        decision = proposed['approval'].removeprefix('personal-advance:')
        self.assertIsNone(first_clock['open'])
        self.assertEqual(first_clock['waiting']['decision'], decision)
        trace = ProductReadTrace(f.http)
        advance_stage = ProductCoordinator._advance_stage
        facts = PersonalProduct.facts
        save = PersonalProduct.save
        request = f.http.request
        pull = f.all_pulls[0]
        ref = f.product.target.ref
        source = value(f.store, 'rev-parse', ref)
        other = value(f.store, 'rev-parse', 'refs/heads/trunk')
        self.assertNotEqual(source, other)
        self.assertEqual((pull['state'], pull['head']['sha']), ('open', source))
        self.assertEqual(value(f.personal.feature, 'rev-parse', 'HEAD'), source)
        pulls_path = f.prefix + '/pulls'
        detail = pulls_path + '/' + str(pull['number'])
        head_filter = f.product.target.owner + ':' + f.product.target.branch
        validated, delivered, received, saved = [], [], [], []
        saved_inventory = timing == 'saved_inventory'
        retain_row = timing == 'save' or saved_inventory
        timeout = operand in ('account', 'ref', 'policy')
        request_ordinal = None
        in_facts = False
        linked = deepcopy(pull)
        healthy_detail = []

        def drift():
            if operand == 'head':
                value(f.store, 'update-ref', ref, other, source)
            elif saved_inventory:
                # The leading prose changes while the original marker is retained.
                pull[operand] = 'Edited outside ADP: ' + linked[operand]
            else:
                pull['state'] = 'closed'
            delivered.append(len(trace.calls))

        def after_stage(owner, view, *args):
            advance_stage(owner, view, *args)
            self.assertEqual(view['reassessment']['request_id'], prior_id)
            validated.append(deepcopy(view))
            if timing == 'stage' and operand == 'pr':
                drift()

        def observe_facts(owner, **kwargs):
            nonlocal in_facts
            in_facts = True
            try:
                return facts(owner, **kwargs)
            finally:
                in_facts = False

        def after_save(owner, row):
            save(owner, row)
            if not validated or saved or len(row['execution']) != len(before['product']['execution']) + 1:
                return
            entry = row['execution'][-1]
            self.assertEqual(entry['view'], validated[0])
            self.assertGreater(entry['view']['expires_at'], f.now)
            self.assertEqual((entry['phase'], entry['reservation'], entry['checks'], entry['result']),
                ('PREPARED', None, [], None))
            self.assertEqual({**row, 'execution': row['execution'][:-1]}, before['product'])
            self.assertEqual(snapshot(), {**before, 'product': row})
            saved.append(deepcopy(row))
            if not saved_inventory:
                drift()

        def observe(method, path, body, **kwargs):
            nonlocal request_ordinal
            response = request(method, path, body, **kwargs)
            if validated and not delivered and timeout and in_facts:
                exact_ref = (method == 'POST' and path == '/graphql' and body['query'] == PERSONAL_REF_QUERY
                    and body['variables']['ref'] == ref)
                policy_route = f.prefix + '/branches/' + f.personal.plan['repository']['default_branch']
                exact_read = {
                    'account': (method, path) == ('GET', '/user'),
                    'ref': exact_ref,
                    'policy': (method, path) == ('GET', policy_route),
                }[operand]
                if exact_read:
                    self.assertEqual(response.status, 200)
                    self.assertGreater(current_budget().end - time.monotonic(), kwargs['seconds'] + trace.request_ms / 1000)
                    self.assertGreater(validated[0]['expires_at'] - f.now, kwargs['seconds'])
                    self.assertGreater(f.c.guard._task_remaining(
                        f.c.memory.observation()['tasks'][key(f.c.task_id)], require_active=True), kwargs['seconds'] * 1000)
                    self.assertEqual(f.product.record(), before['product'])
                    trace.at_ms += int(kwargs['seconds'] * 1000) + 1
                    request_ordinal = current_request()['ordinal']
                    delivered.append(len(trace.calls))
                    return response
            if not validated:
                return response
            inventory_boundary = timing == 'inventory' or saved_inventory and saved
            if inventory_boundary and not delivered and method == 'GET' and path == detail:
                item = json.loads(response.body)
                self.assertEqual((response.status, item['id'], item['state'], item['head']['sha']), (200, pull['id'], 'open', source))
                self.assertEqual(f.product.record(), saved[0] if saved else before['product'])
                if saved_inventory:
                    self.assertEqual((item['title'], item['body']), (linked['title'], linked['body']))
                    healthy_detail.append(item)
                drift()
                return response
            if not delivered or received:
                return response
            if inventory_boundary and method == 'GET':
                route = urlsplit(path)
                if route.path == pulls_path and dict(parse_qsl(route.query)).get('head') == head_filter:
                    item, = json.loads(response.body)
                    if saved_inventory:
                        original, = healthy_detail
                        self.assertEqual(response.status, 200)
                        self.assertEqual(item[operand], pull[operand])
                        self.assertNotEqual(item[operand], original[operand])
                        unchanged = ('id', 'node_id', 'state', 'head', 'base', 'body' if operand == 'title' else 'title')
                        self.assertEqual([item[name] for name in unchanged], [original[name] for name in unchanged])
                        if operand == 'body':
                            self.assertEqual(item['body'].split('\n\n')[-1], original['body'].split('\n\n')[-1])
                    else:
                        state, sha = ('open', other) if operand == 'head' else ('closed', source)
                        self.assertEqual((response.status, item['id'], item['state'], item['head']['sha']), (200, pull['id'], state, sha))
                    self.assertEqual(f.product.record(), saved[0] if saved else before['product'])
                    received.append(len(trace.calls))
            elif operand == 'pr' and method == 'GET' and path == detail:
                item = json.loads(response.body)
                self.assertEqual((response.status, item['id'], item['state'], item['head']['sha']), (200, pull['id'], 'closed', source))
                received.append(len(trace.calls))
            elif timing == 'save' and operand == 'head' and method == 'POST' and path == '/graphql' and body['variables'].get('ref') == ref:
                repo = json.loads(response.body)['data']['node']
                self.assertEqual((response.status, repo['ref']['target']['oid']), (200, other))
                received.append(len(trace.calls))
            return response

        save_observation = patch.object(PersonalProduct, 'save', after_save) if retain_row else nullcontext()
        fact_observation = patch.object(PersonalProduct, 'facts', observe_facts) if timeout else nullcontext()
        try:
            with patch.object(f.http, 'request', observe), trace.capture(f.runtime), save_observation, fact_observation, \
                    patch.object(ProductCoordinator, '_advance_stage', after_stage):
                refused, code = self.command('product-resume', *options, '--reviewed', proposed['approval'], '--authorize-execution')
        finally:
            if delivered and operand == 'head':
                value(f.store, 'update-ref', ref, source, other)
                pull['head']['sha'] = source
            if saved_inventory:
                pull[operand] = linked[operand]
            pull['state'] = 'open'
        self.assertEqual(len(validated), 1)
        self.assertEqual(len(delivered), 1)
        self.assertEqual(len(received), int(not timeout))
        if timing == 'inventory' or saved_inventory:
            self.assertGreater(received[0], delivered[0])
        self.assertEqual(len(saved), int(retain_row))
        reason = 'REQUEST_DEADLINE_EXHAUSTED' if timeout else 'REQUIRED_PR_OBSERVATION_UNVERIFIED'
        if timing == 'save' and operand == 'head':
            reason = 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED'
        self.assertEqual((code, refused['status'], refused['blockers'][0]['code']), (4, 'BLOCKED', reason), refused)
        if timeout:
            cause = refused['blockers'][0]['cause']
            method, route = {'account': ('GET', 'ACCOUNT'), 'ref': ('POST', 'GRAPHQL'), 'policy': ('GET', 'REF')}[operand]
            self.assertEqual((cause['request_ordinal'], cause['method'], cause['route_category'], cause['stop_disposition']),
                (request_ordinal, method, route, 'CONFIRMED'))
            self.assertGreater(cause['operation_remaining_seconds'], 0)
        elif timing == 'save' and operand == 'head':
            self.assertEqual(self.rejections[-1][2], 'Exact published HEAD and current base required')
        if timing == 'inventory' or saved_inventory:
            self.assertIn('Current pull request detail and inventory differ.', self.rejections[-1][2])
        self.assertEqual(f.now, now)
        self.reopen()
        state = {**before, 'product': saved[0]} if saved else before
        self.assertEqual(snapshot(), state)
        self.assertEqual(value(f.personal.feature, 'rev-parse', 'HEAD'), source)
        parked = self.clock()
        self.assertIsNone(parked['open'])
        self.assertGreater(parked['charged_ms'], first_clock['charged_ms'])
        self.assertIsNone(trace.dispatch_clock)
        self.assertEqual(trace.mutations, 0)
        self.emit('REASSESSMENT_REFUSED', timing=timing, operand=operand, reason=reason,
            fault=delivered[0], changed_response=received[0] if received else None, transport=len(trace.calls))
        if saved:
            # Keep the actual unreserved execution for the existing cold reconciliation.
            blocked, code = self.command('product-preview', *options)
            self.assertEqual((code, blocked['status'], blocked['blockers'][0]['code']),
                (4, 'BLOCKED', 'PERSONAL_STATE_OR_AUTHORITY_UNVERIFIED'), blocked)
            self.assertEqual(self.rejections[-1][2], 'Reconcile retained execution first')
            self.reopen()
            self.assertEqual(snapshot(), state)
            self.assertEqual(f.now, now)
            return

        self.assertEqual(parked['waiting']['decision'], decision)
        fresh = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
        self.assertEqual(f.now, now)
        self.assertNotEqual(fresh['approval'], proposed['approval'])
        self.reopen()
        self.assertEqual(snapshot(), before)
        if timing == 'inventory':
            return
        trace = ProductReadTrace(f.http)
        args = (*options, '--reviewed', fresh['approval'], '--authorize-execution')
        with trace.capture(f.runtime):
            self.ok('product-resume', *args, status='PRODUCT_REVIEWED')
        self.reopen()
        after = snapshot()
        self.assertEqual((trace.proposals, len(trace.calls), trace.mutations), ([('REVIEW', 'initial', 20)], 105, 0))
        self.assertEqual(after['product']['execution'][:-1], before['product']['execution'])
        self.assertEqual(after['product']['execution'][-1]['phase'], 'COMPLETE')
        self.assertEqual(after['stop'], before['stop'])
        new, = [w for w in after['workers'] if w not in before['workers']]
        self.assertCountEqual(after['workers'], [*before['workers'], new])
        self.assertEqual((new['purpose'], new['phase'], new['attempt']['predecessor']), ('product', 'ACCOUNTED', None))
        self.assertEqual(new['context']['reassessment']['request_id'], prior_id)
        self.assertEqual((new['attempt']['facts']['stop'], new['observation']['result']['outcome']), ('STOPPED', 'PASS'))
        _, _, guard = f.c.guard._snapshot(f.c.task_id, new['requirement'])
        self.assertIsNone(guard['active'])
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'], 1)
        self.assertEqual(after['roles'], {**before['roles'], 'code_reviewers': before['roles']['code_reviewers'] + 1})
        self.assertEqual(after['launches'], before['launches'] + 1)
        self.assertEqual(after['forge'], before['forge'])
        closed = self.clock()
        self.assertIsNone(closed['open'])
        replay, code = self.command('product-resume', *args)
        self.assertEqual((code, replay['status']), (4, 'BLOCKED'), replay)
        self.reopen()
        self.assertEqual(snapshot(), after)
        self.assertIsNone(self.clock()['open'])
        self.assertEqual(self.clock()['waiting']['decision'], fresh['approval'].removeprefix('personal-advance:'))

    def fresh_review_expiry(self, *, reassess, after_preparation, during_guard=False, discard_gap=None,
                            at_launch=False, ordinary_resume=False):
        f = self.f
        if reassess:
            prior = self.accounted_unknown_review()
            options = ('--for-operation', 'review', '--reassess-review', prior['request_id'])
            preview, apply = 'product-preview', 'product-resume'
        else:
            self.published_pr()
            options = ('--allow-operation', 'REVIEW', '--stop-after', 'REVIEW')
            preview, apply = 'advance-preview', 'advance'
        proposal = self.ok(preview, *options, status='ADVANCE_PROPOSED')
        self.reopen()
        workers = deepcopy(f.c.workers.records())
        prior_review = f.product.record()['review']
        previous_journal = deepcopy(f.product.record()['execution'])
        observed = f.c.memory.observation()
        assignments = deepcopy(observed['tasks'][key(f.c.task_id)]['assignments'])
        requirements = deepcopy(observed['state']['progress_guard']['requirements'])
        launches, roles = len(f.requests), f.c.workers.role_usage()
        effects = deepcopy((f.http.effects, f.http.server.mutations))
        execute, prepare = PersonalWorkers.execute, CodexExecRuntime.prepare_dispatch

        def expire(owner):
            entry = owner.record()['execution'][-1]
            self.assertEqual(entry['view']['expires_at'] - f.now, 300)
            f.now = entry['view']['expires_at']
            self.assertEqual(owner.personal.plan['window']['expires_at'] - f.now, 3300)

        def before_seed(owner, purpose, workspace_context, workspace, **kwargs):
            self.assertEqual(purpose, 'product')
            expire(owner.c.product)
            return execute(owner, purpose, workspace_context, workspace, **kwargs)

        def after_prepare(runtime, request, bound, **kwargs):
            capability = prepare(runtime, request, bound, **kwargs)
            self.assertIsNotNone(capability)
            owner = next(o for o in reversed(self.owners) if isinstance(o, PersonalProduct))
            expire(owner)
            return capability

        args = ('--reviewed', proposal['approval'], '--authorize-execution')
        if reassess:
            for selection in ((), ('--reassess-review', '0' * 64)):
                denied, code = self.command(apply, *options[:2], *selection, *args)
                self.assertEqual((code, denied['status']), (4, 'BLOCKED'), denied)
            self.reopen()
            self.assertEqual((f.c.workers.records(), f.product.record()['execution']), (workers, previous_journal))
        guard_expiries = 0
        if during_guard:
            from adp.memory import Memory
            candidate = Memory._candidate

            def expire_after_candidate(memory, base, state, tasks, *args, **kwargs):
                nonlocal guard_expiries
                prepared = candidate(memory, base, state, tasks, *args, **kwargs)
                # The refusal invalidates the old owning view. A later clock
                # checkpoint uses a fresh view and must not consult that owner.
                if guard_expiries:
                    return prepared
                owner = next(o for o in reversed(self.owners) if isinstance(o, PersonalProduct))
                entries = owner.record()['execution']
                entry = entries[-1] if entries else None
                if entry is not None and entry['reservation'] is not None and any(
                        item['active'] is not None and item['active']['action']['hypothesis'] ==
                        'worker:' + entry['reservation']['request_id']
                        for item in state['progress_guard']['requirements'].values()):
                    expire(owner)
                    guard_expiries += 1
                return prepared

            fault = patch.object(Memory, '_candidate', expire_after_candidate)
        elif at_launch:
            save_native = CodexExecRuntime._save

            def at_starting(runtime, request, record):
                save_native(runtime, request, record)
                if record['status'] == 'STARTING':
                    owner = next(o for o in reversed(self.owners) if isinstance(o, PersonalProduct))
                    expire(owner)

            fault = patch.object(CodexExecRuntime, '_save', at_starting)
        elif after_preparation:
            fault = patch.object(CodexExecRuntime, 'prepare_dispatch', after_prepare)
        else:
            fault = patch.object(PersonalWorkers, 'execute', before_seed)
        unlink = PersonalWorkers.remove_unallocated_seed
        def interrupted_unlink(owner, request):
            if discard_gap == 'after':
                unlink(owner, request)
            raise OSError('Controlled interruption at the unallocated REVIEW unlink')

        interruption = (patch.object(PersonalWorkers, 'remove_unallocated_seed', interrupted_unlink)
            if discard_gap is not None else nullcontext())
        with fault, interruption:
            refused, code = self.command(apply, *options, *args)
        if during_guard:
            self.assertEqual(guard_expiries, 1)
        self.assertEqual(code, 4, refused)
        if discard_gap is None:
            self.assertEqual(refused['blockers'][0]['code'], 'CONSENT_EXPIRED', refused)
        self.assertIn(0, [v['remaining_seconds'] for v in refused['runtime_diagnostics']['permit_checks'].values()])
        if at_launch:
            self.assertEqual(refused['runtime_diagnostics']['permit_checks']['review_launch']['remaining_seconds'], 0)
        self.reopen()
        if discard_gap is not None:
            entry = f.product.record()['execution'][-1]
            self.assertIsNone(entry['reservation'])
            self.assertEqual(entry['phase'], 'PREPARED')
            discard = entry['seed_discard']
            self.assertEqual(discard['reason'], 'CONSENT_EXPIRED')
            self.assertEqual((f.c.workers.directory / (discard['request'] + '.json')).exists(), discard_gap == 'before')
            self.ok('product-preview', '--for-operation', 'review', status='ADVANCE_PROPOSED')
            self.reopen()
            self.assertNotIn('seed_discard', f.product.record()['execution'][-1])
        record = f.product.record()
        self.assertEqual((record['execution'][:-1], record['review']), (previous_journal, prior_review))
        self.assertEqual(len(f.requests), launches + int(at_launch))
        self.assertEqual(f.c.workers.role_usage(), roles)
        self.assertEqual((f.http.effects, f.http.server.mutations), effects)
        self.assertIsNone(self.clock()['open'])
        self.assertTrue(f.c.quiescent())
        current = f.c.memory.observation()['tasks'][key(f.c.task_id)]['assignments']
        if after_preparation:
            failed, = [w for w in f.c.workers.records() if w not in workers]
            self.assert_review_nonlaunch(failed, ordinal=1)
            rid = failed['request']['id']
            witness = {}
            native = f.runtime.observe(rid, _capture=witness)
            self.assertEqual((native.status, native.stopped, witness['record']['pid'], witness['record']['start_time']),
                ('NOT_STARTED', True, None, None))
            self.assertEqual(native.request_digest, digest(failed['request']))
            self.assertIsNone(witness['stop'])
            if at_launch:
                self.assertEqual(witness['record']['nonlaunch'], 'PRELAUNCH_REFUSAL')
            self.assertEqual({k: a for k, a in current.items() if k != failed['assignment']['assignment_id']}, assignments)
            if ordinary_resume:
                from adp.personal_runner import PersonalCoordinator
                f.now = f.personal.plan['window']['expires_at'] + 1
                for cold in (False, True):
                    proposed = self.ok('status', '--for-operation', 'resume', '--seconds', '3600',
                        status='CONTINUATION_PROPOSED')
                    consent = self.ok('resume', '--reviewed', proposed['approval'], '--authorize-execution',
                        status='CONTINUATION_AUTHORIZED')
                    self.assertEqual(consent['result']['execution'], 'NOT_STARTED')
                    if cold:
                        self.reopen()
                    approval = consent['result']['execution_preview']['approval']
                    with patch.object(PersonalCoordinator, '_run', side_effect=AssertionError('No local runner')) as local:
                        resumed, code = self.command('resume', '--reviewed', approval, '--authorize-execution')
                    local.assert_not_called()
                    self.assertEqual((code, resumed['status']), (4, 'PRODUCT_NONLAUNCH_SETTLED'), resumed['blockers'])
                    self.assertEqual(resumed['result']['recovery']['request_id'], rid)
                    self.assertEqual(resumed['result']['recovery']['attempt'], 1)
                    self.assertEqual((resumed['controller']['dispatch'], resumed['controller']['stop']),
                        ('NOT_DISPATCHED', 'NOT_STARTED'))
                    self.reopen()
                    self.assert_review_nonlaunch(failed, ordinal=1)
                    self.assertEqual((f.c.workers.role_usage(), len(f.requests)), (roles, launches))
                    self.assertEqual((f.http.effects, f.http.server.mutations), effects)
                    self.assertEqual(f.product.record(), record)
            recovery_options = ('--for-operation', 'review')
            if reassess:
                recovery_options += ('--reassess-review', prior_review)
            recovery = self.ok('product-preview', *recovery_options, status='ADVANCE_PROPOSED')
            self.assertEqual(recovery['result']['product_recovery']['request_id'], rid)
            recovery_args = (*recovery_options, '--reviewed', recovery['approval'], '--authorize-execution')
            self.reopen()
            self.ok('product-resume', *recovery_args, status='PRODUCT_REVIEWED')
            self.reopen()
            successor, = [w for w in f.c.workers.records() if w['attempt']['predecessor'] == rid]
            self.assertEqual(successor['attempt']['logical_step'], failed['attempt']['logical_step'])
            self.assertEqual((successor['phase'], successor['attempt']['facts']['stop']), ('ACCOUNTED', 'STOPPED'))
            _, _, guard = f.c.guard._snapshot(f.c.task_id, successor['requirement'])
            self.assertEqual(guard['last']['settlement']['lineage']['ordinal'], 2)
            self.assertIsNone(guard['active'])
            native = {}
            f.runtime.observe(successor['request']['id'], _capture=native)
            self.assertTrue(native['stop']['capture']['cli_started'])
            self.assertEqual((len(f.requests), f.c.workers.role_usage()['code_reviewers']),
                (launches + int(at_launch) + 1, roles['code_reviewers'] + 1))
            self.assertEqual(f.product.record()['execution'][:-1], previous_journal)
            self.assertCountEqual(f.c.workers.records(), [*workers, failed, successor])
            _, code = self.command('product-resume', *recovery_args)
            self.assertEqual(code, 4)
            self.assertEqual(len(f.requests), launches + int(at_launch) + 1)
            self.assertEqual((f.http.effects, f.http.server.mutations), effects)
        else:
            self.assertEqual(record['execution'][-1]['phase'], 'INTERRUPTED')
            self.assertEqual(record['execution'][-1]['reservation'], None)
            self.assertEqual(f.c.workers.records(), workers)
            self.assertEqual(current, assignments)
            self.assertEqual(f.c.memory.observation()['state']['progress_guard']['requirements'], requirements)

    def test_first_review_recovery_fences_expiry_before_and_after_allocation(self):
        self.recover_first_review(expire_recovery=True)

    def recover_first_review(self, *, expire_recovery):
        self.published_pr()
        f = self.f
        trace = ProductReadTrace(f.http)
        workers = deepcopy(f.c.workers.records())
        roles = f.c.workers.role_usage()
        effects = deepcopy(f.http.effects)
        mutations = deepcopy(f.http.server.mutations)
        review_only = ('--allow-operation', 'REVIEW', '--stop-after', 'REVIEW')
        admission = ProductCoordinator.observe_work_contract
        refusals = []

        def capture_refusal(coordinator, worker):
            try:
                return admission(coordinator, worker)
            except ADPError as error:
                refusals.append(causal_details(error))
                raise

        with trace.capture(f.runtime), patch.object(ProductCoordinator, 'observe_work_contract', capture_refusal):
            self.spend_until(trace, 185000)
            trace.decision = 'preview'
            p = self.ok('advance-preview', *review_only, status='ADVANCE_PROPOSED')
            trace.decision = 'apply'
            with patch.object(ProductCoordinator, 'status', side_effect=AssertionError('Refusal must not replay status')):
                denied, code = self.command('advance', *review_only, '--reviewed', p['approval'],
                    '--authorize-execution')
        self.reopen()
        self.emit('REVIEW_EXHAUSTION', proposals=trace.proposals, transport=len(trace.calls),
            charged_ms=self.clock()['charged_ms'], refusals=refusals, blockers=denied['blockers'],
            settled_attempts=[w.get('settled_attempt') for w in (denied['result'] or {}).get('workers', [])
                if w['role'] == 'product'])
        self.assertEqual((code, denied['status']), (4, 'BLOCKED'), denied)
        self.assertEqual([r['reason'] for r in refusals], ['OPERATION_TIME_EXHAUSTED'])
        self.assertEqual(denied['blockers'][0]['cause'], refusals[0])
        records = f.c.workers.records()
        failed, = [w for w in records if w['purpose'] == 'product']
        self.assertEqual((failed['purpose'], failed['phase']), ('product', 'SETTLED'))
        facts = failed['attempt']['facts']
        self.assertEqual([facts[k] for k in ('dispatch', 'stop', 'effect', 'outcome', 'verdict')],
            ['NOT_DISPATCHED', 'NOT_STARTED', 'NONE', 'NOTRUN', None])
        published, = [w for w in denied['result']['workers'] if w['role'] == 'product']
        self.assertEqual(published['settled_attempt'], {k: facts[k] for k in
            ('dispatch', 'stop', 'effect', 'outcome', 'verdict')})
        self.assertEqual(published['request_id'], failed['request']['id'])
        self.assertIsNone(f.product.record()['review'])
        self.assertIsNone(f.product.record()['execution'][-1]['result'])
        self.assertEqual([w for w in records if w['purpose'] != 'product'], workers)
        self.assertEqual(len(f.requests), len(workers))
        self.assertEqual(f.c.workers.role_usage(), roles)
        task = f.c.memory.observation()['tasks'][key(f.c.task_id)]
        assignment = task['assignments'][failed['assignment']['assignment_id']]
        self.assertEqual((assignment['status'], assignment['result']), ('incomplete', None))
        _, _, guard = f.c.guard._snapshot(f.c.task_id, failed['requirement'])
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'], 1)
        old_clock = self.clock()
        self.assertGreaterEqual(old_clock['charged_ms'], old_clock['allowance_ms'])
        self.assertIsNone(old_clock['open'])
        self.assertTrue(f.c.quiescent())

        f.now += 10000  # Expire the original machine window and Product consent.
        exhausted, code = self.command('product-preview', '--for-operation', 'review')
        self.assertEqual((code, exhausted['blockers'][0]['code']), (4, 'TASK_TIME_EXHAUSTED'), exhausted)
        p = self.ok('task-time-preview', status='TASK_TIME_RESET_PROPOSED')
        renewed = self.ok('reset-task-time', '--reviewed', p['approval'], '--authorize-memory-write',
            status='TASK_TIME_RESET')
        self.assertEqual(renewed['result']['before'], old_clock)
        self.assertEqual(self.clock()['charged_ms'], 0)
        self.reopen()
        recovery = self.ok('product-preview', '--for-operation', 'review', status='ADVANCE_PROPOSED')
        self.assertEqual(recovery['result']['product_recovery']['request_id'], failed['request']['id'])
        if expire_recovery:
            self.reopen()
            self.check_review_recovery_expiry(recovery, ('--for-operation', 'review'), failed)
            return
        # A second fixture-only reset deliberately invalidates this exact H12
        # decision. Rejected replay must never recreate its pending response.
        p = self.ok('task-time-preview', status='TASK_TIME_RESET_PROPOSED')
        self.ok('reset-task-time', '--reviewed', p['approval'], '--authorize-memory-write', status='TASK_TIME_RESET')
        before_replay = self.clock()
        for _ in range(2):
            replay, code = self.command('product-resume', '--for-operation', 'review', '--reviewed',
                recovery['approval'], '--authorize-execution')
            self.assertEqual((code, replay['status']), (4, 'BLOCKED'), replay)
            self.assertEqual(self.clock(), before_replay)
            self.assertEqual(len(f.requests), len(workers))
        recovery = self.ok('product-preview', '--for-operation', 'review', status='ADVANCE_PROPOSED')
        self.ok('product-resume', '--for-operation', 'review', '--reviewed', recovery['approval'],
            '--authorize-execution', status='PRODUCT_REVIEWED')
        self.reopen()
        records = f.c.workers.records()
        successor, = [w for w in records if w['purpose'] == 'product' and w != failed]
        self.assertCountEqual([w for w in records if w != successor], [*workers, failed])
        self.assertEqual((successor['purpose'], successor['phase']), ('product', 'ACCOUNTED'))
        self.assertEqual(successor['attempt']['predecessor'], failed['request']['id'])
        self.assertEqual(successor['attempt']['logical_step'], failed['attempt']['logical_step'])
        self.assertEqual(successor['attempt']['facts']['stop'], 'STOPPED')
        self.assertTrue((f.runtime.directory / (successor['request']['id'] + '.stop.json')).exists())
        _, _, guard = f.c.guard._snapshot(f.c.task_id, successor['requirement'])
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'], 2)
        self.assertEqual(f.c.workers.role_usage(), {**roles, 'code_reviewers': roles['code_reviewers'] + 1})
        self.assertEqual(len(f.requests), len(workers) + 1)
        self.assertEqual((f.http.effects, f.http.server.mutations), (effects, mutations))
        self.assertEqual(len(f.all_pulls), 1)
        self.assertEqual((self.clock()['open'], self.clock()['waiting']), (None, None))
        self.assertTrue(f.c.quiescent())
        self.emit('REVIEW_RECOVERED', original_attempt=1, successor_attempt=2, launches=1,
            effects=len(effects), forge_mutations=len(mutations), reviewer_roles=f.c.workers.role_usage()['code_reviewers'],
            charged_ms=self.clock()['charged_ms'])

    def test_recover_reassessment_with_current_original_consent(self):
        self.recover_reassessment(expire_original=False)

    def test_recover_reassessment_after_original_consent_expires(self):
        self.recover_reassessment(expire_original=True)

    def test_reassessment_recovery_fences_expiry_before_and_after_allocation(self):
        self.recover_reassessment(expire_original=True, expire_recovery=True)

    def test_reassessment_recovery_refuses_closed_final_pr_inventory(self):
        self.recover_reassessment(expire_original=False, close_final_inventory=True)

    def test_reassessment_recovery_refuses_conflicting_list_author(self):
        """A disputed author cannot spend a successor ordinal or supersede the proved nonlaunch."""
        self.recover_reassessment(expire_original=False, change=lambda row: row['user'].update(id=92))

    def recover_reassessment(self, *, expire_original, expire_recovery=False, close_final_inventory=False, change=None):
        f = self.f
        prior = self.accounted_unknown_review(script_publication=close_final_inventory or not expire_original)
        review = ('--for-operation', 'review')
        options = (*review, '--reassess-review', prior['request_id'])
        workers = deepcopy(f.c.workers.records())
        roles = f.c.workers.role_usage()
        launches = len(f.requests)
        forge = deepcopy((f.http.effects, f.http.server.mutations))
        trace = ProductReadTrace(f.http)
        observe = ProductCoordinator.observe_work_contract

        def delayed_admission(owner, worker):
            clock = self.clock()
            trace.at_ms = clock['open']['started_ms'] + clock['allowance_ms'] - clock['charged_ms'] - 1000
            return observe(owner, worker)

        with trace.capture(f.runtime), patch.object(ProductCoordinator, 'observe_work_contract', delayed_admission):
            proposal = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
            refused, code = self.command('product-resume', *options, '--reviewed', proposal['approval'], '--authorize-execution')
        self.assertEqual((code, refused['blockers'][0]['code']), (4, 'OPERATION_TIME_EXHAUSTED'), refused)
        self.reopen()
        first, = [w for w in f.c.workers.records() if w not in workers]
        self.assert_review_nonlaunch(first, ordinal=1)
        self.assertEqual((len(f.requests), f.c.workers.role_usage()), (launches, roles))
        clock = self.clock()
        self.assertGreaterEqual(clock['charged_ms'], clock['allowance_ms'])
        execution = deepcopy(f.product.record()['execution'])
        entry = execution[-1]
        self.assertEqual(entry['view']['reassessment']['request_id'], prior['request_id'])
        if expire_original:
            f.now += 10000
        self.assertEqual(f.now >= entry['view']['expires_at'], expire_original)
        self.assertEqual(f.now >= f.personal.plan['window']['expires_at'], expire_original)
        self.reopen()
        reset = self.ok('task-time-preview', status='TASK_TIME_RESET_PROPOSED')
        renewed = self.ok('reset-task-time', '--reviewed', reset['approval'], '--authorize-memory-write',
            status='TASK_TIME_RESET')
        self.assertEqual(renewed['result']['before']['charged_ms'], clock['charged_ms'])
        self.assertEqual(self.clock()['charged_ms'], 0)
        self.reopen()
        approved = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
        recovery = approved['result']['product_recovery']
        self.assertEqual((recovery['request_id'], recovery['attempt']), (first['request']['id'], 1))
        self.reopen()
        if expire_recovery:
            self.check_review_recovery_expiry(approved, options, first)
            return
        if expire_original:
            refused, code = self.command('product-resume', *options, '--reviewed', approved['approval'])
            self.assertEqual((code, refused['status']), (4, 'BLOCKED'), refused)
            self.reopen()
            self.assertCountEqual(f.c.workers.records(), [*workers, first])
            self.assertEqual(f.product.record()['execution'][-1], entry)
            self.assertEqual(f.c.workers.role_usage(), roles)
            for selection, stale in ((review, False), ((*review, '--reassess-review', first['request']['id']), False),
                    (options, True)):
                token = proposal['approval'] if stale else approved['approval']
                start = len(self.rejections)
                refused, code = self.command('product-resume', *selection, '--reviewed', token, '--authorize-execution')
                self.assertEqual((code, refused['status']), (4, 'BLOCKED'), refused)
                if not stale:
                    self.assertIn('Select REVIEW alone for the original Product nonlaunch', [r[2] for r in self.rejections[start:]])
                self.reopen()
                self.assertCountEqual(f.c.workers.records(), [*workers, first])
                self.assertEqual(f.product.record()['execution'][-1], entry)
                self.assert_review_nonlaunch(first, ordinal=1)
                approved = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
                self.assertEqual(approved['result']['product_recovery'], recovery)
                self.reopen()
        args = (*options, '--reviewed', approved['approval'], '--authorize-execution')
        trace = ProductReadTrace(f.http)
        with trace.capture(f.runtime):
            if close_final_inventory or change is not None:
                with self.final_review_inventory(trace, close=close_final_inventory, change=change) as observations:
                    final, code = self.command('product-resume', *args)
                self.assertEqual((code, final['status']), (4, 'BLOCKED'), final)
                self.assertEqual([b['code'] for b in final['blockers']], ['REQUIRED_PR_OBSERVATION_UNVERIFIED'])
                self.assert_final_inventory_refusal(trace, observations, transport=66, reservation=f.product.review_binding(first))
                self.assertEqual(f.product.record()['execution'], execution)
                self.assertEqual(f.c.worker(first['request']['id']), first)
                self.assert_review_nonlaunch(first, ordinal=1)
                return
            final, code = self.command('product-resume', *args)
        self.assertEqual((len(trace.calls), trace.mutations), (95, 0))
        self.reopen()
        records = f.c.workers.records()
        successor, = [w for w in records if w.get('attempt', {}).get('predecessor') == first['request']['id']]
        _, task, guard = f.c.guard._snapshot(f.c.task_id, successor['requirement'])
        ordinal = guard['last']['settlement']['lineage']['ordinal']
        self.emit('REASSESSMENT_RECOVERY', original_expired=expire_original,
            response=final['status'], blockers=[b['code'] for b in final['blockers']],
            reasons=sorted({r[2] for r in self.rejections if 'reassessment consent' in r[2]}),
            ordinal=ordinal, launches=len(f.requests) - launches,
            reviewer_charges=f.c.workers.role_usage()['code_reviewers'] - roles['code_reviewers'],
            worker_phase=successor['phase'], dispatch=successor['attempt']['facts']['dispatch'])
        self.assertEqual((code, final['status'], ordinal, successor['phase']), (0, 'PRODUCT_REVIEWED', 2, 'ACCOUNTED'))
        self.assertEqual(final['result']['verdict']['outcome'], 'PASS')
        self.assertCountEqual([w for w in records if w != successor], [*workers, first])
        self.assertEqual(successor['attempt']['logical_step'], first['attempt']['logical_step'])
        self.assertEqual(successor['context']['reassessment'], entry['view']['reassessment'])
        retained = f.product.record()['execution']
        self.assertEqual(retained[:-1], execution[:-1])
        actual = retained[-1]
        self.assertEqual(actual['phase'], 'COMPLETE')
        self.assertEqual([actual[k] for k in ('view', 'approval', 'binding')], [entry[k] for k in ('view', 'approval', 'binding')])
        self.assertEqual((len(f.requests), f.c.workers.role_usage()),
            (launches + 1, {**roles, 'code_reviewers': roles['code_reviewers'] + 1}))
        self.assertEqual(task['assignments'][successor['assignment']['assignment_id']]['status'], 'accepted')
        facts = successor['attempt']['facts']
        self.assertEqual(tuple(facts[k] for k in ('dispatch', 'stop', 'effect', 'outcome', 'verdict')),
            ('DISPATCHED', 'STOPPED', 'NONE', 'PASS', 'PASS'))
        self.assertTrue((f.runtime.directory / (successor['request']['id'] + '.stop.json')).exists())
        self.assertEqual((f.http.effects, f.http.server.mutations), forge)
        self.assertEqual((self.clock()['open'], self.clock()['waiting']), (None, None))
        self.assertTrue(f.c.quiescent())
        replay, code = self.command('product-resume', *options, '--reviewed', approved['approval'], '--authorize-execution')
        self.assertEqual((code, replay['status']), (4, 'BLOCKED'), replay)
        self.reopen()
        self.assertEqual(f.c.workers.records(), records)
        self.assertEqual(len(f.requests), launches + 1)
        self.assertEqual((f.http.effects, f.http.server.mutations), forge)
        self.assertEqual((self.clock()['open'], self.clock()['waiting']), (None, None))

    def check_review_recovery_expiry(self, approved, options, first):
        f = self.f
        workers = f.c.workers.records()
        roles = f.c.workers.role_usage()
        launches = len(f.requests)
        forge = deepcopy((f.http.effects, f.http.server.mutations))
        execute = PersonalWorkers.execute
        prepare = CodexExecRuntime.prepare_dispatch

        def expire_inner_consent():
            f.now += 300  # The renewed inner proposal expires before the machine grant.
            self.assertLess(f.now, load_state(f.directory).plan['window']['expires_at'])

        def expire_before_seed(owner, purpose, context, workspace, **kwargs):
            self.assertEqual(purpose, 'product')
            expire_inner_consent()
            return execute(owner, purpose, context, workspace, **kwargs)

        def expire_after_prepare(runtime, request, bound, **kwargs):
            capability = prepare(runtime, request, bound, **kwargs)
            self.assertIsNotNone(capability)
            expire_inner_consent()
            return capability

        def refuse(proposal):
            refused, code = self.command('product-resume', *options, '--reviewed', proposal['approval'], '--authorize-execution')
            self.assertEqual((code, refused['blockers'][0]['code']), (4, 'CONSENT_EXPIRED'), refused)
            self.assertEqual(refused['blockers'][0]['cause']['invariant'], 'CONSENT_VALIDITY')
            self.reopen()

        with patch.object(PersonalWorkers, 'execute', expire_before_seed):
            refuse(approved)
        self.assertEqual(f.c.workers.records(), workers)
        self.assert_review_nonlaunch(first, ordinal=1)
        approved = self.ok('product-preview', *options, status='ADVANCE_PROPOSED')
        self.assertEqual(approved['result']['product_recovery']['attempt'], 1)
        self.reopen()
        with patch.object(CodexExecRuntime, 'prepare_dispatch', expire_after_prepare):
            refuse(approved)
        records = f.c.workers.records()
        successor, = [w for w in records if w.get('attempt', {}).get('predecessor') == first['request']['id']]
        self.assertCountEqual([w for w in records if w != successor], workers)
        self.assert_review_nonlaunch(successor, ordinal=2)
        self.assertEqual(successor['attempt']['logical_step'], first['attempt']['logical_step'])
        self.assertIsNotNone(successor['attempt']['dispatch_clock'])
        self.assertEqual((len(f.requests), f.c.workers.role_usage()), (launches, roles))
        self.assertEqual((f.http.effects, f.http.server.mutations), forge)
        self.assertIsNone(self.clock()['open'])
        self.assertTrue(f.c.quiescent())
        phase = 'REASSESSMENT_EXPIRY_FENCES' if 'reassessment' in first['context'] else 'REVIEW_EXPIRY_FENCES'
        self.emit(phase, before_allocation=1, settled_after_allocation=2, launches=0,
            reviewer_charges=0, forge_mutations=0, active_reservations=0)

    def assert_review_nonlaunch(self, worker, *, ordinal):
        self.assertEqual((worker['purpose'], worker['phase']), ('product', 'SETTLED'))
        facts = worker['attempt']['facts']
        self.assertEqual(tuple(facts[k] for k in ('dispatch', 'stop', 'effect', 'outcome', 'verdict')),
            ('NOT_DISPATCHED', 'NOT_STARTED', 'NONE', 'NOTRUN', None))
        _, task, guard = self.f.c.guard._snapshot(self.f.c.task_id, worker['requirement'])
        self.assertEqual(task['assignments'][worker['assignment']['assignment_id']]['status'], 'incomplete')
        self.assertIsNone(guard['active'])
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'], ordinal)

    def test_retained_pilot_recovery_private_plan_and_remaining_lifecycle(self):
        f = self.f
        p = self.ok('preview', '--for-operation', 'run', status='PREVIEW')
        self.ok('run', '--reviewed', p['approval'], '--authorize-execution', status='LOCAL_DRAFT_CODE_REVIEWED')
        self.reopen(); workers = deepcopy(f.c.workers.records()); source = f.c.revision()
        tree = value(f.personal.feature, 'rev-parse', 'HEAD^{tree}')
        self.assertEqual(len(workers), 4)
        self.assertEqual(len(f.requests), 4)
        self.assertEqual({w['purpose'] for w in workers}, {'original','develop','candidate','code'})
        self.assertTrue(all(w['phase']=='ACCOUNTED' and w['observation']['stopped'] for w in workers))
        self.assertEqual(len({w['observation']['context_id'] for w in workers}), 4)
        self.assertEqual((f.personal.feature/'product').read_text(), CONTENT)
        self.assertEqual(f.personal.plan['execution_semantics']['version'], 3)
        self.assertEqual(f.personal.plan['execution_semantics']['task_ms'], 3600000)
        self.assertEqual(f.personal.plan['execution_semantics']['runtime_limits'],
            {'request_timeout_seconds':10,'operation_timeout_seconds':300,'request_limit':128})
        self.emit('REVIEWED', revision=source, tree=tree, workers=[w['request']['id'] for w in workers])

        (f.personal.feature/'product').write_text(CONTENT+'unreviewed drift\n')
        denied,code=self.command('publication-preview')
        self.assertEqual((code,denied['status']),(4,'BLOCKED'),denied)
        self.assertFalse(f.c.memory.observation()['state']['execution']['actions'])
        self.assertEqual(f.c.workers.records(),workers);self.assertFalse(f.http.server.mutations)
        (f.personal.feature/'product').write_text(CONTENT)  # Only this disposable fixture's bytes.
        p = self.ok('publication-preview', status='PUBLICATION_PROPOSED')
        pub = PersonalPublication(f.c, transport=f.http)
        view, _, binding = pub.proposed()
        # Authentic supported legacy consent, derived from actual material view
        # and private binding, emulates the retained pre-hotfix publish1 intent.
        old_token = '.'.join(('publish1',str(view['issued_at']),str(view['expires_at']),view['nonce'],
            digest({'view':view,'private_credential':binding})))
        original = PersonalPublication.attempt_proof
        def expire(owner, purpose, subject, payload):
            if purpose=='dispatch-clock':
                action=owner.journal.effect_row(owner.record()['action_id'])
                self.assertIsNotNone(action['effect']['permit']);self.assertIsNone(action['effect']['clock'])
                f.now=owner.window(owner.record())['expires_at']
            return original(owner,purpose,subject,payload)
        with patch.object(PersonalPublication,'attempt_proof',expire):
            failed, code = self.command('publish','--reviewed',old_token,'--authorize-publication',
                '--assume-administrative-quiescence','--confirm-project-publication-rules','--accept-plan-unavailable')
        self.assertEqual((code,failed['status']),(4,'BLOCKED'),(failed,self.rejections[-3:]))
        self.assertEqual(failed['blockers'][0]['cause']['reason'],'CONSENT_EXPIRED')
        self.assertEqual(failed['runtime_diagnostics']['status'],'RETAINED')
        failure_sha=failed['runtime_diagnostics']['sha256']
        self.reopen()
        with patch.object(f.http,'request',side_effect=AssertionError('Cold settled replay must use zero HTTP')), \
                patch.object(f.runtime,'dispatch',side_effect=AssertionError('No completed Worker repeats')):
            settled,code=self.command('publish','--reviewed',old_token,'--reconcile-only','--authorize-memory-write')
        self.assertEqual((code,settled['status']),(4,'NETWORK_ATTEMPT_STOPPED'),settled)
        self.assertEqual(tuple(settled['result']['facts'][n] for n in ('dispatch','stop','effect','outcome')),
            ('NOT_DISPATCHED','NOT_STARTED','NONE','NOTRUN'))
        self.assertEqual(settled['result']['factual_settlement'],'RECORDED')
        self.assertIs(settled['result']['operation_succeeded'],False)
        archive=f.personal.state/'runtime-diagnostics'
        original_diagnostics={sha:(archive/(sha+'.json')).read_bytes() for sha in
            (failure_sha,settled['runtime_diagnostics']['sha256'])}
        self.original_diagnostics.update(original_diagnostics)
        self.assertEqual(len(original_diagnostics),2)
        for sha,raw in original_diagnostics.items():self.assertEqual(hashlib.sha256(raw).hexdigest(),sha)
        latest=(f.personal.state/'runtime-diagnostics.json').read_bytes()
        status,_=self.command('status')
        self.assertEqual(status['runtime_diagnostics']['status'],'OBSERVED_NOT_PERSISTED')
        self.assertEqual((f.personal.state/'runtime-diagnostics.json').read_bytes(),latest)
        for sha,raw in original_diagnostics.items():self.assertEqual((archive/(sha+'.json')).read_bytes(),raw)
        self.reopen();pub=PersonalPublication(f.c,transport=f.http)
        old_row=deepcopy(pub.record());old_action=deepcopy(pub.journal.effect_row(old_row['action_id']))
        guard=pub.guard._snapshot(f.c.task_id,old_row['requirement'])[2]
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'],1)
        self.assertEqual((guard['active'],guard['mode']),(None,'normal'))
        proofs={p:p.read_bytes() for p in pub.evidence.glob('*.json')}
        checkpoint=f.c.memory.observation()['checkpoint']; run=deepcopy(f.c.record())
        parked=deepcopy(self.clock());self.assertIsNone(parked['open'])
        f.now+=10000
        with patch('time.monotonic',return_value=time.monotonic()+10000):self.assertEqual(self.clock(),parked)
        self.reopen();self.assertEqual(self.clock(),parked)
        self.assertGreater(f.now,old_row['view']['expires_at'])
        self.assertGreater(f.now,f.personal.plan['window']['expires_at'])
        self.emit('COLD_SETTLED', checkpoint=checkpoint, facts=settled['result']['facts'],
            diagnostic_sha256=list(original_diagnostics), original_task_clock=parked)

        with invocation_lock(f.c.memory.control,memory=f.c.memory):f.c.open_task_clock()
        active=self.clock(); end=(active['open']['started_ms']+active['allowance_ms']-active['charged_ms']+1000)/1000
        with patch('time.monotonic',return_value=end),invocation_lock(f.c.memory.control,memory=f.c.memory):f.c.close_task_clock()
        self.assertGreater(self.clock()['charged_ms'],self.clock()['allowance_ms'])
        with patch.object(f.http,'request',side_effect=AssertionError('Local reset needs no HTTP')):
            p=self.ok('task-time-preview',status='TASK_TIME_RESET_PROPOSED')
            reset=self.ok('reset-task-time','--reviewed',p['approval'],'--authorize-memory-write',status='TASK_TIME_RESET')
        self.reopen();self.assertEqual(self.clock()['charged_ms'],0);self.assertIsNone(self.clock()['open'])
        old_tasks=f.c.memory._read_ref(reset['result']['before_checkpoint'])[1]
        self.assertGreater(old_tasks[key(f.c.task_id)]['execution_clock']['charged_ms'],3600000)
        with patch.object(f.runtime,'dispatch',side_effect=AssertionError('Refresh only authority, retain reviewed Workers')):
            p=self.ok('status','--for-operation','resume','--seconds','3600',status='CONTINUATION_PROPOSED')
            self.assertTrue(p['approval'].startswith('pc2.'))
            authorized=self.ok('resume','--reviewed',p['approval'],'--authorize-execution',status='CONTINUATION_AUTHORIZED')
            ordinary=authorized['result']['execution_preview']['approval']
            self.ok('resume','--reviewed',ordinary,'--authorize-execution',status='LOCAL_DRAFT_CODE_REVIEWED')
            self.reopen();p=self.ok('publication-preview',status='PUBLICATION_PROPOSED')
            idle=deepcopy(self.clock());f.now+=400  # Beyond the finite300s machine allowance.
            self.assertEqual(self.clock(),idle)
            self.assertLess(f.now,f.personal.plan['window']['expires_at'])
            again=self.ok('publication-preview',status='PUBLICATION_PROPOSED');self.assertEqual(again['approval'],p['approval'])
            self.ok('publish','--reviewed',p['approval'],'--authorize-publication','--accept-plan-unavailable',
                '--assume-administrative-quiescence','--confirm-project-publication-rules',status='PUBLISHED_UNACCEPTED')
        self.reopen();pub=PersonalPublication(f.c,transport=f.http);row=pub.record();action=pub.journal.effect_row(row['action_id'])
        self.assertEqual(pub.journal.effect_row(old_row['action_id']),old_action)
        self.assertEqual((row['view'],row['approval']),(old_row['view'],old_token))
        self.assertEqual(action['effect']['logical_step'],old_action['effect']['logical_step'])
        self.assertEqual(action['effect']['predecessor'],old_action['effect']['permit']['token'])
        guard=pub.guard._snapshot(f.c.task_id,row['requirement'])[2]
        self.assertEqual(guard['last']['settlement']['lineage']['ordinal'],2)
        self.assertTrue(0<action['effect']['clock']['limit_ms']<=300000)
        self.assertEqual(f.c.workers.records(),workers);self.assertEqual(f.c.record(),run)
        self.assertEqual(len(f.requests),4)
        self.assertEqual(f.c.revision(),source);self.assertEqual(value(f.personal.feature,'rev-parse','HEAD^{tree}'),tree)
        self.assertTrue(all(path.read_bytes()==raw for path,raw in proofs.items()))
        self.assertEqual(sum(kind=='ref' for kind,_ in f.http.server.mutations),1)
        self.emit('ORDINAL_TWO_PUBLISHED', action=action, reviewed_source=source, reviewed_tree=tree)

        p=self.ok('pr-preview','--title',self.title,'--body',self.body,status='PR_PROPOSED')
        self.assertIn('plan_disabled_rules_assent',p['result'])
        self.ok('pr-create','--reviewed',p['approval'],'--title',self.title,'--body',self.body,
            '--authorize-pr','--accept-plan-unavailable',*self.effect,status='PR_PRESENT')
        self.assertEqual(len(f.all_pulls),1);self.current_authority()
        p=self.ok('ci-preview',status='ADVANCE_PROPOSED')
        checked = self.ok('check-ci','--reviewed',p['approval'],'--authorize-execution',status='NOT_REQUIRED')
        self.assertEqual((checked['controller']['proposal'], checked['controller']['next_step']),
            (False, 'REVIEW_PRODUCT_PREVIEW'))
        p=self.ok('product-preview','--for-operation','review',status='ADVANCE_PROPOSED')
        self.ok('product-resume','--for-operation','review','--reviewed',p['approval'],'--authorize-execution',status='PRODUCT_REVIEWED')
        self.reopen();all_workers=deepcopy(f.c.workers.records());self.assertEqual(len(all_workers),5)
        self.assertEqual(len(f.requests),5)
        for before in workers:self.assertIn(before,all_workers)
        policy=f.product.record()['intents'][0]['view']['facts']['policy']
        self.assertEqual(policy['availability']['protection_absence'],'NOT_INDEPENDENTLY_OBSERVED')
        self.assertEqual(policy['availability']['rules']['status'],'PLAN_UNAVAILABLE')
        self.manual_merge();self.reopen();self.ok('product-status',status='MERGED_EXTERNALLY_VERIFIED')
        p=self.ok('completion-preview',status='COMPLETION_PROPOSED')
        self.ok('complete','--reviewed',p['approval'],'--authorize-memory-write','--confirm-project-acceptance',status='ACCEPTED_COMPLETION')
        options=('--next-issue','2','--path','product','--feature-branch','work/issue-2','--no-github-ci','--seconds','3600')
        denied,code=self.command('next-preview',*options)
        self.assertEqual((code,denied['status']),(4,'BLOCKED'),denied)
        self.assertFalse((f.personal.state/'next-intent.json').exists())
        p=self.ok('report-preview',status='REPORT_PROPOSED')
        self.ok('report','--reviewed',p['approval'],'--authorize-report',*self.effect,status='REPORTED')
        self.assertEqual(len(f.all_comments),1)
        self.reopen();f.synchronize(f.all_pulls[0]['merge_commit_sha'])
        p=self.ok('next-preview',*options,status='NEXT_PROPOSED')
        execute=(*options,'--reviewed',p['approval'],'--setup-approved',p['setup_approval'],'--authorize-memory-write')
        with patch.object(f.runtime,'dispatch',side_effect=AssertionError('NEXT cannot launch a child Worker')):
            result=self.ok('next',*execute,status='NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
            self.assertEqual((result['controller']['proposal'], result['controller']['next_step']),
                (False, 'REVIEW_RUN_PREVIEW'))
            child=load_state(Path(result['result']['directory']));before=child.memory().observation();intent=deepcopy(child.intent)
            self.ok('next',*execute,status='NEXT_ALREADY_ENROLLED')
        self.assertEqual(child.memory().observation(),before);self.assertEqual(child.intent,intent)
        self.assertFalse(before['tasks']);self.assertEqual(child.admission_plan['execution_semantics']['task_ms'],3600000)
        self.assertEqual(f.c.workers.records(),all_workers)
        self.assertEqual(len(f.all_pulls),1);self.assertEqual(len(f.all_comments),1)
        self.assertFalse(any(method=='PUT' for method,_,_ in f.http.effects))
        self.assertEqual(f.c.memory._read_ref(checkpoint)[0]['execution']['actions'][old_row['action_id']],old_action)
        self.emit('COMPLETE_REPORT_NEXT', child_directory=str(child.directory), child_admission=digest(child.admission_plan),
            original_workers=len(workers), total_workers=len(all_workers), pr_count=len(f.all_pulls), report_count=len(f.all_comments),
            ci='NOT_REQUIRED', policy=policy)
