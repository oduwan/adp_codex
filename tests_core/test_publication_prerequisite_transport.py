"""H10 native route/response predicates over controlled offline TLS replies.

No live credential, target, model or Worker process. Composed receipts are
produced by the real lifecycle using existing in-process stopped captures.
"""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, quote

sys.path.extend((str(Path(__file__).resolve().parents[1] / 'tests'),
                 str(Path(__file__).resolve().parents[1] / 'tests_m7')))
from adp import personal_network_child as native_child
from adp.errors import ADPError
from adp.execution_github import GitHubForgeBackend
from adp.execution_ports import UnconfirmedValidation
from adp.execution_types import Capabilities
from adp.github_product import _Responses
from adp.network_git import GitHubCAS, GitHubTarget
from adp.network_http import NetworkTransportError
from adp.personal_history_track import NativeReadOnly
from adp.personal_network import PersonalGitHubTransport
from adp.personal_publication import PersonalPublication
from adp.personal_track import PersonalTrack
from adp.runtime_limits import BudgetRefusal, RuntimeLimits, current_budget
from network_fixtures import gv

NATIVE_ACCEPTED = PersonalTrack.accepted
from test_development_evidence import prospective_results
import test_lifecycle_consumers as consumers
from test_personal_hotfix_lifecycle import LifecycleCLI
from personal_track_fixtures import TrackTransport


class NativeReplies:
    """Keep parent, child validator/exchange and enclosing budget real."""
    def __init__(self, case, reply):
        self.case, self.reply = case, reply
        self.actor = {'uid': 1001, 'gh': '/synthetic/gh', 'files': {}, 'executable': {'sha256': 'a' * 64}}
        self.calls, self.credentials = [], 0
        case.enterContext(patch.object(PersonalGitHubTransport, '_actor', side_effect=lambda: self.actor))
        case.enterContext(patch('adp.personal_network._supported', return_value=True))
        self.supervisor = case.enterContext(patch('adp.personal_network.supervised_output', side_effect=self.exchange))

    def exchange(self, raw, seconds, *, child: str, **kwargs):
        self.case.assertEqual(child, 'personal_network_child.py')
        value = json.loads(raw)
        if value['kind'] == 'credential':
            self.credentials += 1
            self.case.assertEqual(value['context'], self.actor)
            return json.dumps({'context': self.actor, 'token': 'synthetic-only', 'version': '2.105.0'}).encode()
        self.case.assertEqual(value['token'], 'synthetic-only')
        self.case.assertGreater(value['seconds'], 0)
        self.case.assertLessEqual(value['seconds'], 10)
        connection = Mock()
        def response():
            self.calls.append((value['method'], value['path'], current_budget()))
            status, body, headers = self.reply(value['method'], value['path'], value['body'])
            return SimpleNamespace(status=status, getheaders=lambda: headers,
                read=lambda maximum: json.dumps(body).encode())
        connection.getresponse.side_effect = response
        # exchange_http executes its actual default validator before opening TLS.
        with patch.object(native_child.http.client, 'HTTPSConnection', return_value=connection) as tls:
            result = native_child.exchange_http(value)
        self.case.assertEqual(tls.call_args.args, ('api.github.com', 443))
        return json.dumps(result).encode()


