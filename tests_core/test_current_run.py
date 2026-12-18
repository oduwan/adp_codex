"""One current-format local functional control, synthetic stopped Workers.

No macro cost qualification, actual Codex or GitHub mutation is claimed.
"""
from pathlib import Path
import sys
sys.path.extend((str(Path(__file__).resolve().parents[1]/'tests'),str(Path(__file__).resolve().parents[1]/'tests_m7')))
from personal_fixtures import PersonalFixture
import test_personal_execution as previous
from adp.errors import ADPError
from adp.guard_types import DecisionKind
from adp.schema import key
from test_config import snapshot


class CurrentRunTests(PersonalFixture):
    enroll=previous.PersonalExecutionTests.enroll
    dispatch=previous.PersonalExecutionTests.dispatch
    def test_actual_current_run_local_roles_exact_review_readonly_and_handoff(self):
        self.enroll()
        _,token=self.c.invocation()
        result=self.c.run(reviewed=token,authorized=True)
        self.assertEqual(result['status'],'LOCAL_DRAFT_CODE_REVIEWED')
        self.assertEqual(len(self.requests),4)
        self.assertEqual(len({r.id for r in self.requests}),4)
        row=self.c.record();observed=self.c.memory.inspect()
        self.assertEqual(row['schema_version'],3)
        self.assertEqual(observed['tasks'][key(self.c.task_id)]['source_revision'],row['revision'])
        before=snapshot(self.base)
        self.assertEqual(self.c.review_requirement(_observation_only=True),self.c.requirement('develop'))
        self.c.status();self.assertEqual(snapshot(self.base),before)
        _,handoff=self.c.invocation('handoff')
        report=self.c.run(reviewed=handoff,authorized=True,operation='handoff')
        self.assertEqual(report['status'],'HANDED_OFF')
        self.assertEqual(len(self.requests),4)
        self.assertIsNone(self.c.memory.inspect()['state']['owner'])
