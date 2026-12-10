"""Original current HTTP ownership on the actual native supervisor, offline."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from adp.config import load_json
from adp.errors import ADPError
from adp.network_git import GitHubCAS,GitHubTarget,NetworkUncertain
from adp.network_http import native_response,native_request_facts
from adp.runtime_limits import clock_domain
from adp.schema import encode
from adp.storage import atomic
import test_network_http as native


class NativeRequestRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.control=Path(temporary.name)
        self.target=GitHubTarget('opaque-id','opaque-id',123,'fixture','repo','work/result')
        self.service=GitHubCAS(self.target,native.make_transport());self.service.bind_control(self.control)
        self.identifier='a'*64;self.claim={'intent':self.identifier,'original':'unchanged'}
        atomic(self.control/('network-cas-'+self.identifier+'.json'),encode(self.claim),replace=False)
        self.bound=dict(kind='REQUEST',domain=clock_domain(),started_ms=int(time.monotonic()*1000),limit_ms=5000,limit_source='ATTEMPT')
        self.service.declare_effect(self.identifier,self.claim,bound=self.bound)

    def request(self,service=None):
        service=service or self.service
        with service.effect(self.identifier,self.claim,bound=self.bound),service.bounded():
            return service.request('POST','/graphql',native.QUERY,receipt=lambda *a:None)

    def test_lost_parent_stop_clearing_reopens_exact_native_receipt_without_launch(self):
        with patch('adp.network_http._supported',return_value=True),patch('adp.network_http._child_argv',return_value=native.response_child()), \
                patch.object(self.service,'_confirmed_stop',side_effect=OSError('Controlled lost projection')):
            with self.assertRaises(OSError):self.request()
        original=self.service._effect_record(self.identifier)
        self.assertEqual(original['request']['status'],'STARTING')
        directory=self.service.effect_path(self.identifier)/original['request']['nonce']
        intent,stop=native_request_facts(directory)
        self.assertTrue(stop['stopped']);self.assertEqual(intent['role'],'http')
        restarted=GitHubCAS(self.target,native.make_transport());restarted.bind_control(self.control)
        with patch('adp.network_http.subprocess.Popen',side_effect=AssertionError('Reconciliation is not dispatch')):
            confirmed,recovered=restarted.recover_request(self.identifier)
        self.assertTrue(confirmed);self.assertEqual(recovered['final_request']['status'],'STOPPED')
        self.assertFalse(restarted.unconfirmed_contexts())
        self.assertEqual(json.loads(native_response(directory))['status'],200)
        with patch('adp.network_http.subprocess.Popen',side_effect=AssertionError('No new request')):
            self.assertTrue(restarted.recover_request(self.identifier)[0])

    def test_cold_capture_rejects_fifo_and_original_owner_substitution(self):
        with patch('adp.network_http._supported',return_value=True),patch('adp.network_http._child_argv',return_value=native.response_child()):self.request()
        row=self.service._effect_record(self.identifier);directory=self.service.effect_path(self.identifier)/row['final_request']['nonce']
        output=directory/'http-output.bin';original=output.read_bytes();output.unlink()
        import os
        os.mkfifo(output,0o600);at=time.monotonic()
        with self.assertRaises(ADPError):native_response(directory)
        self.assertLess(time.monotonic()-at,.2);output.unlink();atomic(output,original,replace=False)
        owner=self.service.effect_path(self.identifier)/'owner.json'
        changed=deepcopy(row);changed['binding']['effect']='b'*64;atomic(owner,encode(changed))
        with self.assertRaises(ADPError):self.service.recover_request(self.identifier)

    def test_ordinary_get_current_native_stop_is_recoverable_without_canonical_transaction(self):
        with patch('adp.network_http._supported',return_value=True),patch('adp.network_http._child_argv',return_value=native.response_child()), \
                patch.object(self.service,'_confirmed_stop',side_effect=OSError('Controlled lost GET clearing')):
            with self.assertRaises(OSError):self.service.request('POST','/graphql',native.QUERY)
        marker=load_json(self.service._hazard_path(),8192,protected=True)
        self.assertNotIn('effect',marker);self.assertIn('request',marker)
        restarted=GitHubCAS(self.target,native.make_transport());restarted.bind_control(self.control)
        with patch('adp.network_http.subprocess.Popen',side_effect=AssertionError('Stop readback only')):
            self.assertTrue(restarted.recover_stop())
        self.assertFalse(restarted.unconfirmed_contexts())
        self.assertFalse(any((self.control/'network-requests'/self.target.fingerprint).iterdir()))

    def test_completed_native_preflight_refusal_is_nonlaunch_but_arbitrary_verifier_failure_is_unknown(self):
        with patch('adp.network_http._supported',return_value=False),patch('adp.network_http.subprocess.Popen',side_effect=AssertionError('No native launch')):
            with self.assertRaises(NetworkUncertain):self.request()
        confirmed,row=self.service.recover_request(self.identifier)
        self.assertTrue(confirmed);self.assertEqual(row['final_request']['status'],'NOT_LAUNCHED')
        self.assertFalse(self.service.unconfirmed_contexts())
        # A verifier throwing before it returns supplies no completed predicate.
        verifier=self.service.transport._authority
        with patch('adp.network_http._supported',return_value=True),patch.object(verifier,'verify',side_effect=OSError('private verifier failure')):
            with self.assertRaises(NetworkUncertain):self.request()
        confirmed,row=self.service.recover_request(self.identifier)
        self.assertFalse(confirmed);self.assertEqual(row['final_request']['status'],'STARTING')
        self.assertTrue(self.service.unconfirmed_contexts())

    def test_original_native_rejection_is_distinct_from_generic_unknown_response(self):
        import base64
        route='/repos/fixture/repo/pulls'
        # Use the existing PR validator; the original native response is the proof.
        from adp.personal_product_child import validate_product as validate_request
        self.service.transport.validator=validate_request
        body={'title':'Controlled draft','body':'Controlled scope','head':'work/result','base':'main','draft':True}
        for status,expected in ((422,True),(500,False)):
            with self.subTest(status=status):
                output=json.dumps({'status':status,'body_base64':base64.b64encode(b'{}').decode()}).encode()
                argv=(sys.executable,'-I','-B','-c','import sys;sys.stdin.buffer.read();sys.stdout.buffer.write('+repr(output)+')')
                with patch('adp.network_http._supported',return_value=True),patch('adp.network_http._child_argv',return_value=argv):
                    with self.service.effect(self.identifier,self.claim,bound=self.bound),self.service.bounded():
                        with self.assertRaises(NetworkUncertain):self.service.request('POST',route,body,receipt=lambda *a:None)
                self.assertEqual(self.service.rejected(self.identifier),expected)

    def test_cold_app_author_uses_successful_original_native_creation_response_only(self):
        import base64
        from adp.github_product import GitHubProductForge
        from adp.personal_product_child import validate_product
        self.service.transport.validator=validate_product
        body={'title':'Controlled draft','body':'Controlled scope','head':'work/result','base':'main','draft':True}
        item={'id':41,'user':{'id':91},'html_url':'https://github.com/fixture/repo/pull/1','body':'Controlled scope'}
        for status in (200,422):
            with self.subTest(status=status):
                raw=json.dumps(dict(status=status,body_base64=base64.b64encode(json.dumps(item).encode()).decode())).encode()
                argv=(sys.executable,'-I','-B','-c','import sys;sys.stdin.buffer.read();sys.stdout.buffer.write('+repr(raw)+')')
                with patch('adp.network_http._supported',return_value=True),patch('adp.network_http._child_argv',return_value=argv):
                    with self.service.effect(self.identifier,self.claim,bound=self.bound),self.service.bounded():
                        try:self.service.request('POST','/repos/fixture/repo/pulls',body,final=True)
                        except NetworkUncertain:
                            self.assertEqual(status,422)
                forge=GitHubProductForge.__new__(GitHubProductForge)
                forge.service=self.service;forge.actor_id=None;forge._native_created={}
                self.assertEqual(forge._actor_matches(self.identifier,item),status==200)
                if status==200:
                    for changed in ({'id':42},{'user':{'id':92}},{'body':'Changed scope'},{'html_url':'https://github.com/fixture/repo/pull/2'}):
                        self.assertFalse(forge._actor_matches(self.identifier,{**item,**changed}))
