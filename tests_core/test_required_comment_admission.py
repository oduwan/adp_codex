"""Actual current admission refuses later known governing-comment drift."""
from copy import deepcopy
from unittest.mock import patch

from adp.discovery_github import Response
from adp.personal_storage import PersonalBlocked
from personal_fixtures import PersonalFixture
import test_personal_execution as execution


class RequiredCommentAdmissionTests(PersonalFixture):
    enroll = execution.PersonalExecutionTests.enroll
    dispatch = execution.PersonalExecutionTests.dispatch

    def test_native_timeline_comment_drift_refuses_before_assignment(self):
        reference = 'https://github.com/' + self.name + '/issues/1#issuecomment-99'
        self.transport.api.responses[self.prefix + '/issues/1'].body['body'] += '\nDecision: ' + reference
        comment = {'id': 99, 'node_id': 'IC-99', 'body': 'Acceptance v1',
            'user': {'node_id': 'U-project'}, 'updated_at': 'then', 'html_url': reference,
            'issue_url': 'https://api.github.com' + self.prefix + '/issues/1',
            'url': 'https://api.github.com' + self.prefix + '/issues/comments/99'}
        self.transport.api.responses[self.prefix + '/issues/1/comments?per_page=100&page=1'] = Response(200, [comment])
        self.enroll()
        later = {**deepcopy(comment), 'event': 'commented', 'body': 'Acceptance v2'}
        self.transport.api.responses[self.prefix + '/issues/1/timeline?per_page=100&page=1'] = Response(200, [later])
        _, reviewed = self.c.invocation()
        with patch.object(self.runtime, 'dispatch', side_effect=AssertionError('Stale comment reached dispatch')) as dispatched:
            with self.assertRaises(PersonalBlocked) as refused:
                self.c.run(reviewed=reviewed, authorized=True)
        self.assertEqual(refused.exception.reason, 'REQUIRED_TASK_OBSERVATION_INCOMPLETE')
        dispatched.assert_not_called()
        self.assertEqual(self.requests, [])
        self.assertEqual(self.c.workers.records(), [])

    def test_equivalent_current_comment_observation_consumes_no_attempt(self):
        reference = 'https://github.com/' + self.name + '/issues/1#issuecomment-99'
        self.transport.api.responses[self.prefix + '/issues/1'].body['body'] += '\nDecision: ' + reference
        comment = {'id':99, 'body':'Acceptance v1', 'user':{'id':8}, 'updated_at':'then', 'html_url':reference,
            'issue_url':'https://api.github.com' + self.prefix + '/issues/1',
            'url':'https://api.github.com' + self.prefix + '/issues/comments/99'}
        self.transport.api.responses[self.prefix + '/issues/1/comments?per_page=100&page=1'] = Response(200,[comment])
        self.enroll()
        before = self.c.memory.inspect()
        self.transport.api.responses[self.prefix + '/issues/1/timeline?per_page=100&page=1'] = Response(200,[
            {**comment,'event':'commented','updated_at':'later'}])
        self.c.fresh()
        self.assertEqual(self.c.memory.inspect(),before)
        self.assertEqual(self.c.workers.records(),[])
        self.assertEqual(self.requests,[])
