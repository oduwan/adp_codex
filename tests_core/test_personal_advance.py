"""Finite actual coordinator/CLI boundaries; controlled Worker/GitHub responses."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.extend((str(Path(__file__).resolve().parents[1]/'tests'),str(Path(__file__).resolve().parents[1]/'tests_m7')))
from adp.cli import parser
from adp.errors import ADPError
from adp.guard_types import data
from adp.personal_product import PersonalProduct
from adp.personal_product_review import ProductCoordinator
from adp.personal_publication import PersonalPublication
from adp.personal_runner import AdvanceSelection
from adp.personal_track import PersonalTrack
from adp.network_git import GitHubTarget
from personal_fixtures import NativePersonalReads
from personal_track_fixtures import TrackFixture,TrackTransport


class SelectionTests(unittest.TestCase):
    def test_explicit_selection_and_both_cli_routes_preserve_original_window(self):
        value=AdvanceSelection(('RUN',))
        self.assertFalse(value.authorize_memory);self.assertFalse(value.confirm_acceptance)
        self.assertIsNone(value.next_choices)
        for bad in (replace(value,operations=('RUN','RUN')),replace(value,operations=('READY',)),
                    replace(value,confirm_rules=1),replace(value,confirm_acceptance=True),
                    replace(value,next_reviewed='unpaired')):
            with self.assertRaises(ADPError):bad.values()
        for family in ('personal','codex'):
            args=parser().parse_args([family,'advance-preview','--repo','/tmp/source','--remote','origin',
                '--directory','/tmp/private',*(['--personal'] if family=='codex' else [])])
            self.assertFalse(hasattr(args,'seconds'));self.assertEqual(args.allow_operation,[])
            self.assertEqual(args.enroll_command,'advance-preview')


class AdvanceFixture(TrackFixture):
    def start(self):
        self.choices=replace(self.choices,seconds=3600)
        self.enroll_track()
        plan=self.personal.plan
        target=GitHubTarget(self.rid,plan['repository']['node_id'],17,*self.name.split('/'),plan['feature']['branch'])
        self.http=TrackTransport(self,self.store,target)
        self.c=ProductCoordinator(self.personal,self.transport,NativePersonalReads(self),runtime=self.runtime,clock=lambda:self.now)
        self.track=self.c.track
        pubinit=PersonalPublication.__init__;productinit=PersonalProduct.__init__
        def pub(obj,*a,**kw):
            pubinit(obj,*a,**kw);obj.transport.authorize_write=obj.write_authorized
        def product(obj,*a,**kw):
            productinit(obj,*a,**kw);obj.transport.authorize_write=obj.write_authorized
        patch.object(PersonalPublication,'__init__',pub).start()
        patch.object(PersonalProduct,'__init__',product).start()
        self.addCleanup(patch.stopall)
        return AdvanceSelection(('RUN','PUSH','PR','CI','REVIEW'),'REVIEW',
            'Original task implementation','Implement the admitted task. Refs #1',
            authorize_memory=True,assume_quiescence=True,confirm_rules=True,accept_native=True)

    def advance(self, choices):
        proposed=self.c.advance_preview(choices,transport=self.http)
        return self.c.advance(choices,reviewed=proposed['approval'],authorized=True,transport=self.http)


class AdvanceTests(AdvanceFixture):
    def test_actual_single_lease_five_roles_and_separate_readiness_acceptance_report(self):
        choices=self.start();before=self.c.memory.inspect()
        proposed=self.c.advance_preview(choices,transport=self.http)
        self.assertEqual(self.c.memory.inspect(),before);self.assertEqual(self.requests,[])
        self.assertEqual(proposed['result']['window'],self.personal.plan['window'])
        self.assertEqual(proposed['result']['window']['expires_at'],4600)
        result=self.c.advance(choices,reviewed=proposed['approval'],authorized=True,transport=self.http)
        self.assertEqual(result['status'],'PRODUCT_REVIEWED',result)
        self.assertEqual(len(self.requests),5)
        self.assertEqual(len({o.context_id for o in self.observed.values() if o.context_id}),5)
        self.assertTrue(all(w['phase']=='ACCOUNTED' for w in self.c.workers.records()))
        self.assertEqual([x['stage'] for x in result['stages']],['RUN','PUSH','PR','CI','REVIEW'])
        later=replace(choices,operations=('MERGE','COMPLETE','REPORT'),stop_after='REPORT',delegate_merge=True,accept_envelope=True)
        waiting=self.advance(later)
        self.assertEqual(waiting['status'],'WAITING_HUMAN_APPROVAL')
        self.assertFalse(any(m=='PUT' for m,_,_ in self.http.effects))
        self.all_pulls[0]['draft']=False  # Actual separate synthetic project actor.
        merged=self.advance(later)
        self.assertEqual(merged['status'],'AWAITING_ACCEPTANCE',merged)
        self.assertFalse(self.track.completion_path(next(i for i,o in self.track.originals.items() if o.issue.number==1)).exists())
        actual=replace(later,completion_reviewed=merged['result']['approval'],confirm_acceptance=True)
        completed=self.advance(actual)
        self.assertEqual(completed['status'],'REPORTED',completed)
        self.assertEqual(len(self.requests),5)
        self.assertEqual([m for m,_,_ in self.http.effects],['POST','PUT','POST'])
        self.assertEqual(len(self.all_comments),1)
        # A new current delegation observes the settled original; no duplicate effects.
        again=self.advance(actual)
        self.assertEqual(again['status'],'REPORTED',again)
        self.assertEqual([m for m,_,_ in self.http.effects],['POST','PUT','POST'])

    def test_missing_or_changed_delegation_and_pending_intents_never_launch(self):
        choices=self.start();proposed=self.c.advance_preview(choices,transport=self.http)
        state=self.c.memory.inspect()
        with self.assertRaisesRegex(ADPError,'Separately approve'):
            self.c.advance(choices,reviewed=proposed['approval'],authorized=False,transport=self.http)
        with self.assertRaisesRegex(ADPError,'changed under'):
            self.c.advance(replace(choices,stop_after='MERGE'),reviewed=proposed['approval'],authorized=True,transport=self.http)
        self.assertEqual(self.c.memory.inspect(),state);self.assertEqual(self.requests,[])
        self.assertEqual(self.http.effects,[])
        # No missing stage permission is inferred from the requested milestone.
        none=self.advance(replace(choices,operations=()))
        self.assertEqual(none['status'],'NOT_DELEGATED');self.assertEqual(self.requests,[])
        self.c.initialize_run()
        with patch.object(self.c.workers,'finish',side_effect=OSError('Controlled interruption before original accounting')):
            with self.assertRaisesRegex(OSError,'original accounting'):
                self.c.workers.execute('original',self.c.context('original'),self.a)
        worker=self.c.workers.records()[0];self.assertEqual(worker['phase'],'STOPPED')
        state=self.c.memory.inspect();requests=len(self.requests)
        pending=self.advance(choices)
        self.assertEqual(pending['status'],'RECONCILIATION_REQUIRED',pending)
        self.assertEqual(pending['result']['requests'],[worker['request']['id']])
        self.assertEqual(self.c.memory.inspect(),state);self.assertEqual(len(self.requests),requests)

    def test_ordinary_current_window_expires_without_renewal_or_new_worker(self):
        choices=self.start();proposed=self.c.advance_preview(choices,transport=self.http)
        state=self.c.memory.inspect();self.now=4600
        with self.assertRaisesRegex(ADPError,'expired'):
            self.c.advance(choices,reviewed=proposed['approval'],authorized=True,transport=self.http)
        self.assertEqual(self.c.memory.inspect(),state);self.assertEqual(self.requests,[])
        self.assertEqual(self.personal.plan['window']['expires_at'],4600)
