"""F1 actual service/owner fences, with controlled HTTP and no real Worker."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
sys.path.extend((str(Path(__file__).resolve().parents[1]/'tests'),str(Path(__file__).resolve().parents[1]/'tests_m7')))
from unittest.mock import patch
from adp import backup
from adp.errors import ADPError
from adp.network_git import GitHubCAS, GitHubTarget
from adp.runtime_limits import current_budget
from adp.schema import key
from test_backup import ExportTransport
from personal_fixtures import PersonalFixture
import test_personal_execution as previous


class BackupIsolationTests(PersonalFixture):
    enroll=previous.PersonalExecutionTests.enroll
    dispatch=previous.PersonalExecutionTests.dispatch
    def services(self):
        self.enroll();self.c.initialize_run()
        p=self.personal.plan
        target=GitHubTarget(self.c.memory.repository_id,p['repository']['node_id'],p['repository']['database_id'],
                            *p['repository']['name'].split('/'),backup.BRANCH)
        http=ExportTransport(target=target)
        optional=GitHubCAS(target,http)
        product=GitHubCAS(replace(target,branch=p['feature']['branch']),ExportTransport(target=target))
        product.bind_control(self.c.memory.control)
        return optional,product,http
    def test_uncertain_backup_does_not_poison_actual_product_service_or_handoff(self):
        optional,product,http=self.services()
        before=self.c.memory.inspect()
        http.failure=OSError('Synthetic unconfirmed backup stop')
        result=backup.export(self.c.memory,self.personal.plan['repository']['name'],{},'PR_OPEN',optional,lambda:True)
        self.assertEqual(result['status'],'BACKUP_FAILED')
        self.assertTrue(optional.unconfirmed_contexts())
        self.assertGreater(self.personal.plan['window']['expires_at'],self.now)
        # This actual product-service read must remain usable, not just a helper verdict.
        self.assertEqual(product.inspect_ref(),'a'*40)
        self.assertEqual(self.c.memory.inspect(),before)
        self.assertFalse(list(self.c.memory.control.glob('network-stop-*.json')))
        _,token=self.c.invocation('handoff')
        self.assertEqual(self.c.run(reviewed=token,authorized=True,operation='handoff')['status'],'HANDED_OFF')
        self.assertEqual(self.requests,[])
    def test_genuine_uncertain_product_stop_still_blocks_actual_handoff(self):
        optional,product,http=self.services()
        product.transport.failure=OSError('Synthetic genuine product uncertainty')
        with self.assertRaises(OSError):product.inspect_ref()
        path=product._hazard_path();original=path.read_bytes()
        # Even a successful optional export must not clear an existing product stop.
        backup.export(self.c.memory,self.personal.plan['repository']['name'],{},'PR_OPEN',optional,lambda:True)
        self.assertEqual(path.read_bytes(),original)
        _,token=self.c.invocation('handoff')
        with self.assertRaisesRegex(ADPError,'confirmed transport stops'):
            self.c.run(reviewed=token,authorized=True,operation='handoff')
        self.assertTrue(self.c.memory.inspect()['local_owner']);self.assertEqual(self.requests,[])
    def test_optional_export_does_not_consume_mandatory_parent_budget(self):
        optional,product,http=self.services()
        with product.bounded(name='publication.publish') as parent:
            before=(parent.calls,parent.end,parent.settings.limits)
            backup.export(self.c.memory,self.personal.plan['repository']['name'],{},'PR_OPEN',optional,lambda:True)
            self.assertEqual((parent.calls,parent.end,parent.settings.limits),before)
            self.assertEqual(http.calls,[])

    def test_actual_product_review_rejects_obsolete_run_before_any_admission_or_dispatch(self):
        self.services()
        from adp.personal_product_review import ProductCoordinator
        from personal_fixtures import NativePersonalReads
        from adp.schema import encode
        from test_canonical_memory import files
        c=ProductCoordinator(self.personal,self.transport,NativePersonalReads(self),runtime=self.runtime,clock=lambda:self.now)
        row=c.record();row['schema_version']=1;c.path.write_bytes(encode(row))
        before=files(self.personal.directory)
        with self.assertRaisesRegex(ADPError,'Personal execution journal or generation changed'):
            c.resume_product_review({})
        self.assertEqual(files(self.personal.directory),before);self.assertEqual(self.requests,[])

    def personal_export(self, server, destination):
        from adp.personal_network import PersonalGitHubTransport
        from adp.schema import decode,encode
        import base64,json
        actor={'synthetic':'NOT_GENUINE_GH_CONTEXT'}
        # The real PersonalGitHubTransport runs the actual write fence before
        # this synthetic server receives the request.
        server.authorize_write=lambda:True
        self.assertEqual(self.c.personal.plan['backup_repository'],destination)
        def output(raw,seconds,**kwargs):
            packet=json.loads(raw)
            if packet['kind']=='credential':
                return encode({'context':actor,'token':'DISPOSABLE_NOT_A_REAL_GITHUB_TOKEN','version':'2.80.0'})
            reply=server.request(packet['method'],packet['path'],packet['body'],seconds=packet['seconds'])
            return encode({'status':reply.status,'body_base64':base64.b64encode(reply.body).decode(),'headers':[]})
        with patch.object(PersonalGitHubTransport,'_actor',return_value=actor), \
             patch('adp.personal_network._supported',return_value=True),patch('adp.personal_network.supervised_output',side_effect=output):
            return backup.personal(self.c,'PR_OPEN')

    def opted(self,destination,branch='work/issue-1'):
        # Actual admission and persisted consent, including the selected backup.
        self.choices=replace(self.choices,use_redundant_copy=True,backup_repository=destination,branch=branch)
        optional,product,http=self.services()
        self.c.product=SimpleNamespace(service=product)
        return product

    def test_alternate_personal_recipient_is_observed_pinned_and_written_with_existing_transport(self):
        target=GitHubTarget('17','ALTERNATE',23,'other','archive',backup.BRANCH)
        self.opted('other/archive');server=ExportTransport(target=target)
        before=self.c.memory.inspect()
        result=self.personal_export(server,'other/archive')
        self.assertEqual(result['status'],'BACKUP_EXPORTED')
        self.assertEqual(result['destination'],'other/archive')
        self.assertEqual(self.c.memory.inspect(),before)
        self.assertEqual(len(server.calls),7)
        self.assertEqual(server.calls[0][:2],('GET','/repos/other/archive'))
        self.assertEqual(sum(m=='PUT' for m,_,_ in server.calls),1)
        self.assertTrue(all(p=='/graphql' or p.startswith('/repos/other/archive') for _,p,_ in server.calls))
        self.assertFalse(list(self.c.memory.control.glob('network-stop-*.json')))

    def test_denied_alternate_access_and_wrong_identity_warn_without_any_mutation(self):
        self.opted('other/archive');target=GitHubTarget('17','ALTERNATE',23,'other','archive',backup.BRANCH)
        for change in ({'permissions':{'push':False}},{'full_name':'unselected/repository'},{'id':'not-an-actual-id'}):
            server=ExportTransport(target=target);server.metadata.update(change)
            before=self.c.memory.inspect();result=self.personal_export(server,'other/archive')
            self.assertEqual(result['status'],'UNAVAILABLE');self.assertEqual(len(server.calls),1)
            self.assertEqual(self.c.memory.inspect(),before)
            self.assertFalse(any(m=='PUT' for m,_,_ in server.calls))

    def test_metadata_only_transport_cannot_write_or_read_an_unselected_recipient(self):
        from adp.personal_network import PersonalGitHubTransport
        from adp.network_http import NetworkTransportError
        from adp.network_git import UPDATE_REFS_MUTATION
        transport=PersonalGitHubTransport('other/archive',authorize_write=lambda:True)
        mutations=[('PUT','/repos/other/archive/contents/.adp/backup/'+'a'*64+'/'+'b'*64+'/snapshot.json',
                    {'message':'ADP portable snapshot','branch':backup.BRANCH,'content':'e30='}),
                   ('GET','/repos/unselected/project',None),('GET','/user',None)]
        for method,path,body in mutations:
            with self.assertRaises(NetworkTransportError):transport.request(method,path,body,seconds=10)
        with self.assertRaises(ADPError):transport.bind_repository('GUESSED',23)

    def test_actual_personal_product_branch_collision_refuses_before_mutation(self):
        from test_config import run
        product=self.opted(self.name,branch=backup.BRANCH)
        run(self.a,'worktree','add','-b',backup.BRANCH,str(self.personal.feature))
        server=ExportTransport(target=replace(product.target,branch=backup.BRANCH))
        before=self.c.memory.inspect();result=self.personal_export(server,self.name)
        self.assertEqual(result['status'],'BACKUP_FAILED')
        self.assertFalse(any(m=='PUT' or b and 'mutation' in b.get('query','') for m,_,b in server.calls))
        self.assertEqual(self.c.memory.inspect(),before)
        self.assertEqual(run(self.personal.feature,'status','--porcelain'),'')

    def test_actual_original_checkout_branch_collision_refuses_with_a_distinct_feature_branch(self):
        from test_config import run
        product=self.opted(self.name)
        run(self.a,'worktree','add','-b','work/issue-1',str(self.personal.feature))
        run(self.a,'checkout','-b',backup.BRANCH)
        server=ExportTransport(target=replace(product.target,branch=backup.BRANCH))
        before=self.c.memory.inspect();result=self.personal_export(server,self.name)
        self.assertEqual(result['status'],'BACKUP_FAILED')
        self.assertEqual([(m,p) for m,p,_ in server.calls],[('GET','/repos/'+self.name)])
        self.assertEqual(self.c.memory.inspect(),before)
