"""Mandatory, durable Progress Guard boundary. Never executes a product action."""
from __future__ import annotations

import copy
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict
from typing import TypeVar

from .errors import ADPError, AuthorityError, Conflict
from .guard_schema import (COUNTERS, MAX_FACTS, action, campaign_spec, digest, followup_action,
                           limits, observation, record, report, requirement_id,
                           strings)
from .guard_types import (Action, ActionKind, Attestation, Baseline, Campaign, CasePermit,
                          Classification, Decision, DecisionKind, EvidenceAuthority,
                          ForensicReport, ForensicRequest, Observation, Outcome, Permit, ProgressKind,
                          Requirement, data)
from .memory import Memory
from .schema import encode, integer, key, require, string

T = TypeVar("T")
BAD_OUTCOMES = {Outcome.FAIL, Outcome.ERROR, Outcome.TIMEOUT}
MAX_STEP_ATTEMPTS = 3  # Fixed operator-approved #118 policy; initial plus two successors.


class GuardRefusal(Conflict):
    """A denied boundary operation carries its exact accepted baseline."""

    def __init__(self, decision: Decision, *, phase="ADMISSION"):
        self.decision = decision
        super().__init__(decision.reason)
        self.causal = (("reason", "PROGRESS_GUARD_STOPPED"), ("phase", phase), ("causal_clock", "NONE"))