class PublicationHeadTransportTests(unittest.TestCase):
    def setUp(self):
        self.target = GitHubTarget('17', 'R_personal', 17, 'personal', 'project', 'work/issue-1')
        self.path = self.target.api + '/pulls?state=all&head=personal%3Awork%2Fissue-1&per_page=100&page=1'

    def test_exact_encoded_inventory_uses_cold_native_parent_and_child_and_one_budget(self):
        native = NativeReplies(self, lambda m,p,b: (200, {'id':17,'full_name':'personal/project'} if p==self.target.api else [], []))
        http = PersonalGitHubTransport(self.target)
        service = GitHubCAS(self.target, http)
        backend = GitHubForgeBackend('personal/project', '17', _Responses(service), None, head_ref=self.target.ref)
        self.assertIsNone(http._token)
        with service.bounded() as budget:
            self.assertEqual(backend.inventory('PR', {}), ())
            self.assertEqual(budget.calls, 2)
            self.assertEqual([p for _,p,_ in native.calls], [self.target.api,self.path])
            self.assertTrue(all(b is budget for _,_,b in native.calls))
        self.assertEqual(native.credentials, 1)
        self.assertIsNone(http.authorize_write)
        self.assertEqual(native_child.validate_personal('GET', self.path.removesuffix('page=1')+'page=20', None, 5), b'null')

    def test_malformed_heads_pages_and_mutations_never_fall_back_to_discovery(self):
        bad = [self.path.replace('personal%3A','foreign%3A'), self.path.replace('%3A',':'),
            self.path.replace('%2F','%2f'), self.path.replace('%3A','%253A'),
            self.path.replace('work%2Fissue-1','work%2F..%2Fissue'), self.path.replace('work%2Fissue-1','work%2Fx.lock'),
            self.path.replace('page=1','page=0'), self.path.replace('page=1','page=01'),
            self.path.replace('page=1','page=21'), self.path+'&extra=1',
            self.target.api+'/pulls?head=personal&state=all&per_page=100&page=1',
            self.target.api+'/pulls?state=all&head=personal&per_page=100&page=1',
            self.target.api+'/pulls?state=all&head&per_page=100&page=1',
            self.target.api+'/pulls?state=all&HEAD=personal&per_page=100&page=1',
            self.path+'&head=personal']
        for path in bad:
            with self.subTest(path=path), self.assertRaises((ValueError, ADPError)):
                native_child.validate_personal('GET',path,None,5)
        for method,path,body,seconds in [('GET',self.path,{},5),('GET',self.path,None,61),
            ('GET',self.path.replace('issue-1','x'*1100),None,5),
            ('POST',self.target.api+'/pulls',{'head':'work/task','base':'trunk','title':'x','body':'x','draft':True},5),
            ('PUT',self.target.api+'/pulls/5/merge',{'sha':'a'*40,'merge_method':'merge'},5),
            ('POST',self.target.api+'/issues/1/comments',{'body':'x'},5),('PATCH',self.target.api+'/issues/1',{},5)]:
            with self.subTest(method=method,path=path), self.assertRaises((ValueError, ADPError)):
                native_child.validate_personal(method,path,body,seconds)

    def test_recipient_binding_and_changed_credential_refuse_without_http(self):
        native=NativeReplies(self,lambda *a:(200,[],[]));http=PersonalGitHubTransport(self.target)
        with self.assertRaises(NetworkTransportError) as error:http.request('GET',self.path,None,seconds=5)
        self.assertEqual(error.exception.reason,'RECIPIENT_UNVERIFIED');self.assertEqual(native.credentials,0)
        http.bind_repository(self.target.node_id,self.target.database_id)
        foreign=self.path.replace('/personal/project/','/foreign/project/').replace('personal%3A','foreign%3A')
        with self.assertRaises(NetworkTransportError):http.request('GET',foreign,None,seconds=5)
        self.assertEqual(native.credentials,0)
        http.request('GET',self.path,None,seconds=5)
        count=len(native.calls);native.actor={**native.actor,'uid':1002}
        with self.assertRaises(NetworkTransportError):http.request('GET',self.path,None,seconds=5)
        self.assertEqual(len(native.calls),count)

    def test_existing_safe_pagination_predicate_precedes_headerless_forge(self):
        rows=[{'body':str(i)} for i in range(100)];headers=[]
        native=NativeReplies(self,lambda *a:(200,rows,headers));http=PersonalGitHubTransport(self.target)
        http.bind_repository(self.target.node_id,self.target.database_id)
        next_url='https://api.github.com'+self.path.removesuffix('page=1')+'page=2'
        headers[:]=[('link',f'<{next_url}>; rel="next"')]
        http.request('GET',self.path,None,seconds=5)
        full=deepcopy(rows)
        for body,link in [([],f'<{next_url}>; rel="next"'),([{}]*101,None),([], 'malformed'),
            (full,f'<{next_url}>; rel="next", <{next_url}>; rel="next"'),
            (full,f'<{next_url.replace("api.github.com","foreign.invalid")}>; rel="next"'),
            (full,f'<{next_url.replace("personal%3Awork%2Fissue-1","personal%3Aother")}>; rel="next"'),
            (full,f'<{next_url.replace("page=2","page=21")}>; rel="next"')]:
            rows[:]=body;headers[:]=[] if link is None else [('link',link)]
            with self.subTest(link=link),self.assertRaises(NetworkTransportError):http.request('GET',self.path,None,seconds=5)
            self.assertIsNone(http.last_response)

    def test_exact_head_rows_and_unconfirmed_stop_keep_existing_fences(self):
        rows=[]
        native=NativeReplies(self,lambda m,p,b:(200,{'id':17,'full_name':'personal/project'} if p==self.target.api else rows,[]))
        service=GitHubCAS(self.target,PersonalGitHubTransport(self.target))
        backend=GitHubForgeBackend('personal/project','17',_Responses(service),None,head_ref=self.target.ref)
        good={'id':1,'body':'x','head':{'ref':'work/issue-1','repo':{'id':17,'full_name':'personal/project'}}}
        for bad in ([good,good],[{**good,'head':{**good['head'],'ref':'other'}}],
                [{**good,'head':{**good['head'],'repo':{'id':18,'full_name':'foreign/project'}}}]):
            rows[:]=bad
            self.assertIsNone(backend.inventory('PR',{}))
        with patch('adp.personal_network.supervised_output',side_effect=UnconfirmedValidation('fixture:h10','/synthetic')):
            with self.assertRaises(ADPError):service.request('GET',self.path)
        before=len(native.calls)
        with self.assertRaises(ADPError):service.request('GET',self.path)
        self.assertEqual(len(native.calls),before)

    def test_exact_head_inventory_cannot_renew_or_escape_enclosing_request_budget(self):
        native=NativeReplies(self,lambda m,p,b:(200,{'id':17,'full_name':'personal/project'},[]))
        service=GitHubCAS(self.target,PersonalGitHubTransport(self.target))
        backend=GitHubForgeBackend('personal/project','17',_Responses(service),None,head_ref=self.target.ref)
        with self.assertRaises(BudgetRefusal), service.bounded() as budget:
            budget.tighten(RuntimeLimits(request_limit=64))
            for _ in range(63):service.request('GET',self.target.api)
            end=budget.end
            with self.assertRaises(BudgetRefusal):backend.inventory('PR',{})
            self.assertEqual(budget.calls,65)
            self.assertEqual(budget.maximum_calls,64)
            self.assertLessEqual(budget.end,end)
        self.assertEqual([p for _,p,_ in native.calls],[self.target.api]*64)


