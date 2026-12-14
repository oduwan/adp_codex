"""Causal API-version/merge-observer regression; no network, model or pilot."""
from copy import deepcopy
import json
import unittest

from adp.github_product import GitHubProductForge, _Responses
from adp.network_git import GitHubCAS, GitHubTarget
from adp.network_http import Response
from github_api_contract_fixtures import child_response


class GitHubAPIContractTests(unittest.TestCase):
    def observe(self, *, personal, change=None, force_version=None):
        base, source, tree, merge = ('a' * 40, 'b' * 40, 'c' * 40, 'd' * 40)
        target = GitHubTarget('17', 'R-selected', 17, 'owner', 'repo', 'work/result')
        repository = dict(id=17, node_id=target.node_id, full_name='owner/repo')
        identity = dict(id='51', number=5, repository_id='17', url='https://github.com/owner/repo/pull/5')
        pull = dict(id=51, number=5, html_url=identity['url'], draft=False, state='closed', merged=True,
            merge_commit_sha=merge, head=dict(sha=source, ref='work/result', repo=repository),
            base=dict(sha=base, ref='trunk', repo=repository))
        commit = dict(sha=merge, tree=dict(sha=tree), parents=[dict(sha=base), dict(sha=source)])
        if change:change(pull, commit)
        calls = []

        class Transport:
            def bind_repository(self, node_id, database_id):
                assert (node_id, database_id) == (target.node_id, target.database_id)

            def request(self, method, path, body, *, seconds):
                assert method == 'GET' and body is None
                value = pull if path.endswith('/pulls/5') else commit
                response, _, request = child_response(Response(200, json.dumps(value).encode()),
                    method, path, body, seconds, personal=personal, force_version=force_version)
                calls.append(request)
                return response

        service = GitHubCAS(target, Transport())
        forge = GitHubProductForge.__new__(GitHubProductForge)
        forge.repository, forge.repository_id, forge.head_ref = 'owner/repo', '17', target.ref
        forge.service, forge.transport = service, _Responses(service)
        payload = dict(pull=identity, revision=source, head_ref=target.ref, base_ref='refs/heads/trunk',
            expected_base=base, source_tree=tree, method='merge')
        return forge.observe('e' * 64, 'MERGE', payload, attempted=True), calls

    def test_both_actual_http_children_supply_the_required_merged_pr_contract(self):
        for personal in (False, True):
            with self.subTest(personal=personal):
                result, calls = self.observe(personal=personal)
                self.assertEqual((result.status, result.revision), ('PRESENT', 'd' * 40))
                self.assertEqual([c[1] for c in calls], ['/repos/owner/repo/pulls/5', '/repos/owner/repo/git/commits/' + 'd' * 40])
                self.assertTrue(all(c[2]['X-GitHub-Api-Version'] == '2022-11-28' for c in calls))

    def test_missing_native_merge_oid_still_refuses_without_inference(self):
        for personal in (False, True):
            with self.subTest(personal=personal):
                result, calls = self.observe(personal=personal, force_version='2026-03-10')
                self.assertEqual(result.status, 'UNKNOWN')
                self.assertEqual(len(calls), 1)

    def test_exact_merge_identity_tree_and_ordered_ancestry_still_refuse_drift(self):
        controls = [lambda p,c:p.update(merge_commit_sha='not-an-oid'),
            lambda p,c:c.update(sha='f' * 40), lambda p,c:c['tree'].update(sha='f' * 40),
            lambda p,c:c['parents'].reverse(), lambda p,c:c['parents'][0].update(sha='f' * 40),
            lambda p,c:c['parents'].append(dict(sha='f' * 40)),
            lambda p,c:p['head'].update(sha='f' * 40), lambda p,c:p['base'].update(ref='other'),
            lambda p,c:p['head'].update(repo=dict(id=18, node_id='R-foreign', full_name='foreign/repo'))]
        for personal in (False, True):
            for index, change in enumerate(controls):
                with self.subTest(personal=personal,control=index):
                    result, _ = self.observe(personal=personal, change=change)
                    self.assertEqual(result.status, 'UNKNOWN')