class ProgressGuard:
    """The owning Conductor persists every reservation and material observation.

    New guard data cannot be enabled implicitly. The external authority verifies
    operator admissions and independently supplied review evidence; no authority
    object means no authenticated progress/review/admission. It is never derived
    from issue text or a worker's claimed role. No public reset/override exists.
    """

    def __init__(self, memory: Memory, *, authority: EvidenceAuthority | None = None,
                 clock: Callable[[], int] | None = None):
        self.memory = memory
        self.authority = authority
        self.clock = clock or (lambda: int(time.time()))

    def _now(self) -> int:
        now = self.clock()
        integer(now)
        return now

    def clock_subject(self, task_id, operation, operands):
        """Authenticate a clock transition, never a dispatch capability."""
        observed = self.memory.observation()
        require(observed["health"] == "SYNCED" and observed["local_owner"],
                "Task clock needs its actual synchronized owner")
        task = self.memory._task(observed["tasks"], task_id)
        return self._clock_subject(observed["checkpoint"], observed["state"], task, operation, operands)

    def _clock_subject(self, checkpoint, state, task, operation, operands):
        from .discovery_schema import digest
        return digest({"checkpoint": checkpoint, "context": self._context(state, task),
            "clock": task.get("execution_clock"), "operation": operation, "operands": operands})

    def task_clock(self, task_id, operation, operands, evidence):
        """Commit an authenticated clock transition through its existing owner."""
        with self.memory.transaction():
            head, state, tasks = self.memory._start()
            task = self.memory._task(tasks, task_id)
            previous = task.get("execution_clock")
            updated = self._clock_update(head, state, task, operation, operands, evidence)
            if previous != updated:
                task["execution_clock"] = updated
                self.memory._checkpoint(head, state, tasks)
                from .runtime_limits import observe_task_charge
                observe_task_charge(previous, updated)
            return copy.deepcopy(updated)

    def _clock_update(self, head, state, task, operation, operands, evidence):
        """Same clock rules for one enclosing M1 consent/wait checkpoint.

        The caller holds the existing canonical transaction and commits the
        returned value with its related consent change. This grants no dispatch.
        """
        from .runtime_limits import clock_new, clock_start, clock_charge, clock_wait, clock_resume, clock_recover, clock_reset
        require(operation in ("admit", "start", "charge", "recover", "wait", "resume", "reset"), "Unknown task clock operation")
        self._verify(evidence, "task-clock/" + operation,
            self._clock_subject(head, state, task, operation, operands))
        old = task.get("execution_clock")
        if operation == "admit":
            from .schema import fields
            fields(operands, "allowance_ms")
            require(old is None, "An admitted task allowance cannot be refilled")
            updated = clock_new(operands["allowance_ms"])
        else:
            require(old is not None, "Explicit active-time admission is required")
            if operation == "reset":
                from .schema import fields
                fields(operands, "decision checkpoint")
                self._clock_quiescent(state, task)
                require(operands['checkpoint'] == head, 'Task-time reset request is stale')
                updated = clock_reset(old, **operands)
            elif operation == "start":
                from .schema import fields
                fields(operands, "identity domain at_ms limit_ms" + (" recovery_ms" if "recovery_ms" in operands else ""))
                updated = clock_start(old, **operands)
            elif operation == "recover":
                from .schema import fields
                fields(operands, "identity domain" + (" stopped_report" if "stopped_report" in operands else ""))
                self._clock_quiescent(state, task, stopped_report=operands.get("stopped_report"))
                updated = clock_recover(old, operands["identity"], operands["domain"])
            elif operation == "charge":
                from .schema import fields
                fields(operands, "identity elapsed_ms" + (" stopped_report" if "stopped_report" in operands else ""))
                if old["open"] is not None:
                    self._clock_quiescent(state, task, stopped_report=operands.get("stopped_report"))
                updated = clock_charge(old, operands["identity"], operands["elapsed_ms"])
            else:
                from .schema import fields
                fields(operands, "decision checkpoint" + (" settle" if "settle" in operands else "")
                       + (" recovery_ms" if "recovery_ms" in operands else "")
                       + (" choice" if "choice" in operands else "")
                       + (" previous" if "previous" in operands else ""))
                pending = {n: operands[n] for n in ("decision", "checkpoint", "choice") if n in operands}
                if operation == "wait":
                    # The proof authenticates private/runtime boundaries;
                    # these canonical facts must independently be quiescent.
                    self._clock_quiescent(state, task)
                    require(old["waiting"] == pending or operands["checkpoint"] == head,
                            "Wait names a stale checkpoint")
                    updated = old
                    require("settle" not in operands or operands["settle"] is True, "Explicit atomic settlement required")
                    if "previous" in operands:
                        require(operands["checkpoint"] == head, "Replacement wait needs the current checkpoint")
                        updated = clock_resume(old, **operands["previous"])
                    if operands.get("settle") is True and old["open"] is not None:
                        from .runtime_limits import clock_domain, clock_elapsed
                        domain = clock_domain()
                        interval = old["open"]
                        updated = (clock_charge(updated, interval["id"], clock_elapsed(interval, domain, int(time.monotonic() * 1000)))
                            if interval["domain"] == domain else clock_recover(updated, interval["id"], domain))
                    require("recovery_ms" not in operands, "Wait cannot admit another interval")
                    updated = clock_wait(updated, **pending)
                else:
                    require("settle" not in operands, "Resume cannot settle another interval")
                    require("previous" not in operands, "Resume cannot replace the decision")
                    updated = clock_resume(old, **pending)
                    if "recovery_ms" in operands:
                        from .runtime_limits import clock_domain, clock_identity
                        domain, at = clock_domain(), int(time.monotonic() * 1000)
                        updated = clock_start(updated, clock_identity(updated, domain, at), domain, at,
                            updated["allowance_ms"] - updated["charged_ms"], operands["recovery_ms"])
                        updated["open"]["decision"] = pending
        return updated

    def stopped_jobs(self, state, task):
        # An incomplete assignment can be a positively settled failure or
        # nonexecution. The authenticated clock proof must verify those native
        # facts; neither incomplete nor accepted status alone proves a stop.
        current = state['execution']['tasks'].get(task['key'])
        stopped_jobs = set()
        for assignment, job in (current or {}).get('jobs',{}).items():
            if job.get('permit') is None or 'facts_checkpoint' not in job:continue
            permit = job['permit']
            baseline = permit['decision']['baseline']
            assigned = task['assignments'].get(assignment)
            if (baseline['repository_id'] != state['repository_id'] or baseline['task_key'] != task['key']
                    or assigned is None or assigned['worker'] != 'worker:' + job['request_id']
                    or assigned['generation'] != job['generation']
                    or assigned['source_revision'] != job['revision']):continue
            original = state
            if job['facts_checkpoint'] is not None:original, _ = self.memory._read_ref(job['facts_checkpoint'])
            item = original['progress_guard']['requirements'][permit['decision']['baseline']['requirement_id']]
            facts = (item.get('last') or {}).get('settlement',{}).get('facts')
            seed = job['seed']
            logical = (seed['logical_step'] if 'logical_step' in seed else digest(dict(
                forensic_request=seed['forensic_request'],task_key=task['key'],requirement=baseline['requirement_id'])))
            if (facts is not None and facts['attempt'] == permit['token'] and facts['logical_step'] == logical
                    and facts['stop'] in ('STOPPED','NOT_STARTED')):
                stopped_jobs.add(assignment)
        return stopped_jobs

    def _clock_quiescent(self, state, task, *, stopped_report=None):
        from .runtime_limits import causal_require
        current = state['execution']['tasks'].get(task['key'])
        stopped_jobs = self.stopped_jobs(state, task)
        require(all(a["status"] in ("accepted", "incomplete") or identifier in stopped_jobs
                    for identifier,a in task["assignments"].items()),
                "Active or uncertain assignments cannot be paused")
        execution = state["execution"]
        report_requirement = None
        if stopped_report is not None:
            action = execution["actions"].get(stopped_report)
            report_requirement = self.stopped_report_reservation(state, task, action)
            causal_require(report_requirement is not None,
                "Original REPORT transport stop is unverified", reason="TRANSPORT_STOP_UNCONFIRMED", phase="ACCOUNTING")
        require(all(r["active"] is None or identifier == report_requirement
                    for identifier, r in state["progress_guard"]["requirements"].items()
                    if task["key"] in r["tasks"]), "Active Guard work cannot be paused")
        require(not self.memory._inbox(), "Unaccounted delivery cannot be paused")
        causal_require(all(identifier == stopped_report or self.settled_action(a)
                    for identifier, a in execution["actions"].items() if a["task_key"] == task["key"]),
                    "Unsettled external effect cannot be paused",
                    reason="EFFECT_UNRECONCILED", phase="ACCOUNTING")
        require(current is None or all((j["status"] == "COMPLETE" or identifier in stopped_jobs)
                    and j["validation_stop"] in ("CONFIRMED", "NOT_STARTED")
                    for identifier,j in current["jobs"].items()), "Unsettled execution/validation cannot be paused")
        causal_require(not any(self.memory.control.glob("network-stop-*.json")),
                "Unconfirmed network context cannot be paused", reason="TRANSPORT_STOP_UNCONFIRMED", phase="ACCOUNTING")
        from .network_http import native_read_contexts
        causal_require(not native_read_contexts(self.memory.control),'Unconfirmed native HTTP stop cannot be paused',
                reason="TRANSPORT_STOP_UNCONFIRMED", phase="ACCOUNTING")

    def settled_action(self, action):
        """Read original canonical stop/effect facts, without projecting success."""
        native = action.get('effect')
        if native is not None and native['permit'] is None and action.get('operation') in ('PUSH','PR','MERGE','REPORT') and 'task_key' in action:
            from .execution_memory import ExecutionJournal
            observed = self.memory.observation()
            state = observed['state']; task = observed['tasks'].get(action.get('task_key'))
            identifiers = [aid for aid,a in state['execution']['actions'].items() if a == action]
            if task is None or len(identifiers) != 1:return False
            seed = native['seed']; item = self._get(state,task,seed['requirement'])
            last = (item['last'] or {}).get('settlement',{})
            exhausted = (item['mode'] == 'operator' and last.get('lineage',{}).get('ordinal') == MAX_STEP_ATTEMPTS
                and last.get('facts',{}).get('attempt') == native['predecessor']
                and item['last']['context'] == seed['context'] and item['sequence'] == seed['sequence'] + 1)
            return (observed['health'] == 'SYNCED'
                and action['generation'] == state['generation'] and action['revision'] == task['source_revision']
                and native['clock'] is None and native['facts_checkpoint'] is None
                and item['active'] is None and seed['context'] == self._context(state,task)
                and (item['sequence'] == seed['sequence'] or exhausted)
                and (action['status'] == 'PREPARED' and action['observation'] is None
                    or action['status'] == 'OBSERVED' and action['observation'] == dict(
                        status='UNKNOWN',reference='network:unadmitted',revision=action['revision'],body_digest=None))
                and ExecutionJournal(self.memory).unclaimed_effect(identifiers[0]))
        if action['status'] == 'OBSERVED':return True
        native = action.get('effect', action.get('local'))
        if native is None or native['permit'] is None or native['facts_checkpoint'] is None:return False
        original, _ = self.memory._read_ref(native['facts_checkpoint'])
        permit = native['permit']
        baseline = permit['decision']['baseline']
        item = original['progress_guard']['requirements'][baseline['requirement_id']]
        facts = (item['last'] or {}).get('settlement',{}).get('facts')
        return (original['repository_id'] == baseline['repository_id']
            and original['generation'] == action['generation']
            and facts is not None and facts['attempt'] == permit['token']
            and facts['logical_step'] == native['logical_step'] and facts['predecessor'] == native['predecessor']
            and facts['stop'] in ('STOPPED','NOT_STARTED') and facts['effect'] not in ('UNKNOWN','CONFLICTING'))

    def stopped_report_reservation(self, state, task, action):
        """Identify the reservation held solely for an unknown REPORT delivery."""
        if (action is None or action["operation"] != "REPORT" or action["status"] != "SUBMITTED"
                or action["observation"] is not None or action["task_key"] != task["key"]
                or action["generation"] != state["generation"]):
            return None
        effect = action.get("effect")
        if effect is None or effect["permit"] is None or effect["facts_checkpoint"] is None:
            return None
        permit = effect["permit"]
        identifier = effect["seed"]["requirement"]
        active = self._get(state, task, identifier)["active"]
        if active is None or active["id"] != permit["token"] or active["context"] != self._context(state, task):
            return None
        original, _ = self.memory._read_ref(effect["facts_checkpoint"])
        witness = original["progress_guard"]["requirements"][identifier]["active"]
        facts = active.get("facts")
        if (witness == active and facts is not None and facts["attempt"] == permit["token"]
                and facts["logical_step"] == effect["logical_step"] and facts["predecessor"] == effect["predecessor"]
                and (facts["dispatch"], facts["stop"], facts["effect"]) == ("DISPATCHED", "STOPPED", "UNKNOWN")):
            return identifier
        return None

    @staticmethod
    def remaining(state, task):
        """Observation of retained limits, never an admission or clock repair."""
        from .runtime_limits import clock_domain, clock_elapsed
        clock = task.get('execution_clock')
        task_ms = None
        if clock is not None:
            interval = clock['open']
            if interval is None or interval['domain'] == clock_domain():
                elapsed = 0 if interval is None else clock_elapsed(interval, clock_domain(), int(time.monotonic() * 1000))
                task_ms = max(0, clock['allowance_ms'] - clock['charged_ms'] - elapsed)
        frontiers = {}
        for identifier, item in state['progress_guard']['requirements'].items():
            if task['key'] not in item['tasks']:continue
            lineage = ((item['active'] or {}).get('lineage') or
                (item['last'] or {}).get('settlement', {}).get('lineage'))
            frontiers[identifier] = {'mode':item['mode'], 'semantic':{
                n:max(0,item['limits'][n] - item['counters'][n]) for n in item['limits']},
                'logical_step':lineage['logical_step'] if lineage else None,
                'physical_attempts_remaining':max(0, MAX_STEP_ATTEMPTS - lineage['ordinal']) if lineage else None}
        return {'task_ms':task_ms, 'task_clock':'NOT_ADMITTED' if clock is None else 'WAITING' if clock['waiting']
            else 'CURRENT_DOMAIN' if task_ms is not None else 'ORIGINAL_CLOCK_DOMAIN_REQUIRES_RECONCILIATION',
            'requirements':frontiers, 'permission':'NOT_GRANTED_BY_STATUS'}



    @staticmethod
    def _context(state: dict, task: dict) -> dict:
        return {"repository_id": state["repository_id"], "task_key": task["key"], "revision": task["source_revision"],
                "iteration": task["iteration"], "generation": state["generation"],
                "task_epoch": state["progress_guard"]["task_epochs"][task["key"]]}

    @staticmethod
    def _requirements(state: dict) -> dict:
        require(state["schema_version"] == 3, "Current canonical state is required; old formats are unsupported")
        return state["progress_guard"]["requirements"]

    @staticmethod
    def _get(state: dict, task: dict, identifier: str) -> dict:
        requirements = ProgressGuard._requirements(state)
        require(isinstance(identifier, str), "Invalid requirement identifier")
        if identifier not in requirements or task["key"] not in requirements[identifier]["tasks"]:
            raise AuthorityError("Task/requirement baseline has not been independently admitted")
        return requirements[identifier]

    @staticmethod
    def _baseline(identifier: str, state: dict, task: dict, item: dict) -> Baseline:
        return Baseline(state["repository_id"], identifier, item["contract"], item["gate"], task["key"],
                        task["source_revision"], task["iteration"], state["generation"],
                        state["progress_guard"]["task_epochs"][task["key"]], item["sequence"], digest(item), tuple(item["unresolved"]))

    def _decision(self, identifier: str, state: dict, task: dict, item: dict) -> Decision:
        kind = {"normal": DecisionKind.ALLOW, "forensic": DecisionKind.FORENSIC_REQUIRED,
                "ready": DecisionKind.ALLOW, "running": DecisionKind.FORENSIC_REQUIRED,
                "operator": DecisionKind.OPERATOR_DECISION_REQUIRED,
                "unsafe": DecisionKind.STOP_UNSAFE}[item["mode"]]
        reason = item["reason"]
        if item["active"] is not None:
            kind = DecisionKind.FORENSIC_REQUIRED
            reason = "Finish or explicitly abandon the reserved attempt; replacement workers cannot bypass it"
        elif item['mode'] == 'forensic' and item['forensic_round'] >= 2 and item['request'] is None:
            kind = DecisionKind.OPERATOR_DECISION_REQUIRED
            reason = 'No reassessment allowance remains; retained current independent progress or an operator decision is required'
        elif (item['mode'] == 'ready' and 'execution_step' not in item['plan']
                and item['last'] is not None and 'settlement' in item['last']):
            kind = DecisionKind.OPERATOR_DECISION_REQUIRED
            reason = 'Original bounded plan execution binding is missing; no implicit dispatch'
        settled = (item["last"] or {}).get("settlement")
        if (item["active"] is None and item.get("resources", {}).get("schema_version") == 2
                and settled is not None and settled.get("lineage", {}).get("ordinal") == MAX_STEP_ATTEMPTS
                and self.retryable(settled["facts"])):
            kind = DecisionKind.OPERATOR_DECISION_REQUIRED
            reason = "Three physical attempts exhausted for this logical step; retain progress for an operator decision. No automatic reset or extension."
        campaign = item["campaign"]
        if campaign and campaign["stopped"] is None and None in campaign["results"]:
            kind = DecisionKind.FORENSIC_REQUIRED
            reason = "Only the authorized finite campaign may continue; ordinary attempts are blocked"
        if item["mode"] in ("unsafe", "operator"):
            kind = DecisionKind.STOP_UNSAFE if item["mode"] == "unsafe" else DecisionKind.OPERATOR_DECISION_REQUIRED
            reason = item["reason"]
        from .accounting_policy import entry
        continuation = entry(state)
        if continuation is not None and task["key"] == continuation["child_task"] and kind == DecisionKind.ALLOW:
            if not continuation["window"]["issued_at"] <= self._now() < continuation["window"]["expires_at"]:
                kind, reason = DecisionKind.OPERATOR_DECISION_REQUIRED, "The distinct accounting continuation window expired; never renew it"
            elif not self._qualified_accounting(state, task):
                kind, reason = DecisionKind.OPERATOR_DECISION_REQUIRED, "The exact accounting episode activation/provenance is unverified"
        return Decision(kind, reason, self._baseline(identifier, state, task, item))

    def _qualified_accounting(self, state, task):
        from .accounting_policy import entry
        relation = entry(state)
        if relation is None or task["key"] != relation["child_task"]:
            return True
        verify = getattr(self.authority, "qualify_accounting", None)
        if not callable(verify) or not callable(getattr(self.authority, "fence_accounting", None)):
            return False
        try:
            return verify(state, task) is True
        except (ADPError, OSError, KeyError, ValueError, TypeError, AttributeError):
            return False

    def _accounting_fence(self):
        require(self.authority.fence_accounting() is True, "Accounting episode admission expired or lost provenance")

    def _snapshot(self, task_id: str, identifier: str) -> tuple[dict, dict, dict]:
        inspected = self.memory.observation()
        if inspected["health"] != "SYNCED":
            raise Conflict("Guard needs a synchronized canonical checkpoint; inspect recovery")
        state = inspected["state"]
        task = self.memory._task(inspected["tasks"], task_id)
        return state, task, self._get(state, task, identifier)

    def inspect(self, task_id: str, identifier: str) -> Decision:
        """Read-only; freshness and approval are evaluated against the live task."""
        return self._decision(identifier, *self._snapshot(task_id, identifier))

    def _change(self, task_id: str, identifier: str,
                transition: Callable[[dict, dict, dict], T], *, _admission=False, _admission_check=None) -> tuple[T, Decision]:
        with self.memory.transaction():
            head, state, tasks = self.memory._start()
            task = self.memory._task(tasks, task_id)
            item = self._get(state, task, identifier)
            before = encode(item)
            previous = copy.deepcopy(item)
            value = transition(state, task, item)
            if encode(item) != before:
                from .accounting_policy import observe
                observe(state, task, previous, item)
                item["sequence"] += 1
                record(item, identifier, self.memory.repository_id)
                from .accounting_policy import entry
                relation = entry(state)
                if _admission and value is not None and relation is not None and task["key"] == relation["child_task"]:
                    self.memory._checkpoint(head, state, tasks, _fence=self._accounting_fence)
                elif _admission_check is not None and value is not None:
                    if self.memory._checkpoint(head, state, tasks, _admission_check=lambda: _admission_check(task)) is None:
                        value = None
                else:
                    self.memory._checkpoint(head, state, tasks)
            return value, self._decision(identifier, state, task, item)

    def _verify(self, evidence: Attestation | None, purpose: str, subject: str,
                *, authors: list[str] | None = None) -> None:
        if not isinstance(evidence, Attestation) or self.authority is None:
            raise AuthorityError("Independently supplied verified evidence is required")
        string(evidence.reviewer, 128)
        string(evidence.reference)
        require(evidence.subject == subject, "Review evidence does not bind the exact accepted baseline and payload")
        if authors and evidence.reviewer in authors:
            raise AuthorityError("The author cannot act as the independent reviewer")
        if self.authority.verify(evidence, purpose=purpose, subject=subject) is not True:
            raise AuthorityError("External evidence authority refused identity, role or provenance")

    @staticmethod
    def _specification(spec: Requirement) -> dict:
        spec_data = data(spec)
        limits(spec_data["limits"])
        strings(spec_data["acceptance"], 16, 128, nonempty=True)
        strings(spec_data["dependencies"], 16, 128)
        return spec_data

    @staticmethod
    def _registered(state: dict, task: dict, spec: Requirement) -> str | None:
        """Pure exact binding lookup on a qualified canonical subject, not ALLOW."""
        expected = ProgressGuard._specification(spec)
        identifier = requirement_id(spec.contract, spec.gate)
        item = ProgressGuard._requirements(state).get(identifier)
        if item is not None:
            require(all(item[name] == expected[name] for name in ("contract", "gate", "acceptance", "dependencies", "limits")),
                    "An accepted baseline/threshold cannot be changed or reset")
            if task["key"] in item["tasks"]:
                return identifier
        return None

    def admission_subject(self, task_id: str, spec: Requirement) -> str:
        spec_data = self._specification(spec)
        inspected = self.memory.observation()
        require(inspected["health"] == "SYNCED", "Admission requires synchronized memory")
        task = self.memory._task(inspected["tasks"], task_id)
        return digest({"repository": self.memory.repository_id,
                       "task_key": task["key"], "requirement": spec_data})

    def register(self, task_id: str, spec: Requirement, evidence: Attestation) -> str:
        identifier = requirement_id(spec.contract, spec.gate)
        subject = self.admission_subject(task_id, spec)
        self._verify(evidence, "admission", subject)
        with self.memory.transaction():
            head, state, tasks = self.memory._start()
            task = self.memory._task(tasks, task_id)
            requirements = self._requirements(state)
            spec_data = data(spec)
            if self._registered(state, task, spec) is not None:
                return identifier
            if identifier in requirements:
                item = requirements[identifier]
                item["tasks"] = sorted([*item["tasks"], task["key"]])
                item["sequence"] += 1
            else:
                item = {**spec_data, "tasks": [task["key"]], "sequence": 0,
                    "mode": "normal", "counters": {name: 0 for name in COUNTERS.split()},
                    "authors": [], "seen_facts": [], "cause": None,
                    "unresolved": list(spec.acceptance), "pending_dependencies": list(spec.dependencies),
                    "last": None, "last_event": None, "active": None, "forensic_round": 0, "request": None,
                    "plan": None, "approval": None, "campaign": None, "campaign_runs": 0,
                    "reason": "Admitted baseline; a bounded attempt may be reserved"}
                requirements[identifier] = item
            record(item, identifier, self.memory.repository_id)
            self.memory._checkpoint(head, state, tasks)
            return identifier

    @staticmethod
    def _terminal(item: dict, reason: str, *, unsafe: bool = False) -> None:
        item["mode"] = "unsafe" if unsafe else "operator"
        item["reason"] = reason

    @staticmethod
    def _threshold(item: dict) -> None:
        if item["mode"] != "normal":
            return
        for name, threshold in item["limits"].items():
            actual = item["counters"][name]
            # Two unfalsifiable exploratory proposals are tolerated; block #3.
            reached = actual > threshold if name == "explorations" else actual >= threshold
            if reached:
                item["mode"] = "forensic"
                item["reason"] = f"{name} threshold reached without independently established progress"
                return

    def _d_followup(self, state, task, identifier, item, proposed, logical):
        """Only actual bounded Developer output may feed existing D consumers."""
        plan = item['plan']
        if (logical is None or plan is None or plan.get('execution_step') in (None, logical)
                or not followup_action(proposed)):
            return False
        execution = state['execution']['tasks'].get(task['key'])
        if execution is None:return False
        step = plan['execution_step']
        candidates = []
        for assignment, job in execution['jobs'].items():
            if (job['role'] != 'DEVELOPER' or job.get('seed', {}).get('logical_step') != step
                    or job.get('facts_checkpoint') is None or job['result'] is None
                    or job['result']['outcome'] != 'PASS' or job['result']['approved']
                    or job['status'] != 'COMPLETE'):
                continue
            assigned = task['assignments'].get(assignment)
            if (assigned is None or assigned['status'] != 'accepted' or assigned['result']['outcome'] != 'PASS'
                    or job['receipt'] not in assigned['result']['evidence']
                    or assigned['worker'] != 'worker:' + job['request_id']
                    or assigned['generation'] != job['generation'] or assigned['source_revision'] != job['revision']):
                continue
            original, _ = self.memory._read_ref(job['facts_checkpoint'])
            record = original['progress_guard']['requirements'][identifier]
            last = record['last'];settlement = (last or {}).get('settlement')
            facts = (settlement or {}).get('facts')
            if (facts is None or facts['attempt'] != job['permit']['token'] or facts['logical_step'] != step
                    or facts['stop'] != 'STOPPED' or facts['risk'] is not None or facts['outcome'] != 'PASS'
                    or facts['result'] != job['receipt'] or facts['effect'] != 'NONE'
                    or record['plan'] != plan or record['request'] != item['request']
                    or last['action'] != job['seed']['action'] or last['context'] != job['seed']['context']
                    or last['action']['kind'] != ActionKind.CORRECTION or last['action']['actor'] != 'worker:' + job['request_id']
                    or last['action']['hypothesis'] != plan['report']['plan']['action']
                    or last['action']['exit_criteria'] != plan['report']['plan']['pass_means']):
                continue
            context = self._context(state, task)
            if context != last['context']:
                previous = last['context']
                if (any(context[n] != previous[n] for n in ('repository_id','task_key','generation','task_epoch'))
                        or context['iteration'] != previous['iteration'] + 1):continue
                commits = [a for a in state['execution']['actions'].values()
                    if a.get('local', {}).get('logical_step') == digest(dict(worker=job['request_id'],operation='COMMIT'))
                    and a['status'] == 'OBSERVED' and a['observation']['status'] == 'PRESENT'
                    and a['observation']['revision'] == context['revision'] and a['revision'] == previous['revision']
                    and a['source_ref'] == job['source_ref'] == execution['source_ref']
                    and a['generation'] == context['generation'] and a['local']['seed']['context'] == previous
                    and a['local']['facts_checkpoint'] is not None]
                if len(commits) != 1:continue
                commit = commits[0]
                committed, _ = self.memory._read_ref(commit['local']['facts_checkpoint'])
                effect = committed['progress_guard']['requirements'][identifier]['last']['settlement']['facts']
                if (effect['attempt'] != commit['local']['permit']['token'] or effect['stop'] != 'STOPPED'
                        or effect['effect'] != 'PRESENT' or effect['risk'] is not None):continue
            candidates.append((assignment, job))
        if len(candidates) != 1:return False
        assignment, developer = candidates[0]
        life = state['execution']['lifecycles'].get(task['key'])
        sources = [developer['result_digest']]
        if life is not None and life['job'] == assignment and life['gate'] is not None and life['workspace'] is not None:
            sources.append(life['workspace'])
        if proposed['actor'] == 'conductor:local-stage':
            return any(a['operation'] in ('STAGE','COMMIT') and a['task_key'] == task['key']
                and a.get('local', {}).get('logical_step') == logical
                and logical == digest(dict(worker=developer['request_id'],operation=a['operation']))
                and a['local']['source'] in sources
                and a['local']['seed']['action'] == proposed and a['local']['seed']['context'] == self._context(state,task)
                for a in state['execution']['actions'].values())
        if proposed['actor'] == 'conductor:project-observation':
            return (life is not None and proposed['hypothesis'] == 'project-check:' + developer['request_id'] + ':' + logical)
        return any(j['role'] in ('REVIEWER','COORDINATION') and j['seed'].get('logical_step') == logical
            and j['seed']['action'] == proposed and j['seed']['context'] == self._context(state,task)
            and (j['role'] == 'REVIEWER' or life is not None and life['phase'] in ('COMMITTED_CHECKS','PENDING_VALIDATION','CHECKING'))
            for j in execution['jobs'].values())

    def begin(self, task_id: str, identifier: str, proposal: Action, *, logical_step=None, stage_evidence=None,
              preparation_seconds=None, _successor=None, _forensic=None, _allocation_fence=None, _assign_worker=None) -> Permit:
        proposed = data(proposal)
        action(proposed)
        from .runtime_limits import settings_for, PARAMETERS
        preparation = settings_for().limits.operation_timeout_seconds if preparation_seconds is None else preparation_seconds
        integer(preparation, 1)
        require(preparation <= PARAMETERS["operation_timeout_seconds"].maximum, "Preparation exceeds configured safety ceiling")
        refusal = None

        def admission_check(task):
            nonlocal refusal
            try:
                _allocation_fence()
                if "execution_clock" in task:
                    self._task_remaining(task, require_active=True)
            except ADPError as error:
                refusal = error
                return False
            return True

        def transition(state: dict, task: dict, item: dict) -> str | None:
            original = copy.deepcopy(item) if _allocation_fence is not None else None
            decision = self._decision(identifier, state, task, item)
            if _forensic is not None:
                request_id, proof = _forensic
                request = item['request']
                require(item['mode'] == 'forensic' and item['active'] is None and request is not None
                    and request['id'] == request_id and request['context'] == self._context(state, task)
                    and proposal.actor == 'conductor:independent-observation' and proposal.kind == ActionKind.REVIEW
                    and proposal.hypothesis == 'forensic:' + request_id
                    and proposal.exit_criteria == 'One authentic independent forensic report'
                    and logical_step == digest(dict(forensic_request=request_id, task_key=task['key'], requirement=identifier)),
                    'Physical Forensic admission must name its exact current read-only request')
                campaign = item['campaign']
                require(campaign is None or campaign['stopped'] is not None or None not in campaign['results'],
                    'An active campaign cannot be bypassed by a Forensic Worker')
                self._verify(proof, 'forensic-attempt', self._forensic_attempt_subject(state, task, identifier, item,
                    request_id, proposed, _successor[0] if _successor is not None else None))
            if decision.kind != DecisionKind.ALLOW and not (_forensic is not None and decision.kind == DecisionKind.FORENSIC_REQUIRED):
                return None
            require(task.get("execution_clock", {}).get("waiting") is None,
                    "Resume the pending task decision before admitting new work")
            require(task["source_revision"] is not None, "An attempt requires an exact source revision")
            resources = item.get("resources")
            if logical_step is not None:
                if resources is None:
                    require(item['last'] is None or 'settlement' not in item['last'],
                        'Historical settlement has no approved per-step origin; operator disposition required')
                    resources = item['resources'] = dict(schema_version=2, root=None, roots=[])
                require(resources.get('schema_version') == 2,
                    'Historical resource admission has no per-step retry policy; operator disposition required')
            require(resources is not None or item['last'] is None or 'settlement' not in item['last'],
                'Factual legacy settlement grants no execution or new attempt allowance')
            logical = logical_step or digest({"context": self._context(state, task), "requirement": identifier})
            last = item['last']
            followup = item['mode'] == 'ready' and self._d_followup(state, task, identifier, item, proposed, logical)
            if item['mode'] == 'ready':
                plan = item['plan']
                require('execution_step' in plan or last is None or 'settlement' not in last,
                    'Original bounded plan execution binding is missing; no implicit dispatch')
                step = plan.get('execution_step')
                require(step is None or _successor is not None and logical == step or followup,
                    'The executed bounded plan requires its original logical step and authenticated successor')
            predecessor, ordinal = None, 1
            if resources is not None:
                require(resources.get('schema_version') == 2 and logical_step is not None,
                    'New physical admission needs the fixed per-step contract and exact logical step')
                from .guard_schema import lineage
                from .runtime_limits import clock_domain
                lineage({"logical_step": logical, "predecessor": None, "ordinal": 1})
                last = item["last"]
                root = resources["root"]
                if root is not None:
                    require(root["context"]["task_key"] == task["key"], "A task alias cannot replace the original resource owner")
                    if _successor is None:
                        require(logical not in resources["roots"], "Use the consumed logical root and an authenticated successor")
                        if _forensic is None:
                            self._verify(stage_evidence, "logical-stage", self._logical_stage_subject(state, task, identifier, item, logical, proposed))
                if _successor is not None:
                    predecessor, proof = _successor
                    settled = last.get("settlement") if last is not None else None
                    require(settled is not None and settled["facts"]["attempt"] == predecessor
                            and settled["facts"]["logical_step"] == logical
                            and last["context"] == self._context(state, task)
                            and self.retryable(settled["facts"]), "Predecessor is not positively settled and eligible")
                    if _forensic is None:
                        self._verify(proof, "successor", self._successor_subject(state, task, identifier, item, predecessor, proposed))
                    require('lineage' in settled, 'Original per-step ordinal is missing; no inferred retry allowance')
                    ordinal = settled['lineage']['ordinal'] + 1
                    if ordinal > MAX_STEP_ATTEMPTS:
                        item.update(mode='operator', reason='Three physical attempts exhausted for this logical step; retain progress for an operator decision. No automatic reset or extension.')
                        return None
                elif last is not None and last.get("settlement") is not None:
                    require(last["settlement"]["facts"]["logical_step"] != logical,
                            "Use an authenticated successor; a consumed logical step cannot restart")
                self._task_remaining(task, require_active=True)
            bounded = item["mode"] == "ready" and not followup
            if bounded:
                if item["request"]["context"] != self._context(state, task):
                    item["mode"] = "forensic"
                    item["request"] = None
                    item["plan"] = None
                    item["reason"] = "Reviewed source/generation changed; re-review before a bounded attempt"
                    return None
                plan = item["plan"]["report"]["plan"]
                require(proposal.hypothesis == plan["action"] and proposal.exit_criteria == plan["pass_means"],
                        "Bounded action must match the independently reviewed discriminating plan")
                item['plan']['execution_step'] = logical
                require(all(proposed[k] <= plan[k] for k in ("seconds", "samples", "payload_bytes")),
                        "Reviewed action containment cannot be raised")
            elif proposal.kind == ActionKind.DIAGNOSTIC and proposal.exit_criteria is None:
                item["counters"]["explorations"] += 1
                self._threshold(item)
                if item["mode"] != "normal":
                    return None
            if _allocation_fence is not None and not admission_check(task):
                item.clear()
                item.update(original)
                return None
            if _assign_worker is not None:
                require(_allocation_fence is not None, "A joint Worker assignment requires its allocation fence")
                self.memory._assign(state, {task["key"]: task}, task_id, _assign_worker)
            if proposal.actor not in item["authors"]:
                item["authors"].append(proposal.actor)
            now = self._now()
            token = digest({"baseline": asdict(self._baseline(identifier, state, task, item)), "action": proposed})
            item["active"] = {"id": token, "context": self._context(state, task), "action": proposed,
                              "bounded": bounded, "started": now, "deadline": now + proposal.seconds}
            if _forensic is not None:item['active']['forensic_request'] = _forensic[0]
            if resources is not None:
                if _successor is None:
                    resources["roots"].append(logical)
                    resources["root"] = {"logical_step": logical, "context": self._context(state, task), "attempt": token}
                item["active"].update(lineage={"logical_step": logical, "predecessor": predecessor,
                    "ordinal": ordinal},
                    preparation_clock={"kind": "PREPARATION", "domain": clock_domain(),
                        "started_ms": int(time.monotonic() * 1000), "limit_ms": preparation * 1000,
                        "limit_source": "PREPARATION"}, dispatch_clock=None)
                self._sample_task_clock(task, item["active"]["preparation_clock"])
            if bounded or followup:
                item["mode"] = "running"
            return token
        token, decision = self._change(task_id, identifier, transition, _admission=True,
            _admission_check=admission_check if _allocation_fence is not None else None)
        if refusal is not None:
            raise refusal
        if token is None:
            raise GuardRefusal(decision)
        return Permit(token, Decision(DecisionKind.ALLOW, "One exact bounded reservation; no execution authority granted",
                                      decision.baseline))

    def _forensic_attempt_subject(self, state, task, identifier, item, request_id, action, predecessor):
        return digest(dict(baseline=asdict(self._baseline(identifier, state, task, item)), request=item['request'],
            request_id=request_id, action=action, predecessor=predecessor))


    def forensic_attempt_subject(self, task_id, identifier, request_id, action, *, predecessor=None):
        state, task, item = self._snapshot(task_id, identifier)
        return self._forensic_attempt_subject(state, task, identifier, item, request_id, data(action), predecessor)


    def begin_forensic(self, task_id, identifier, request_id, action, evidence, *, predecessor=None):
        _, task, _ = self._snapshot(task_id, identifier)
        logical = digest(dict(forensic_request=request_id, task_key=task['key'], requirement=identifier))
        return self.begin(task_id, identifier, action, logical_step=logical,
            _forensic=(request_id, evidence), _successor=(predecessor, evidence) if predecessor is not None else None)


    @staticmethod
    def retryable(facts):
        return (facts["risk"] is None and facts["dispatch"] in ("NOT_DISPATCHED", "DISPATCHED")
            and facts["stop"] in ("NOT_STARTED", "STOPPED") and facts["effect"] in ("NONE", "ABSENT", "REJECTED")
            and facts["verdict"] is None and facts["outcome"] in ("ERROR", "TIMEOUT", "NOTRUN", "UNKNOWN"))






    @staticmethod
    def _attempt_remaining(bound):
        from .runtime_limits import attempt_remaining
        return attempt_remaining(bound)

    @staticmethod
    def _sample_task_clock(task, bound):
        clock = task.get("execution_clock")
        if clock is not None and clock["open"] is not None and "recovery_ms" in clock["open"]:
            from .runtime_limits import clock_sample
            from .execution_supervisor import REAP_SECONDS, WORKSPACE_SECONDS
            cleanup_ms = (2 * REAP_SECONDS + WORKSPACE_SECONDS) * 1000 if bound.get("kind") in ("WORKER", "LOCAL") else 0
            task["execution_clock"] = clock_sample(clock, bound["domain"], bound["started_ms"],
                min(bound["limit_ms"] + cleanup_ms, clock["open"]["limit_ms"]))

    @staticmethod
    def _task_remaining(task, *, require_active=False):
        from .runtime_limits import clock_domain, clock_elapsed, BudgetRefusal
        clock = task.get("execution_clock")
        require(clock is not None and clock["waiting"] is None, "Current active-task authority is required")
        require(not require_active or clock["open"] is not None, "Actual task interval must remain active during execution")
        elapsed = 0
        if clock["open"] is not None:
            require(clock["open"]["domain"] == clock_domain(), "Reconcile the original task clock domain")
            elapsed = clock_elapsed(clock["open"], clock_domain(), int(time.monotonic() * 1000))
        remaining = clock["allowance_ms"] - clock["charged_ms"] - elapsed
        if remaining <= 0:raise BudgetRefusal("TASK_TIME_EXHAUSTED", "Cumulative active task allowance exhausted")
        return remaining

    def dispatch_clock_subject(self, task_id, identifier, permit, kind, seconds):
        state, task, item = self._snapshot(task_id, identifier)
        return digest({"baseline": asdict(self._baseline(identifier, state, task, item)),
            "permit": permit.token, "kind": kind, "seconds": seconds})

    def bind_dispatch_clock(self, task_id, identifier, permit, kind, seconds, evidence):
        """Bind once at actual dispatch admission; replay never renews it."""
        integer(seconds, 1)
        require(kind in ("LOCAL", "WORKER", "REQUEST"), "Unsupported dispatch clock")
        def transition(state, task, item):
            active = self._active(state, task, item, permit.token)
            require("lineage" in active and "facts" not in active, "Original unsettled bounded attempt required")
            require('forensic_request' not in active or kind == 'WORKER', 'Physical Forensic admission has only a Worker watchdog')
            require(seconds <= active["action"]["seconds"], "Dispatch watchdog exceeds original allowance")
            existing = active["dispatch_clock"]
            if existing is not None:
                require(existing["kind"] == kind and existing["limit_ms"] <= seconds * 1000,
                        "Cannot replace the original dispatch clock")
                return copy.deepcopy(existing)  # Bound readback; no dispatch capability.
            subject = digest({"baseline": asdict(self._baseline(identifier, state, task, item)),
                "permit": permit.token, "kind": kind, "seconds": seconds})
            self._verify(evidence, "dispatch-clock", subject)
            self._attempt_remaining(active["preparation_clock"])
            from .runtime_limits import clock_domain
            task_remaining = self._task_remaining(task, require_active=True)
            bound = {"kind": kind, "domain": clock_domain(), "started_ms": int(time.monotonic() * 1000),
                "limit_ms": min(seconds * 1000, task_remaining),
                "limit_source": "TASK" if task_remaining <= seconds * 1000 else "ATTEMPT"}
            active["dispatch_clock"] = bound
            self._sample_task_clock(task, bound)
            return copy.deepcopy(bound)
        return self._change(task_id, identifier, transition)[0]

    @staticmethod
    def settlement_subject(task_id, identifier, permit, facts):
        return digest({"task": task_id, "requirement": identifier, "permit": data(permit), "facts": facts})

    def settle(self, task_id, identifier, permit, facts, attestation):
        """Record authentic original facts after expiry, without new execution."""
        from .guard_schema import attempt_facts
        attempt_facts(facts)
        require(facts["attempt"] == permit.token and permit.decision.baseline.requirement_id == identifier,
                "Settlement names another original permit")
        require(permit.decision.baseline.task_key == key(task_id)
                and permit.decision.baseline.repository_id == self.memory.repository_id,
                "Settlement names another original task or repository")
        def transition(state, task, item):
            self._verify(attestation, "settlement", self.settlement_subject(task_id, identifier, permit, facts))
            active, last = item["active"], item["last"]
            if active is None:
                require(last is not None and last.get("settlement", {}).get("facts") == facts,
                        "Factual settlement conflicts with the original result")
                return
            require(active["id"] == permit.token, "Settlement names another active attempt")
            baseline = permit.decision.baseline
            require(active["context"] == {"repository_id": baseline.repository_id, "task_key": baseline.task_key,
                "revision": baseline.revision, "iteration": baseline.iteration, "generation": baseline.generation,
                "task_epoch": baseline.task_epoch}, "Settlement changed the original permit context")
            if "lineage" in active:
                require(all(facts[n] == active["lineage"][n] for n in ("logical_step", "predecessor")),
                        "Settlement changed the original attempt lineage")
            if 'forensic_request' in active:
                require(facts['verdict'] is None and facts['effect'] == 'NONE',
                    'Physical Forensic facts cannot substitute for a product judgment or external effect')
            if "facts" in active:
                old = active["facts"]
                require(set(old["evidence"]) <= set(facts["evidence"]) and facts["elapsed_ms"] >= old["elapsed_ms"],
                        "Refinement cannot erase prior evidence or resource usage")
                require(all(old[n] in ("UNKNOWN", None) or old[n] == facts[n]
                    for n in ("dispatch", "stop", "result", "effect", "verdict", "outcome", "stopped_at", "stop_clock", "risk")),
                    "Authentic earlier facts cannot be contradicted")
                require(old.get("finding") is None or old["finding"] == facts.get("finding"), "Known finding cannot be erased")
                require(all(facts.get("usage", {}).get(n, -1) >= amount for n, amount in old.get("usage", {}).items()),
                        "Measured original usage cannot be erased")
            if "usage" in facts and "resources" in item and item["resources"].get('schema_version') != 2:
                # Preserve authentic accounting of an old admitted record; new
                # attempts retain receipt usage without another cumulative meter.
                previous = active.get("observed_usage", dict(samples=0, payload_bytes=0))
                observed = item["resources"].setdefault("observed", dict(samples=0, payload_bytes=0))
                for name, amount in facts["usage"].items():
                    require(amount >= previous[name], "Original measured usage cannot decrease")
                    observed[name] += amount - previous[name]
                active["observed_usage"] = copy.deepcopy(facts["usage"])
            usage_overrun = any(amount > active["action"][name] for name, amount in facts.get("usage", {}).items())
            if facts["stop"] == "UNKNOWN" or facts["effect"] in ("UNKNOWN", "CONFLICTING"):
                active["facts"] = copy.deepcopy(facts)
                item["reason"] = "Original stop/effect fact remains unresolved; no successor dispatch"
                if facts["risk"] is not None or usage_overrun:self._terminal(item, "Authentic safety/authority/containment hazard", unsafe=True)
                return
            measured = data(Observation(Outcome(facts["outcome"]), tuple(facts["evidence"]), tuple(item["unresolved"]),
                risk=facts["risk"], finding=facts.get("finding"),
                elapsed_seconds=facts["elapsed_ms"] // 1000 if "usage" in facts else (facts["elapsed_ms"] + 999) // 1000,
                **facts.get("usage", {})))
            if facts["verdict"] is not None:
                self._account(item, active["action"], {**measured, "outcome": facts["verdict"]}, False)
            bound, stop_clock = active.get("dispatch_clock"), facts["stop_clock"]
            stop_after = None
            if bound is not None and stop_clock is not None and bound["domain"] == stop_clock["domain"]:
                require(stop_clock["observed_ms"] >= bound["started_ms"], "Stop observation predates original dispatch clock")
                stop_after = stop_clock["observed_ms"] > bound["started_ms"] + bound["limit_ms"]
            elif bound is None and "lineage" not in active and facts["stopped_at"] is not None:
                stop_after = facts["stopped_at"] > active["deadline"]  # Original legacy UTC meaning only.
            item["last_event"] = "attempt"
            item["last"] = {"context": active["context"], "action": active["action"], "observation": measured,
                "counters": copy.deepcopy(item["counters"]), "settlement": {"facts": copy.deepcopy(facts),
                    "accounted_at": self._now(), "accounting_after_reservation_utc": self._now() > active["deadline"],
                    "reported_duration_over_dispatch_limit": facts["elapsed_ms"] >
                        (bound or {"limit_ms": active["action"]["seconds"] * 1000})["limit_ms"],
                    "stop_observed_after_dispatch_limit": stop_after,
                    "accepted": False, "acceptance": None}}
            if item.get('resources', {}).get('schema_version') == 2:
                item['last']['settlement']['lineage'] = copy.deepcopy(active['lineage'])
            item["active"] = None
            if "preparation_clock" in active:
                from .runtime_limits import clock_domain
                interval = task.get("execution_clock", {}).get("open")
                if interval is not None and interval["domain"] == clock_domain():
                    self._sample_task_clock(task, {**active["preparation_clock"], "started_ms": int(time.monotonic() * 1000)})
                elif interval is not None and stop_clock is not None and interval["domain"] == stop_clock["domain"]:
                    # Original-domain native timing remains a known aggregate
                    # lower bound after reboot. Never cap an authentic overrun
                    # at the earlier dispatch reservation. Snapshot/reaping and
                    # subsequent preparation retain their separate finite bound.
                    known = max(stop_clock["observed_ms"], interval["started_ms"] + interval.get("observed_ms", 0))
                    self._sample_task_clock(task, {**active["preparation_clock"], "kind": "LOCAL", "started_ms": known})
            if facts["risk"] is not None or usage_overrun:
                self._terminal(item, "Authentic safety/authority/containment hazard", unsafe=True)
            elif (not active['bounded'] and item['mode'] == 'running' and item['plan'] is not None):
                if facts['verdict'] is None:
                    item.update(mode='ready', reason='Original bounded Developer followup retained; current independent progress is required')
                else:
                    item.update(mode='forensic', request=None, plan=None,
                        reason='Bounded Developer followup judgment retained; current independent reassessment is required')
            elif active['bounded']:
                if facts['verdict'] is None:
                    # Preserve the same independently admitted logical plan.
                    # A successor still needs positive retryable facts, current
                    # authority and remaining physical/role/resource allowance.
                    item['mode'] = 'ready'
                    item['reason'] = 'Original bounded execution fact settled; current successor authority or applicable judgment required'
                else:
                    item['mode'] = 'forensic'
                    item['request'] = item['plan'] = None
                    item['reason'] = 'Bounded judgment retained; current independent progress or remaining reassessment is required'
            else:
                self._threshold(item)
                if item["mode"] == "normal":item["reason"] = "Original attempt factually settled; future authority is separate"
        return self._change(task_id, identifier, transition)[1]

    def _successor_subject(self, state, task, identifier, item, predecessor, action):
        return digest({"baseline": asdict(self._baseline(identifier, state, task, item)),
            "predecessor": predecessor, "action": action})

    def _logical_stage_subject(self, state, task, identifier, item, logical, action):
        return digest({"baseline": asdict(self._baseline(identifier, state, task, item)),
            "logical_step": logical, "action": action})

    def logical_stage_subject(self, task_id, identifier, logical, action):
        state, task, item = self._snapshot(task_id, identifier)
        return self._logical_stage_subject(state, task, identifier, item, logical, data(action))

    def successor_subject(self, task_id, identifier, predecessor, action):
        state, task, item = self._snapshot(task_id, identifier)
        return self._successor_subject(state, task, identifier, item, predecessor, data(action))

    def successor(self, task_id, identifier, predecessor, action, attestation, *,
                  _allocation_fence=None, _assign_worker=None):
        state, task, item = self._snapshot(task_id, identifier)
        require("resources" in item and item["last"] is not None and "settlement" in item["last"],
                "A bounded settled predecessor is required")
        logical = item["last"]["settlement"]["facts"]["logical_step"]
        return self.begin(task_id, identifier, action, logical_step=logical, _successor=(predecessor, attestation),
                          _allocation_fence=_allocation_fence, _assign_worker=_assign_worker)

    def accept_settled(self, task_id, identifier, permit, measured, *, evidence):
        """Separately validate a retained judgment against the current context."""
        supplied = data(measured)
        observation(supplied)
        def transition(state, task, item):
            last = item["last"]
            require(item["active"] is None and last is not None and "settlement" in last,
                    "Original factual settlement is required before current acceptance")
            settled, facts = last["settlement"], last["settlement"]["facts"]
            require(facts["attempt"] == permit.token and facts["verdict"] is not None
                    and facts["stop"] == "STOPPED" and facts["risk"] is None
                    and measured.outcome == facts["verdict"] and measured.risk is None
                    and measured.progress is not None and last["context"] == self._context(state, task),
                    "Retained judgment is not applicable current independent progress")
            if settled["accepted"]:
                require(last["observation"] == supplied and settled["acceptance"]["evidence"] == data(evidence),
                        "Current acceptance conflicts with the original selected judgment")
                self._verify(evidence, "progress", settled["acceptance"]["subject"], authors=item["authors"])
                return
            require(item["mode"] not in ("unsafe", "operator"), "Actual terminal hazards cannot be accepted away")
            subject = digest({"baseline": asdict(self._baseline(identifier, state, task, item)),
                "permit": permit.token, "observation": supplied})
            require(self._progress(state, task, item, supplied, evidence, subject), "Actual independently verified progress required")
            self._account(item, last["action"], supplied, True)
            last["observation"], last["counters"] = supplied, copy.deepcopy(item["counters"])
            settled.update(accepted=True, acceptance={"subject": subject, "evidence": data(evidence)})
        return self._change(task_id, identifier, transition)[1]

    @staticmethod
    def _active(state: dict, task: dict, item: dict, token: str) -> dict:
        active = item["active"]
        if active is None or active["id"] != token:
            raise Conflict("Attempt token is absent, stale or already terminal")
        if active["context"] != ProgressGuard._context(state, task):
            raise Conflict("Attempt revision/generation changed; explicitly abandon it as incomplete")
        return active

    def progress_subject(self, task_id: str, identifier: str, permit: Permit, measured: Observation) -> str:
        state, task, item = self._snapshot(task_id, identifier)
        if item["active"] is None and item["last"] is not None and "settlement" in item["last"]:
            require(item["last"]["settlement"]["facts"]["attempt"] == permit.token
                    and item["last"]["context"] == self._context(state, task), "Selected settled result changed context")
        else:
            self._active(state, task, item, permit.token)
        observation(data(measured))
        return digest({"baseline": asdict(self._baseline(identifier, state, task, item)),
                       "permit": permit.token, "observation": data(measured)})

    def _progress(self, state: dict, task: dict, item: dict, measured: dict,
                  evidence: Attestation | None, subject: str) -> bool:
        proof = measured["progress"]
        if proof is None:
            require(measured["unresolved"] == item["unresolved"], "Acceptance cannot disappear without verified evidence")
            return False
        self._verify(evidence, "progress", subject, authors=item["authors"])
        kind = proof["kind"]
        identity = (proof["fact"] if kind in (ProgressKind.REQUIREMENT_VERIFIED, ProgressKind.DEPENDENCY_RESOLVED)
                    else task["source_revision"] if kind == ProgressKind.CORRECTION_APPROVED
                    else sorted(proof["evidence"]))
        fact = digest({"kind": kind, "identity": identity})
        require(fact not in item["seen_facts"], "Replayed evidence is not new progress")
        require(len(item["seen_facts"]) < MAX_FACTS, "Progress evidence capacity requires operator disposition")
        expected = list(item["unresolved"])
        kind = proof["kind"]
        if kind == ProgressKind.REQUIREMENT_VERIFIED:
            require(measured["outcome"] == Outcome.PASS and proof["fact"] in expected,
                    "Verification requires a newly satisfied admitted requirement and measured PASS")
            expected.remove(proof["fact"])
        elif kind == ProgressKind.DEPENDENCY_RESOLVED:
            require(proof["fact"] in item["pending_dependencies"], "Dependency was not admitted or already resolved")
            item["pending_dependencies"].remove(proof["fact"])
        elif kind == ProgressKind.CAUSE_NARROWED:
            require(proof["parent_cause"] == item["cause"] and proof["fact"] != item["cause"],
                    "Narrowing must extend the accepted cause chain")
            item["cause"] = proof["fact"]
        elif kind == ProgressKind.CORRECTION_APPROVED:
            require(measured["outcome"] == Outcome.PASS, "An independently approved correction requires measured PASS")
            item["approval"] = {"context": self._context(state, task), "reviewer": evidence.reviewer,
                                "reference": evidence.reference, "subject": subject}
        require(measured["unresolved"] == expected, "Unresolved acceptance set differs from proved transition")
        item["unresolved"] = expected
        item["seen_facts"].append(fact)
        return True

    @staticmethod
    def _account(item: dict, action_data: dict, measured: dict, meaningful: bool) -> None:
        if meaningful:
            item["counters"] = {name: 0 for name in COUNTERS.split()}
            item["forensic_round"] = 0
            item["request"] = None
            item["plan"] = None
            item["campaign_runs"] = 0
            item["mode"] = "normal"
            item["reason"] = "Independently established progress against the accepted baseline"
            return
        counters = item["counters"]
        counters["stalls"] += 1
        if measured["outcome"] in BAD_OUTCOMES:
            counters["failures"] += 1
        if action_data["kind"] == ActionKind.CORRECTION:
            counters["corrections"] += 1
        if measured["finding"] is not None:
            counters["reviews"] += 1

    def observe(self, task_id: str, identifier: str, permit: Permit,
                measured: Observation, *, evidence: Attestation | None = None) -> Decision:
        return self._observe(task_id, identifier, permit, measured, evidence=evidence)

    def observe_stage(self, task_id: str, identifier: str, permit: Permit, measured: Observation, *, factual=False) -> Decision:
        """Close a verified internal personal stage, not a progress verdict.

        The default is refusal. The owning authority must verify the fixed
        prospective stage and actual receipt/effect at this exact checkpoint.
        All context, hazard, deadline and lifetime accounting paths still run.
        """
        return self._observe(task_id, identifier, permit, measured, stage=True, factual_stage=factual)

    def _observe(self, task_id: str, identifier: str, permit: Permit,
                 measured: Observation, *, evidence: Attestation | None = None, stage=False, factual_stage=False) -> Decision:
        require(isinstance(measured, Observation), "Expected a typed guard observation")
        input_error = None
        try:
            supplied = data(measured)
            observation(supplied)
        except ADPError as exc:
            supplied = None
            input_error = exc
        def transition(state: dict, task: dict, item: dict) -> None:
            if item["mode"] in ("unsafe", "operator"):
                raise GuardRefusal(self._decision(identifier, state, task, item), phase="ACCOUNTING")
            active = item["active"]
            if active is None or active["id"] != permit.token:
                raise Conflict("Attempt token is absent, stale or already terminal")
            require("facts" not in active, "Retained original facts require authenticated settlement refinement")
            now = self._now()
            risk = measured.risk if isinstance(measured.risk, str) and measured.risk in (
                "safety", "authority", "contamination", "containment") else None
            exceeded = any(type(getattr(measured, name)) is int and getattr(measured, name) > active["action"][budget]
                           for name, budget in (("elapsed_seconds", "seconds"), ("samples", "samples"),
                                                ("payload_bytes", "payload_bytes")))
            neutral_stage = stage and factual_stage and supplied is not None and risk is None and not exceeded
            if neutral_stage:
                # Factual consumption of an existing observation reservation,
                # never another read or a successful project judgment. The
                # owning qualifier must prove the original charge/result/stop.
                qualify = getattr(self.authority, 'qualify_stage', None)
                require(not active['bounded'] and active.get('dispatch_clock') is None
                    and measured.progress is None and measured.finding is None and risk is None
                    and measured.unresolved == tuple(item['unresolved']) and callable(qualify)
                    and qualify(state, task, identifier, permit, measured, factual=True) is True,
                    'Original operational stage lacks authenticated quiescent facts')
            if 'lineage' in active:
                # This entry is pure current-authorized bookkeeping. Actual
                # dispatched work must first use factual B/C settlement.
                require(active['dispatch_clock'] is None, 'Dispatched work requires factual settlement')
                expired = False
            else:expired = not neutral_stage and (now < active['started'] or now > active['deadline'])
            unsafe = risk is not None or expired or exceeded
            if unsafe:
                # A reported hazard takes precedence over inadmissible progress
                # or ancillary malformed fields. Never leave a reusable permit.
                measured_data = copy.deepcopy(supplied) if supplied is not None else data(
                    Observation(Outcome.UNKNOWN, ("guard:invalid-payload-with-risk",), (), risk=risk or "containment"))
                measured_data["progress"] = None
                measured_data["unresolved"] = list(item["unresolved"])
                measured_data["risk"] = risk or "containment"
                meaningful = False
            else:
                self._active(state, task, item, permit.token)
                if input_error is not None:
                    raise input_error
                if measured.progress is not None:
                    require(self._qualified_accounting(state, task), "Unqualified accounting episode cannot attest new progress")
                measured_data = supplied
                subject = digest({"baseline": asdict(self._baseline(identifier, state, task, item)),
                                  "permit": permit.token, "observation": measured_data})
                if stage:
                    qualify = getattr(self.authority, "qualify_stage", None)
                    require(not active["bounded"] and (neutral_stage or measured.outcome == Outcome.PASS) and measured.progress is None and measured.finding is None
                            and measured.risk is None and measured.unresolved == tuple(item["unresolved"])
                            and callable(qualify)
                            and (neutral_stage or qualify(state, task, identifier, permit, measured) is True),
                            "Internal stage lacks exact prospective authority and observed completion")
                    # Qualification is observational but may take time. The
                    # original permit must still be live when it finishes.
                    if not neutral_stage and 'lineage' not in active and not active["started"] <= self._now() <= active["deadline"]:
                        unsafe = True
                        measured_data = {**measured_data, "outcome": Outcome.UNKNOWN, "risk": "containment"}
                    meaningful = False
                else:
                    meaningful = self._progress(state, task, item, measured_data, evidence, subject)
            semantic_stage = neutral_stage and measured.outcome == Outcome.FAIL
            if not stage or unsafe or semantic_stage:
                self._account(item, active["action"], measured_data, meaningful)
            item["last_event"] = "attempt"
            item["last"] = {"context": active["context"], "action": active["action"],
                            "observation": measured_data, "counters": copy.deepcopy(item["counters"])}
            item["active"] = None
            if unsafe:
                self._terminal(item, "Safety, authority, contamination or containment violation; operator disposition required", unsafe=True)
            elif not active['bounded'] and item['mode'] == 'running' and item['plan'] is not None and not meaningful:
                if stage:
                    item.update(mode='ready', reason='Original bounded Developer followup observation retained')
                else:
                    item.update(mode='forensic', request=None, plan=None,
                        reason='Bounded Developer followup judgment retained; current independent reassessment is required')
            elif active["bounded"] and not meaningful:
                if item["forensic_round"] >= 2:
                    self._terminal(item, "Both bounded proofs failed without narrowing; further exploration requires an operator decision")
                else:
                    item["mode"] = "forensic"
                    item["reason"] = "Bounded proof did not narrow uncertainty; one renewed independent reassessment remains"
                    item["request"] = None
                    item["plan"] = None
            elif not stage or semantic_stage:
                self._threshold(item)
        _, decision = self._change(task_id, identifier, transition)
        return decision

    def abandon(self, task_id: str, identifier: str, *, evidence_reference: str) -> Decision:
        """Acknowledge interrupted/stale work as UNKNOWN; never silently retry it."""
        string(evidence_reference)
        def transition(state: dict, task: dict, item: dict) -> None:
            self._abandon_transition(state, task, item, identifier, evidence_reference)
        _, decision = self._change(task_id, identifier, transition)
        return decision

    def _abandon_transition(self, state, task, item, identifier, evidence_reference):
        """Existing lock-held transition, shared with exact archival fencing."""
        if item["mode"] in ("unsafe", "operator"):
            raise GuardRefusal(self._decision(identifier, state, task, item), phase="ACCOUNTING")
        active = item["active"]
        require(active is not None, "There is no reserved attempt to abandon")
        require("facts" not in active, "Retained original facts require authenticated settlement refinement")
        expired = self._now() < active["started"] or self._now() > active["deadline"]
        measured = data(Observation(Outcome.UNKNOWN, (evidence_reference,), tuple(item["unresolved"])))
        self._account(item, active["action"], measured, False)
        item["last_event"] = "attempt"
        item["last"] = {"context": active["context"], "action": active["action"],
                        "observation": measured, "counters": copy.deepcopy(item["counters"])}
        item["active"] = None
        if expired:
            self._terminal(item, "An interrupted attempt exceeded containment; operator disposition required", unsafe=True)
        elif active["bounded"]:
            if item["forensic_round"] >= 2:
                self._terminal(item, "Second bounded proof interrupted; operator decision required")
            else:
                item.update(mode="forensic", reason="Interrupted bounded proof needs the final independent reassessment", request=None, plan=None)
        else:
            self._threshold(item)

    def request_forensic(self, task_id: str, identifier: str) -> ForensicRequest:
        def transition(state: dict, task: dict, item: dict) -> dict:
            if item["mode"] != "forensic" or item["active"] is not None:
                raise GuardRefusal(self._decision(identifier, state, task, item))
            campaign = item["campaign"]
            require(campaign is None or campaign["stopped"] is not None or None not in campaign["results"],
                    "Complete the finite campaign before independent reassessment")
            existing = item["request"]
            context = self._context(state, task)
            if existing is not None and existing["context"] == context:
                return copy.deepcopy(existing)
            if existing is None:
                if item['forensic_round'] >= 2:raise GuardRefusal(self._decision(identifier, state, task, item))
                item["forensic_round"] += 1
            baseline = digest(item)
            from_campaign = item["last_event"] == "campaign"
            refs = ([campaign["spec"]["evidence_reference"]] if from_campaign else
                    item["last"]["observation"]["evidence"] if item["last"] else ["guard:unfalsifiable-proposals"])
            observed = [outcome for outcome in campaign["results"] if outcome is not None] if from_campaign else []
            latest_context = campaign["context"] if from_campaign else item["last"]["context"] if item["last"] else context
            request = {"id": digest({"baseline": baseline, "context": context}),
                       "round": item["forensic_round"], "context": context, "baseline": baseline,
                       "excluded_authors": list(item["authors"]), "evidence": refs,
                       "contract": item["contract"], "gate": item["gate"], "unresolved": list(item["unresolved"]),
                       "counters": copy.deepcopy(item["counters"]),
                       "hypothesis": ("Finite campaign method: " + campaign["spec"]["inventory"][len(observed) - 1]
                                      if from_campaign else item["last"]["action"]["hypothesis"] if item["last"] else None),
                       "outcome": observed[-1] if from_campaign else item["last"]["observation"]["outcome"] if item["last"] else None,
                       "observation_context": copy.deepcopy(latest_context),
                       "cause": item["cause"], "reason": item["reason"]}
            item["request"] = request
            return copy.deepcopy(request)
        request, _ = self._change(task_id, identifier, transition)
        return request

    def forensic_subject(self, task_id: str, identifier: str, result: ForensicReport) -> str:
        _, _, item = self._snapshot(task_id, identifier)
        report(data(result))
        return digest({"request": item["request"], "report": data(result)})

    def accept_forensic(self, task_id: str, identifier: str, result: ForensicReport,
                        evidence: Attestation) -> Decision:
        result_data = data(result)
        report(result_data)
        def transition(state: dict, task: dict, item: dict) -> None:
            request = item["request"]
            require(item["mode"] == "forensic" and request is not None
                    and result.request_id == request["id"], "Forensic result is stale or unsolicited")
            require(item['active'] is None, 'Original physical Forensic attempt must be factually settled before its report is accepted')
            require(request["context"] == self._context(state, task), "Forensic exact revision/generation changed")
            self._verify(evidence, "forensic", digest({"request": request, "report": result_data}),
                         authors=item["authors"])
            item["plan"] = {"report": result_data, "reviewer": evidence.reviewer,
                            "reference": evidence.reference, 'execution_step': None}
            if result.classification in (Classification.SCOPE_MISMATCH, Classification.DEPENDENCY_DEFECT):
                self._terminal(item, "Independent finding requires the responsible owner/operator; no in-scope execution admitted")
            elif result.plan is None:
                self._terminal(item, "Independent review supplied no finite discriminating exit; operator decision required")
            else:
                item["mode"] = "ready"
                item["reason"] = "One independently reviewed bounded proof is available; uncertainty remains explicit"
        _, decision = self._change(task_id, identifier, transition)
        return decision

    def require_approval(self, task_id: str, identifier: str) -> Baseline:
        state, task, item = self._snapshot(task_id, identifier)
        decision = self._decision(identifier, state, task, item)
        if (decision.kind != DecisionKind.ALLOW or item["approval"] is None
                or item["approval"]["context"] != self._context(state, task)):
            if decision.kind in (DecisionKind.STOP_UNSAFE, DecisionKind.OPERATOR_DECISION_REQUIRED):
                raise GuardRefusal(decision)
            raise GuardRefusal(Decision(DecisionKind.FORENSIC_REQUIRED,
                "Independent correction approval is absent or invalidated by source/generation change", decision.baseline))
        approval = item["approval"]
        self._verify(Attestation(approval["reviewer"], approval["reference"], approval["subject"]),
                     "progress", approval["subject"], authors=item["authors"])
        return decision.baseline

    def campaign_subject(self, task_id: str, identifier: str, spec: Campaign) -> str:
        state, task, item = self._snapshot(task_id, identifier)
        campaign_spec(data(spec))
        return digest({"baseline": asdict(self._baseline(identifier, state, task, item)), "campaign": data(spec)})

    def start_campaign(self, task_id: str, identifier: str, spec: Campaign,
                       evidence: Attestation) -> str:
        proposed = data(spec)
        campaign_spec(proposed)
        def transition(state: dict, task: dict, item: dict) -> str:
            if item["mode"] in ("unsafe", "operator", "ready", "running") or item["active"] is not None:
                raise GuardRefusal(self._decision(identifier, state, task, item))
            require(item["request"] is None, "Finish the outstanding forensic request before starting a campaign")
            require(item["campaign_runs"] == 0, "Another census without verified progress requires operator disposition")
            subject = digest({"baseline": asdict(self._baseline(identifier, state, task, item)), "campaign": proposed})
            self._verify(evidence, "campaign", subject)
            require(task["source_revision"] is not None, "Campaign requires an exact source revision")
            now = self._now()
            campaign = {"id": subject, "context": self._context(state, task), "spec": proposed,
                        "results": [None] * len(spec.inventory), "started": now, "deadline": now + spec.seconds,
                        "last_time": now, "samples": 0, "payload_bytes": 0, "stopped": None,
                        "active_case": None, "interruption": None}
            item["campaign"] = campaign
            item["campaign_runs"] = 1
            # Reserve the worst-case representation before admitting the survey.
            campaign["results"] = [Outcome.TIMEOUT] * len(spec.inventory)
            encode(state)
            campaign["results"] = [None] * len(spec.inventory)
            return subject
        token, _ = self._change(task_id, identifier, transition)
        return token

    def next_case(self, task_id: str, identifier: str, token: str) -> CasePermit:
        """Durably reserve exactly one next method before returning a case permit."""
        def transition(state: dict, task: dict, item: dict) -> dict | None:
            campaign = item["campaign"]
            require(campaign is not None and campaign["id"] == token, "Campaign token is stale")
            if item["mode"] in ("unsafe", "operator") or campaign["stopped"] is not None:
                return None
            if campaign["active_case"] is not None:
                return None
            if None not in campaign["results"]:
                raise Conflict("Campaign is complete")
            now = self._now()
            if (campaign["context"] != self._context(state, task) or now < campaign["last_time"]
                    or now > campaign["deadline"]):
                campaign["stopped"] = "stale source/generation, clock or deadline"
                self._terminal(item, "Campaign containment no longer holds", unsafe=True)
                return None
            index = campaign["results"].index(None)
            case_id = campaign["spec"]["inventory"][index]
            case = {"id": digest({"campaign": token, "index": index, "sequence": item["sequence"]}),
                    "case_id": case_id, "index": index, "started": now}
            campaign["active_case"] = case
            campaign["last_time"] = now
            return copy.deepcopy(case)
        case, decision = self._change(task_id, identifier, transition)
        if case is None:
            if decision.kind not in (DecisionKind.STOP_UNSAFE, DecisionKind.OPERATOR_DECISION_REQUIRED):
                decision = Decision(DecisionKind.FORENSIC_REQUIRED,
                    "Record or explicitly abandon the already reserved case before admitting another", decision.baseline, "campaign")
            raise GuardRefusal(decision)
        return CasePermit(case["id"], case["case_id"], Decision(DecisionKind.ALLOW,
            "Only this reserved method in the fixed campaign is admitted", decision.baseline, "campaign"))

    @staticmethod
    def _case(item: dict, token: str, permit: CasePermit) -> tuple[dict, dict]:
        campaign = item["campaign"]
        require(campaign is not None and campaign["id"] == token, "Campaign token is stale")
        if item["mode"] in ("unsafe", "operator") or campaign["stopped"] is not None:
            raise Conflict("Campaign is stopped")
        case = campaign["active_case"]
        if (not isinstance(permit, CasePermit) or case is None
                or case["id"] != permit.token or case["case_id"] != permit.case_id):
            raise Conflict("An exact durably reserved case permit is required")
        return campaign, case

    def record_case(self, task_id: str, identifier: str, token: str, permit: CasePermit,
                    outcome: Outcome, *, samples: int = 0, payload_bytes: int = 0,
                    risk: str | None = None) -> Decision:
        recognized_risk = risk if isinstance(risk, str) and risk in ("safety", "authority", "contamination", "containment") else None
        input_error = None
        try:
            require(isinstance(outcome, str) and outcome in set(Outcome) - {Outcome.UNKNOWN}, "Invalid campaign measured outcome")
            integer(samples)
            integer(payload_bytes)
            if risk is not None:
                require(recognized_risk is not None, "Invalid campaign stop reason")
        except ADPError as exc:
            input_error = exc
        def transition(state: dict, task: dict, item: dict) -> None:
            campaign, case = self._case(item, token, permit)
            index = case["index"]
            now = self._now()
            stale = campaign["context"] != self._context(state, task)
            sample_overflow = type(samples) is int and samples > campaign["spec"]["samples"] - campaign["samples"]
            payload_overflow = type(payload_bytes) is int and payload_bytes > campaign["spec"]["payload_bytes"] - campaign["payload_bytes"]
            exceeded = now < campaign["last_time"] or now > campaign["deadline"] or sample_overflow or payload_overflow
            unsafe = stale or exceeded or recognized_risk is not None
            if input_error is not None and not unsafe:
                raise input_error
            actual = outcome if isinstance(outcome, str) and outcome in set(Outcome) - {Outcome.UNKNOWN} else Outcome.ERROR
            observed_samples = samples if type(samples) is int and samples >= 0 else 0
            observed_payload = payload_bytes if type(payload_bytes) is int and payload_bytes >= 0 else 0
            campaign["results"][index] = actual
            campaign["active_case"] = None
            campaign["last_time"] = now
            # Saturating overflow sentinels remain bounded even when an invalid
            # or near-integer-limit measurement accompanies the real hazard.
            campaign["samples"] = min(campaign["spec"]["samples"] + 1, campaign["samples"] + observed_samples)
            campaign["payload_bytes"] = min(campaign["spec"]["payload_bytes"] + 1, campaign["payload_bytes"] + observed_payload)
            measured = data(Observation(Outcome(actual), (campaign["spec"]["evidence_reference"],), tuple(item["unresolved"])))
            self._account(item, {"kind": ActionKind.CHECK}, measured, False)
            item["last_event"] = "campaign"
            if unsafe:
                campaign["stopped"] = "stale revision/generation" if stale else recognized_risk or "containment"
                self._terminal(item, "Campaign stopped for a real safety, contamination or containment constraint", unsafe=True)
            else:
                self._threshold(item)
        _, decision = self._change(task_id, identifier, transition)
        state, task, item = self._snapshot(task_id, identifier)
        campaign = item["campaign"]
        if campaign["stopped"] is None and None in campaign["results"]:
            return Decision(DecisionKind.ALLOW, "Only another durably reserved remaining case may proceed", decision.baseline, "campaign")
        return decision

    def abandon_case(self, task_id: str, identifier: str, token: str, permit: CasePermit,
                     *, evidence_reference: str) -> Decision:
        """Acknowledge a lost runner result as ERROR and stop the affected census."""
        string(evidence_reference)
        def transition(state: dict, task: dict, item: dict) -> None:
            campaign, case = self._case(item, token, permit)
            campaign["results"][case["index"]] = Outcome.ERROR
            campaign["active_case"] = None
            campaign["interruption"] = {"case_id": case["case_id"], "evidence": evidence_reference}
            campaign["stopped"] = "interrupted case; runner outcome unavailable"
            measured = data(Observation(Outcome.ERROR, (evidence_reference,), tuple(item["unresolved"])))
            self._account(item, {"kind": ActionKind.CHECK}, measured, False)
            item["last_event"] = "campaign"
            self._terminal(item, "Interrupted in-flight method needs operator disposition; no method PASS is inferred", unsafe=True)
        _, decision = self._change(task_id, identifier, transition)
        return decision

    def campaign_summary(self, task_id: str, identifier: str) -> dict:
        _, _, item = self._snapshot(task_id, identifier)
        campaign = item["campaign"]
        require(campaign is not None, "No campaign has been admitted")
        inventory = campaign["spec"]["inventory"]
        quarantined = set(campaign["spec"]["quarantined"])
        results = [outcome or Outcome.NOTRUN for outcome in campaign["results"]]
        raw = Counter(results)
        effective = Counter(outcome for case, outcome in zip(inventory, results) if case not in quarantined)
        counts = {outcome.value: effective[outcome] for outcome in Outcome if outcome != Outcome.UNKNOWN}
        counts["QUARANTINED"] = len(quarantined)
        return {"original_denominator": len(inventory), "inventory_digest": digest({"inventory": inventory}),
                "counts": counts, "raw_counts": {outcome.value: raw[outcome] for outcome in Outcome if outcome != Outcome.UNKNOWN},
                "observed": sum(outcome is not None for outcome in campaign["results"]),
                "attempted": sum(outcome not in (Outcome.SKIP, Outcome.NOTRUN) for outcome in results),
                "complete": None not in campaign["results"], "stopped": campaign["stopped"],
                "all_observed_pass": campaign["stopped"] is None and not quarantined and all(outcome == Outcome.PASS for outcome in results),
                "formal_acceptance": False}
