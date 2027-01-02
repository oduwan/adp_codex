"""Real signed authority/profile predicates with controlled external observations."""
from pathlib import Path
import sys
sys.path.extend((str(Path(__file__).resolve().parents[1]/'tests'),str(Path(__file__).resolve().parents[1]/'tests_m7')))
from copy import deepcopy
from current_signed_fixture import CurrentOperatorFixture
from test_config import snapshot
from adp.operator_profile import load_profile
from adp.operator_setup import setup,status
from adp.errors import ADPError
from adp.enrollment import Plan, apply_plan


class CurrentSignedTests(CurrentOperatorFixture):
    def test_only_explicit_observed_version_assent_builds_a_ticket_publisher(self):
        from adp.ticket_publication import TicketPublisher
        delegation = self.body["delegation"]
        delegation["operations"].append("TICKET_EDIT")
        with self.assertRaisesRegex(ADPError, "Explicit project assent"):
            self.refresh_profile()
        delegation["ticket_envelope"] = "OBSERVED_VERSION"
        self.refresh_profile()
        setup(self.profile, authorized=True)
        controller = self.installed(mutating=True).build()
        spec, = controller.track.tasks
        self.assertIsInstance(spec.ticket_publisher, TicketPublisher)
        self.assertIs(spec.ticket_publisher.c, controller.conductor)
        self.assertEqual(controller.conductor.journal.inspect()["state"]["execution"]["ticket_effects"], {})

    def test_signed_current_setup_status_and_repeat_preserve_authority(self):
        before=snapshot(self.base)
        observed=status(self.profile)
        self.assertEqual(observed['memory_health'],'UNINITIALIZED')
        self.assertEqual(snapshot(self.base),before)

        result=setup(self.profile,authorized=True)
        self.assertEqual(result['status'],'SETUP_COMPLETE')
        memory=self.profile.memory();first=memory.inspect()
        self.assertEqual(first['state']['execution']['schema_version'],3)
        self.assertTrue(first['local_owner'])
        self.assertEqual(memory.store,memory.directory/'coordination.git')
        setup(self.profile,authorized=True)
        self.assertEqual(memory.inspect(),first)
        before=snapshot(self.base);status(self.profile)
        self.assertEqual(snapshot(self.base),before)

    def test_guided_old_intent_refuses_before_setup_writes_and_current_build_uses_one_memory(self):
        from adp.operator_controller import InstalledProject
        setup(self.profile,authorized=True)
        controller=InstalledProject(self.profile,mutating=True).build()
        self.assertEqual(controller.conductor.memory.store,self.profile.memory().store)
        self.assertIs(controller.track.c,controller.conductor)
        self.assertIsNone(controller.track.tasks[0].ticket_publisher)
        self.assertFalse(hasattr(controller.conductor,'backup_export'))
        # Version1 is a genuinely unsupported previous guided intent. The
        # production entry point must reject it before touching setup paths.
        path=self.profile_path.parent/'intent.json'
        self.write(path,{'schema_version':1,'approval':'a'*64,'profile_digest':'b'*64,
            'trust_digest':'c'*64,'repository_id':self.rid,'issue':1,'phase':'PENDING','document':{},'effects':{}})
        before=snapshot(self.base);plan=Plan({},self.profile,None)
        with self.assertRaisesRegex(ADPError,'Retained enrollment intent is invalid'):
            apply_plan(plan,approved=plan.approval,authorized=True)
        self.assertEqual(snapshot(self.base),before)

    def test_current_guided_protocol_reaches_actual_codex_projection_and_signed_selection_is_authenticated(self):
        from adp.codex_cli import project
        from adp.enrollment import SCHEMA
        raw={'schema_version':SCHEMA,'command':'status','mode':'READ_ONLY','status':'NOT_ENROLLED',
            'facts':None,'questions':[],'plan':None,'approval':None,'result':None,'blockers':[],
            'execution_authority':'UNKNOWN'}
        self.assertEqual(project('status',raw,4)['status'],'NOT_ENROLLED')
        with self.assertRaises(ADPError):project('status',{**raw,'schema_version':1},4)
        self.body['memory']['backup_repository']='other/archive'
        self.refresh_profile()
        self.assertEqual(self.profile.payload['memory']['backup_repository'],'other/archive')
        document=self.signed('profile',self.body)
        document['payload']['memory']['backup_repository']='other/substitution'
        self.write(self.profile_path,document)
        with self.assertRaises(ADPError):load_profile(self.profile_path,self.trust,clock=lambda:self.now)

    def test_old_signed_memory_shape_and_tampered_signature_refuse_without_writes(self):
        original=deepcopy(self.body)
        self.body['memory']={'repo':str(self.base/'old-control'),'remote':'memory','branch':'old',
            'storage':str(self.base/'old-memory'),'private_state':str(self.base/'private'),'owner':'old'}
        self.sign_write('profile',self.body)
        before=snapshot(self.base)
        with self.assertRaises(ADPError):load_profile(self.profile_path,self.trust,clock=lambda:self.now)
        self.assertEqual(snapshot(self.base),before)
        self.body=original;self.refresh_profile()
        document=self.signed('profile',self.body);document['signature']='0'*64
        self.write(self.profile_path,document);before=snapshot(self.base)
        with self.assertRaises(ADPError):load_profile(self.profile_path,self.trust,clock=lambda:self.now)
        self.assertEqual(snapshot(self.base),before)
