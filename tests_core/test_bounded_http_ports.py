"""Whole-response boundaries for every formerly synchronous supported port."""
import base64
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from adp import network_http
from adp.errors import ADPError
from adp.discovery_github import GitHubHTTPTransport,GitHubDiscoveryAdapter
from adp.execution_github import GitHubMutationTransport
from adp.execution_ports import UnconfirmedValidation,validation_stopped
from adp.personal_github import PersonalGitHubRead
from adp.project_validation_github import GitHubValidationHTTP
from adp.runtime_limits import BudgetRefusal,RuntimeLimits,RuntimeSettings


class BoundedHTTPPortTests(unittest.TestCase):
    def test_slow_progress_body_is_stopped_at_original_deadline_on_all_four_ports(self):
        settings=RuntimeSettings(RuntimeLimits(3,40,128))
        for cls,path in ((GitHubHTTPTransport,'/repos/owned/selected'),(PersonalGitHubRead,'/user'),
                (GitHubValidationHTTP,'/repos/owned/selected'),(GitHubMutationTransport,'/repos/owned/selected/pulls')):
            with self.subTest(port=cls.__name__),tempfile.TemporaryDirectory() as root:
                progress=Path(root)/'progress'
                code=("import sys,time;from pathlib import Path;sys.path.insert(0,"+repr(str(Path(__file__).resolve().parents[1]))+")\n"
                    "from adp import bounded_http_child as child\nfrom adp import personal_network_child as native\n"
                    "class Reply:\n status=200\n def getheaders(self):return [('X-RateLimit-Remaining','100')]\n"
                    " def read(self,maximum):\n  for i in range(100):\n   with open("+repr(str(progress))+",'a') as f:f.write('progress\\n')\n   time.sleep(.04)\n  return b'{}'\n"
                    "class Connection:\n def request(self,*a,**k):pass\n def getresponse(self):return Reply()\n def close(self):pass\n"
                    "native.http.client.HTTPSConnection=lambda *a,**k:Connection()\nraise SystemExit(child.main())\n")
                argv=(sys.executable,'-I','-B','-c',code);stops=[]
                def stopped(*a):
                    value=validation_stopped(*a);stops.append(value);return value
                client=cls('controlled-private-token',runtime_settings=settings)
                at=time.monotonic()
                with patch('adp.network_http._child_argv',return_value=argv),patch('adp.network_http.validation_stopped',side_effect=stopped):
                    with self.assertRaises(BudgetRefusal):
                        if cls is GitHubMutationTransport:client.request('POST',path,{'title':'Controlled draft'})
                        elif cls is GitHubValidationHTTP:client.get(path,seconds=1)
                        else:client.get(path)
                self.assertLess(time.monotonic()-at,5)
                self.assertGreater(len(progress.read_text().splitlines()),2)
                self.assertLess(len(progress.read_text().splitlines()),100)
                self.assertTrue(stops);self.assertTrue(all(s['stopped'] for s in stops))

    def test_native_milestones_distinguish_client_entry_and_response_from_child_launch(self):
        from adp.runtime_limits import capture_measurements

        for interrupted, bound in (('before_client', True), ('in_client', True), (None, True), (None, False), ('client_error', False)):
            with self.subTest(interrupted=interrupted, bound=bound), tempfile.TemporaryDirectory() as root:
                marker = Path(root) / 'actual-client-entry'
                child_source = Path(__file__).resolve().parents[1]
                code = (
                    "import sys, time\nfrom pathlib import Path\n"
                    f"sys.path.insert(0, {str(child_source)!r})\n"
                    "from adp import bounded_http_child as child, personal_network_child as native\n"
                    "class Reply:\n status = 200\n def getheaders(self): return []\n"
                    " def read(self, maximum):\n"
                    f"  if {interrupted == 'client_error'}: raise OSError('synthetic body failure')\n"
                    "  return b'{}'\n"
                    "class Connection:\n def request(self, *a, **k):\n"
                    f"  Path({str(marker)!r}).touch()\n"
                    f"  if {interrupted == 'in_client'}: time.sleep(20)\n"
                    " def getresponse(self): return Reply()\n def close(self): pass\n"
                    "def connect(*a, **k):\n"
                    f" if {interrupted == 'before_client'}: time.sleep(20)\n"
                    " return Connection()\nnative.http.client.HTTPSConnection = connect\n"
                    "raise SystemExit(child.main())\n"
                )
                client = GitHubHTTPTransport('synthetic-private-token', runtime_settings=RuntimeSettings())
                if bound:
                    client.bind_control(Path(root))
                argv = (sys.executable, '-I', '-B', '-c', code)
                with patch('adp.network_http._child_argv', return_value=argv), capture_measurements() as capture:
                    if interrupted is None:
                        self.assertEqual(client.get('/repos/owned/selected', seconds=10).body, {})
                    elif interrupted == 'client_error':
                        self.assertEqual(client.get('/repos/owned/selected', seconds=10).status, 0)
                    else:
                        with self.assertRaises(BudgetRefusal):
                            client.get('/repos/owned/selected', seconds=3)
                row, = capture['rows'][-1]['requests']
                stages = row['stages']
                self.assertEqual('http.child_started' in stages, bound)
                self.assertIn('http.stop_confirmed', stages)
                self.assertEqual(marker.exists(), interrupted != 'before_client')
                self.assertEqual('http.client_entered' in stages, marker.exists())
                self.assertEqual(row.get('http_client'), 'STARTED' if marker.exists() else None)
                self.assertEqual('http.response_received' in stages, interrupted in (None, 'client_error'))
                if bound:
                    _, stop = network_http.native_request_facts(client.control)
                    self.assertIsNotNone(stop)
                    if interrupted is None:
                        self.assertEqual(json.loads(network_http.native_response(client.control))['status'], 200)

    def test_typed_unknown_stop_propagates_and_prevents_next_discovery_request(self):
        calls=[]
        class Unknown:
            def get(self,path):
                calls.append(path);raise UnconfirmedValidation('validation:original','/private/original')
        adapter=GitHubDiscoveryAdapter('owned/selected',Unknown())
        with self.assertRaises(UnconfirmedValidation):adapter.discover()
        self.assertEqual(len(calls),1)

    def test_native_headers_survive_and_forge_original_input_bound_is_preserved(self):
        headers=[['Link','<https://api.github.com/repos/owned/selected/issues?page=2>; rel="next"'],['X-RateLimit-Remaining','9']]
        raw=json.dumps(dict(status=200,headers=headers,body_base64=base64.b64encode(b'{}').decode())).encode()
        for cls in (GitHubHTTPTransport,PersonalGitHubRead,GitHubValidationHTTP,GitHubMutationTransport):
            client=cls('controlled-private-token')
            with self.subTest(port=cls.__name__),patch('adp.network_http.supervised_output',return_value=raw):
                if cls is GitHubMutationTransport:response=client.request('GET','/repos/owned/selected')
                elif cls is GitHubValidationHTTP:response=client.get('/repos/owned/selected',seconds=1)
                elif cls is PersonalGitHubRead:response=client.get('/user')
                else:response=client.get('/repos/owned/selected')
                self.assertEqual(response.headers,tuple((k.lower(),v) for k,v in headers))
        client=GitHubMutationTransport('controlled-private-token')
        with patch('adp.network_http.supervised_output',side_effect=AssertionError('No launch')):
            for body in ({'body':'x'*1048576},{'number':float('nan')}):
                with self.subTest(body_kind=type(next(iter(body.values()))).__name__),self.assertRaises((ValueError,ADPError)):
                    client.request('POST','/repos/owned/selected/pulls',body)

    def test_unknown_stop_in_late_discovery_hydration_aborts_remaining_requests(self):
        from discovery_fixtures import responses,pull
        from adp.discovery_github import FixtureTransport
        for failed in ('/issues/1/comments?', '/pulls/10'):
            server=FixtureTransport(responses(prs=[pull()]))
            get=server.get
            def request(path):
                if failed in path:
                    server.calls.append(path)
                    raise UnconfirmedValidation('validation:original','/private/original')
                return get(path)
            with self.subTest(route=failed),patch.object(server,'get',side_effect=request):
                with self.assertRaises(UnconfirmedValidation):GitHubDiscoveryAdapter('alpha/product',server).discover()
                self.assertIn(failed,server.calls[-1])

    def test_bound_ports_reconcile_original_native_stop_and_block_cold_unknown_before_launch(self):
        from adp.storage import atomic
        from adp.config import load_json
        raw=json.dumps(dict(status=200,headers=[],body_base64=base64.b64encode(b'{}').decode())).encode()
        argv=(sys.executable,'-I','-B','-c','import sys;sys.stdin.buffer.read();sys.stdout.buffer.write('+repr(raw)+')')
        for cls in (GitHubHTTPTransport,PersonalGitHubRead,GitHubValidationHTTP,GitHubMutationTransport):
            with self.subTest(port=cls.__name__),tempfile.TemporaryDirectory() as root:
                def request(client):
                    if cls is GitHubMutationTransport:return client.request('GET','/repos/owned/selected')
                    if cls is GitHubValidationHTTP:return client.get('/repos/owned/selected',seconds=10)
                    return client.get('/repos/owned/selected')
                client=cls('controlled-private-token');client.bind_control(Path(root))
                with patch('adp.network_http._child_argv',return_value=argv):request(client)
                original=load_json(client.control/'http.json',8192,protected=True)
                stop=client.control/'http-stop.json';authentic=stop.read_bytes();stop.unlink()
                cold=cls('controlled-private-token');cold.bind_control(Path(root))
                with patch('adp.network_http.subprocess.Popen',side_effect=AssertionError('Unknown original child cannot overlap')):
                    with self.assertRaises(UnconfirmedValidation):request(cold)
                self.assertEqual(load_json(cold.control/'http.json',8192,protected=True),original)
                atomic(stop,authentic,replace=False)
                with patch('adp.network_http._child_argv',return_value=argv):request(cold)
                self.assertNotEqual(load_json(cold.control/'http.json',8192,protected=True)['nonce'],original['nonce'])
                self.assertEqual(len(list(cold.control.iterdir())),3)
