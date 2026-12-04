"""Native Git objects/worktrees and a complete controlled personal lifecycle."""
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend((str(ROOT/'tests'), str(ROOT/'tests_m7')))
from test_config import GitFixture, snapshot
from test_personal_advance import AdvanceFixture
import test_personal_advance_next as next_controls
from adp.git import git, optional_config, value
from adp.personal_git import administration
from adp.personal_storage import PersonalBlocked, load_state


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


class GitCreationTests(GitFixture):
    def worktree(self, label):
        branch = 'work/' + label
        git(self.a, 'update-ref', 'refs/heads/'+branch, value(self.a, 'rev-parse', 'HEAD'), '0'*40)
        path = self.base / label
        git(self.a, 'worktree', 'add', '--', str(path), branch)
        return path

    def test_native_creation_matrix_keeps_parent_umask_config_and_native_sgid(self):
        for shared in (False, True):
            git(self.a, 'init', '--shared=0600' if shared else '--shared=false', '--template=')
            parent_mode = mode(self.a/'.git')
            shared_setting = optional_config(self.a, 'core.sharedRepository')
            if shared: self.assertEqual(parent_mode, 0o2700)
            for mask in (0o022, 0o002):
                with self.subTest(shared=shared, umask=oct(mask)):
                    old = os.umask(mask)
                    try:
                        root = self.worktree(('shared-' if shared else 'plain-')+oct(mask)[2:])
                        bound = administration(root)  # Actual production permission predicate.
                        self.assertEqual(mode(root/'.git'), 0o600)
                        self.assertFalse(mode(Path(bound['directory']['path'])) & 0o022)
                        (root/'product').write_text('native staged fixture\n')
                        git(root, 'add', '--', 'product')
                        tree = value(root, 'write-tree')
                        head = value(root, 'rev-parse', 'HEAD')
                        commit = git(root, 'commit-tree', tree, '-p', head, '-m', 'Fixture native CAS').decode().strip()
                        git(root, 'update-ref', value(root, 'symbolic-ref', 'HEAD'), commit, head)
                        self.assertEqual(value(root, 'rev-parse', 'HEAD'), commit)
                        self.assertFalse(mode(Path(bound['directory']['path'])/'index') & 0o022)
                        administration(root)
                    finally:
                        self.assertEqual(os.umask(old), mask)
                    self.assertEqual(mode(self.a/'.git'), parent_mode)
            self.assertEqual(optional_config(self.a, 'core.sharedRepository'), shared_setting)

    def test_existing_unsafe_worktree_indirection_and_admin_remain_refused(self):
        git(self.a, 'init', '--shared=0600', '--template=')
        root = self.worktree('unsafe-existing')
        admin = Path(value(root, 'rev-parse', '--absolute-git-dir'))
        for path, unsafe in ((root/'.git', 0o664), (admin, 0o2775)):
            saved = mode(path); path.chmod(unsafe)  # Disposable pre-existing contamination only.
            before = snapshot(self.base)
            with self.assertRaises(PersonalBlocked) as error: administration(root)
            self.assertEqual(error.exception.subreason, 'UNSAFE_PERMISSIONS')
            self.assertEqual(value(root, 'rev-parse', 'HEAD'), value(self.a, 'rev-parse', 'HEAD'))
            self.assertEqual(snapshot(self.base), before)
            self.assertEqual(mode(path), unsafe)
            path.chmod(saved)

    def test_explicit_group_writable_sharing_is_not_overridden_or_adopted(self):
        git(self.a, 'init', '--shared=group', '--template=')
        self.assertTrue(mode(self.a/'.git') & 0o020)
        before = snapshot(self.base)
        with self.assertRaises(PersonalBlocked): administration(self.a)
        self.assertEqual(value(self.a, 'config', '--get', 'core.sharedRepository'), '1')
        self.assertEqual(snapshot(self.base), before)