def dependent_fixture(method):
    # Keep the reusable TestCase fixture out of unittest's module census.
    class Fixture(consumers.TrackHistoryConsumers):
        def captures(self):
            if not hasattr(self,'observed'):self.observed={}
            caps=Capabilities('codex-exec',self.runtime.host,'SYNTHETIC_TEST_ONLY',True,True,True,True,1)
            patch.object(self.runtime,'capabilities',return_value=caps).start()
            prospective_results(self)

        def enroll(self,*args,**kwargs):
            super().enroll(*args,**kwargs);self.captures()

        def next_choices(self,number):
            return replace(super().next_choices(number),github_ci=False,checks=(),accept_native_job_records=False,
                recoverable_execution=True,seconds=3600)

        def advance(self,number):
            result=super().advance(number);self.captures();return result
    return Fixture(method)


class PublicationPrerequisiteTransportTests(LifecycleCLI,unittest.TestCase):
    fixture_type=staticmethod(dependent_fixture)

    def dependent(self):
        self.accepted();f=self.f
        report=self.ok('report-preview',status='REPORT_PROPOSED')
        self.ok('report','--reviewed',report['approval'],'--authorize-report',*self.effect,status='REPORTED')
        receipt=f.c.track.completion_path(next(i for i,o in f.c.track.originals.items() if o.issue.number==1))
        receipt_bytes=receipt.read_bytes();memory=f.c.memory
        f.synchronize(f.all_pulls[0]['merge_commit_sha']);f.advance(2)
        predecessor=memory.inspect()  # NEXT already released the predecessor owner.
        _,token=f.c.invocation();self.assertEqual(f.c.run(reviewed=token,authorized=True)['status'],'LOCAL_DRAFT_CODE_REVIEWED')
        plan=f.personal.plan;target=GitHubTarget(f.rid,plan['repository']['node_id'],17,*f.name.split('/'),plan['feature']['branch'])
        replies=TrackTransport(f,f.store,target)
        def response(method,path,body):
            self.assertTrue(method=='GET' or path=='/graphql' and 'mutation ' not in body['query'],'No HTTP effect')
            native=replies.request(method,path,body,seconds=5)
            value=json.loads(native.body)
            if '/pulls?' in path:
                head=parse_qs(path.partition('?')[2])['head'][0].partition(':')[2]
                value=[p for p in value if p['head']['ref']==head]
            return native.status,value,replies.last_response[2]
        native=NativeReplies(self,response)
        # Remove fixture transport injection: actual accepted() must select the
        # default publication port via with_reads/NativeReadOnly.
        self.enterContext(patch.object(PersonalTrack,'accepted',NATIVE_ACCEPTED))
        publication=PersonalPublication(f.c)
        self.assertIs(type(publication.transport),PersonalGitHubTransport)
        self.assertIs(publication.transport.validator,native_child.validate_personal)
        self.assertIsNone(publication.transport._token)
        return f,publication,native,memory,predecessor,receipt,receipt_bytes

    def test_default_native_preview_and_qualified_dispatch_preserve_predecessor_and_budget(self):
        f,pub,native,parent,before,receipt,raw=self.dependent()
        from adp.personal_product import PersonalProduct
        transports=[];init=PersonalProduct.__init__
        def historical(product,*args,**kwargs):
            init(product,*args,**kwargs)
            transports.append(product.transport)
        actions=deepcopy(f.c.memory.inspect()['state']['execution']['actions'])
        effect_root=f.c.memory.control/'network-effects'
        effects={str(p.relative_to(effect_root)):p.read_bytes() for p in effect_root.rglob('owner.json')}
        with patch.object(PersonalProduct,'__init__',historical):proposal=pub.preview()
        self.assertTrue(proposal['approval'].startswith('publish3.'))
        expected=f.prefix+'/pulls?state=all&head='+quote(f.name.split('/')[0]+':'+f.all_pulls[0]['head']['ref'],safe='')+'&per_page=100&page=1'
        self.assertIn(expected,[p for _,p,_ in native.calls])
        self.assertTrue(transports)
        self.assertTrue(all(isinstance(t,NativeReadOnly) and t.transport is pub.transport for t in transports))
        self.assertEqual(native.credentials,1)
        self.assertFalse(pub.path.exists());self.assertEqual(parent.inspect(),before);self.assertEqual(receipt.read_bytes(),raw)
        self.assertEqual(f.c.memory.inspect()['state']['execution']['actions'],actions)
        self.assertEqual({str(p.relative_to(effect_root)):p.read_bytes() for p in effect_root.rglob('owner.json')},effects)
        reply=native.reply
        for field in ('source','actor','base'):
            def changed(method,path,body,field=field):
                status,value,headers=reply(method,path,body)
                if path==f.prefix+'/pulls/'+str(f.all_pulls[0]['number']):
                    value=deepcopy(value)
                    if field=='source':value['head']['sha']='f'*40
                    elif field=='actor':value['merged_by']['id']=92
                    else:value['base']['ref']='unapproved'
                return status,value,headers
            native.reply=changed
            with self.subTest(field=field),self.assertRaises(ADPError):pub.preview()
            self.assertFalse(pub.path.exists());self.assertEqual(parent.inspect(),before)
        native.reply=reply
        proposal=pub.preview()
        workers=deepcopy(f.c.workers.records());preflights=[]
        class PreflightComplete(Exception):pass
        def no_effect(*args,validate=None,**kwargs):
            self.assertIsNotNone(validate)
            budget=pub.service._budget.get();self.assertIs(budget,current_budget());start=budget.calls
            native_start=len(native.calls)
            result=validate()
            self.assertIs(result[0],pub.service);self.assertEqual(result[1],pub.target.ref)
            reads=native.calls[native_start:]
            self.assertIn(('GET',f.prefix+'/pulls/'+str(f.all_pulls[0]['number'])),[(m,p) for m,p,_ in reads])
            self.assertTrue(all(b is budget for _,_,b in reads))
            preflights.append((budget,start,budget.calls))
            raise PreflightComplete('Controlled stop after real dispatch preflight; before upload/CAS')
        with patch.object(pub.port,'submit',side_effect=no_effect):
            with self.assertRaisesRegex(PreflightComplete,'real dispatch preflight'):
                pub.publish(reviewed=proposal['approval'],authorized=True,assume_quiescence=True,confirm_project_rules=True)
        self.assertEqual(len(preflights),1);self.assertGreater(preflights[0][2],preflights[0][1])
        self.assertEqual(parent.inspect(),before);self.assertEqual(receipt.read_bytes(),raw)
        self.assertEqual(f.c.workers.records(),workers)
        self.assertFalse(any(m in ('PUT','PATCH','DELETE') or m=='POST' and p!='/graphql' for m,p,_ in native.calls))
        owners=list((f.c.memory.control/'network-effects').glob('*/owner.json'))
        self.assertLessEqual(len(owners),1)
        for owner in owners:
            value=json.loads(owner.read_bytes())
            self.assertEqual(value['objects'],[])
            self.assertIsNone(value['request']);self.assertIsNone(value['final_request'])
        self.assertFalse(any(a['operation'] in ('PR','MERGE','REPORT') for a in f.c.memory.inspect()['state']['execution']['actions'].values()))
