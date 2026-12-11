"""Focused receipt comparisons reuse M4 fixtures; no publication or worker."""
from types import SimpleNamespace

from adp.discovery_github import Response
from adp.errors import ADPError
from adp.personal_publication import read_originals, PersonalPublication
from adp.runtime_limits import DEFAULTS
from personal_fixtures import PersonalFixture
from discovery_fixtures import issue


class PersonalPublicationObservationTests(PersonalFixture):
    def validated_baseline(self):
        transport = self.transport
        observation, _ = self.observe()
        selected = next(i for i in observation.snapshot.issues if i.number == 1)
        pub = PersonalPublication.__new__(PersonalPublication)
        pub.personal = SimpleNamespace(repository_id=self.rid, plan={"issue": 1, "repository": {"name": self.name}})
        pub.target = SimpleNamespace(api=self.prefix)
        pub.read, pub.clock = transport, lambda: self.now
        pub.service = SimpleNamespace(limits=DEFAULTS)
        baseline = pub.current_original()
        self.assertEqual(baseline[selected.url]["contract"], selected.revision)
        return pub, baseline

    def test_targeted_receipts_are_the_actual_validated_original_and_detect_changes(self):
        pub, baseline = self.validated_baseline()
        self.assertEqual(pub.current_original(), baseline)
        base = self.prefix + "/issues/1"
        for path, changed in ((base, {**self.transport.api.responses[base].body, "body": "Unapproved scope; same timestamp"}),
                (base + "/dependencies/blocked_by?per_page=100&page=1", [issue(3, name=self.name)])):
            original = self.transport.api.responses[path]
            self.transport.api.responses[path] = Response(200, changed)
            with self.subTest(path=path):
                self.assertNotEqual(pub.current_original(), baseline)
            self.transport.api.responses[path] = original

    def test_incidental_comment_and_timeline_churn_preserve_work_and_read_count(self):
        pub, baseline = self.validated_baseline()
        base = self.prefix + "/issues/1"
        self.transport.api.responses[base + "/comments?per_page=100&page=1"] = Response(200,
            [{"id": 90, "body": "Ordinary discussion", "updated_at": "2026-11-09T08:00:00Z",
              "user": {"id": 71, "node_id": "U-author"}}])
        self.transport.api.responses[base + "/timeline?per_page=100&page=1"] = Response(200, [{"event": "commented", "timestamp": "new"}])
        start = len(self.transport.calls)
        self.assertEqual(pub.current_original(), baseline)
        self.assertEqual(len(self.transport.calls) - start, 6)

    def test_targeted_partial_forbidden_conflicting_and_unstable_records_fail_closed(self):
        pub, _ = self.validated_baseline()
        base = self.prefix + "/issues/1"
        route = base + "/comments?per_page=100&page=1"
        original = self.transport.api.responses[route]
        for response in (Response(403, None), Response(200, [], (("link", "malformed"),)),
                         Response(200, [], (("link", ""), ("Link", "")))):
            self.transport.api.responses[route] = response
            with self.subTest(response=response), self.assertRaises(ADPError):
                pub.current_original()
        self.transport.api.responses[route] = original
        for endpoint, malformed in (("comments", {"id": False}),
                ("dependencies/blocked_by", {"id": 91, "number": 3}),
                ("sub_issues", {"id": 92, "number": 2}),
                ("timeline", {"event": "cross-referenced", "source": {}})):
            path = base + "/" + endpoint + "?per_page=100&page=1"
            before = self.transport.api.responses[path]
            self.transport.api.responses[path] = Response(200, [malformed])
            with self.subTest(endpoint=endpoint), self.assertRaises(ADPError):pub.current_original()
            self.transport.api.responses[path] = before
        first = self.transport.api.responses[base]
        second = Response(200, {**first.body, "body": "Changed between reads"})
        self.transport.api.responses[base] = (first, second)
        with self.assertRaises(ADPError):
            pub.current_original()