class GitPermissionLifecycleTests(AdvanceFixture):
    def setUp(self):
        super().setUp()
        # Native Git creates the actual SGID parent before real enrollment.
        subprocess.run(['git', '-C', str(self.a), 'init', '--shared=0600', '--template='],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(mode(self.a/'.git'), 0o2700)
        self.choices = replace(self.choices, workspace=self.base/'workspaces'/'issue-1')
        self.developer_boundaries = []

    def dispatch(self, request):
        purpose = json.loads(request.prompt.split('\n', 1)[1])['purpose']
        if purpose == 'develop':
            row = self.c.record()
            self.assertEqual(row['phase'], 'DEVELOP')
            self.assertEqual(row['actions']['feature']['worktree']['status'], 'OBSERVED')
            self.assertEqual(self.c.worker(row['original_review'])['phase'], 'ACCOUNTED')
            bound = administration(self.personal.feature)
            self.assertEqual(mode(self.personal.feature/'.git'), 0o600)
            self.assertFalse(mode(Path(bound['directory']['path'])) & 0o022)
            self.developer_boundaries.append({'request':request.id, 'phase':row['phase'],
                'pointer_mode':oct(mode(self.personal.feature/'.git')),
                'admin_mode':oct(mode(Path(bound['directory']['path'])))})
        return super().dispatch(request)  # Existing deterministic external Worker executor.

    def next_choices(self, number):
        return replace(super().next_choices(number), seconds=3600)

    def test_actual_host_conditions_through_feature_publish_merge_report_and_next(self):
        old_mask = os.umask(0o002)
        try:
            receipt, selected = next_controls.NextTests.predecessor(self, interrupt_report=False)
            self.assertTrue(self.personal.plan['feature']['prepare'])
            self.assertEqual(len(self.developer_boundaries), 1)
            self.assertEqual(len(self.requests), 5)
            self.assertEqual(len({request.id for request in self.requests}), 5)
            self.assertTrue(all(w['phase']=='ACCOUNTED' for w in self.c.workers.records()))
            self.assertEqual(len(self.all_pulls), 1)
            self.assertEqual(len(self.all_comments), 1)
            memory = self.c.memory; before = memory.inspect()
            effects = deepcopy(self.http.effects); workers = len(self.requests)
            original_window = deepcopy(self.personal.plan['window'])
            # Existing explicit separate project-owner sync, not ADP fetch/reset.
            self.synchronize(receipt['merge'])
            outer = self.c.advance_preview(selected, transport=self.http)
            proposal = self.c.advance(selected, reviewed=outer['approval'], authorized=True, transport=self.http)
            self.assertEqual(proposal['status'], 'NEXT_PROPOSED', proposal)
            approved = replace(selected, next_reviewed=proposal['result']['approval'],
                               setup_approved=proposal['result']['setup_approval'])
            outer = self.c.advance_preview(approved, transport=self.http)
            result = self.c.advance(approved, reviewed=outer['approval'], authorized=True, transport=self.http)
            self.assertEqual(result['status'], 'NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED', result)
            child = load_state(Path(result['directory']))
            self.assertEqual(child.plan['issue'], 2)
            self.assertEqual(child.plan['checkout']['head'], receipt['merge'])
            self.assertEqual(child.plan['window']['expires_at']-child.plan['window']['issued_at'], 3600)
            self.assertTrue(child.memory().inspect()['local_owner'])
            self.assertIsNone(memory.inspect()['state']['owner'])
            self.assertFalse((child.state/'run.json').exists())
            self.assertEqual(len(self.requests), workers)
            self.assertEqual(self.http.effects, effects)
            self.assertEqual(self.personal.plan['window'], original_window)
            self.assertEqual(mode(self.a/'.git'), 0o2700)
            self.assertEqual(value(self.a, 'config', '--get', 'core.sharedRepository'), '0600')
            print('ACTUAL_GIT_PERMISSION_LIFECYCLE',json.dumps({'status':result['status'],
                'developer_boundary':self.developer_boundaries, 'workers':workers,
                'merge':receipt['merge'], 'report_comments':len(self.all_comments),
                'old_checkpoint':before['checkpoint'], 'new_owner_generation':child.memory().inspect()['state']['generation'],
                'source':child.plan['checkout']['head'], 'new_workers':len(self.requests)-workers,
                'mutation_methods':[method for method,_,_ in effects]},sort_keys=True),flush=True)
        finally:
            self.assertEqual(os.umask(old_mask), 0o002)
