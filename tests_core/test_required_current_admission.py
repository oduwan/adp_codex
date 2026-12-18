"""Known stale required source cannot enter actual current Worker admission."""
from copy import deepcopy
from unittest.mock import patch

from adp.discovery_github import Response
from adp.guard_types import Outcome
from adp.personal_storage import PersonalBlocked
from personal_fixtures import PersonalFixture
import test_result_projection as projection


class RequiredAdmissionTests(PersonalFixture):
    enroll = projection.ResultProjectionTests.enroll
    dispatch = projection.ResultProjectionTests.dispatch

    def test_known_governing_drift_refuses_run_before_any_worker_assignment(self):
        self.purpose, self.outcome = 'develop', Outcome.PASS
        self.transport.api.responses[self.prefix + '/issues/1'].body['body'] += (
            '\nArchitecture: https://github.com/' + self.name + '/issues/2')
        self.enroll()
        original = self.transport.get
        calls = 0
        inventory = self.prefix + '/issues?state=all&sort=created&direction=asc&per_page=100&page=1'
        def get(path):
            nonlocal calls
            response = original(path)
            if path == inventory:
                calls += 1
                if calls % 2 == 0:
                    rows = deepcopy(response.body)
                    rows[1]['body'] += ' New governing acceptance.'
                    return Response(200, rows)
            return response
        self.transport.get = get
        _, token = self.c.invocation()
        with patch.object(self.runtime, 'dispatch', side_effect=AssertionError('Known stale input reached dispatch')) as dispatch:
            with self.assertRaises(PersonalBlocked) as refused:
                self.c.run(reviewed=token, authorized=True)
        self.assertEqual(refused.exception.reason, 'REQUIRED_TASK_OBSERVATION_INCOMPLETE')
        dispatch.assert_not_called()
        self.assertEqual(self.c.workers.records(), [])
        self.assertTrue(all(not t['assignments'] for t in self.c.memory.inspect()['tasks'].values()))
