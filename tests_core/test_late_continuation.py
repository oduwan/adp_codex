"""Both late renewal positions with real M1/M2, controlled native/runtime ports."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.extend((str(Path(__file__).resolve().parents[1] / 'tests'),
                 str(Path(__file__).resolve().parents[1] / 'tests_m7')))
from adp.discovery_types import Issue
from adp.discovery_schema import digest, typed
from adp.cli import parser
from adp.errors import ADPError
import adp.personal_cli as personal_cli
from adp.personal_cli import run
from adp.personal_continuation import preview, apply
from adp.personal_product import PersonalProduct
from adp.personal_product_review import ProductCoordinator
from adp.personal_report import PersonalReport
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import LIMIT, load_state
from adp.personal_track import PersonalTrack
from adp.project_validation_types import EvidenceGate
from adp.schema import key
from personal_fixtures import NativePersonalReads
from personal_ci_diagnostic import stage1_operations
from test_personal_advance import AdvanceFixture
from test_personal_hotfix_lifecycle import LifecycleCLI


class LateResumeDiagnosticTests(LifecycleCLI, unittest.TestCase):
    def cli(self, family, verb, *options):
        f = self.f
        args = parser().parse_args([family, verb, *(["--personal"] if family == "codex" else []),
            "--repo", str(f.a), "--remote", "forge", "--directory", str(f.personal.directory), *options])
        return run(args, transport=f.transport, runtime=f.runtime, clock=lambda: f.now, publication_transport=f.http)

    def cold_resume(self, family, expected_status):
        f = self.f
        f.now = f.personal.plan["window"]["expires_at"] + 1
        self.reopen()
        proposed, code = self.cli(family, "status", "--for-operation", "resume", "--seconds", "3600")
        self.assertEqual((code, proposed["status"]), (0, "CONTINUATION_PROPOSED"), proposed["blockers"])
        granted, code = self.cli(family, "resume", "--authorize-execution", "--reviewed", proposed["approval"])
        self.assertEqual((code, granted["status"]), (0, "CONTINUATION_AUTHORIZED"), granted["blockers"])
        self.reopen()
        approval = granted["result"]["execution_preview"]["approval"]
        roster, role_usage = f.c.workers.records(), f.c.workers.role_usage()
        effects, mutations = deepcopy(f.http.effects), deepcopy(f.http.server.mutations)
        actions = f.c.memory.observation()["state"]["execution"]["actions"]
        clock = self.clock()
        captured = []
        retain = personal_cli._retain_measurements

        def observe(personal, capture, elapsed, *, command):
            captured.append((command, capture["roots_started"], tuple(
                (r["root"], r["name"], r["transport_calls"]) for r in capture["rows"])))
            return retain(personal, capture, elapsed, command=command)

        with (patch.object(personal_cli, "_retain_measurements", observe),
              patch.object(PersonalCoordinator, "_run", side_effect=AssertionError("No ordinary draft resume")),
              patch.object(f.runtime, "dispatch", side_effect=AssertionError("No new Worker")),
              patch.object(f.http, "request", wraps=f.http.request) as native,
              patch.object(f.transport, "get", wraps=f.transport.get) as discovery):
            resumed, code = self.cli(family, "resume", "--authorize-execution", "--reviewed", approval)
        self.assertEqual((code, resumed["status"]), (0, expected_status), resumed["blockers"])
        self.reopen()
        self.assertEqual(f.c.workers.records(), roster)
        self.assertEqual(f.c.workers.role_usage(), role_usage)
        self.assertEqual((f.http.effects, f.http.server.mutations), (effects, mutations))
        self.assertEqual(f.c.memory.observation()["state"]["execution"]["actions"], actions)
        settled_clock = self.clock()
        self.assertEqual(settled_clock["allowance_ms"], clock["allowance_ms"])
        self.assertEqual(settled_clock.get("reset"), clock.get("reset"))
        self.assertIsNone(settled_clock["open"])
        self.assertEqual(len(f.all_pulls), 1)

        self.assertEqual(len(captured), 1)
        command, last_ordinal, roots = captured[0]
        self.assertEqual(command, "resume")
        diagnostics = resumed["runtime_diagnostics"]
        charged = diagnostics["timing"]["observed_task_charge"]
        self.assertEqual(settled_clock["charged_ms"] - clock["charged_ms"],
            sum(sample["milliseconds"] for sample in charged.values()))
        if expected_status == "REPORT_PROPOSED":
            native.assert_not_called()
            discovery.assert_not_called()
            self.assertTrue(resumed["controller"]["proposal"])
            self.assertTrue(resumed["approval"])
            self.assertEqual(diagnostics["timing"]["completed_request_counts"]["transport_calls"], 0)
            self.assertEqual([(name, calls) for _, name, calls in roots],
                [("personal.continuation_admission", 0), ("product.report_preview", 0)])
            self.assertEqual([r["operation"] for r in diagnostics["timing"]["roots"]],
                ["personal.continuation_admission", "product.report_preview"])
            self.assertEqual(diagnostics["last_operation"]["name"], "product.report_preview")
            return

        self.assertFalse(resumed["controller"]["proposal"])
        self.assertEqual(resumed["controller"]["next_step"],
            "ASSESS_EXACT_MERGE" if expected_status == "PR_DRAFT" else "REVIEW_PROJECT_ACCEPTANCE")
        self.assertEqual(diagnostics["status"], "RETAINED")
        raw = (f.personal.state / "runtime-diagnostics.json").read_bytes()
        document = json.loads(raw)
        archive = f.personal.state / "runtime-diagnostics"
        files = list(archive.glob("*.json"))
        self.assertLessEqual(len(files), personal_cli.DIAGNOSTIC_RECORD_LIMIT)
        self.assertTrue(all(path.stat().st_size <= LIMIT for path in files))
        checksum = hashlib.sha256(raw).hexdigest()
        self.assertEqual(diagnostics["sha256"], checksum)
        self.assertEqual((archive / (checksum + ".json")).read_bytes(), raw)
        self.assertEqual((document["operations_dropped"], document["operation_summaries_dropped"]), (0, 0))
        ordinals = [ordinal for ordinal, _, _ in roots]
        for field in ("operations", "operation_summaries"):
            self.assertEqual([r["root"] for r in document[field]], ordinals)
        detail, summary = document["operations"][-1], document["operation_summaries"][-1]
        timing = diagnostics["timing"]["roots"][-1]
        ordinal, name, calls = roots[-1]
        self.assertEqual((ordinal, name), (last_ordinal, "product.resume_reviewed"))
        self.assertEqual((detail["root"], summary["root"], timing["ordinal"]), (ordinal,) * 3)
        self.assertEqual([detail["name"], summary["name"], diagnostics["last_operation"]["name"], timing["operation"]], [name] * 4)
        self.assertEqual([detail["transport_calls"], summary["transport_calls"],
            diagnostics["last_operation"]["transport_calls"], timing["transport_calls"]], [calls] * 4)
        for private in (str(f.base), "/repos/personal/project/", "PRIVATE_FIXTURE_CREDENTIAL", approval):
            self.assertNotIn(private.encode(), raw)
            self.assertNotIn(private, json.dumps(diagnostics))

    def resume_positions(self, family):
        self.reviewed()
        self.cold_resume(family, "PR_DRAFT")
        self.manual_merge()
        self.cold_resume(family, "MERGED_EXTERNALLY_VERIFIED")
        proposal = self.ok("completion-preview", status="COMPLETION_PROPOSED")
        self.ok("complete", "--reviewed", proposal["approval"], "--authorize-memory-write",
            "--confirm-project-acceptance", status="ACCEPTED_COMPLETION")
        self.reopen()
        self.cold_resume(family, "REPORT_PROPOSED")
        self.assertEqual(self.f.all_comments, [])

    def test_personal_cold_product_resumes_retain_the_original_diagnostic_root(self):
        """Personal resumes keep the Product root at both retained positions and reach REPORT."""
        self.resume_positions("personal")

    def test_codex_personal_cold_product_resumes_retain_the_original_diagnostic_root(self):
        """Codex Personal resumes keep the same Product root and the zero-read REPORT path."""
        self.resume_positions("codex")


class LateContinuationTests(AdvanceFixture):
    def reconnect(self):
        self.personal = load_state(self.personal.directory)
        self.c = ProductCoordinator(self.personal, self.transport, NativePersonalReads(self), runtime=self.runtime, clock=lambda: self.now)
        self.track = self.c.track
        self.product = PersonalProduct(self.c, transport=self.http)

    def usage(self):
        state = self.c.memory.inspect()['state']
        return {'assignments': state['assignment_sequence'], 'checks': self.c.record()['observations'],
            'counters': {k: v['counters'] for k, v in state['progress_guard']['requirements'].items()}}

    def renew(self, *, resume_status=None):
        self.now = self.personal.plan['window']['expires_at'] + 1
        before = self.c.memory.inspect()
        marker = self.c.memory.control / 'network-stop-controlled.json'
        marker.write_text('{}')
        try:
            with self.assertRaisesRegex(ADPError, 'confirmed transport stops'): preview(self.c, seconds=3600)
        finally: marker.unlink()  # Deliberately injected prerequisite restored; no unknown effect retried.
        proposal = preview(self.c, seconds=3600)
        self.assertEqual(self.c.memory.inspect(), before)
        with self.assertRaises(ADPError): apply(self.c, reviewed=proposal['approval'] + 'x', authorized=True, seconds=3600)
        result = apply(self.c, reviewed=proposal['approval'], authorized=True, seconds=3600)
        self.assertEqual((result['status'], result['execution']), ('CONTINUATION_AUTHORIZED', 'NOT_STARTED'))
        checkpoint = self.c.memory.inspect()['checkpoint']
        self.reconnect()
        retained = apply(self.c, reviewed=proposal['approval'], authorized=True, seconds=3600)
        self.assertEqual((retained['status'], retained['expires_at']), ('CONTINUATION_RETAINED', result['expires_at']))
        self.assertEqual(self.c.memory.inspect()['checkpoint'], checkpoint)
        if resume_status is not None:
            family = "codex" if resume_status == "REPORT_PROPOSED" else "personal"
            args = ["--repo", str(self.a), "--remote", "forge", "--directory", str(self.personal.directory)]
            if family == "codex":
                args.append("--personal")
            def command(verb, *options):
                return run(parser().parse_args([family, verb, *args, *options]), transport=self.transport,
                    ci_transport=NativePersonalReads(self), runtime=self.runtime, clock=lambda: self.now,
                    publication_transport=self.http)
            if "execution_preview" in result:
                self.assertEqual(retained["execution_preview"], result["execution_preview"])
                approval = retained["execution_preview"]["approval"]
            else:
                proposed, code = command("status", "--for-operation", "resume")
                self.assertEqual((code, proposed["status"]), (0, "PREVIEW"), proposed["blockers"])
                approval = proposed["approval"]
            with patch.object(PersonalCoordinator, "_run",
                    side_effect=AssertionError("Late resume must use the phase owner")) as local:
                resumed, code = command("resume", "--authorize-execution", "--reviewed", approval)
            local.assert_not_called()
            self.assertEqual((code, resumed["status"]), (0, resume_status), resumed["blockers"])
            if resume_status == "REPORT_PROPOSED":
                self.assertTrue(resumed["controller"]["proposal"])
                self.assertIsNotNone(resumed["approval"])
                identity = typed(Issue, self.personal.intent["original"]).identity
                self.assertEqual(resumed["result"]["completion"], digest(self.track.accepted(identity)))
            else:
                self.assertEqual(resumed["controller"]["next_step"], "REVIEW_PROJECT_ACCEPTANCE")
            self.reconnect()
        return proposal

    def closed_stage_refusals(self, required):
        flow = self.product
        before = self.c.memory.inspect(); effects = deepcopy(self.http.effects); requests = len(self.requests)
        intent, at = flow.settled_merge()
        action = before['state']['execution']['actions'][intent['action']]
        response = flow.journal._response_path(intent['action'])
        claim = flow.effect_binding(intent, action)[1]
        # Restore only deliberately injected fixture corruption, never repair
        # an unknown live effect or reset canonical accounting.
        for path in (response, claim):
            raw = path.read_bytes(); held = path.with_name(path.name + '.controlled-held')
            path.rename(held)
            try:
                with self.assertRaises((ADPError, OSError)): flow.settled_merge()
            finally: held.rename(path)
            wrong = json.loads(raw)
            if path == response:
                wrong['guard']['token'] = 'wrong-original-permit'
            else: wrong['generation'] += 1
            path.write_text(json.dumps(wrong))
            try:
                with self.assertRaises(ADPError): flow.settled_merge()
            finally: path.write_bytes(raw)
        raw = response.read_bytes(); wrong = json.loads(raw)
        wrong['stop'].update(confirmed=False, request_timely=False, operation_timely=False)
        response.write_text(json.dumps(wrong))
        try:
            with self.assertRaisesRegex(ADPError, 'response/stop/window'): flow.settled_merge()
        finally: response.write_bytes(raw)
        changed = deepcopy(before)
        changed['state']['execution']['actions'][intent['action']]['status'] = 'SUBMITTED'
        with self.assertRaisesRegex(ADPError, 'presence/source/review'): flow.settled_merge(_observed=changed)
        changed = deepcopy(before)
        changed['state']['progress_guard']['requirements'][intent['requirement']]['last']['observation']['outcome'] = 'UNKNOWN'
        with self.assertRaisesRegex(ADPError, 'accounting is unsettled'): flow.settled_merge(_observed=changed)
        wrong = deepcopy(intent); wrong['view']['validation'] = 'f' * 64
        with self.assertRaisesRegex(ADPError, 'CI selection/provenance'): flow.merge_ci(wrong, at)
        if required:
            wrong = deepcopy(flow.record()); wrong['gates'][-1].update(status='UNKNOWN', qualified=False)
            with patch.object(flow, 'record', return_value=wrong):
                with self.assertRaisesRegex(ADPError, 'not qualified'): flow.merge_ci(intent, at)
        self.assertEqual(self.c.memory.inspect(), before)
        self.assertEqual((len(self.requests), self.http.effects), (requests, effects))
        print('ACTUAL_CLOSED_STAGE_REFUSALS', json.dumps({'ci': required, 'source': self.c.revision(),
            'response_claim_missing_or_changed': True, 'unconfirmed_stop': True, 'unaccounted_or_unknown_merge': True,
            'changed_validation': True, 'unknown_required_ci': required, 'canonical_effects_requests_unchanged': True}), flush=True)

    def late_positions(self, required, *, composed=False):
        self.choices = replace(self.choices, github_ci=required)
        if required: self.capture_ci()
        choices = self.start()
        if not required: choices = replace(choices, operations=tuple(x for x in choices.operations if x != 'CI'))
        self.assertEqual(self.advance(choices)['status'], 'PRODUCT_REVIEWED')
        self.all_pulls[0]['draft'] = False  # Separate controlled project actor, never an engine operation.
        merged = self.advance(replace(choices, operations=('MERGE',), stop_after='MERGE', delegate_merge=True, accept_envelope=True))
        self.assertEqual(merged['status'], 'MERGED_DELEGATED_VERIFIED')
        self.product = self.c.product
        self.closed_stage_refusals(required)
        identity = typed(Issue, self.personal.intent['original']).identity
        workers = {p.name: p.read_bytes() for p in self.c.workers.directory.glob('*.json')}
        usage = self.usage(); gates = deepcopy(self.product.record()['gates']); effects = deepcopy(self.http.effects)
        product_bytes = self.product.path.read_bytes(); requests = len(self.requests); source = self.c.revision()
        path = self.track.completion_path(identity)
        self.assertTrue((self.personal.state / 'prepared-track.json').exists())
        self.assertFalse(path.exists())
        # A finite time-only window at settled MERGE must not requalify CI,
        # reopen the PR or consume another model context.
        first = self.renew(resume_status=None if composed else 'MERGED_DELEGATED_VERIFIED')
        self.assertEqual(self.usage(), usage)
        with (patch.object(self.runtime, 'dispatch', side_effect=AssertionError('No late Worker')),
              patch.object(PersonalProduct, 'observe_ci', side_effect=AssertionError('No repeated settled CI'))):
            if composed:
                completion = replace(choices, operations=('COMPLETE',), stop_after='COMPLETE')
                waiting = self.advance(completion)
                self.assertEqual(waiting['status'], 'AWAITING_ACCEPTANCE')
                self.assertEqual(waiting['next_decision'], 'REVIEW_PROJECT_ACCEPTANCE')
                self.assertFalse(path.exists())
            # The direct lane sets up the late REPORT checks independently of #191.
            proposal = self.track.completion_preview(self.c.product)
            self.assertEqual(proposal['status'], 'COMPLETION_PROPOSED')
            self.assertFalse(path.exists())
            if required and not composed:
                gate = typed(EvidenceGate, self.c.product.record()['gates'][-1]['gate'])
                ci_path = self.personal.state / 'product-checks' / (digest(gate.request) + '.json')
                held = ci_path.with_suffix('.controlled-held')
                reconstruct = PersonalTrack._completion_preview
                def missing_at_write(track, product):
                    verified = reconstruct(track, product)
                    ci_path.rename(held)
                    return verified
                with patch.object(PersonalTrack, '_completion_preview', missing_at_write):
                    try:
                        with self.assertRaises((ADPError, OSError)):
                            self.track.complete(self.c.product, reviewed=proposal['approval'], authorized=True,
                                confirm_acceptance=True)
                    finally:
                        self.assertTrue(held.exists(), 'Reached the write after valid CI reconstruction')
                        held.rename(ci_path)
                self.assertFalse(path.exists())
                self.assertEqual((self.usage(), self.http.effects, len(self.requests)), (usage, effects, requests))
            if composed:
                self.assertEqual(waiting['result']['approval'], proposal['approval'])
                confirmed = replace(completion, confirm_acceptance=True, completion_reviewed=proposal['approval'])
                accepted = self.advance(confirmed)
                self.assertEqual(accepted['status'], 'ACCEPTED_COMPLETION')
            else:
                with self.assertRaises(ADPError):
                    self.track.complete(self.c.product, reviewed=proposal['approval'], authorized=True, confirm_acceptance=False)
                self.assertFalse(path.exists())
                accepted = self.track.complete(self.c.product, reviewed=proposal['approval'], authorized=True, confirm_acceptance=True)
            receipt_bytes = path.read_bytes(); receipt = json.loads(receipt_bytes)
            self.assertEqual(receipt['ci']['status'], 'PASS' if required else 'NOT_REQUIRED')
            clock = deepcopy(self.c.memory.observation()['tasks'][key(self.c.task_id)].get('execution_clock'))
            self.reconnect()
            if composed:
                replay = self.advance(confirmed)
                self.assertEqual((replay['status'], replay['result']), ('ACCEPTED_COMPLETION', receipt))
            else:
                self.assertEqual(accepted, receipt)
                self.assertEqual(self.track.complete(self.c.product, reviewed=proposal['approval'], authorized=True,
                    confirm_acceptance=True), receipt)
            self.assertEqual(path.read_bytes(), receipt_bytes)
            self.assertEqual(self.c.memory.observation()['tasks'][key(self.c.task_id)].get('execution_clock'), clock)
            self.assertEqual(self.usage(), usage)
            self.assertEqual(self.http.effects, effects)
            self.assertFalse(self.all_comments)
            self.assertFalse((self.personal.state / 'report.json').exists())
            # A second time-only window at accepted completion must authenticate
            # the ORIGINAL acceptance checkpoint/grant, not today's timestamp.
            second = self.renew(resume_status='REPORT_PROPOSED')
            self.assertEqual(self.usage(), usage)
            self.assertEqual(self.track.accepted(identity, transport=self.http, runtime=self.runtime), receipt)
            report = replace(choices, operations=('REPORT',), stop_after='REPORT')
            qualify = PersonalReport.qualifications
            def qualified_report(flow, provider, plan):
                if required:
                    with self.assertRaisesRegex(ADPError, 'explicit REPORT check constraint'):
                        qualify(flow, provider, replace(plan, required_checks=('explicit-report-check',)))
                value = qualify(flow, provider, plan)
                if required:
                    self.assertEqual(value.checks, ())
                    self.assertEqual(len(value.reviews), 1)
                    self.assertEqual(value.reviews[0].revision, receipt['source'])
                    print('ACTUAL_ACCEPTED_REPORT_QUALIFICATION', json.dumps({'required_current_checks': list(plan.required_checks),
                        'historical_ci': receipt['ci']['status'], 'review_principal': value.reviews[0].reviewer,
                        'current_report_view': flow.active['view']['completion'], 'explicit_constraint_refused': True}), flush=True)
                return value
            with patch.object(PersonalReport, 'qualifications', qualified_report):
                result = self.advance(report)
            self.assertEqual(result['status'], 'REPORTED')
            count = len(self.all_comments)
            self.assertEqual(self.advance(report)['status'], 'REPORTED')
            self.assertEqual(len(self.all_comments), count)
            self.assertEqual(path.read_bytes(), receipt_bytes)
            self.assertEqual(self.track.accepted(identity, transport=self.http, runtime=self.runtime), receipt)
            # The next native base remains a separate operator prerequisite.
            next_choice = replace(report, operations=('NEXT',), stop_after='NEXT', next_choices=self.next_choices(2))
            before = self.c.memory.inspect()
            with self.assertRaisesRegex(ADPError, 'Synchronize'): self.advance(next_choice)
            self.assertEqual(self.c.memory.inspect(), before)
        self.assertEqual(len(self.requests), requests)
        self.assertEqual(self.c.revision(), source)
        self.assertEqual({p.name: p.read_bytes() for p in self.c.workers.directory.glob('*.json')}, workers)
        self.assertEqual(self.c.product.record()['gates'], gates)
        self.assertEqual(self.product.path.read_bytes(), product_bytes)
        self.assertEqual(len(self.http.effects), len(effects) + 1)
        self.assertEqual(self.http.effects[-1][0], 'POST')
        self.assertEqual(self.c.record()['observations'], usage['checks'])
        print('ACTUAL_LATE_CONTINUATION', json.dumps({'ci': required, 'source': source, 'merge': receipt['merge'],
            'workers': requests, 'old_usage': usage, 'final_usage': self.usage(), 'acceptance_checkpoint': receipt['checkpoint'],
            'grant1': first['approval'], 'grant2': second['approval'], 'report_count': count,
            'result': 'BOTH_LATE_POSITIONS_COMPLETED'}, sort_keys=True), flush=True)

    @stage1_operations
    def test_optional_ci_both_late_positions_and_exact_report(self): self.late_positions(False)

    @stage1_operations
    def test_required_ci_both_late_positions_and_exact_report(self): self.late_positions(True)

    @stage1_operations
    def test_optional_ci_composed_late_completion_and_report(self): self.late_positions(False, composed=True)

    @stage1_operations
    def test_required_ci_composed_late_completion_and_report(self): self.late_positions(True, composed=True)

    def test_completion_binds_verified_absence_under_required_ci(self):
        from adp.personal_storage import approval, create_private, persist_intent
        from adp.schema import encode
        from adp.storage import atomic

        enroll = self.enroll
        plan = self.plan
        def enroll_retained_absence(ci_transport=None):
            self.choices = replace(self.choices, checks=(), accept_native_job_records=False)
            prepared, original, docs = plan(ci_transport=ci_transport)
            self.assertTrue(all(rule['rules'] == 'OBSERVED' and not rule['required_check_contexts']
                for rule in prepared['branch_rules']))
            # Track requires fresh isolated features. A retained UNKNOWN plan
            # can reach verified absence through its exact human interpretation
            # and independent Product review of the observed empty policy.
            prepared['check_requirements'] = 'UNKNOWN'
            token = approval(prepared)
            directory, marker = (Path(prepared['effects'][k]) for k in ('directory', 'marker'))
            create_private(marker.parent)
            atomic(marker, encode({'schema_version': 1, 'directory': str(directory), 'approval': token}), replace=False)
            persist_intent(directory, prepared, original, docs)
            with patch.object(self, 'plan', side_effect=lambda **options: plan(approved=token, **options)):
                return enroll(ci_transport)

        with patch.object(self, 'enroll', enroll_retained_absence):
            choices = self.start((1,))
        self.assertEqual(self.personal.plan['check_requirements'], 'UNKNOWN')
        choices = replace(choices, confirm_no_checks=True)
        self.assertEqual(self.advance(choices)['status'], 'PRODUCT_REVIEWED')
        self.all_pulls[0]['draft'] = False
        merged = self.advance(replace(choices, operations=('MERGE',), stop_after='MERGE',
            delegate_merge=True, accept_envelope=True))
        self.assertEqual(merged['status'], 'MERGED_DELEGATED_VERIFIED')
        product = self.c.product
        proposal = self.track.completion_preview(product)
        receipt = self.track.complete(product, reviewed=proposal['approval'], authorized=True, confirm_acceptance=True)
        self.assertEqual(receipt['ci']['status'], 'NOT_REQUIRED')
        self.assertTrue(receipt['ci']['verified_absence'])
        self.assertFalse(receipt['ci']['qualified'])
        self.assertEqual(receipt['ci']['interpretation'], 'EXACT_OPERATOR_INTERPRETATION_PENDING_INDEPENDENT_PRODUCT_REVIEW')
        self.assertEqual(receipt['ci']['revision'], receipt['source'])
        self.assertEqual([method for method, _, _ in self.http.effects], ['POST', 'PUT'])
        self.assertEqual(self.all_comments, [])

    def test_completion_refuses_released_owner_and_new_generation(self):
        from adp.execution_memory import invocation_lock

        self.choices = replace(self.choices, github_ci=False)
        choices = self.start((1,))
        choices = replace(choices, operations=tuple(x for x in choices.operations if x != 'CI'))
        self.assertEqual(self.advance(choices)['status'], 'PRODUCT_REVIEWED')
        self.all_pulls[0]['draft'] = False
        merged = self.advance(replace(choices, operations=('MERGE',), stop_after='MERGE',
            delegate_merge=True, accept_envelope=True))
        self.assertEqual(merged['status'], 'MERGED_DELEGATED_VERIFIED')
        product = self.c.product
        proposal = self.track.completion_preview(product)
        path = self.track.completion_path(typed(Issue, self.personal.intent['original']).identity)
        memory = self.personal.memory()
        canonical = memory.observation()['state']
        generation = canonical['generation']
        worker_files = {p.name: p.read_bytes() for p in self.c.workers.directory.glob('*.json')}
        effects = deepcopy(self.http.effects)

        def apply_exact():
            return self.track.complete(product, reviewed=proposal['approval'], authorized=True, confirm_acceptance=True)

        with invocation_lock(memory.control, memory=memory):
            released = memory.handoff()
        self.assertIsNone(released['state']['owner'])
        self.assertEqual(released['state']['generation'], generation)
        with self.assertRaisesRegex(ADPError, 'owner'):
            apply_exact()
        self.assertFalse(path.exists())
        with invocation_lock(memory.control, memory=memory):
            replacement = memory.claim('controlled replacement owner')
        self.assertTrue(replacement['local_owner'])
        self.assertEqual(replacement['state']['generation'], generation + 1)
        with self.assertRaisesRegex(ADPError, 'generation'):
            apply_exact()
        self.assertFalse(path.exists())
        self.assertEqual({p.name: p.read_bytes() for p in self.c.workers.directory.glob('*.json')}, worker_files)
        self.assertEqual(replacement['state']['assignment_sequence'], canonical['assignment_sequence'])
        self.assertEqual((self.http.effects, self.all_comments), (effects, []))

if __name__ == '__main__': unittest.main()
