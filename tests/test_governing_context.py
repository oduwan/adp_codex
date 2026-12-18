"""Explicit project source semantics, bounded existing native reads only."""
from dataclasses import replace
import unittest

from adp.discovery import complete_snapshot
from adp.discovery_github import Response
from adp.discovery_schema import contract_changes, contract_digest, governing_references, work_contract
from adp.discovery_types import Selection
from adp.errors import ADPError
from discovery_fixtures import discover, issue


class GoverningContextTests(unittest.TestCase):
    def test_scoped_indirect_document_loads_own_governing_comment_once(self):
        reference = 'https://github.com/alpha/product/issues/9'
        comment = 'https://github.com/alpha/product/issues/1#issuecomment-99'
        comments = '/repos/alpha/product/issues/1/comments?per_page=100&page=1'
        rows = [issue(1,body='Architecture: '+reference)]
        snapshot,transport = discover(rows,task=1,changed={
            '/repos/alpha/product/issues/9':Response(200,issue(9,body='Decision: '+comment)),
            comments:Response(200,[{'id':99,'body':'Required decision','user':{'id':8},'updated_at':'then','html_url':comment}])})
        self.assertTrue(complete_snapshot(snapshot,(snapshot.issues[0].identity,)))
        self.assertEqual(transport.calls.count(comments),1)
        self.assertEqual(len([c for c in snapshot.coverage if c.name.endswith(':comments')]),1)
        self.assertEqual(len(work_contract(snapshot.issues[0])['decisions']),2)

    def test_actual_operation_reader_skips_only_unneeded_discussion(self):
        from adp.discovery_github import FixtureTransport
        from adp.personal_publication import read_originals
        from discovery_fixtures import responses
        path='/repos/alpha/product/issues/1/comments?per_page=100&page=1'
        entries=responses([issue(1)]);entries[path]=Response(403,{})
        read=FixtureTransport(entries)
        self.assertTrue(read_originals(read,'repo-opaque-A','alpha/product',('/repos/alpha/product/issues/1',),clock=lambda:100,request_limit=128))
        self.assertNotIn(path,read.calls)
        row=issue(1,body='Decision: https://github.com/alpha/product/issues/1#issuecomment-99')
        entries=responses([row]);entries[path]=Response(403,{})
        read=FixtureTransport(entries)
        with self.assertRaises(ADPError):
            read_originals(read,'repo-opaque-A','alpha/product',('/repos/alpha/product/issues/1',),clock=lambda:100,request_limit=128)
        self.assertIn(path,read.calls)

    def test_declared_architecture_native_issue_and_transitive_decision_are_bound(self):
        reference = 'https://github.com/alpha/product/issues/9'
        comment = reference + '#issuecomment-99'
        rows = [issue(1, body='Architecture: ' + reference), issue(2)]
        doc = issue(9, body='Decision: ' + comment)
        changed = {'/repos/alpha/product/issues/9': Response(200, doc),
            '/repos/alpha/product/issues/9/comments?per_page=100&page=1': Response(200, [
                {'id':99, 'node_id':'IC-99', 'body':'Mandatory focused check; excludes deployments.',
                 'user':{'node_id':'U-decision'}, 'updated_at':'then', 'html_url':comment}])}
        snapshot, _ = discover(rows, changed=changed)
        first = snapshot.issues[0]
        decisions = work_contract(first)['decisions']
        self.assertEqual([d[0] for d in decisions], [reference, comment])
        self.assertFalse(any(r.kind == 'BLOCKED_BY' for r in first.relations))
        self.assertEqual(contract_digest(first), contract_digest(replace(first,
            comments=tuple(replace(c, updated_at='later') for c in first.comments))))
        for field in ('body', 'author'):
            changed_comment = replace(first.comments[-1], **{field:'different'})
            after = replace(first, comments=(*first.comments[:-1], changed_comment))
            self.assertEqual(contract_changes(first, after), ('decisions',))
        self.assertEqual(contract_digest(snapshot.issues[1]), contract_digest(discover(rows[1:])[0].issues[0]))
        with self.assertRaisesRegex(ADPError, 'unavailable'):
            contract_digest(replace(first, comments=()))

    def test_declaration_is_explicit_cycle_is_bounded_and_unrelated_inventory_is_retained(self):
        reference = 'https://github.com/alpha/product/issues/9'
        self.assertEqual(governing_references('Context: ' + reference), ())
        self.assertEqual(governing_references('## Authoritative references\n- '+reference+'\n## Notes\nhttps://github.com/alpha/product/issues/10'), (reference,))
        rows = [issue(1), issue(2, body='Architecture: '+reference)]
        rows[0]['milestone'] = {'number':1}
        snapshot, _ = discover(rows, selection=Selection('repo-opaque-A', milestone=1))
        self.assertEqual([i.number for i in snapshot.issues], [1,2])
        self.assertTrue(complete_snapshot(snapshot, (snapshot.issues[0].identity,)))
        self.assertFalse(complete_snapshot(snapshot, (snapshot.issues[1].identity,)))
        rows[0]['body'] = 'Architecture: '+reference
        doc = issue(9, body='Architecture: '+reference)
        snapshot, _ = discover(rows[:1], changed={'/repos/alpha/product/issues/9':Response(200, doc)})
        self.assertEqual(len(work_contract(snapshot.issues[0])['decisions']),1)
        with self.assertRaisesRegex(ADPError, 'bounds'):
            governing_references('\n'.join('Architecture: https://github.com/alpha/product/issues/'+str(i) for i in range(1,18)))
