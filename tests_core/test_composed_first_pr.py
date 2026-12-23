"""G: ordinary CLI, authentic controlled participants, disposable provider/Git.

No live model/provider or installed candidate. Participant judgments inspect
the actual finite fixture contract/source; production accepts their native
supervisor/result/independence receipts through its normal validation path.
"""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

from adp.cli import parser
from adp.codex_runtime import CodexExecRuntime
from adp.execution_memory import EffectReceiptError, ExecutionJournal
from adp.execution_ports import UnconfirmedValidation
from adp.network_git import GitHubTarget
from adp.network_http import RequestNotLaunched
from adp.network_objects import closure
from adp.personal_cli import run
from adp.personal_product import PersonalProduct
from adp.personal_product_review import ProductCoordinator
from adp.personal_publication import PersonalPublication
from adp.personal_storage import load_state
from adp.schema import key
from adp.runtime_limits import AuthorizationPredicate, authorization_require
from network_fixtures import gv
from personal_product_fixtures import ProductFixture, ProductTransport


EXPECTED = {'product':'recovered feature\n', **{'part-'+c:'controlled '+c for c in 'abcd'}}
TICKET = 'Write exactly these admitted files/contents: '+json.dumps(EXPECTED, sort_keys=True)+'. Preserve all other files.'


