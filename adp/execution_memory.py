"""Conductor extension using the accepted M1 transaction, token and queue."""
from __future__ import annotations

import copy
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from threading import get_ident

from .errors import ADPError
from .execution_schema import execution_schema
from .schema import require


class EffectReceiptError(ADPError):
    """A local evidence failure is not an unconfirmed HTTP process or a retry."""

_INVOCATIONS = ContextVar("adp_invocation_leases", default=())

class _InvocationLease:
    def __init__(self, path):
        self.path = path
        self.owner = get_ident()
        self.pid = os.getpid()
        self.active = True

    def holds(self, directory):
        return (self in _INVOCATIONS.get() and self.active and self.pid == os.getpid()
                and self.owner == get_ident() and self.path == directory / "conductor-invocation.lock")


@contextmanager
def invocation_lock(directory, *, lease=None, memory=None):
    import fcntl
    from .config import safe_path
    from .errors import Conflict
    path = safe_path(directory / "conductor-invocation.lock")
    if lease is not None:
        require(type(lease) is _InvocationLease and lease.holds(directory),
                "The caller must hold the exact Conductor invocation lock")
        if memory is None:
            yield lease
        else:
            require(memory.control == directory, "Owning memory differs from invocation lock")
            with memory.owning(lease):
                yield lease
        return
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    owned = _InvocationLease(path)
    token = None
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Conflict("Another Conductor invocation owns this local execution queue") from exc
        token = _INVOCATIONS.set((*_INVOCATIONS.get(), owned))
        if memory is None:
            yield owned
        else:
            require(memory.control == directory, "Owning memory differs from invocation lock")
            with memory.owning(owned):
                yield owned
    finally:
        if token is not None:
            _INVOCATIONS.reset(token)
        owned.active = False
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


class QueuedMemory:
    """Serialized internal observation through the one canonical reader."""
    def __init__(self, memory):
        self._memory = memory

    def __getattr__(self, name):
        return getattr(self._memory, name)

    def observation(self, **kwargs):
        # Internal parallel consumers retain the existing mutation queue.
        # Public inspect/status delegates directly to the nonblocking reader.
        from .storage import _MUTEX
        with _MUTEX:
            return self._memory.observation(**kwargs)

