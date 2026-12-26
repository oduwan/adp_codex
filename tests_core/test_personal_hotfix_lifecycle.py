"""H4 production CLI/advance over disposable Git, native controlled roles and HTTP.

No live model/provider/pilot qualification is claimed by these fixtures.
"""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from select import select
import subprocess
import sys
import time
import traceback
import unittest
from unittest.mock import patch

from adp.cli import parser
from adp.errors import ADPError
from adp.personal_cli import run
from adp.personal_product import PersonalProduct
from adp.personal_report import PersonalReport
from adp.personal_product_review import ProductCoordinator
from adp.personal_publication import PersonalPublication
from adp.personal_storage import load_state
from adp.schema import key
from network_fixtures import gv
import test_lifecycle_consumers as consumers


class LifecycleCLI:
    fixture_type = consumers.TrackHistoryConsumers
    title = 'Original task implementation'
    body = 'Implement the admitted task. Refs #1'
    effect = ('--authorize-memory-write','--assume-administrative-quiescence','--confirm-project-rules')

    def setUp(self):
        self.rejections=[]
        self.f=self.fixture_type('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.owners=[]
        for cls in (PersonalPublication,PersonalProduct,PersonalReport):
            init=cls.__init__
            def bound(obj,*args,_init=init,**kw):
                _init(obj,*args,**kw);self.owners.append(obj)
                obj.transport.authorize_write=self.write_authorized
            self.enterContext(patch.object(cls,'__init__',bound))
        self.f.native_track();self.f.local_and_publish()
        self.f.http.authorize_write=self.write_authorized

    def write_authorized(self):
        owners=[o for o in self.owners if getattr(o,'_dispatching',False) or getattr(o,'_writing',None) is not None]
        self.assertEqual(len(owners),1)
        return owners[0].write_authorized()

    def command(self,verb,*extra):
        import adp.personal_cli as cli
        f=self.f
        args=parser().parse_args(['codex',verb,'--personal','--repo',str(f.a),'--remote','forge',
            '--directory',str(f.personal.directory),*extra])
        causal=cli.causal_details
        def retained(error):
            if isinstance(error,BaseException):
                self.rejections.append((verb,type(error).__name__,str(error),traceback.format_tb(error.__traceback__)))
            return causal(error)
        with patch.object(cli,'causal_details',retained):
            return run(args,transport=f.transport,runtime=f.runtime,clock=lambda:f.now,publication_transport=f.http)

    def ok(self,verb,*extra,status):
        result,code=self.command(verb,*extra)
        self.assertEqual((code,result['status']),(0,status),(result,self.rejections[-3:]))
        return result

    def reopen(self):
        f=self.f;f.personal=load_state(f.personal.directory)
        f.c=ProductCoordinator(f.personal,f.transport,None,runtime=f.runtime,clock=lambda:f.now)
        f.product=PersonalProduct(f.c,transport=f.http)
        return f.product

    def clock(self):
        return self.f.personal.memory().observation()['tasks'][key(self.f.c.task_id)]['execution_clock']

    def current_authority(self, *, seconds=3600, status='LOCAL_DRAFT_CODE_REVIEWED'):
        f=self.f;workers=deepcopy(f.c.workers.records())
        with patch.object(f.runtime,'dispatch',side_effect=AssertionError('Retain completed applicable Workers')):
            proposed,code=self.command('status','--for-operation','resume','--seconds',str(seconds))
            self.assertEqual(code,0,proposed)
            if proposed['status']=='CONTINUATION_PROPOSED':
                consent=self.ok('resume','--reviewed',proposed['approval'],'--authorize-execution',status='CONTINUATION_AUTHORIZED')
                approval=consent['result']['execution_preview']['approval']
            else:
                self.assertEqual(proposed['status'],'PREVIEW',proposed);approval=proposed['approval']
            resumed = self.ok('resume','--reviewed',approval,'--authorize-execution',status=status)
        self.reopen();self.assertEqual(f.c.workers.records(),workers)
        return resumed

    def create_pr(self):
        p=self.ok('pr-preview','--title',self.title,'--body',self.body,status='PR_PROPOSED')
        return self.ok('pr-create','--reviewed',p['approval'],'--title',self.title,'--body',self.body,
            '--authorize-pr',*self.effect,status='PR_PRESENT')

    def reviewed(self):
        self.create_pr()
        self.current_authority()
        p=self.ok('ci-preview',status='ADVANCE_PROPOSED')
        self.ok('check-ci','--reviewed',p['approval'],'--authorize-execution',status='NOT_REQUIRED')
        p=self.ok('product-preview','--for-operation','review',status='ADVANCE_PROPOSED')
        self.ok('product-resume','--for-operation','review','--reviewed',p['approval'],
            '--authorize-execution',status='PRODUCT_REVIEWED')
        self.reopen()

    def manual_merge(self):
        """The controlled external project actor, without an ADP merge invocation."""
        f=self.f;p=next(p for p in f.all_pulls if p['head']['ref']==f.personal.plan['feature']['branch']);p['draft']=False;source=f.c.revision()
        old=gv(f.store,'rev-parse','refs/heads/trunk')
        merged=gv(f.store,'commit-tree',gv(f.store,'rev-parse',source+'^{tree}'),'-p',old,'-p',source,
            '-m','Controlled external manual merge')
        gv(f.store,'update-ref','refs/heads/trunk',merged,old)
        p.update(merged=True,state='closed',merge_commit_sha=merged,merged_by={'id':91})
        f.transport.api.responses[f.prefix+'/branches/trunk'].body['commit']={'sha':merged}
        return merged

    def accepted(self):
        self.reviewed();self.manual_merge()
        self.ok('product-status',status='MERGED_EXTERNALLY_VERIFIED')
        p=self.ok('completion-preview',status='COMPLETION_PROPOSED')
        self.ok('complete','--reviewed',p['approval'],'--authorize-memory-write',
            '--confirm-project-acceptance',status='ACCEPTED_COMPLETION')
        self.reopen()

    @contextmanager
    def merged_inventory(self, path, change, *, after_commit=True):
        """Intercept the exact scoped list following the linked detail."""
        from urllib.parse import parse_qs
        from adp.network_http import Response
        from adp.schema import encode

        f = self.f
        pull = f.all_pulls[0]
        api = f.product.target.api
        commit = api + '/git/commits/' + pull['merge_commit_sha']
        detail = api + '/pulls/' + str(pull['number'])
        request = f.http.request
        seen = []

        def intercept(method, route, body, *, seconds):
            result = request(method, route, body, seconds=seconds)
            if route == commit and after_commit:
                self.assertEqual(json.loads(result.body)['sha'], pull['merge_commit_sha'])
                seen.append('merge')
            elif route == detail and seen == (['merge'] if after_commit else []):
                self.assertEqual(json.loads(result.body), pull)
                seen.append('detail')
            elif route.startswith(api + '/pulls?') and seen[-1:] == ['detail']:
                self.assertFalse(path.exists())
                self.assertEqual(parse_qs(route.split('?')[1])['head'],
                    [f.product.target.owner + ':' + pull['head']['ref']])
                rows = json.loads(result.body)
                self.assertEqual(rows, [pull])
                change(rows[0])
                seen.append('list')
                return Response(200, encode(rows))
            return result

        with patch.object(f.http, 'request', intercept):
            try:
                yield
            finally:
                self.assertEqual(seen, ['merge', 'detail', 'list'] if after_commit else ['detail', 'list'])

class PersonalHotfixLifecycleTests(LifecycleCLI, unittest.TestCase):
    def pending_report_projection(self):
        from adp.personal_report import PersonalReport
        self.accepted();f=self.f;p=self.ok('report-preview',status='REPORT_PROPOSED')
        with patch('adp.personal_report.report_target_witness',side_effect=OSError('Controlled lost REPORT projection')):
            result,code=self.command('report','--reviewed',p['approval'],'--authorize-report',*self.effect)
        self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
        self.reopen();report=PersonalReport(f.c,transport=f.http);row=report.report_record()
        action=deepcopy(report.journal.effect_row(row['action']))
        self.assertIsNone(row['after']);self.assertIsNotNone(row['comment'])
        self.assertIsNone(f.c.record()['coordination']);self.assertIsNone(self.clock()['open'])
        self.assertEqual(report.journal.effect_prior(row['action'],report.guard)['effect'],'PRESENT')
        return p['approval'],row['action'],action

    def test_expired_report_projection_readback_charges_new_actual_work_and_replays_locally(self):
        from adp.execution_memory import invocation_lock
        approval,identifier,original=self.pending_report_projection();f=self.f
        before=deepcopy(self.clock());workers=deepcopy(f.c.workers.records());effects=deepcopy(f.http.effects)
        f.now+=10000;self.reopen();at=[time.monotonic()+20000];reads=[];request=f.http.request
        def observed(method,path,body,**kw):
            self.assertEqual(method,'GET');self.assertIsNotNone(self.clock()['open'])
            reads.append((path,self.clock()['open']['id']))
            result=request(method,path,body,**kw);at[0]+=2
            return result
        with patch('time.monotonic',side_effect=lambda:at[0]),patch.object(f.http,'request',observed):
            self.ok('report','--reviewed',approval,'--reconcile-only','--authorize-memory-write',status='REPORTED')
        self.reopen();self.assertTrue(reads);self.assertIsNone(self.clock()['open'])
        self.assertEqual(self.clock()['charged_ms'],before['charged_ms']+2000*len(reads))
        self.assertEqual(self.clock()['last']['id'],reads[0][1])
        self.assertEqual(f.product.journal.effect_row(identifier),original)
        self.assertEqual(f.c.workers.records(),workers);self.assertEqual(f.http.effects,effects)
        with patch('time.monotonic',side_effect=lambda:at[0]),invocation_lock(f.c.memory.control,memory=f.c.memory):
            f.c.prepare_task_clock();clock=self.clock()
            at[0]=(clock['open']['started_ms']+clock['allowance_ms']-clock['charged_ms']+1000)/1000
            f.c.close_task_clock()
        closed=deepcopy(self.clock())
        with patch.object(f.http,'request',side_effect=AssertionError('Completed REPORT replay has no HTTP')):
            self.ok('report','--reviewed',approval,'--reconcile-only','--authorize-memory-write',status='REPORTED')
        self.assertEqual(self.clock(),closed);self.assertEqual(f.http.effects,effects)

    def test_report_projection_unknown_readback_stop_keeps_original_transport_fence(self):
        from adp.execution_ports import UnconfirmedValidation
        approval,identifier,original=self.pending_report_projection();f=self.f
        workers=deepcopy(f.c.workers.records());effects=deepcopy(f.http.effects);f.now+=10000;self.reopen()
        with patch.object(f.http,'request',side_effect=UnconfirmedValidation('fixture:report-cleanup',str(f.personal.directory))):
            result,code=self.command('report','--reviewed',approval,'--reconcile-only','--authorize-memory-write')
        self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
        self.reopen();active=deepcopy(self.clock());self.assertIsNotNone(active['open'])
        self.assertTrue(list(f.c.memory.control.glob('network-stop-*.json')))
        with patch.object(f.http,'request',side_effect=AssertionError('Unknown cleanup stop prohibits another read')):
            result,code=self.command('report','--reviewed',approval,'--reconcile-only','--authorize-memory-write')
        self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
        self.reopen();self.assertEqual(self.clock(),active)
        self.assertEqual(f.product.journal.effect_row(identifier),original)
        self.assertEqual(f.c.workers.records(),workers);self.assertEqual(f.http.effects,effects)

    def test_pr_delayed_answer_cold_restart_and_closed_idle_clock(self):
        f=self.f;p=self.ok('pr-preview','--title',self.title,'--body',self.body,status='PR_PROPOSED')
        before=deepcopy(self.clock());workers=deepcopy(f.c.workers.records())
        self.assertIsNone(before['open'])
        f.now+=400;self.reopen()
        result=self.ok('pr-create','--reviewed',p['approval'],'--title',self.title,'--body',self.body,
            '--authorize-pr',*self.effect,status='PR_PRESENT')
        self.reopen();self.assertIsNone(self.clock()['open'])
        self.assertEqual(f.c.workers.records(),workers);self.assertEqual(len(f.all_pulls),1)
        self.assertEqual(self.clock()['allowance_ms'],before['allowance_ms'])
        effects=deepcopy(f.http.effects)
        self.ok('pr-create','--reviewed',p['approval'],'--authorize-pr',*self.effect,status='PR_PRESENT')
        self.assertEqual(f.http.effects,effects)

    def test_delegated_merge_delayed_answer_preserves_separate_authority(self):
        self.reviewed();f=self.f;f.all_pulls[0]['draft']=False
        p=self.ok('merge-preview','--delegate-merge',status='MERGE_PROPOSED')
        workers=deepcopy(f.c.workers.records());grant=deepcopy(f.personal.grant);f.now+=8*86400;self.reopen()
        refused,code=self.command('merge','--reviewed',p['approval'],'--authorize-merge',*self.effect)
        self.assertEqual((code,refused['status']),(4,'BLOCKED'),refused)
        self.assertFalse(any(m=='PUT' for m,_,_ in f.http.effects))
        self.ok('merge','--reviewed',p['approval'],'--authorize-merge','--delegate-merge',
            '--accept-head-atomic-base-observed',*self.effect,status='MERGED_DELEGATED_VERIFIED')
        self.reopen();self.assertIsNone(self.clock()['open']);self.assertEqual(f.c.workers.records(),workers)
        self.assertEqual(f.personal.grant,grant)
        self.assertEqual(sum(m=='PUT' for m,_,_ in f.http.effects),1)

    def test_completion_answer_survives_expired_enclosing_authority(self):
        self.reviewed();self.manual_merge();f=self.f
        p=self.ok('completion-preview',status='COMPLETION_PROPOSED')
        workers=deepcopy(f.c.workers.records());f.now+=10000;self.reopen()
        self.current_authority(status='MERGED_EXTERNALLY_VERIFIED')
        self.ok('complete','--reviewed',p['approval'],'--authorize-memory-write',
            '--confirm-project-acceptance',status='ACCEPTED_COMPLETION')
        self.reopen();self.assertIsNone(self.clock()['open']);self.assertEqual(f.c.workers.records(),workers)

    def test_completion_reconciles_merged_detail_and_scoped_list(self):
        """A newer contradictory list stops admission even after a valid merge GET."""
        from adp.personal_storage import PersonalBlocked

        self.reviewed()
        merge = self.manual_merge()
        f = self.f
        track, product = f.c.track, f.product
        pull = f.all_pulls[0]
        identity = next(i for i, original in track.originals.items() if original.issue.number == 1)
        path = track.completion_path(identity)
        proposed = track.completion_preview(product)
        effects, workers = deepcopy(f.http.effects), deepcopy(f.c.workers.records())
        alternate = gv(f.store, 'commit-tree', gv(f.store, 'rev-parse', merge + '^{tree}'),
            '-p', pull['base']['sha'], '-p', pull['head']['sha'], '-m', 'Different valid merge')
        self.assertNotEqual(alternate, merge)
        self.assertEqual(gv(f.store, 'show', '-s', '--format=%T %P', merge),
                         gv(f.store, 'show', '-s', '--format=%T %P', alternate))

        def apply():
            return track.complete(product, reviewed=proposed['approval'], authorized=True, confirm_acceptance=True)

        # Cover the status read separately from the last pull at acceptance.
        for field, value in (('title', pull['title'] + ' edited'), ('body', pull['body'] + ' edited'),
                ('merge_commit_sha', alternate), ('merged_by', {'id': 92}), ('merged', False),
                ('state', 'open'), ('draft', True), ('merged_at', None), ('merged_at', True), ('user', {'id': 92}),
                ('number', pull['number'] + 1), ('html_url', pull['html_url'] + '1'),
                ('base', {**pull['base'], 'repo': {**pull['base']['repo'], 'id': 99}}),
                ('head', {**pull['head'], 'repo': {**pull['head']['repo'], 'node_id': 'another'}})):
            with self.subTest(field=field):
                def change(listed):
                    self.assertNotEqual(listed.get(field, 'omitted'), value)
                    listed[field] = value
                with self.merged_inventory(path, change, after_commit=field != 'draft'):
                    with self.assertRaisesRegex(PersonalBlocked, 'detail and inventory differ') as caught:
                        apply()
                self.assertEqual(caught.exception.reason, 'REQUIRED_PR_OBSERVATION_UNVERIFIED')
                self.assertFalse(path.exists())
                self.assertEqual((f.http.effects, f.c.workers.records(), f.all_comments), (effects, workers, []))

        # Missing common list identity is different from omitted detail-only data.
        for field in ('number', 'html_url', 'draft', 'merge_commit_sha'):
            with self.subTest(missing=field), self.merged_inventory(path, lambda row: row.pop(field)):
                with self.assertRaisesRegex(PersonalBlocked, 'detail and inventory differ') as caught:
                    apply()
                self.assertEqual(caught.exception.reason, 'REQUIRED_PR_OBSERVATION_UNVERIFIED')
                self.assertFalse(path.exists())

        def omit_detail_only(listed):
            for name in ('merged_by', 'merged', 'mergeable', 'mergeable_state'):
                listed.pop(name)
            listed['merged_at'] = '2026-11-09T08:00:02Z'

        with self.merged_inventory(path, omit_detail_only):
            receipt = apply()
        self.assertEqual(receipt['merge'], merge)
        saved = path.read_bytes()
        self.reopen()
        self.assertEqual(f.c.track.complete(f.product, reviewed=proposed['approval'], authorized=True,
            confirm_acceptance=True), receipt)
        self.assertEqual(path.read_bytes(), saved)
        self.assertEqual(tuple(path.parent.glob('*.json')), (path,))
        self.assertEqual((f.http.effects, f.c.workers.records(), f.all_comments), (effects, workers, []))

    def test_completion_authenticates_the_selected_prepared_packet(self):
        """Reusing Track cannot substitute another packet for the approved original."""
        from adp.personal_storage import read_private
        from adp.schema import encode
        from adp.storage import atomic
        from adp.ticket_preparation import PACKET

        self.reviewed()
        self.manual_merge()
        f = self.f
        track, product = f.c.track, f.product
        prepared = f.personal.state / 'prepared-track.json'
        original = prepared.read_bytes()
        pointer = read_private(prepared)
        packet = track.archive.packet(pointer['packet'])
        path = track.completion_path(packet.identity)
        proposed = track.completion_preview(product)
        self.assertEqual(proposed['result']['packet'], pointer['packet'])
        effects, workers = deepcopy(f.http.effects), deepcopy(f.c.workers.records())

        def apply():
            return track.complete(product, reviewed=proposed['approval'], authorized=True, confirm_acceptance=True)

        missing = PACKET + 'f' * 64
        atomic(prepared, encode(dict(pointer, packet=missing)))
        try:
            with self.assertRaises(FileNotFoundError) as cold:
                ProductCoordinator(load_state(f.personal.directory), f.transport, None,
                    runtime=f.runtime, clock=lambda: f.now)
            with self.assertRaises(FileNotFoundError) as reused:
                apply()
            self.assertEqual(cold.exception.filename, reused.exception.filename)
            self.assertEqual(Path(cold.exception.filename).name, 'packet-' + 'f' * 64 + '.json')
            self.assertFalse(path.exists())
        finally:
            atomic(prepared, original)

        atomic(prepared, encode(dict(pointer, packet=None)))
        try:
            with self.assertRaisesRegex(ADPError, 'Invalid private packet reference'):
                apply()
            self.assertFalse(path.exists())
        finally:
            atomic(prepared, original)

        # Both packets resolve by content hash. Neither is the selected judgment.
        other = next(i for i in track.originals if i != packet.identity)
        for variant, reason in ((replace(packet, identity=other), 'prepared admission changed'),
                                (replace(packet, goal='Unreviewed goal'), 'differs from its original reviewed preparation')):
            with self.subTest(reason=reason):
                ref = track.archive.save_packet(variant)
                self.assertEqual(track.archive.packet(ref), variant)
                atomic(prepared, encode(dict(pointer, packet=ref)))
                try:
                    with self.assertRaisesRegex(ADPError, reason):
                        apply()
                    self.assertFalse(path.exists())
                finally:
                    atomic(prepared, original)
        self.assertEqual(track.completion_preview(product)['approval'], proposed['approval'])
        receipt = apply()
        self.assertEqual(receipt['packet'], pointer['packet'])
        saved = path.read_bytes()
        self.reopen()
        self.assertEqual(f.c.track.complete(f.product, reviewed=proposed['approval'], authorized=True,
            confirm_acceptance=True), receipt)
        self.assertEqual(f.c.track.accepted(packet.identity), receipt)
        self.assertEqual(f.c.track.audit_accepted(packet.identity, transport=f.http, runtime=f.runtime), receipt)
        self.assertEqual(path.read_bytes(), saved)
        self.assertEqual(tuple(path.parent.glob('*.json')), (path,))
        self.assertEqual((f.http.effects, f.c.workers.records(), f.all_comments), (effects, workers, []))

    def test_completion_refuses_changed_merge_evidence_and_late_pr_drift(self):
        from multiprocessing import get_context
        from adp.network_http import Response
        from adp.schema import encode
        from adp.personal_track import PersonalTrack

        self.reviewed(); merge = self.manual_merge(); f = self.f
        track, product = f.c.track, f.product
        identity = next(i for i, original in track.originals.items() if original.issue.number == 1)
        path = track.completion_path(identity)
        item = f.all_pulls[0]
        detail = product.target.api + '/pulls/' + str(item['number'])
        commit = product.target.api + '/git/commits/' + merge
        request = f.http.request
        original = track.completion_preview(product)['approval']
        effects, workers = deepcopy(f.http.effects), deepcopy(f.c.workers.records())
        alternate = gv(f.store, 'commit-tree', gv(f.store, 'rev-parse', merge + '^{tree}'),
            '-p', item['base']['sha'], '-p', item['head']['sha'], '-m', 'Controlled distinct merge commit')

        def complete():
            return track.complete(product, reviewed=original, authorized=True, confirm_acceptance=True)

        for field in ('repository', 'pull', 'head', 'actor', 'merge'):
            with self.subTest(changed_before_apply=field):
                seen = []
                def changed_before(method, route, body, *, seconds):
                    result = request(method, route, body, seconds=seconds)
                    # These changes precede apply and agree across both reads.
                    if '/pulls?' in route and field in ('actor', 'merge'):
                        rows = json.loads(result.body)
                        if field == 'actor': rows[0]['merged_by']['id'] += 1
                        if field == 'merge': rows[0]['merge_commit_sha'] = alternate
                        return Response(200, encode(rows))
                    if route != detail:
                        return result
                    seen.append(field)
                    current = json.loads(result.body)
                    if field == 'repository': current['head']['repo']['id'] += 1
                    if field == 'pull': current['node_id'] += '-other'
                    if field == 'head': current['head']['sha'] = 'e' * 40
                    if field == 'actor': current['merged_by']['id'] += 1
                    if field == 'merge': current['merge_commit_sha'] = alternate
                    return Response(200, encode(current))

                with patch.object(f.http, 'request', changed_before):
                    reason = 'Exact completion evidence changed' if field in ('actor', 'merge') else 'original linked pull request'
                    with self.assertRaisesRegex(ADPError, reason): complete()
                self.assertIn(field, seen)
                self.assertFalse(path.exists())
                self.assertEqual((f.http.effects, f.c.workers.records(), f.all_comments), (effects, workers, []))

        before = ('tree', 'parents', 'base', 'method', 'absent')
        after = ('actor', 'merge', 'disposition', 'policy')
        for field in before + after:
            with self.subTest(field=field):
                seen = []
                def changed(method, route, body, *, seconds):
                    result = request(method, route, body, seconds=seconds)
                    if route == commit:
                        current = json.loads(result.body)
                        if field in before:
                            seen.append(field)
                        if field == 'tree': current['tree']['sha'] = 'e' * 40
                        if field == 'parents': current['parents'].reverse()
                        if field == 'base': current['parents'][0]['sha'] = 'e' * 40
                        if field == 'method': current['parents'].pop()
                        if field == 'absent': return Response(404, b'{}')
                        if field in before: return Response(200, encode(current))
                        seen.append('merge_verified')
                        if field == 'policy':
                            f.http.rules = [{'type': 'required_linear_history'}]
                            seen.append(field)
                    if (route == detail or '/pulls?' in route) and seen and field in ('actor', 'merge', 'disposition'):
                        response = json.loads(result.body)
                        current = response if route == detail else response[0]
                        seen.append(field)
                        if field == 'actor': current['merged_by']['id'] += 1
                        if field == 'merge': current['merge_commit_sha'] = alternate
                        if field == 'disposition': current.update(merged=False, state='open')
                        return Response(200, encode(response))
                    return result

                try:
                    with patch.object(f.http, 'request', changed):
                        error = OSError if field == 'absent' else ADPError
                        reason = ('HTTP 404' if field == 'absent' else
                            'External merge result/actor|verified merge|merged PR disposition|unqualified merge')
                        with self.assertRaisesRegex(error, reason):
                            complete()
                finally:
                    if field == 'policy': f.http.rules = []
                self.assertIn(field, seen)
                self.assertFalse(path.exists())
                self.assertEqual((f.http.effects, f.c.workers.records(), f.all_comments), (effects, workers, []))

        real_preview = PersonalTrack._completion_preview
        original_product = product.path.read_bytes()
        def inject_review_loss(owner, selected):
            result = real_preview(owner, selected)
            row = selected.record()
            row['review'] = None
            selected.path.write_bytes(encode(row, 131072))
            return result
        with patch.object(PersonalTrack, '_completion_preview', inject_review_loss):
            try:
                with self.assertRaisesRegex(ADPError, 'Product evidence changed before recording'): complete()
            finally:
                self.assertNotEqual(product.path.read_bytes(), original_product)
                product.path.write_bytes(original_product)
        self.assertFalse(path.exists())

        def inject_stop(owner, selected):
            result = real_preview(owner, selected)
            marker.write_text('{}')
            return result
        marker = f.c.memory.control / 'network-stop-completion-fixture.json'
        with patch.object(PersonalTrack, '_completion_preview', inject_stop):
            try:
                with self.assertRaisesRegex(ADPError, 'Unconfirmed network context'): complete()
            finally:
                self.assertTrue(marker.exists())
                marker.unlink()
        self.assertFalse(path.exists())
        process_context = get_context('fork')
        parent, child = process_context.Pipe(duplex=False)
        def cold_apply():
            self.reopen()
            def export(coordinator, operation):
                self.assertEqual(operation, 'TICKET_COMPLETE')
                self.assertTrue(path.is_file())
                return {'status': 'CONTROLLED_BACKUP'}
            with patch('adp.backup.personal', side_effect=export) as export_once:
                answer = f.c.track.accept_completion(f.product, reviewed=original,
                    authorized=True, confirm_acceptance=True)
                self.assertEqual(answer['status'], 'ACCEPTED_COMPLETION')
                export_once.assert_called_once_with(f.c, 'TICKET_COMPLETE')
                self.assertEqual((f.http.effects, f.c.workers.records(), f.all_comments), (effects, workers, []))
            child.send(path.read_bytes())

        actor = process_context.Process(target=cold_apply)
        actor.start()
        child.close()
        try:
            self.assertTrue(parent.poll(90), 'Cold process did not record the exact approved acceptance')
            original_bytes = parent.recv()
        finally:
            parent.close()
            actor.join(10)
            if actor.is_alive():
                actor.kill()
                actor.join()
        self.assertEqual(actor.exitcode, 0)
        self.reopen()
        with patch('adp.backup.personal') as export_again:
            f.c.track.accept_completion(f.product, reviewed=original, authorized=True, confirm_acceptance=True)
            export_again.assert_not_called()
        accepted = f.c.track.accepted(identity)
        self.assertEqual(accepted['merge'], merge)
        self.assertEqual(accepted['ci']['status'], 'NOT_REQUIRED')
        self.assertEqual(path.read_bytes(), original_bytes)
        self.assertEqual((f.http.effects, f.c.workers.records(), f.all_comments), (effects, workers, []))

    def test_composed_completion_preserves_original_timed_recoverable_answer(self):
        from adp.personal_runner import AdvanceSelection
        from adp.personal_task_time import preview as reset_preview, reset

        self.create_pr()
        self.reopen()
        f = self.f
        self.assertEqual(f.execute_product('CI')['status'], 'NOT_REQUIRED')
        self.assertEqual(f.execute_product('REVIEW')['status'], 'PRODUCT_REVIEWED')
        self.manual_merge()
        self.assertIsNone(f.personal.grant)
        selected = AdvanceSelection(('COMPLETE',), 'COMPLETE', authorize_memory=True)
        proposed = f.c.advance_preview(selected, transport=f.http)
        waiting = f.c.advance(selected, reviewed=proposed['approval'], authorized=True, transport=f.http)
        self.assertEqual(waiting['status'], 'AWAITING_ACCEPTANCE')
        identity = next(i for i, original in f.c.track.originals.items() if original.issue.number == 1)
        path = f.c.track.completion_path(identity)
        self.assertFalse(path.exists())
        confirmed = replace(selected, confirm_acceptance=True, completion_reviewed=waiting['result']['approval'])
        checkpoint = f.c.memory.observation()['checkpoint']
        proposed = f.c.advance_preview(confirmed, transport=f.http)
        self.assertNotEqual(f.c.memory.observation()['checkpoint'], checkpoint)
        self.assertEqual(f.c.advance_preview(confirmed, transport=f.http)['approval'], proposed['approval'])
        reset_choice = reset_preview(f.c)
        self.assertEqual(reset(f.c, reviewed=reset_choice['approval'], authorized=True)['status'], 'TASK_TIME_RESET')
        with self.assertRaisesRegex(ADPError, 'Advance changed under the original invocation lease'):
            f.c.advance(confirmed, reviewed=proposed['approval'], authorized=True, transport=f.http)
        self.assertFalse(path.exists())
        proposed = f.c.advance_preview(confirmed, transport=f.http)
        self.reopen()
        workers, effects = f.c.workers.records(), deepcopy(f.http.effects)
        result = f.c.advance(confirmed, reviewed=proposed['approval'], authorized=True, transport=f.http)
        self.assertEqual(result['status'], 'ACCEPTED_COMPLETION')
        self.assertTrue(path.exists())
        self.assertIsNone(f.c.personal.grant)
        self.assertEqual((f.c.workers.records(), f.http.effects, f.all_comments), (workers, effects, []))

    def test_composed_completion_retains_queue_and_one_receipt(self):
        from adp.execution_memory import invocation_lock
        from adp.personal_runner import AdvanceSelection
        from adp.personal_track import PersonalTrack, immutable

        self.reviewed(); self.manual_merge(); f = self.f
        self.assertTrue(f.personal.grant['approval'].startswith('pc2.'))
        self.assertTrue(f.c.recoverable())
        track, product = f.c.track, f.product
        identity = next(i for i, original in track.originals.items() if original.issue.number == 1)
        path = track.completion_path(identity)
        workers, effects = deepcopy(f.c.workers.records()), deepcopy(f.http.effects)
        competitor = """
import sys
from pathlib import Path
from adp.errors import Conflict
from adp.execution_memory import invocation_lock

print('ready', flush=True)
for _ in sys.stdin:
    try:
        with invocation_lock(Path(sys.argv[1])):
            pass
    except Conflict:
        print('blocked', flush=True)
    else:
        # Acknowledge only after releasing the queue for the next parent probe.
        print('acquired', flush=True)
"""
        with subprocess.Popen([sys.executable, '-u', '-c', competitor, str(f.c.memory.control)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
            def receive():
                self.assertTrue(select([child.stdout], [], [], 10)[0], 'Competitor did not answer')
                return child.stdout.readline().strip()

            def compete(expected):
                child.stdin.write('probe\n'); child.stdin.flush()
                self.assertEqual(receive(), expected)

            try:
                self.assertEqual(receive(), 'ready')
                with invocation_lock(f.base) as foreign:
                    with self.assertRaisesRegex(ADPError, 'exact Conductor invocation lock'):
                        track.completion_preview(product, _lease=foreign)
                with invocation_lock(f.c.memory.control) as released:
                    pass
                for invalid in (released, object()):
                    with self.assertRaisesRegex(ADPError, 'exact Conductor invocation lock'):
                        track.completion_preview(product, _lease=invalid)
                compete('acquired')
                selection = AdvanceSelection(('COMPLETE',), 'COMPLETE', authorize_memory=True)
                preview = PersonalTrack._completion_preview
                proposal_sites = []

                def qualify(owner, selected):
                    compete('blocked')
                    result = preview(owner, selected)
                    proposal_sites.append(result[0])
                    return result

                def advance(choices):
                    question = f.c.advance_preview(choices, transport=f.http)
                    return f.c.advance(choices, reviewed=question['approval'], authorized=True, transport=f.http)

                with patch.object(PersonalTrack, '_completion_preview', qualify):
                    cold = track.completion_preview(product)
                    self.assertEqual(cold['result']['method'], 'merge')
                    self.assertEqual(cold['result']['parents'], [cold['result']['expected_base'], cold['result']['source']])
                    waiting = advance(selection)
                    self.assertEqual(waiting['status'], 'AWAITING_ACCEPTANCE')
                    self.assertEqual(waiting['result']['approval'], cold['approval'])
                    self.assertFalse(path.exists())
                    confirmed = replace(selection, confirm_acceptance=True, completion_reviewed=cold['approval'])
                    question = f.c.advance_preview(confirmed, transport=f.http)
                    f.now += 1
                    def interrupt(destination, receipt):
                        self.assertEqual(destination, path)
                        compete('blocked')
                        raise OSError('Interrupted at the immutable acceptance write')

                    with patch('adp.personal_track.immutable', interrupt):
                        with self.assertRaisesRegex(OSError, 'Interrupted at the immutable acceptance write'):
                            f.c.advance(confirmed, reviewed=question['approval'], authorized=True, transport=f.http)
                    self.assertFalse(path.exists())
                    self.assertEqual(len(proposal_sites), 5)
                    shown, reconstructed, recording = proposal_sites[-3:]
                    self.assertEqual({p['approval'] for p in (shown, reconstructed, recording)}, {cold['approval']})
                    self.assertEqual({k for k in shown['result'] if shown['result'][k] != reconstructed['result'][k]},
                                     {'checkpoint'})
                    self.assertNotEqual(recording['result']['expires_at'], shown['result']['expires_at'])
                    compete('acquired')

                    self.reopen()
                    def committed(destination, receipt):
                        self.assertEqual(destination, path)
                        compete('blocked')
                        immutable(destination, receipt)
                        raise OSError('Interrupted after the immutable acceptance write')

                    with patch('adp.personal_track.immutable', committed):
                        with self.assertRaisesRegex(OSError, 'Interrupted after the immutable acceptance write'):
                            advance(confirmed)
                    restored = path.read_bytes()
                    compete('acquired')
                    self.reopen()
                    clock = deepcopy(self.clock())
                    replay = f.c.advance(confirmed, reviewed=question['approval'], authorized=True, transport=f.http)
                    self.assertEqual(replay['status'], 'ACCEPTED_COMPLETION')
                    self.assertEqual(self.clock(), clock)
                    self.assertEqual(path.read_bytes(), restored)
                    self.assertEqual(tuple(path.parent.glob('*.json')), (path,))
                    self.assertEqual((f.c.workers.records(), f.http.effects, f.all_comments), (workers, effects, []))
            finally:
                child.stdin.close()
                self.assertEqual(child.wait(timeout=10), 0)

    def test_manual_merge_cannot_waive_new_native_required_ci(self):
        self.reviewed();self.manual_merge();f=self.f;workers=deepcopy(f.c.workers.records())
        rules=f.http.rules
        rules.append({'type':'required_status_checks','parameters':{'required_status_checks':[
            {'context':'unit','integration_id':7}],'strict_required_status_checks_policy':True}})
        result,code=self.command('product-status')
        self.assertEqual((code,result['status']),(4,'EXTERNAL_MERGE_OBSERVED_UNQUALIFIED'),result)
        result,code=self.command('completion-preview')
        self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
        self.assertEqual(f.c.workers.records(),workers);self.assertFalse(any(m=='PUT' for m,_,_ in f.http.effects))

    def test_explicit_resets_after_acceptance_preserve_original_receipt_and_report(self):
        from adp.execution_memory import invocation_lock
        self.accepted();f=self.f;workers=deepcopy(f.c.workers.records())
        identity=next(i for i,o in f.c.track.originals.items() if o.issue.number==1)
        path=f.c.track.completion_path(identity);original=path.read_bytes()
        for n in range(2):
            p=self.ok('task-time-preview',status='TASK_TIME_RESET_PROPOSED')
            self.ok('reset-task-time','--reviewed',p['approval'],'--authorize-memory-write',status='TASK_TIME_RESET')
            self.reopen();self.assertIsNone(self.clock()['open'])
            if n==0:
                at=[time.monotonic()]
                with patch('time.monotonic',side_effect=lambda:at[0]),invocation_lock(f.c.memory.control,memory=f.c.memory):
                    f.c.prepare_task_clock();at[0]+=.001;f.c.close_task_clock()
        p=self.ok('report-preview',status='REPORT_PROPOSED')
        self.ok('report','--reviewed',p['approval'],'--authorize-report',*self.effect,status='REPORTED')
        self.assertEqual(path.read_bytes(),original);self.assertEqual(f.c.workers.records(),workers)

    def test_fresh_ci_and_product_preview_require_existing_explicit_continuation(self):
        self.create_pr();f=self.f;workers=deepcopy(f.c.workers.records())
        with patch.object(f.runtime,'dispatch',side_effect=AssertionError('Preview cannot launch a Worker')):
            p=self.ok('ci-preview',status='CONTINUATION_PROPOSED')
            self.assertTrue(p['approval'].startswith('pc2.'))
            p=self.ok('product-preview','--for-operation','review',status='CONTINUATION_PROPOSED')
            self.assertTrue(p['approval'].startswith('pc2.'))
        self.assertEqual(f.c.workers.records(),workers)
        self.current_authority()
        self.ok('ci-preview',status='ADVANCE_PROPOSED')

    def test_report_delayed_answer_retains_accepted_history_and_one_effect(self):
        self.accepted();f=self.f;workers=deepcopy(f.c.workers.records())
        p=self.ok('report-preview',status='REPORT_PROPOSED');f.now+=400;self.reopen()
        self.ok('report','--reviewed',p['approval'],'--authorize-report',*self.effect,status='REPORTED')
        self.reopen();self.assertIsNone(self.clock()['open']);self.assertEqual(f.c.workers.records(),workers)
        self.assertEqual(len(f.all_comments),1)
        self.ok('report','--reviewed',p['approval'],'--reconcile-only','--authorize-memory-write',status='REPORTED')
        self.assertEqual(len(f.all_comments),1)

    def test_next_delayed_setup_and_replay_observe_same_unstarted_child(self):
        self.accepted();f=self.f
        p=self.ok('report-preview',status='REPORT_PROPOSED')
        self.ok('report','--reviewed',p['approval'],'--authorize-report',*self.effect,status='REPORTED')
        self.reopen();merged=f.all_pulls[0]['merge_commit_sha'];f.synchronize(merged)
        options=('--next-issue','2','--path','product','--feature-branch','work/issue-2','--no-github-ci','--seconds','1800')
        p=self.ok('next-preview',*options,status='NEXT_PROPOSED');f.now+=10000;self.reopen()
        result=self.ok('next',*options,'--reviewed',p['approval'],'--setup-approved',p['setup_approval'],
            '--authorize-memory-write',status='NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
        child=load_state(Path(result['result']['directory']));before=child.memory().observation()
        self.assertFalse(before['tasks']);self.assertIsNone(before['state']['execution'].get('personal_grant'))
        self.ok('next',*options,'--reviewed',p['approval'],'--setup-approved',p['setup_approval'],
            '--authorize-memory-write',status='NEXT_ALREADY_ENROLLED')
        self.assertEqual(child.memory().observation(),before)

    def test_next_cold_continuation_after_parent_release_preserves_original_child(self):
        import adp.personal_track as track
        from adp.personal_storage import read_private
        self.accepted();f=self.f;p=self.ok('report-preview',status='REPORT_PROPOSED')
        self.ok('report','--reviewed',p['approval'],'--authorize-report',*self.effect,status='REPORTED')
        self.reopen();workers=deepcopy(f.c.workers.records());f.synchronize(f.all_pulls[0]['merge_commit_sha'])
        options=('--next-issue','2','--path','product','--feature-branch','work/issue-2','--no-github-ci','--seconds','1800')
        p=self.ok('next-preview',*options,status='NEXT_PROPOSED')
        execute=(*options,'--reviewed',p['approval'],'--setup-approved',p['setup_approval'],'--authorize-memory-write')
        with patch.object(track,'apply_personal',side_effect=OSError('Controlled original parent release gap')):
            result,code=self.command('next',*execute)
        self.assertEqual((code,result['status']),(4,'BLOCKED'),result)
        original=read_private(f.personal.state/'next-intent.json')
        self.assertIsNone(f.c.memory.observation()['state']['owner'])
        effects=deepcopy(f.http.effects)
        f.all_comments.clear()  # A later external deletion cannot revoke the admitted transfer.
        f.now=original['view']['plan']['window']['expires_at']+1000
        self.reopen()
        result=self.ok('next',*execute,status='NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED')
        child=load_state(Path(result['result']['directory']));before=child.memory().observation()
        self.assertEqual(child.admission_plan,original['view']['plan'])
        self.assertFalse(before['tasks']);self.assertIsNone(before['state']['execution'].get('personal_grant'))
        self.ok('next',*execute,status='NEXT_ALREADY_ENROLLED')
        self.assertEqual(child.memory().observation(),before)
        self.assertEqual(f.c.workers.records(),workers);self.assertEqual(f.http.effects,effects)
        self.assertEqual(len(f.all_comments),0)