class ComposedFirstPR(unittest.TestCase):
    def setUp(self):
        self.f = ProductFixture('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.f.transport.api.responses[self.f.prefix+'/issues/1'].body['body'] = TICKET
        self.runtime = None;self.http = None;self.requests = []
        self.proofs = []
        self.addCleanup(self.retain)
        self.owners = []
        for cls in (PersonalPublication, PersonalProduct):
            init = cls.__init__
            def bound(obj, *args, _init=init, **kwargs):
                _init(obj, *args, **kwargs);self.owners.append(obj)
                obj.transport.authorize_write = self.write_authorized
            self.enterContext(patch.object(cls, '__init__', bound))

    def retain(self):
        destination = os.environ.get('ADP_COMPOSED_EVIDENCE_DIRECTORY')
        if destination:
            path = Path(destination)/self._testMethodName
            path.mkdir(parents=True, mode=0o700)
            (path/'proof.json').write_text(json.dumps(self.proofs, indent=2)+'\n')
            shutil.copytree(self.f.base, path/'fixture')

    def emit(self, **facts):
        self.proofs.append(facts)
        print('COMPOSED_PROOF '+json.dumps(facts, sort_keys=True), flush=True)

    def write_authorized(self):
        active = [o for o in self.owners if getattr(o, '_dispatching', False) or getattr(o, '_writing', None) is not None]
        self.assertEqual(len(active), 1)
        return active[0].write_authorized()

    def command(self, verb, *extra):
        args = parser().parse_args(['codex', verb, '--personal', '--repo', str(self.f.a),
            '--remote', 'forge', '--directory', str(self.f.directory), *extra])
        return run(args, transport=self.f.transport, runtime=self.runtime, clock=lambda:self.f.now,
            publication_transport=self.http)

    def ok(self, verb, *extra, status):
        report, code = self.command(verb, *extra)
        self.assertEqual((code, report['status']), (0, status), report)
        return report

    def enroll(self):
        options = ['--github-id', self.f.rid, '--issue', '1', '--feature-branch', 'work/issue-1',
            '--seconds', '1800', '--no-github-ci', '--recoverable-execution']
        for path in EXPECTED:options += ['--path', path]
        plan = self.ok('plan', *options, status='PROPOSED')
        self.ok('apply', *options, '--approve', plan['approval'], '--authorize-memory-write', status='ENROLLED')
        self.personal = load_state(self.f.directory)
        self.assertEqual(self.personal.plan, plan['plan'])
        self.assertEqual(self.personal.plan['execution_semantics']['version'], 3)
        self.assertEqual(self.personal.plan['execution_semantics']['task_ms'], 1800000)
        self.command_path = self.f.base/'controlled-participant'
        self.command_path.write_text('''#!/usr/bin/env python3
import hashlib,json,os,subprocess,sys
from pathlib import Path
if '--version' in sys.argv:print('controlled-participant');sys.exit(0)
if '--help' in sys.argv:print('--json --output-schema --ephemeral --ignore-user-config --sandbox');sys.exit(0)
context=json.loads(sys.stdin.read().split('\\n',1)[1]);purpose=context['purpose']
root=Path(sys.argv[sys.argv.index('-C')+1])
expected='''+repr(EXPECTED)+'''
assert context['original']['body']=='''+repr(TICKET)+'''
assert set(context['paths'])==set(expected) and context['development_protocol']==2
print(json.dumps({'type':'thread.started','thread_id':'controlled:'+str(os.getpid())}),flush=True)
def git(*args):return subprocess.check_output(['git','-C',str(root),*args],text=True).strip()
if purpose=='original':
 assert (root/'product').read_text()=='unchanged\\n'
 assert not any((root/p).exists() for p in expected if p!='product')
else:
 if purpose=='develop':
  for path,text in expected.items():(root/path).write_text(text)
 assert all((root/path).read_text()==text for path,text in expected.items())
 if purpose=='candidate':assert set(git('diff','--cached','--name-only').splitlines())==set(expected)
 if purpose in ('code','product'):
  assert git('rev-parse','HEAD')==context['revision']
  assert set(git('diff-tree','--no-commit-id','--name-only','-r','HEAD').splitlines())==set(expected)
  assert all(subprocess.check_output(['git','-C',str(root),'show','HEAD:'+p]).decode()==text for p,text in expected.items())
assert purpose in ('original','develop','candidate','code','product')
summary='Controlled independent '+purpose+' inspection: actual original, admitted paths and source matched'
if purpose=='develop':summary=json.dumps({'change':'Implement exact five-file fixture contract','checks':[{'command':'controlled participant: assert five actual file contents','outcome':'PASS','result':'All five actual contents matched'}],'limitations':'Controlled fixture participant; no live model or native CI qualification'})
result={'outcome':'PASS','approved':purpose!='develop','criteria':[] if purpose=='develop' else [purpose],'summary':summary,'forensic':None}
print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':json.dumps(result)}}),flush=True)
print(json.dumps({'type':'turn.completed'}),flush=True)
''')
        self.command_path.chmod(0o700)
        self.restart()
        initial = gv(self.f.a, 'rev-parse', 'HEAD')
        self.store = self.f.base/'provider.git';self.store.mkdir()
        gv(self.store, 'init', '--bare', '--initial-branch=trunk')
        gv(self.store, 'fetch', '--no-tags', str(self.f.a), initial)
        gv(self.store, 'update-ref', 'refs/heads/trunk', initial)
        p = self.personal.plan
        self.target = GitHubTarget(self.f.rid, p['repository']['node_id'], 17, *self.f.name.split('/'), p['feature']['branch'])
        self.http = ProductTransport(self.f, self.store, self.target)

    def restart(self):
        self.personal = load_state(self.f.directory)
        self.runtime = CodexExecRuntime(self.personal.state/'runtime', executable=str(self.command_path))
        dispatch = self.runtime.dispatch
        def launched(request, **kwargs):
            self.requests.append(request.id)
            return dispatch(request, **kwargs)
        self.enterContext(patch.object(self.runtime, 'dispatch', launched))

    def cold(self):
        self.personal = load_state(self.f.directory)
        return ProductCoordinator(self.personal, self.f.transport, None, runtime=self.runtime, clock=lambda:self.f.now)

    def reviewed(self):
        self.enroll()
        preview = self.ok('preview', status='PREVIEW')
        reviewed = self.ok('run', '--reviewed', preview['approval'], '--authorize-execution',
            status='LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(reviewed['controller']['next_step'], 'REVIEW_PUBLICATION_PREVIEW')
        c = self.cold();rows = deepcopy(c.workers.records())
        self.assertEqual(len(rows), 4)
        self.assertEqual({r['purpose'] for r in rows}, {'original','develop','candidate','code'})
        self.assertTrue(all(r['phase']=='ACCOUNTED' and r['attempt']['facts']['dispatch']=='DISPATCHED' for r in rows))
        self.assertEqual(len(self.requests), 4)
        self.assertEqual(len({r['observation']['context_id'] for r in rows}), 4)
        self.assertEqual(c.workers.role_usage(), dict(scope_reviewers=1, developers=1, candidate_reviewers=1, code_reviewers=1))
        self.assertEqual(sum(self.runtime._stop_receipt(r['request']['id'], self.runtime._read(r['request']['id']))['capture']['cli_started'] for r in rows), 4)
        return c, rows, c.revision(), gv(self.personal.feature, 'rev-parse', 'HEAD^{tree}')

    def task_usage(self, c):
        task = c.memory.observation()['tasks'][key(c.task_id)]
        self.assertNotIn('execution_resources', task)
        return task['execution_clock']['allowance_ms']-c.guard._task_remaining(task)

    def first_pr(self, operations=('PUSH','PR')):
        flags = ['--stop-after','PR','--title','Recovered exact source','--body','Implement the exact original fixture. Refs #1',
            '--authorize-memory-write','--assume-administrative-quiescence','--confirm-project-rules']
        for op in operations:flags += ['--allow-operation',op]
        preview = self.ok('advance-preview', *flags, status='ADVANCE_PROPOSED')
        return self.ok('advance', *flags, '--reviewed', preview['approval'], '--authorize-execution', status='PR_PRESENT')

    def assert_first_pr(self, rows, revision, tree):
        c = self.cold()
        self.assertEqual(c.workers.records(), rows);self.assertEqual(len(self.requests), 4)
        self.assertEqual(c.workers.role_usage(), dict(scope_reviewers=1, developers=1, candidate_reviewers=1, code_reviewers=1))
        self.assertEqual(c.revision(), revision);self.assertEqual(gv(self.personal.feature, 'rev-parse', 'HEAD^{tree}'), tree)
        self.assertEqual(self.http.server.refs()[self.target.ref], revision)
        self.assertEqual(len(self.http.pulls), 1);self.assertEqual(self.http.pulls[0]['head']['sha'], revision)
        self.assertEqual(sum(k=='ref' for k,_ in self.http.server.mutations), 1)
        self.assertEqual(sum(method=='POST' and path.endswith('/pulls') for method,path,_ in self.http.effects), 1)
        clock = c.memory.observation()['tasks'][key(c.task_id)]['execution_clock']
        self.assertEqual(clock['allowance_ms'], 1800000)
        self.emit(reviewed_sha=revision, tree=tree, worker_launches=len(self.requests),
            worker_records_sha256=hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest(),
            role_usage=c.workers.role_usage(), task_allowance_ms=clock['allowance_ms'], task_used_ms=self.task_usage(c),
            ref_mutations=1, pr_mutations=1, pull_id=self.http.pulls[0]['id'])
        return c

    def test_ordinary_cli_run_and_advance_to_one_first_pr(self):
        c, rows, revision, tree = self.reviewed()
        before = self.task_usage(c)
        created = self.first_pr()
        self.assertEqual(created['controller']['next_step'], 'OBSERVE_PRODUCT_AND_CHECK_REQUIREMENTS')
        self.assertGreater(self.task_usage(self.assert_first_pr(rows, revision, tree)), before)

    @staticmethod
    def nonlaunch():
        try:authorization_require(False, 'Controlled current request nonlaunch', 'CALLBACK_DENIED')
        except AuthorizationPredicate as predicate:raise RequestNotLaunched(predicate)

    def publish(self, token):
        return self.command('publish', '--reviewed', token, '--authorize-publication',
            '--assume-administrative-quiescence', '--confirm-project-publication-rules')

    def test_partial_transfer_successor_then_lost_pr_response_cold_reconciliation(self):
        c, rows, revision, tree = self.reviewed();used = self.task_usage(c)
        pub = PersonalPublication(c, transport=self.http)
        objects = closure(self.personal.feature, revision, pub.service.known_commit)
        self.assertEqual(len(objects), 7)
        approval = self.ok('publication-preview', status='PUBLICATION_PROPOSED')['approval']
        request = self.http.request;entered = []
        def partial(method, path, body, **kwargs):
            if method=='POST' and '/git/' in path:
                entered.append(path)
                if len(entered)==3:
                    self.assertTrue(self.http.authorize_write());self.nonlaunch()
            return request(method, path, body, **kwargs)
        with patch.object(self.http, 'request', partial):report, code = self.publish(approval)
        self.assertEqual((code, report['status']), (4, 'NETWORK_ATTEMPT_STOPPED'), report)
        self.assertEqual(report['result']['cause']['invariant'], 'CALLBACK_DENIED')
        self.assertEqual(report['result']['next_decision'], 'REVIEW_ORIGINAL_ATTEMPT_DISPOSITION')
        self.assertEqual(report['controller']['next_step'], 'RECONCILE_ORIGINAL_PUBLICATION')
        self.assertEqual((report['result']['facts']['stop'], report['result']['facts']['effect']), ('STOPPED','ABSENT'))
        original = pub.record();first = original['action_id']
        predecessor = deepcopy(pub.journal.effect_row(first));claim = pub.port._claim_path(first).read_bytes()
        facts = deepcopy(pub.journal.effect_prior(first, pub.guard))
        self.assertEqual(len(pub.service._effect_record(first)['objects']), 2)
        self.assertEqual(sum(k=='ref' for k,_ in self.http.server.mutations), 0)
        self.assertEqual(len(self.http.pulls), 0)
        charged = self.task_usage(c);self.assertGreater(charged, used)
        self.restart()
        report, code = self.publish(approval)
        self.assertEqual((code, report['status']), (0, 'PUBLISHED_UNACCEPTED'), report)
        self.assertEqual(report['controller']['next_step'], 'REVIEW_PR_PREVIEW')
        fresh = PersonalPublication(self.cold(), transport=self.http);second = fresh.record()['action_id']
        self.assertNotEqual(first, second)
        self.assertEqual(fresh.journal.effect_row(first), predecessor)
        self.assertEqual(fresh.journal.effect_prior(first, fresh.guard), facts)
        self.assertEqual(fresh.port._claim_path(first).read_bytes(), claim)
        successor = fresh.journal.effect_row(second)
        self.assertEqual(successor['effect']['predecessor'], predecessor['effect']['permit']['token'])
        self.assertNotEqual(successor['effect']['permit']['token'], predecessor['effect']['permit']['token'])
        self.assertEqual(len(fresh.service._effect_record(second)['objects']), 7)
        self.assertEqual(sum(k!='ref' for k,_ in self.http.server.mutations), 7)
        self.assertEqual(fresh.guard._snapshot(c.task_id, fresh.record()['requirement'])[2]['last']['settlement']['lineage']['ordinal'], 2)
        self.assertGreater(self.task_usage(self.cold()), charged)
        self.assertEqual(self.cold().workers.records(), rows)
        pr = self.ok('pr-preview', '--title','Recovered exact source', '--body','Implement the exact original fixture. Refs #1', status='PR_PROPOSED')
        retain = ExecutionJournal.retain_response;lost = []
        def lose(journal, identifier, expected, *args, **kwargs):
            if expected['operation']=='PR':
                lost.append(identifier)
                raise EffectReceiptError('Controlled parent loss before original response retention')
            return retain(journal, identifier, expected, *args, **kwargs)
        with patch.object(ExecutionJournal, 'retain_response', lose):
            report, code = self.command('pr-create', '--reviewed',pr['approval'], '--authorize-pr',
                '--title',pr['result']['title'], '--body',pr['result']['body'],
                '--authorize-memory-write','--assume-administrative-quiescence','--confirm-project-rules')
        self.assertEqual((code, report['status']), (4,'BLOCKED'), report)
        self.assertEqual(len(lost), 1);self.assertEqual(len(self.http.pulls), 1)
        self.restart()
        product = PersonalProduct(self.cold(), transport=self.http)
        original_pr = deepcopy(product.journal.effect_row(lost[0]))
        self.assertEqual(original_pr['status'], 'SUBMITTED')
        self.assertEqual(product.service._effect_record(lost[0])['final_request']['status'], 'STOPPED')
        original_facts = product.journal.effect_prior(lost[0], product.guard)
        self.assertEqual((original_facts['stop'], original_facts['effect']), ('STOPPED','UNKNOWN'))
        pr_claim = product.forge._claim_path(lost[0]).read_bytes()
        self.assertFalse(product.journal._response_path(lost[0]).exists())
        self.ok('pr-create', '--reviewed',pr['approval'], '--reconcile-only','--authorize-memory-write', status='PR_PRESENT')
        recovered = product.journal.effect_row(lost[0])
        self.assertEqual(recovered['effect']['permit'], original_pr['effect']['permit'])
        self.assertEqual(product.journal.effect_prior(lost[0], product.guard)['effect'], 'PRESENT')
        self.assertEqual(product.forge._claim_path(lost[0]).read_bytes(), pr_claim)
        self.assertFalse(product.journal._response_path(lost[0]).exists())
        state, _ = product.c.memory._read_ref(recovered['effect']['facts_checkpoint'])
        settled = state['progress_guard']['requirements'][recovered['effect']['seed']['requirement']]['last']['settlement']
        self.assertEqual(settled['lineage']['ordinal'], 1)
        self.assertEqual(len([a for a in product.journal.inspect()['state']['execution']['actions'].values() if a['operation']=='PR']), 1)
        self.first_pr(('PR',))
        self.assert_first_pr(rows, revision, tree)
        self.emit(partial_acknowledgements=2, successor_missing_objects=5, total_object_mutations=7,
            push_predecessor=first, push_successor=second, push_ordinal=2, lost_pr_action=lost[0],
            pr_ordinal=1, same_original_claim=True, original_facts_preserved=True)

    def test_unknown_current_transport_stop_blocks_cold_successor(self):
        c, rows, revision, tree = self.reviewed()
        approval = self.ok('publication-preview', status='PUBLICATION_PROPOSED')['approval']
        request = self.http.request
        def unknown(method, path, body, **kwargs):
            if method=='POST' and '/git/' in path:
                self.assertTrue(self.http.authorize_write())
                raise UnconfirmedValidation('controlled:original-http', 'missing-original-native-stop')
            return request(method, path, body, **kwargs)
        with patch.object(self.http, 'request', unknown):report, code = self.publish(approval)
        self.assertEqual((code, report['status']), (4,'BLOCKED'), report)
        pub = PersonalPublication(self.cold(), transport=self.http);first = pub.record()['action_id']
        facts = pub.journal.effect_prior(first, pub.guard)
        self.assertEqual((facts['stop'], facts['effect']), ('UNKNOWN','UNKNOWN'))
        before = deepcopy(pub.journal.effect_row(first));mutations = deepcopy(self.http.server.mutations)
        self.restart();report, code = self.publish(approval)
        self.assertEqual(code, 4, report)
        self.assertIn(report['status'], ('BLOCKED','NETWORK_UNRESOLVED'))
        self.assertEqual(pub.journal.effect_row(first), before)
        self.assertEqual(len([a for a in pub.journal.inspect()['state']['execution']['actions'].values() if a['operation']=='PUSH']), 1)
        self.assertEqual(self.http.server.mutations, mutations);self.assertEqual(len(self.http.pulls), 0)
        self.assertEqual(self.cold().workers.records(), rows);self.assertEqual(len(self.requests), 4)
        self.emit(reviewed_sha=revision, original_action=first, physical_attempts=1, worker_launches=4,
            effect='UNKNOWN', stop='UNKNOWN', ref_mutations=0, pr_mutations=0,
            missing_fact='Authenticated stop/nonlaunch for the original current native request',
            disposition='Preserve original owner/claim/request. No successor or adoption without authentic settlement.')


if __name__ == '__main__':unittest.main()
