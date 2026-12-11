"""F1/F3 actual signed selection/credential scope, controlled native HTTP only."""
import base64,json
from dataclasses import replace
from unittest.mock import patch
from types import SimpleNamespace
from adp import backup
from adp.operator_setup import setup
from adp.network_git import GitHubCAS,UPDATE_REFS_MUTATION
from adp.schema import encode
from current_signed_fixture import CurrentOperatorFixture
from test_backup import ExportTransport
from test_config import run,snapshot


class BackupSignedTests(CurrentOperatorFixture):
    def controller(self,destination=None):
        self.body['memory']['backup_repository']=destination or self.name;self.refresh_profile()
        setup(self.profile,authorized=True)
        installed=self.installed(mutating=True);controller=installed.build()
        original=installed.services[self.profile.tasks[0].task_id]
        return controller.conductor,original

    def invoke(self,c,original,server):
        server.authorize_write=lambda:True # Actual transport invokes export's real fence first.
        def output(raw,seconds,**kwargs):
            packet=json.loads(raw)
            reply=server.request(packet['method'],packet['path'],packet['body'],seconds=packet['seconds'])
            return encode({'status':reply.status,'body_base64':base64.b64encode(reply.body).decode()})
        with patch('adp.network_http._supported',return_value=True),patch('adp.network_http.supervised_output',side_effect=output):
            return backup.signed(c,self.profile,original,{'repository_id':self.rid,'issue_id':self.profile.tasks[0].issue_id,'forge':'github'},'PR_OPEN')

    def test_same_recipient_uses_original_signed_scope_and_actual_success_does_not_change_m1(self):
        c,original=self.controller();server=ExportTransport(target=replace(original.target,branch=backup.BRANCH))
        before=snapshot(self.base);result=self.invoke(c,original,server)
        self.assertEqual(result['status'],'BACKUP_EXPORTED');self.assertEqual(len(server.calls),6)
        self.assertEqual(snapshot(self.base),before)
        self.assertEqual(c._quiesce([]),[])

    def test_alternate_signed_recipient_cannot_widen_existing_immutable_credential(self):
        c,original=self.controller('other/archive');before=snapshot(self.base)
        with patch('adp.network_http.supervised_output') as transport:
            result=backup.signed(c,self.profile,original,{'repository_id':self.rid,'issue_id':self.profile.tasks[0].issue_id,'forge':'github'},'PR_OPEN')
        self.assertEqual(result['status'],'UNAVAILABLE');transport.assert_not_called()
        self.assertEqual(snapshot(self.base),before)

    def test_actual_signed_workspace_branch_collision_refuses_even_when_profile_declares_another_branch(self):
        c,original=self.controller()
        run(self.product,'checkout','-b',backup.BRANCH)
        server=ExportTransport(target=replace(original.target,branch=backup.BRANCH));before=snapshot(self.base)
        result=self.invoke(c,original,server)
        self.assertEqual(result['status'],'BACKUP_FAILED');self.assertFalse(server.calls)
        self.assertEqual(snapshot(self.base),before)

    def test_uncertain_optional_signed_request_does_not_change_actual_conductor_quiescence(self):
        from adp.execution_ports import UnconfirmedValidation
        c,original=self.controller();server=ExportTransport(target=replace(original.target,branch=backup.BRANCH),
            failure=UnconfirmedValidation('fixture:synthetic-unconfirmed-backup','/disposable/supervisor-evidence'))
        before=snapshot(self.base);result=self.invoke(c,original,server)
        self.assertEqual(result['status'],'BACKUP_FAILED');self.assertTrue(result['unconfirmed_transport'])
        self.assertEqual(snapshot(self.base),before)
        self.assertEqual(c._quiesce([]),[])
        self.assertFalse(list(c.memory.control.glob('network-stop-*.json')))
