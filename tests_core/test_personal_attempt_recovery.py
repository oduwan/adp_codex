"""Controlled participants through actual personal authority/runtime/receipts."""
from dataclasses import replace
from pathlib import Path
import json
import unittest
from unittest.mock import patch

from adp.codex_runtime import CodexExecRuntime
from adp.errors import ADPError
from adp.execution_types import RuntimeStatus
from adp.execution_memory import invocation_lock
from adp.personal_enrollment import apply_personal
from adp.personal_runner import PersonalCoordinator
from adp.personal_storage import PersonalBlocked, approval
from adp.schema import key
from adp.discovery_schema import typed
from adp.guard_types import Permit
from adp.schema import encode
from adp.storage import atomic, temporary_slot
import personal_fixtures as fixtures


class PersonalAttemptRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.PersonalFixture("runTest")
        self.f.setUp(); self.addCleanup(self.f.doCleanups)
        choices = replace(self.f.choices, github_ci=False, recoverable_execution=True)
        plan, original, docs = self.f.plan(choices=choices)
        self.personal = apply_personal(plan, original, docs, approved=approval(plan), authorized=True,
            transport=self.f.transport, clock=lambda: self.f.now)
        self.command = self.f.base / "controlled-codex"
        self.participant()
        self.runtime = CodexExecRuntime(self.personal.state / "runtime", executable=str(self.command))
        self.c = PersonalCoordinator(self.personal, self.f.transport, None, runtime=self.runtime, clock=lambda: self.f.now)

    def participant(self, *, fail_developer=False, reject_developer=False):
        self.command.write_text("#!/usr/bin/env python3\nimport sys,json,os\nfrom pathlib import Path\n"
            "if '--version' in sys.argv:print('controlled-participant');sys.exit(0)\n"
            "if '--help' in sys.argv:print('--json --output-schema --ephemeral --ignore-user-config --sandbox');sys.exit(0)\n"
            "context=json.loads(sys.stdin.read().split('\\n',1)[1]);purpose=context['purpose']\n"
            "print(json.dumps({'type':'thread.started','thread_id':'controlled:'+str(os.getpid())}),flush=True)\n"
            "root=Path(sys.argv[sys.argv.index('-C')+1])\n"
            "if purpose=='develop':\n (root/'product').write_text(" + repr("retained partial output\n" if fail_developer else "original ticket implemented\n") + ")\n"
            + (" if True:sys.exit(7)\n" if fail_developer else "")
            + "summary='Controlled independent inspection of actual supplied original and source'\n"
            "if purpose=='develop':summary=json.dumps({'change':'Controlled admitted edit','checks':[{'command':'controlled-local-check','outcome':'PASS','result':'Controlled participant fixture'}],'limitations':'Synthetic participant, not live model qualification'})\n"
            "result={'outcome':'PASS','approved':purpose!='develop','criteria':[] if purpose=='develop' else [purpose],'summary':summary,'forensic':None}\n"
            + ("if purpose=='develop':result.update(outcome='FAIL',summary='Controlled genuine failed local evaluation')\n" if reject_developer else "")
            +
            "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':json.dumps(result)}}),flush=True)\n"
            "print(json.dumps({'type':'turn.completed'}),flush=True)\n")
        self.command.chmod(0o700)

    def run_personal(self):
        _, reviewed = self.c.invocation("resume")
        return self.c.run(reviewed=reviewed, authorized=True, operation="resume")

    def test_native_ordinary_worker_results_use_factual_settlement_and_current_acceptance(self):
        result = self.run_personal()
        self.assertEqual(result["status"], "LOCAL_DRAFT_CODE_REVIEWED")
        rows = self.c.workers.records()
        self.assertEqual([r["purpose"] for r in sorted(rows, key=lambda r:r["attempt"]["facts"]["observed_at"])].count("develop"), 1)
        self.assertEqual(len(rows), 4)
        self.assertEqual({r["purpose"] for r in rows}, {"original", "develop", "candidate", "code"})
        self.assertTrue(all(r["phase"] == "ACCOUNTED" and r["attempt"]["facts"]["dispatch"] == "DISPATCHED" for r in rows))
        self.assertEqual(len({r["observation"]["context_id"] for r in rows}), 4)
        state = self.c.memory.observation()
        task = state["tasks"][key(self.c.task_id)]
        self.assertEqual(task["execution_clock"]["allowance_ms"], 1800000)
        self.assertIsNone(task["execution_clock"]["open"])
        status = self.c.status()
        self.assertEqual(status["task_charge"]["interval"], "NO_OPEN_INTERVAL")
        self.assertEqual(status["task_charge"]["last_basis"], "MONOTONIC")
        self.assertEqual(status["task_charge"]["committed_ms"], task["execution_clock"]["charged_ms"])

    def test_stopped_developer_failure_retains_owned_output_without_product_failure(self):
        self.participant(fail_developer=True)
        with self.assertRaises(PersonalBlocked) as stopped:self.run_personal()
        self.assertEqual(stopped.exception.reason, "WORKER_INFRASTRUCTURE_SETTLED")
        rows = self.c.workers.records()
        failed = [r for r in rows if r["purpose"] == "develop"]
        self.assertEqual(len(failed), 1)
        row = failed[0]
        self.assertEqual(row["phase"], "SETTLED")
        self.assertTrue(self.c.workers.settled(row))
        self.assertIsNone(row["attempt"]["facts"]["verdict"])
        self.assertEqual((self.personal.feature / "product").read_text(), "retained partial output\n")
        item = self.c.guard._snapshot(self.c.task_id, row["requirement"])[2]
        self.assertEqual(set(item["counters"].values()), {0})
        self.assertEqual(item["last"]["settlement"]["lineage"]["ordinal"], 1)

    def test_retained_partial_output_with_user_edit_refuses_replacement(self):
        self.participant(fail_developer=True)
        with self.assertRaises(PersonalBlocked):self.run_personal()
        (self.personal.feature / "product").write_text("subsequent user edit\n")
        self.participant()
        before = len(self.c.workers.records())
        with self.assertRaisesRegex(ADPError, "never overwrite user edits"):self.run_personal()
        self.assertEqual(len(self.c.workers.records()), before)
        self.assertEqual((self.personal.feature / "product").read_text(), "subsequent user edit\n")

    def test_one_successor_preserves_scope_and_failed_predecessor_charges(self):
        self.participant(fail_developer=True)
        with self.assertRaises(PersonalBlocked):self.run_personal()
        before = self.c.workers.records()
        failed = next(r for r in before if r["purpose"] == "develop")
        scope = next(r for r in before if r["purpose"] == "original")
        self.participant()
        result = self.run_personal()
        self.assertEqual(result["status"], "LOCAL_DRAFT_CODE_REVIEWED")
        rows = self.c.workers.records()
        self.assertEqual(len(rows), 5)
        self.assertEqual(self.c.worker(scope["request"]["id"]), scope)
        self.assertEqual(self.c.worker(failed["request"]["id"]), failed)
        self.assertTrue(self.c.workers.settled(failed))
        children = [r for r in rows if r.get("attempt", {}).get("predecessor") == failed["request"]["id"]]
        self.assertEqual(len(children), 1)
        self.assertEqual(children[0]["attempt"]["facts"]["predecessor"], failed["permit"]["token"])
        self.assertEqual(children[0]["phase"], "ACCOUNTED")
        self.assertEqual(len([r for r in rows if r["purpose"] == "develop"]), 2)
        item = self.c.guard._snapshot(self.c.task_id, failed["requirement"])[2]
        self.assertEqual(item["resources"]["schema_version"], 2)
        self.assertEqual(item["last"]["settlement"]["lineage"]["ordinal"], 1)  # Code's distinct step.
        self.assertEqual(children[0]["attempt"]["facts"]["logical_step"], failed["attempt"]["facts"]["logical_step"])
        self.assertEqual(sum(self.runtime._stop_receipt(r["request"]["id"], self.runtime._read(r["request"]["id"]))["capture"]["cli_started"] for r in rows), 5)

    def test_genuine_replacement_workers_exhaust_original_role_allowance(self):
        self.participant(fail_developer=True)
        for _ in range(2):
            with self.assertRaises(PersonalBlocked) as stopped:self.run_personal()
            self.assertEqual(stopped.exception.reason, "WORKER_INFRASTRUCTURE_SETTLED")
        before = self.c.workers.records()
        with self.assertRaises(PersonalBlocked) as exhausted:self.run_personal()
        self.assertEqual(exhausted.exception.reason, "PERSONAL_ROLE_BUDGET_EXHAUSTED")
        self.assertEqual(self.c.workers.records(), before)
        self.assertEqual(len([r for r in before if r["purpose"] == "develop"]), 2)

    def test_authentic_scope_accounting_after_old_utc_reservation_keeps_progress(self):
        native_wait = self.runtime.wait
        calls = []
        def late_parent(identifier):
            observed = native_wait(identifier)
            calls.append(identifier)
            if len(calls) == 1:self.f.now += 301
            return observed
        with patch.object(self.runtime, "wait", side_effect=late_parent):
            result = self.run_personal()
        self.assertEqual(result["status"], "LOCAL_DRAFT_CODE_REVIEWED")
        rows = self.c.workers.records()
        scope = next(r for r in rows if r["purpose"] == "original")
        item = self.c.guard._snapshot(self.c.task_id, scope["requirement"])[2]
        self.assertTrue(item["last"]["settlement"]["accounting_after_reservation_utc"])
        self.assertTrue(item["last"]["settlement"]["accepted"])
        self.assertFalse(item["last"]["settlement"]["stop_observed_after_dispatch_limit"])
        self.assertEqual(len(calls), 4)
        self.assertEqual(len(rows), 4)

    def interrupt_after_failed_canonical_settlement(self):
        native_settle = self.c.guard.settle
        def interrupted(task, requirement, permit, facts, proof):
            result = native_settle(task, requirement, permit, facts, proof)
            if facts["outcome"] == "ERROR":raise OSError("Controlled crash after failed canonical settlement")
            return result
        self.participant(fail_developer=True)
        with patch.object(self.c.guard, "settle", side_effect=interrupted), self.assertRaises(OSError):self.run_personal()
        row = next(r for r in self.c.workers.records() if r["purpose"] == "develop")
        self.assertEqual(row["phase"], "SUBMITTED")
        self.assertIsNotNone(row["attempt"]["facts"])
        self.assertIsNone(self.c.guard._snapshot(self.c.task_id, row["requirement"])[2]["active"])
        return row

    def test_cold_settlement_finishes_after_user_edit_without_replacement(self):
        before = self.interrupt_after_failed_canonical_settlement()
        (self.personal.feature / "product").write_text("subsequent user edit\n")
        self.participant()
        self.runtime = CodexExecRuntime(self.personal.state / "runtime", executable=str(self.command))
        self.c = PersonalCoordinator(self.personal, self.f.transport, None, runtime=self.runtime, clock=lambda:self.f.now)
        with self.assertRaisesRegex(ADPError, "never overwrite user edits"):self.run_personal()
        row = self.c.worker(before["request"]["id"])
        self.assertEqual(row["phase"], "SETTLED")
        self.assertEqual(row["attempt"]["facts"], before["attempt"]["facts"])
        self.assertTrue(self.c.workers.settled(row))
        self.assertEqual(len(self.c.workers.records()), 2)
        self.assertEqual((self.personal.feature / "product").read_text(), "subsequent user edit\n")

    def test_late_factual_settlement_does_not_restore_consumed_dispatch_authority(self):
        before = self.interrupt_after_failed_canonical_settlement()
        self.f.now = self.personal.plan["window"]["expires_at"] + 100
        with patch.object(self.runtime, "dispatch", side_effect=AssertionError("No factual Worker dispatch")):
            with invocation_lock(self.c.memory.control, memory=self.c.memory):
                row = self.c.workers.settle_failure(before)
        self.assertEqual(row["phase"], "SETTLED")
        self.assertEqual(row["attempt"]["facts"], before["attempt"]["facts"])
        self.assertTrue(self.c.workers.settled(row))
        self.assertEqual(len(self.c.workers.records()), 2)
        with self.assertRaisesRegex(ADPError, "stale or already terminal"):
            self.c.guard.bind_dispatch_clock(self.c.task_id, row["requirement"], typed(Permit, row["permit"]), "WORKER", 300, None)

    def test_authentic_failed_evaluation_keeps_semantic_charges_and_cannot_infrastructure_retry(self):
        self.participant(reject_developer=True)
        self.run_personal()
        rows = [r for r in self.c.workers.records() if r["purpose"] == "develop"]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["phase"] == "ACCOUNTED" and r["attempt"]["facts"]["verdict"] == "FAIL" for r in rows))
        self.assertTrue(all(not self.c.guard.retryable(r["attempt"]["facts"]) for r in rows))
        item = self.c.guard._snapshot(self.c.task_id, rows[0]["requirement"])[2]
        self.assertEqual(item["counters"]["failures"], 2)
        self.assertEqual(item["counters"]["reviews"], 2)
        self.assertEqual(item["counters"]["corrections"], 1)
        self.assertEqual(len(item["resources"]["roots"]), 2)  # Two semantic evaluations, one physical attempt each.

    def conflicting_failed_delivery(self, *, interrupted):
        self.participant(fail_developer=True)
        with self.assertRaises(PersonalBlocked):self.run_personal()
        row = next(r for r in self.c.workers.records() if r["purpose"] == "develop")
        path = self.c.memory.inbox / (key(row["assignment"]["assignment_id"]) + ".json")
        if interrupted:path = temporary_slot(path)
        claim = {"schema_version": 1, **row["assignment"], "result": {"outcome": "UNKNOWN",
            "summary": "Controlled late contradictory delivery claim", "evidence": ["fixture:late-inbox"]}}
        atomic(path, encode(claim))
        self.participant()
        with self.assertRaises(PersonalBlocked) as blocked:self.c.workers.fence()
        self.assertEqual(blocked.exception.reason, "WORKER_DELIVERY_RECONCILIATION_REQUIRED")
        if interrupted:
            with self.assertRaisesRegex(ADPError, "original synchronized M1 owner"):self.run_personal()
        else:
            with self.assertRaises(PersonalBlocked) as outer:self.run_personal()
            self.assertEqual(outer.exception.reason, "WORKER_DELIVERY_RECONCILIATION_REQUIRED")
        self.assertEqual(len(self.c.workers.records()), 2)
        self.assertEqual(path.read_bytes(), encode(claim))

    def test_exact_late_delivery_blocks_settled_failed_predecessor_successor(self):
        self.conflicting_failed_delivery(interrupted=False)

    def test_interrupted_delivery_slot_blocks_settled_failed_predecessor_successor(self):
        self.conflicting_failed_delivery(interrupted=True)

    def test_positive_scope_nonlaunch_keeps_reservation_charge_and_one_real_role_slot(self):
        native_prepare = self.runtime.prepare_dispatch
        capabilities = []
        def interrupted(request, bound, **kwargs):
            capabilities.append((request, bound, native_prepare(request, bound, **kwargs)))
            raise OSError("Controlled parent crash after durable native preparation")
        with patch.object(self.runtime, "prepare_dispatch", side_effect=interrupted), self.assertRaises(OSError):self.run_personal()
        self.assertEqual(len(capabilities), 1)
        original_request, original_bound, old_capability = capabilities[0]
        with self.assertRaises(PersonalBlocked) as settled:self.run_personal()
        self.assertEqual(settled.exception.reason, "WORKER_NONLAUNCH_SETTLED")
        failed = self.c.worker(original_request.id)
        self.assertEqual(failed["phase"], "SETTLED")
        self.assertEqual(failed["attempt"]["facts"]["dispatch"], "NOT_DISPATCHED")
        with self.assertRaisesRegex(ADPError, "absent or consumed"):
            self.runtime.dispatch(original_request, dispatch_clock=original_bound, prepared=old_capability)
        result = self.run_personal()
        self.assertEqual(result["status"], "LOCAL_DRAFT_CODE_REVIEWED")
        scopes = [r for r in self.c.workers.records() if r["purpose"] == "original"]
        self.assertEqual(len(scopes), 2)
        self.assertEqual(sum(r["attempt"]["facts"]["dispatch"] == "DISPATCHED" for r in scopes), 1)
        child = next(r for r in scopes if r["phase"] == "ACCOUNTED")
        self.assertEqual(child["attempt"]["predecessor"], failed["request"]["id"])
        item = self.c.guard._snapshot(self.c.task_id, failed["requirement"])[2]
        self.assertEqual(item["last"]["settlement"]["lineage"]["ordinal"], 2)
        self.assertEqual(child["attempt"]["facts"]["predecessor"], failed["permit"]["token"])
        self.assertEqual(len(self.c.workers.records()), 5)

    def test_three_native_nonlaunches_spend_physical_allowance_without_a_fourth_seed_or_role_charge(self):
        native_prepare = self.runtime.prepare_dispatch
        def interrupted(request, bound, **kwargs):
            native_prepare(request, bound, **kwargs)
            raise OSError('Controlled loss after native PREPARED')
        for ordinal in range(1, 4):
            with patch.object(self.runtime, 'prepare_dispatch', side_effect=interrupted), self.assertRaises(OSError):
                self.run_personal()
            with self.assertRaises(PersonalBlocked) as settled:self.run_personal()
            self.assertEqual(settled.exception.reason, 'WORKER_NONLAUNCH_SETTLED')
            rows = self.c.workers.records()
            self.assertEqual(len(rows), ordinal)
            row = max(rows, key=lambda r:r['assignment']['assignment_id'])
            item = self.c.guard._snapshot(self.c.task_id, row['requirement'])[2]
            self.assertEqual(item['last']['settlement']['lineage']['ordinal'], ordinal)
            self.assertEqual(row['attempt']['facts']['dispatch'], 'NOT_DISPATCHED')
            self.assertEqual(row['phase'], 'SETTLED')
        before = self.c.workers.records()
        with patch.object(self.runtime, 'dispatch', side_effect=AssertionError('No fourth dispatch')):
            with self.assertRaises(ADPError):self.run_personal()
        self.assertEqual(self.c.workers.records(), before)
        self.assertEqual({r['purpose'] for r in before}, {'original'})
        for r in before:
            native = self.runtime._read(r['request']['id'])
            self.assertEqual((native['status'], native['pid']), ('PREPARED', None))
            self.assertIsNone(self.runtime._stop_receipt(r['request']['id'], native))
        self.assertIn('Three physical attempts exhausted', self.c.guard.inspect(self.c.task_id, row['requirement']).reason)

    def test_unavailable_owning_reply_reobserves_original_native_result_without_unsafe_or_replacement(self):
        native_wait = self.runtime.wait
        def unavailable(identifier):
            observed = native_wait(identifier)
            if self.c.worker(identifier)["purpose"] == "code":
                return replace(observed, status=RuntimeStatus.UNKNOWN, result=None, stopped=None)
            return observed
        with patch.object(self.runtime, "wait", side_effect=unavailable):result = self.run_personal()
        self.assertEqual(result["status"], "LOCAL_DRAFT_CODE_REVIEWED")
        self.assertEqual(len(self.c.workers.records()), 4)
        code = next(r for r in self.c.workers.records() if r["purpose"] == "code")
        item = self.c.guard._snapshot(self.c.task_id, code["requirement"])[2]
        self.assertEqual(item["mode"], "normal")
        self.assertTrue(item["last"]["settlement"]["accepted"])

    def test_missing_native_stop_stays_active_then_exact_developer_result_refines_without_repetition(self):
        native_wait, held = self.runtime.wait, []
        def missing_stop(identifier):
            observed = native_wait(identifier)
            if self.c.worker(identifier)["purpose"] == "develop":
                original = self.runtime.directory / (identifier + ".stop.json")
                retained = self.runtime.directory / (identifier + ".withheld-stop")
                original.rename(retained)
                held.append((original, retained))
                return self.runtime.observe(identifier)
            return observed
        with patch.object(self.runtime, "wait", side_effect=missing_stop), self.assertRaises(PersonalBlocked):self.run_personal()
        developer = next(r for r in self.c.workers.records() if r["purpose"] == "develop")
        item = self.c.guard._snapshot(self.c.task_id, developer["requirement"])[2]
        self.assertEqual(item["mode"], "normal")
        self.assertEqual(item["active"]["facts"]["stop"], "UNKNOWN")
        self.assertEqual(item["active"]["facts"]["dispatch"], "UNKNOWN")
        self.assertIsNone(item["active"]["facts"]["risk"])
        checkpoint = self.c.memory.observation()["checkpoint"]
        self.assertEqual(len(held), 1)
        original, retained = held[0];retained.rename(original)
        self.runtime = CodexExecRuntime(self.personal.state / "runtime", executable=str(self.command))
        self.c = PersonalCoordinator(self.personal, self.f.transport, None, runtime=self.runtime, clock=lambda:self.f.now)
        result = self.run_personal()
        self.assertEqual(result["status"], "LOCAL_DRAFT_CODE_REVIEWED")
        rows = self.c.workers.records()
        self.assertEqual(len(rows), 4)
        self.assertEqual(sum(r["purpose"] == "develop" for r in rows), 1)
        historical, _ = self.c.memory._read_ref(checkpoint)
        self.assertEqual(historical["progress_guard"]["requirements"][developer["requirement"]]["active"]["facts"]["stop"], "UNKNOWN")
        item = self.c.guard._snapshot(self.c.task_id, developer["requirement"])[2]
        from adp.config import load_json
        for row in rows:
            native = load_json(self.runtime.directory / (row['request']['id'] + '.stop.json'))
            self.assertEqual(row['attempt']['facts']['usage']['samples'], native['capture']['samples'])
            self.assertEqual(row['attempt']['facts']['usage']['payload_bytes'], native['capture']['bytes'])
        self.assertNotIn('observed', item['resources'])

    def test_native_sample_overrun_retains_actual_usage_and_original_containment_fence(self):
        marker = "print(json.dumps({'type':'item.completed'"
        self.command.write_text(self.command.read_text().replace(marker, "if purpose=='code':sys.stdout.write('\\n'*5000);sys.stdout.flush()\n" + marker))
        with self.assertRaises(PersonalBlocked) as blocked:self.run_personal()
        self.assertEqual(blocked.exception.reason, "WORKER_RESOURCE_EXHAUSTED")
        code = next(r for r in self.c.workers.records() if r["purpose"] == "code")
        self.assertEqual(code["attempt"]["facts"]["risk"], "containment")
        self.assertGreater(code["attempt"]["facts"]["usage"]["samples"], code["request"]["samples"])
        item = self.c.guard._snapshot(self.c.task_id, code["requirement"])[2]
        self.assertEqual(item["mode"], "unsafe")
        self.assertEqual(code["attempt"]["facts"]["usage"]["samples"], code["observation"]["samples"])
        self.assertNotIn('used', item['resources'])
        self.assertEqual(set(item["counters"].values()), {0})
        with self.assertRaises(ADPError):self.run_personal()
        self.assertEqual(len(self.c.workers.records()), 4)

    def test_criteria_bearing_operational_result_is_fenced_without_inventing_product_fail(self):
        marker = "print(json.dumps({'type':'item.completed'"
        self.command.write_text(self.command.read_text().replace(marker,
            "if purpose=='code':result.update(outcome='ERROR',approved=False,criteria=['code'])\n" + marker))
        with self.assertRaises(PersonalBlocked) as blocked:self.run_personal()
        self.assertEqual(blocked.exception.reason, "WORKER_PROTOCOL_CONTRADICTION")
        code = next(r for r in self.c.workers.records() if r["purpose"] == "code")
        self.assertEqual(code["observation"]["result"]["criteria"], ["code"])
        self.assertEqual(code["attempt"]["facts"]["risk"], "authority")
        self.assertIsNone(code["attempt"]["facts"]["verdict"])
        item = self.c.guard._snapshot(self.c.task_id, code["requirement"])[2]
        self.assertEqual(item["mode"], "unsafe")
        self.assertEqual(set(item["counters"].values()), {0})

    def test_closed_operational_code_failure_gets_one_same_sha_successor_without_repeating_completed_roles(self):
        marker = "print(json.dumps({'type':'item.completed'"
        self.command.write_text(self.command.read_text().replace(marker,
            "if purpose=='code':result.update(outcome='ERROR',approved=False,criteria=[])\n" + marker))
        with self.assertRaises(PersonalBlocked) as blocked:self.run_personal()
        self.assertEqual(blocked.exception.reason, "WORKER_INFRASTRUCTURE_SETTLED")
        before = self.c.workers.records()
        failed = next(r for r in before if r["purpose"] == "code")
        self.assertIsNone(failed["attempt"]["facts"]["risk"])
        self.participant()
        result = self.run_personal()
        self.assertEqual(result["status"], "LOCAL_DRAFT_CODE_REVIEWED")
        rows = self.c.workers.records()
        self.assertEqual(len(rows), 5)
        for purpose in ("original", "develop", "candidate"):
            self.assertEqual([r for r in rows if r["purpose"] == purpose], [r for r in before if r["purpose"] == purpose])
        codes = [r for r in rows if r["purpose"] == "code"]
        self.assertEqual(len(codes), 2)
        self.assertEqual({r["request"]["revision"] for r in codes}, {result["revision"]})
        successor = next(r for r in codes if r["phase"] == "ACCOUNTED")
        self.assertEqual(successor["attempt"]["predecessor"], failed["request"]["id"])

    def completed_output_with_later_user_edit(self, purpose):
        native_wait = self.runtime.wait
        def user_edit(identifier):
            observed = native_wait(identifier)
            if self.c.worker(identifier)["purpose"] == purpose:
                (self.personal.feature / "product").write_text("subsequent user edit\n")
            return observed
        with patch.object(self.runtime, "wait", side_effect=user_edit), self.assertRaisesRegex(ADPError, "preserve user edits"):
            self.run_personal()
        worker = next(r for r in self.c.workers.records() if r["purpose"] == purpose)
        self.assertEqual(worker["phase"], "STOPPED")
        self.assertEqual(worker["observation"]["result"]["outcome"], "PASS")
        item = self.c.guard._snapshot(self.c.task_id, worker["requirement"])[2]
        self.assertEqual(item["last"]["settlement"]["facts"]["result"], worker["observation"]["receipt"])
        self.assertFalse(item["last"]["settlement"]["accepted"])
        self.assertIsNone(self.c.record()["developer" if purpose == "develop" else "code_review"])
        self.assertEqual((self.personal.feature / "product").read_text(), "subsequent user edit\n")
        # Controlled user restoration, not an engine restore/reset operation.
        (self.personal.feature / "product").write_text("original ticket implemented\n")
        result = self.run_personal()
        self.assertEqual(result["status"], "LOCAL_DRAFT_CODE_REVIEWED")
        rows = self.c.workers.records()
        self.assertEqual(len(rows), 4)
        self.assertEqual(sum(r["purpose"] == purpose for r in rows), 1)
        self.assertEqual(self.c.worker(worker["request"]["id"])["phase"], "ACCOUNTED")

    def test_completed_developer_snapshot_never_adopts_later_user_bytes_or_repeats_worker(self):
        self.completed_output_with_later_user_edit("develop")

    def test_completed_code_snapshot_waits_for_current_adoption_without_repeating_review(self):
        self.completed_output_with_later_user_edit("code")

    def test_new_code_review_never_claims_committed_sha_while_user_worktree_is_dirty(self):
        native_execute = self.c.workers.execute
        def user_edit(purpose, context, workspace, **kwargs):
            if purpose == "code":(workspace / "product").write_text("uncommitted user edit\n")
            return native_execute(purpose, context, workspace, **kwargs)
        with patch.object(self.c.workers, "execute", side_effect=user_edit), self.assertRaisesRegex(ADPError, "clean source"):
            self.run_personal()
        rows = self.c.workers.records()
        self.assertEqual(len(rows), 3)
        self.assertEqual({r["purpose"] for r in rows}, {"original", "develop", "candidate"})
        self.assertEqual((self.personal.feature / "product").read_text(), "uncommitted user edit\n")
