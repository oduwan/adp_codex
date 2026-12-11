"""G: ordinary CLI, authentic controlled participants, disposable provider/Git.

No live model/provider or installed candidate. Participant judgments inspect
the actual finite fixture contract/source; production accepts their native
supervisor/result/independence receipts through its normal validation path.
"""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from adp.cli import parser
from adp.codex_runtime import CodexExecRuntime
from adp.network_git import GitHubTarget
from adp.personal_cli import run
from adp.personal_product import PersonalProduct
from adp.personal_product_review import ProductCoordinator
from adp.personal_publication import PersonalPublication
from adp.personal_storage import load_state
from adp.schema import key
from network_fixtures import gv
from personal_product_fixtures import ProductFixture, ProductTransport


EXPECTED = {'product':'recovered feature\n', **{'part-'+c:'controlled '+c for c in 'abcd'}}
TICKET = 'Write exactly the five admitted files with the supplied fixture contents. Preserve all other files.'


class ComposedFirstPR(unittest.TestCase):
    def setUp(self):
        self.f = ProductFixture('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.f.transport.api.responses[self.f.prefix+'/issues/1'].body['body'] = TICKET
        self.runtime = None;self.http = None;self.requests = []
        self.owners = []
        for cls in (PersonalPublication, PersonalProduct):
            init = cls.__init__
            def bound(obj, *args, _init=init, **kwargs):
                _init(obj, *args, **kwargs);self.owners.append(obj)
                obj.transport.authorize_write = self.write_authorized
            self.enterContext(patch.object(cls, '__init__', bound))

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
        self.runtime = CodexExecRuntime(self.personal.state/'runtime', executable=str(self.command_path))
        dispatch = self.runtime.dispatch
        def launched(request, **kwargs):
            self.requests.append(request.id)
            return dispatch(request, **kwargs)
        self.enterContext(patch.object(self.runtime, 'dispatch', launched))
        initial = gv(self.f.a, 'rev-parse', 'HEAD')
        self.store = self.f.base/'provider.git';self.store.mkdir()
        gv(self.store, 'init', '--bare', '--initial-branch=trunk')
        gv(self.store, 'fetch', '--no-tags', str(self.f.a), initial)
        gv(self.store, 'update-ref', 'refs/heads/trunk', initial)
        p = self.personal.plan
        self.target = GitHubTarget(self.f.rid, p['repository']['node_id'], 17, *self.f.name.split('/'), p['feature']['branch'])
        self.http = ProductTransport(self.f, self.store, self.target)

    def cold(self):
        self.personal = load_state(self.f.directory)
        return ProductCoordinator(self.personal, self.f.transport, None, runtime=self.runtime, clock=lambda:self.f.now)

    def reviewed(self):
        self.enroll()
        preview = self.ok('preview', status='PREVIEW')
        self.ok('run', '--reviewed', preview['approval'], '--authorize-execution', status='LOCAL_DRAFT_CODE_REVIEWED')
        c = self.cold();rows = deepcopy(c.workers.records())
        self.assertEqual(len(rows), 4)
        self.assertEqual({r['purpose'] for r in rows}, {'original','develop','candidate','code'})
        self.assertTrue(all(r['phase']=='ACCOUNTED' and r['attempt']['facts']['dispatch']=='DISPATCHED' for r in rows))
        self.assertEqual(len(self.requests), 4)
        self.assertEqual(sum(self.runtime._stop_receipt(r['request']['id'], self.runtime._read(r['request']['id']))['capture']['cli_started'] for r in rows), 4)
        return c, rows, c.revision(), gv(self.personal.feature, 'rev-parse', 'HEAD^{tree}')

    def first_pr(self, operations=('PUSH','PR')):
        flags = ['--stop-after','PR','--title','Recovered exact source','--body','Implement the exact original fixture. Refs #1',
            '--authorize-memory-write','--assume-administrative-quiescence','--confirm-project-rules']
        for op in operations:flags += ['--allow-operation',op]
        preview = self.ok('advance-preview', *flags, status='ADVANCE_PROPOSED')
        return self.ok('advance', *flags, '--reviewed', preview['approval'], '--authorize-execution', status='PR_PRESENT')

    def assert_first_pr(self, rows, revision, tree):
        c = self.cold()
        self.assertEqual(c.workers.records(), rows);self.assertEqual(len(self.requests), 4)
        self.assertEqual(c.revision(), revision);self.assertEqual(gv(self.personal.feature, 'rev-parse', 'HEAD^{tree}'), tree)
        self.assertEqual(self.http.server.refs()[self.target.ref], revision)
        self.assertEqual(len(self.http.pulls), 1);self.assertEqual(self.http.pulls[0]['head']['sha'], revision)
        self.assertEqual(sum(k=='ref' for k,_ in self.http.server.mutations), 1)
        self.assertEqual(sum(method=='POST' and path.endswith('/pulls') for method,path,_ in self.http.effects), 1)
        clock = c.memory.observation()['tasks'][key(c.task_id)]['execution_clock']
        self.assertEqual(clock['allowance_ms'], 1800000)
        return c

    def test_ordinary_cli_run_and_advance_to_one_first_pr(self):
        c, rows, revision, tree = self.reviewed()
        self.first_pr()
        self.assert_first_pr(rows, revision, tree)


if __name__ == '__main__':unittest.main()