class ExecutionJournal:
    def __init__(self, memory, *, clock=None):
        self.memory = memory
        self.clock = clock or (lambda: int(time.time()))

    @staticmethod
    def effect_subject(action):
        from .discovery_schema import digest
        return digest({k: v for k, v in action.items() if k not in ("status", "observation")})

    def _effect(self, execution, state, tasks, identifier, expected, baseline=None):
        from .guard import ProgressGuard
        from .schema import KEY
        require(type(identifier) is str and KEY.fullmatch(identifier), "Exact original effect identity required")
        actual = execution["actions"].get(identifier)
        require(actual is not None and self.effect_subject(actual) == self.effect_subject(expected)
                and actual["generation"] == state["generation"], "Original effect or owning generation changed")
        task = tasks[actual["task_key"]]
        require(task["source_revision"] == actual["revision"], "Original effect source changed")
        # M1 source iteration is bound below by the original Guard context.
        # It is not the Conductor's independent logical product iteration.
        if baseline is not None:
            context = ProgressGuard._context(state, task)
            from .schema import key
            expected_context = (baseline if type(baseline) is dict else
                {name: (key(baseline.task_id) if name == "task_key" and hasattr(baseline, "task_id")
                        else getattr(baseline, name)) for name in context})
            require(context == expected_context,
                    "Original effect accounting incarnation changed")
        return actual, task

    def _response_path(self, identifier):
        from .config import safe_path
        from .schema import KEY
        require(type(identifier) is str and KEY.fullmatch(identifier), "Unsafe original effect identity")
        return safe_path(self.memory.control / ("effect-response-" + identifier + ".json"))

    def _claim(self, identifier, action, binding):
        """An existing consumed claim is usable only for its exact action."""
        from .config import load_json, safe_path
        from .discovery_schema import digest
        from .policy_types import Operation
        target, path, claim = binding
        require(target.memory_id == self.memory.repository_id and action["source_ref"] == target.ref,
                "Original dispatch repository/source binding changed")
        if action["operation"] == Operation.PUSH:
            prefix = "network-cas-"
            expected = {"intent": identifier, "generation": action["generation"], "repository": target.memory_id,
                "github_node": target.node_id, "github_database_id": target.database_id, "endpoint": target.fingerprint,
                "ref": action["target"], "old": action["expected_target"], "new": action["revision"],
                "action": digest({k: action[k] for k in ("task_key", "generation", "operation", "revision", "source_ref", "target", "expected_target", "payload")})}
            require(action["target"] == target.ref, "Original PUSH target changed")
        else:
            require(action["operation"] in (Operation.PR, Operation.MERGE, Operation.REPORT), "Unsupported original effect")
            prefix = "forge-intent-"
            expected = {"intent": identifier, "generation": action["generation"], "payload": digest(action["payload"]),
                "operation": action["operation"], "repository": str(target.database_id)}
        require(path == safe_path(self.memory.control / (prefix + identifier + ".json"))
                and claim == expected and load_json(path, protected=True) == expected,
                "Original one-use claim, path or effect identity changed")

    def retain_response(self, identifier, expected, claim_path, claim, summary, stop, baseline, *, target):
        """One immutable original response fact, never a canonical status/ALLOW.

        Called only by a consumed dispatch's final native request. No checkpoint
        is added while a later immutable object write still holds its old fence.
        """
        from .config import load_json
        from .discovery_schema import digest
        from .guard import ProgressGuard
        from .schema import encode
        from .storage import atomic
        def retain(execution, state, tasks):
            action, task = self._effect(execution, state, tasks, identifier, expected, baseline)
            self._claim(identifier, action, (target, claim_path, claim))
            require(action["status"] == "SUBMITTED", "Original submitted dispatch changed")
            original_guard = None
            if hasattr(baseline, "requirement_id"):
                item = ProgressGuard._get(state, task, baseline.requirement_id)
                active = item["active"]
                if active is not None and item["sequence"] == baseline.sequence:
                    original_guard = {"requirement": baseline.requirement_id, "sequence": baseline.sequence,
                        "token": active["id"], "started": active["started"], "deadline": active["deadline"]}
            receipt = {"schema_version": 1, "action": identifier, "subject": self.effect_subject(action),
                "repository": self.memory.repository_id, "owner": digest(state["owner"]),
                "context": ProgressGuard._context(state, task), "claim": digest(claim),
                "response": summary, "stop": stop, "guard": original_guard}
            self._validate_response(receipt)
            path = self._response_path(identifier)
            if path.exists():
                require(load_json(path, 8192, protected=True) == receipt, "Original response evidence changed")
            else:
                atomic(path, encode(receipt, 8192), replace=False)
        try:
            self.change(retain)
            from .runtime_limits import reached
            reached("effect.response_retained")
        except (ADPError, OSError):
            raise EffectReceiptError("Original response evidence was not durably retained; no retry") from None

    @staticmethod
    def _validate_response(receipt):
        from .schema import fields, integer
        from .execution_schema import fingerprint
        fields(receipt, "schema_version action subject repository owner context claim response stop guard")
        require(type(receipt["schema_version"]) is int and receipt["schema_version"] == 1,
                "Unsupported original effect response")
        for name in ("action", "subject", "owner", "claim"):
            fingerprint(receipt[name])
        fields(receipt["response"], "acknowledged digest")
        require(type(receipt["response"]["acknowledged"]) is bool, "Unknown response acknowledgement")
        fingerprint(receipt["response"]["digest"])
        fields(receipt["stop"], "confirmed request_timely operation_timely observed_at elapsed_ms domain started_ns observed_ns request_deadline_ns operation_deadline_ns")
        for name in ("confirmed", "request_timely", "operation_timely"):
            require(type(receipt["stop"][name]) is bool, "Malformed original stop evidence")
        integer(receipt["stop"]["observed_at"]); integer(receipt["stop"]["elapsed_ms"])
        fingerprint(receipt["stop"]["domain"])
        for name in ("started_ns", "observed_ns", "request_deadline_ns", "operation_deadline_ns"):
            integer(receipt["stop"][name])
        stop = receipt["stop"]
        require(stop["request_timely"] == (stop["confirmed"] and stop["started_ns"] <= stop["observed_ns"] <= stop["request_deadline_ns"])
                and stop["operation_timely"] == (stop["confirmed"] and stop["started_ns"] <= stop["observed_ns"] <= stop["operation_deadline_ns"]),
                "Original clock-bound evidence is inconsistent")
        if receipt["guard"] is not None:
            fields(receipt["guard"], "requirement sequence token started deadline")
            fingerprint(receipt["guard"]["requirement"]); fingerprint(receipt["guard"]["token"])
            for name in ("sequence", "started", "deadline"):
                integer(receipt["guard"][name])

    def response(self, identifier, expected, claim_path, claim, *, target, baseline=None):
        """Read a retained original fact. Missing legacy evidence stays UNKNOWN."""
        from .config import load_json
        from .discovery_schema import digest
        from .guard import ProgressGuard
        self._claim(identifier, expected, (target, claim_path, claim))
        path = self._response_path(identifier)
        if not path.exists():
            return None
        receipt = load_json(path, 8192, protected=True)
        self._validate_response(receipt)
        from .codex_runtime import _host_identity
        require(receipt["stop"]["domain"] == digest(_host_identity()), "Original response clock/host context is unavailable")
        observed = self.inspect()
        state, tasks = observed["state"], observed["tasks"]
        _, task = self._effect(state["execution"], state, tasks, identifier, expected, baseline)
        require(observed["local_owner"] and receipt["action"] == identifier
                and receipt["subject"] == self.effect_subject(expected)
                and receipt["repository"] == self.memory.repository_id
                and receipt["owner"] == digest(state["owner"])
                and receipt["context"] == ProgressGuard._context(state, task)
                and receipt["claim"] == digest(claim) and load_json(claim_path, protected=True) == claim,
                "Original response belongs to another subject, owner or claim")
        return receipt

    def observe_effect(self, identifier, expected, observation, baseline, *, binding, witness=None, persist=None):
        """Retain exact authenticated presence before unrelated future checks.

        The native observer, not an ACK or caller-supplied diagnostic count,
        authenticates presence. Local ownership/CAS is still checked under lock.
        """
        from .execution_types import ExternalObservation
        from .guard_types import data
        from .config import load_json
        from .discovery_schema import digest
        from .policy_types import Operation
        require(type(observation) is ExternalObservation and observation.status == "PRESENT",
                "An exact independent effect observation is required")
        target, claim_path, claim = binding
        require(target.memory_id == self.memory.repository_id and expected["source_ref"] == target.ref,
                "Observed effect repository/source binding differs")
        operation, payload = expected["operation"], expected["payload"]
        if operation == Operation.PUSH:
            require(observation.reference == expected["target"] == target.ref
                    and observation.revision == expected["revision"] and observation.body_digest is None,
                    "Observed PUSH does not match its exact original target/SHA")
        else:
            require(type(witness) is dict, "Native original-effect witness required")
            if operation == Operation.MERGE:
                pull, commit = witness["pull"], witness["commit"]
                require(observation.reference == payload["pull"]["url"] and commit["sha"] == observation.revision
                        and commit["tree"]["sha"] == payload["source_tree"]
                        and [p["sha"] for p in commit["parents"]] == ([payload["expected_base"], expected["revision"]]
                            if payload["method"] == "merge" else [payload["expected_base"]])
                        and str(pull["id"]) == payload["pull"]["id"] and pull["merged"] is True
                        and pull["merge_commit_sha"] == observation.revision, "Original merged effect witness differs")
            else:
                require(observation.revision == expected["revision"]
                        and observation.body_digest == digest(payload["body"]), "Observed body/source differs")
                if operation == Operation.PR:
                    pull = witness
                    require(type(pull["number"]) is int and pull["number"] > 0
                            and observation.reference == pull["html_url"] == target.endpoint + "/pull/" + str(pull["number"])
                            and pull["body"] == payload["body"] + "\n\n<!-- adp-product:v1:" + identifier + " -->"
                            and pull["title"] == payload["title"] and pull["draft"] is payload["draft"],
                            "Original PR identity/body differs")
                else:
                    require(operation == Operation.REPORT, "Unsupported external observation")
                    comment = witness["comment"]
                    require(type(comment["id"]) is int and comment["id"] > 0
                            and observation.reference == comment["html_url"] == payload["target"] + "#issuecomment-" + str(comment["id"])
                            and payload["target"].startswith(target.endpoint + "/issues/")
                            and comment["body"] == payload["body"] + "\n\n<!-- adp-product:v1:" + identifier + " -->"
                            and comment["user"]["id"] == witness["actor"], "Original report identity/body/actor differs")
                    pull = None
            if pull is not None:
                from .schema import integer, string
                integer(pull["id"], 1); string(pull["node_id"], 256)
                require(pull["head"]["sha"] == expected["revision"]
                        and pull["head"]["ref"] == payload["head_ref"].removeprefix("refs/heads/")
                        and pull["base"]["ref"] == payload["base_ref"].removeprefix("refs/heads/")
                        and all(str(ref["repo"]["id"]) == str(target.database_id)
                            and ref["repo"]["node_id"] == target.node_id and ref["repo"]["full_name"] == target.owner + "/" + target.name
                            for ref in (pull["head"], pull["base"])), "Original PR repository/source witness differs")
        def retain(execution, state, tasks):
            action, _ = self._effect(execution, state, tasks, identifier, expected, baseline)
            self._claim(identifier, action, binding)
            require(action["status"] in ("SUBMITTED", "OBSERVED"), "No submitted original effect to reconcile")
            newly = action["status"] != "OBSERVED"
            if not newly:
                require(action["observation"] == data(observation), "Original observed effect changed")
            else:
                action.update(status="OBSERVED", observation=data(observation))
            if persist is not None:
                persist()
            return newly
        if self.change(retain):
            from .runtime_limits import reached
            reached("effect.observed")

    def update_effect(self, identifier, expected, observed, baseline, persist, *, binding):
        """Update only an original private accounting receipt under M1 fencing."""
        from .config import load_json
        from .guard_types import data
        def update(execution, state, tasks):
            action, _ = self._effect(execution, state, tasks, identifier, expected, baseline)
            self._claim(identifier, action, binding)
            require(action["status"] == "OBSERVED" and action["observation"] == data(observed),
                    "Original qualified effect or claim changed before accounting")
            persist()
        self.change(update)

    def account_effect(self, identifier, expected, observed, guard, permit, reference, receipt,
                       *, pending=None, persist_pending=None, expected_action=None, binding, witness=None):
        """Reconcile the original reservation; never admit or grant progress.

        Existing Guard.observe owns its own mutation lock/checkpoint. A crash
        between these existing checkpoints must replay the same sequence and
        exact canonical normalization, not spend another permit.
        """
        from .guard_types import Observation, Outcome, data
        from .guard import ProgressGuard
        from .discovery_schema import digest, typed
        baseline = permit.decision.baseline
        owning = self.inspect()
        require(owning["local_owner"], "Only the current local Conductor may reconcile original accounting")
        task_id = owning["tasks"][baseline.task_key]["id"]
        state, task, item = guard._snapshot(task_id, baseline.requirement_id)
        require(state["owner"] == owning["state"]["owner"], "Original accounting owner changed")
        action, _ = self._effect(state["execution"], state, {task["key"]: task}, identifier, expected, baseline)
        self._claim(identifier, action, binding)
        require(action["status"] == "OBSERVED" and action["observation"] == data(observed),
                "Accounting needs the original independently observed effect")
        context = ProgressGuard._context(state, task)
        if receipt is not None:
            self._validate_response(receipt)
            require(receipt["action"] == identifier and receipt["subject"] == self.effect_subject(action)
                    and receipt["repository"] == self.memory.repository_id and receipt["owner"] == digest(state["owner"])
                    and receipt["context"] == context and receipt["claim"] == digest(binding[2]),
                    "Original accounting response belongs to a different effect or owner")
        def same_action(value):
            if expected_action is not None:
                return value == expected_action
            hypotheses = {"PR": identifier, "MERGE": "personal:personal-merge:" + identifier,
                          "REPORT": "personal:personal-report:" + identifier}
            return (value["actor"] == "personal:coordinator" and value["kind"] == "CHECK"
                    and value["hypothesis"] == hypotheses.get(expected["operation"]))
        if item["active"] is None:
            last = item["last"]
            if not (item["sequence"] == baseline.sequence + 1 and last is not None and last["context"] == context):
                require(item["mode"] in ("unsafe", "operator"), "Original effect accounting history changed")
                return None, guard._decision(baseline.requirement_id, state, task, item)
            actual = last["observation"]
            require(actual["evidence"] == [reference] and actual["unresolved"] == list(baseline.unresolved)
                    and actual["progress"] is None and actual["finding"] is None
                    and actual["outcome"] in ("PASS", "UNKNOWN") and actual["risk"] in (None, "containment")
                    and (actual["risk"] is None or item["mode"] == "unsafe") and same_action(last["action"]),
                    "Original effect accounting evidence differs")
            if pending is not None:
                normalized = {**pending, "progress": None, "unresolved": list(baseline.unresolved), "risk": "containment"}
                require(actual in (pending, normalized, {**normalized, "outcome": "UNKNOWN"}),
                        "Canonical guard result is not the original closed normalization")
            return typed(Observation, actual), guard._decision(baseline.requirement_id, state, task, item)
        require(item["sequence"] == baseline.sequence and item["active"]["id"] == permit.token
                and item["active"]["context"] == context
                and same_action(item["active"]["action"]),
                "Original effect permit, sequence or action changed")
        if item["mode"] in ("unsafe", "operator"):
            return None, guard._decision(baseline.requirement_id, state, task, item)
        require(digest(item) == baseline.record_digest, "Original reservation changed before effect accounting")
        active, now = item["active"], guard._now()
        stop = receipt["stop"] if receipt is not None else None
        original_guard = receipt["guard"] if receipt is not None else None
        timely = (stop is not None and original_guard is not None and original_guard["token"] == permit.token
                  and original_guard["started"] == active["started"] and original_guard["deadline"] == active["deadline"]
                  and stop["confirmed"] and stop["request_timely"] and stop["operation_timely"]
                  and active["started"] <= stop["observed_at"] <= active["deadline"])
        unsafe = not timely or not active["started"] <= now <= active["deadline"]
        measured = (typed(Observation, pending) if pending is not None else
                    Observation(Outcome.UNKNOWN if unsafe else Outcome.PASS, (reference,), baseline.unresolved,
                                risk="containment" if unsafe else None))
        require(measured.evidence == (reference,) and measured.unresolved == baseline.unresolved
                and measured.progress is None and measured.finding is None and measured.outcome in (Outcome.PASS, Outcome.UNKNOWN)
                and measured.risk in (None, "containment"), "Pending effect result changed")
        if persist_pending is not None and pending is None:
            self.update_effect(identifier, expected, observed, baseline, lambda: persist_pending(data(measured)), binding=binding)
        if unsafe:
            from dataclasses import replace
            measured = replace(measured, outcome=Outcome.UNKNOWN, risk="containment", progress=None)
        guard.observe(task_id, baseline.requirement_id, permit, measured)
        from .runtime_limits import reached
        reached("effect.accounted")
        # Return the actual committed outcome, including a deadline crossed
        # inside observe(), rather than rewriting it to the proposed outcome.
        return self.account_effect(identifier, expected, observed, guard, permit, reference, receipt,
            pending=data(measured), expected_action=expected_action, binding=binding, witness=witness)

    def effect_accounting(self, identifier, guard, permit, reference, *, observed=None, current=None, expected_action=None):
        """Read original accounting, never observe, reserve or grant progress.

        A corrected source may retain an older effect. Its last result must bind
        the ORIGINAL permit context; source iteration is not a product counter.
        The sole active exception is the exact next owning permit on this same
        requirement, before it has replaced that predecessor's last result.
        """
        from .guard_types import DecisionKind
        from .guard import ProgressGuard
        observed = self.inspect() if observed is None else observed
        state, baseline = observed["state"], permit.decision.baseline
        task = observed["tasks"][baseline.task_key]
        item = guard._get(state, task, baseline.requirement_id)
        decision = guard._decision(baseline.requirement_id, state, task, item).kind
        if item["mode"] in ("unsafe", "operator"):
            return "UNRESOLVED_TERMINAL", decision
        own = item["active"] is not None and current is not None and current.decision.baseline.requirement_id == baseline.requirement_id
        if own:
            active = guard._active(state, task, item, current.token)
            own = (item["mode"] == "normal" and item["sequence"] == current.decision.baseline.sequence
                and current.decision.baseline.sequence == baseline.sequence + 2
                and active["started"] <= guard._now() < active["deadline"])
        if item["active"] is not None and not own:
            return "PENDING", decision
        action = state["execution"]["actions"].get(identifier)
        if action is None or action["status"] != "OBSERVED":
            return "PENDING", decision
        context = {name: getattr(baseline, name) for name in ProgressGuard._context(state, task)}
        last = item["last"]
        valid = (action["task_key"] == baseline.task_key and action["generation"] == baseline.generation == state["generation"]
            and action["revision"] == baseline.revision
            and state["progress_guard"]["task_epochs"][task["key"]] == baseline.task_epoch
            and action["observation"] is not None and action["observation"]["status"] == "PRESENT"
            and last is not None and last["context"] == context
            and last["observation"]["evidence"] == [reference] and last["observation"]["outcome"] == "PASS"
            and last["observation"]["risk"] is None and last["observation"]["progress"] is None
            and last["observation"]["finding"] is None and last["observation"]["unresolved"] == list(baseline.unresolved)
            and (last["action"] == expected_action if expected_action is not None else
                last["action"]["actor"] == "personal:coordinator" and last["action"]["kind"] == "CHECK"
                and last["action"]["hypothesis"] == {"PR": identifier,
                    "REPORT": "personal:personal-report:" + identifier}.get(action["operation"]))
            and (item["sequence"] == baseline.sequence + 1 if not own else True))
        if not valid:
            return "UNKNOWN", decision
        return "RECORDED", DecisionKind.ALLOW if own else decision


    def inspect(self):
        observed = self.memory.observation()
        require(observed["health"] == "SYNCED", "Execution needs synchronized memory; use explicit recovery")
        require(observed["state"]["schema_version"] == 3, "Current execution schema is required")
        return observed

    def seed_job(self, task_id, expected_admission, job):
        """One original M1 assignment and complete execution seed checkpoint."""
        from .guard import ProgressGuard
        from .schema import key
        from .execution_schema import job_schema
        job_schema(job)
        require(job.get('seed') is not None and job['permit'] is None
            and job['status'] == 'PREPARED' and job['dispatch_state'] == 'PREPARED', 'An original undispatched Worker seed is required')
        with self.memory.transaction():
            head, state, tasks = self.memory._start()
            require(state['schema_version'] == 3, 'Current execution schema is required')
            task = self.memory._task(tasks, task_id)
            execution = state['execution']['tasks'][key(task_id)]
            require(execution['admission'] == expected_admission and execution['revision'] == job['revision']
                and execution['source_ref'] == job['source_ref'] and state['generation'] == job['generation']
                and ProgressGuard._context(state, task) == job['seed']['context'], 'Worker seed admission/source/owner changed')
            require(all(j['status'] in ('COMPLETE', 'CANCELLED') for j in execution['jobs'].values())
                and all(a['status'] != 'pending' for a in task['assignments'].values()),
                'An unfinished original assignment or Worker needs reconciliation before another seed')
            assignment = self.memory._assign(state, tasks, task_id, 'worker:' + job['request_id'])
            execution['jobs'][assignment['assignment_id']] = copy.deepcopy(job)
            execution_schema(state['execution'], self.memory.repository_id)
            self.memory._checkpoint(head, state, tasks)
            return assignment['assignment_id']

    def cancel_unadmitted_job(self, task_id, identifier, assignment_id, expected):
        """Retire only an original seed proven never admitted by its Guard owner."""
        from .guard import ProgressGuard
        from .schema import key
        from .storage import temporary_slot
        with self.memory.transaction():
            head, state, tasks = self.memory._start()
            task = self.memory._task(tasks, task_id)
            job = state['execution']['tasks'][key(task_id)]['jobs'][assignment_id]
            item = ProgressGuard._get(state, task, identifier)
            require(job == expected and ('forensic_request' in job.get('seed', {}) or 'logical_step' in job.get('seed', {}))
                and job['permit'] is None and job['result'] is None and job['facts_checkpoint'] is None
                and job['status'] == job['dispatch_state'] == 'PREPARED'
                and job['generation'] == state['generation']
                and job['seed']['context'] == ProgressGuard._context(state, task)
                and item['active'] is None and item['sequence'] == job['seed']['guard_sequence'],
                'Original Forensic seed admission is unresolved; reconcile before cancellation')
            assignment = task['assignments'][assignment_id]
            require(assignment['status'] == 'pending' and assignment['result'] is None
                and not any(p.exists() for p in (self.memory.inbox / (key(assignment_id) + '.json'),
                    temporary_slot(self.memory.inbox / (key(assignment_id) + '.json')))),
                'Original Forensic delivery needs reconciliation')
            job['status'] = 'COMPLETE'  # Bookkeeping closure only; no physical permit or result was created.
            assignment['status'] = 'incomplete'
            self.memory._checkpoint(head, state, tasks)



    def change(self, callback):
        with self.memory.transaction():
            head, state, tasks = self.memory._start()
            require(state["schema_version"] == 3, "Current execution schema is required")
            before = copy.deepcopy(state["execution"])
            coordination = copy.deepcopy({k: v for k, v in state.items() if k != "execution"})
            original_tasks = copy.deepcopy(tasks)
            result = callback(state["execution"], state, tasks)
            require(coordination == {k: v for k, v in state.items() if k != "execution"}
                    and original_tasks == tasks, "Execution journal cannot mutate accepted task/guard/owner fields")
            execution_schema(state["execution"], self.memory.repository_id)
            if before != state["execution"]:
                self.memory._checkpoint(head, state, tasks)
            return result
