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
        return digest({k: v for k, v in action.items() if k not in ("status", "observation", "effect")})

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

    def unclaimed_effect(self, identifier):
        """Native contradiction fence only; the original seed proves nonadmission."""
        from .config import safe_path
        from .policy_schema import fingerprint
        fingerprint(identifier)
        paths = [self.memory.control/(prefix+identifier+'.json') for prefix in
            ('network-cas-', 'forge-intent-', 'ticket-intent-', 'effect-response-')]
        paths.append(self.memory.control/'network-effects'/identifier)
        return not any(safe_path(p).exists() or p.is_symlink() for p in paths)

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

    def observe_effect(self, identifier, expected, observation, baseline, *, binding, witness=None, persist=None, actor=None, service=None):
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
            if operation == Operation.PR and 'effect' in expected:
                require(type(actor) is int and actor > 0 and type(witness.get('user')) is dict
                    and witness['user'].get('id') == actor, 'Original PR native author/provenance is unverified')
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
        def original_facts(state, action):
            effect = action.get('effect')
            if effect is None or effect['permit'] is None:return None
            token = effect['permit']['token']
            def at(item):
                facts = ((item['active'] or {}).get('facts') if (item['active'] or {}).get('id') == token else
                    (item['last'] or {}).get('settlement', {}).get('facts'))
                return facts if facts is not None and facts['attempt'] == token else None
            facts = at(state['progress_guard']['requirements'][effect['seed']['requirement']])
            if facts is None and effect['facts_checkpoint'] is not None:
                original, _ = self.memory._read_ref(effect['facts_checkpoint'])
                facts = at(original['progress_guard']['requirements'][effect['seed']['requirement']])
            return facts
        def compatible(facts):
            require(facts is None or facts['effect'] not in ('NONE','ABSENT','REJECTED'),
                'Later presence contradicts original settled nonexecution/absence/rejection; requalification required')
        state = self.inspect()['state']
        current = state['execution']['actions'].get(identifier,{})
        if current.get('effect',{}).get('permit') is not None:
            compatible(original_facts(state,current))
            require(service is not None and service.target == target and service.journal is not None
                and service.control == service.journal.memory.control == self.memory.control,
                'Original native service/journal binding differs')
            # Refuse native negatives before the canonical transaction, so the
            # owning view remains available for factual settlement in finally.
            native = self.effect_facts(identifier,service)
            require(native['effect'] not in ('NONE','ABSENT','REJECTED'),
                'Presence contradicts original native nonexecution/absence/rejection; requalification required')
            require(native['stop'] == 'STOPPED', 'Original native stop is unconfirmed; presence cannot be projected')
        def retain(execution, state, tasks):
            action, _ = self._effect(execution, state, tasks, identifier, expected, baseline)
            self._claim(identifier, action, binding)
            require(action["status"] in ("SUBMITTED", "OBSERVED"), "No submitted original effect to reconcile")
            compatible(original_facts(state,action))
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

    def effect_row(self, identifier):
        execution = self.inspect()['state']['execution']
        return execution['actions'][identifier] if identifier in execution['actions'] else execution['ticket_effects'][identifier]

    def effect_task(self, row):
        return row['task_id'] if 'task_id' in row else self.inspect()['tasks'][row['task_key']]['id']

    def set_effect(self, identifier, **values):
        def update(execution,state,tasks):
            rows = execution['actions'] if identifier in execution['actions'] else execution['ticket_effects']
            rows[identifier]['effect'].update(values)
        self.change(update)

    def declare_effect(self, identifier, row, guard, task_id, requirement, logical, action, *, predecessor=None, collection="actions"):
        """Existing action journal retains C's original admission operands."""
        from .guard_types import data
        state, task, item = guard._snapshot(task_id, requirement)
        row = copy.deepcopy(row)
        row['effect'] = dict(permit=None, clock=None, logical_step=logical, predecessor=predecessor,
            facts_checkpoint=None, seed=dict(action=data(action), context=guard._context(state, task),
                requirement=requirement, sequence=item['sequence']))
        def declare(execution, state, tasks):
            require(collection in ('actions','ticket_effects') and identifier not in execution[collection], 'Physical effect attempt already exists')
            execution[collection][identifier] = row
        if collection == 'ticket_effects':
            # The existing M1 assignment and its owning seed are one checkpoint.
            with self.memory.transaction():
                head,state,tasks=self.memory._start()
                task=self.memory._task(tasks,task_id)
                require(guard._context(state,task) == row['effect']['seed']['context']
                    and state['generation'] == row['generation'], 'Original ticket declaration context changed')
                assignment=self.memory._assign(state,tasks,task_id,'ticket:'+identifier)
                row['assignment']=assignment['assignment_id']
                declare(state['execution'],state,tasks)
                execution_schema(state['execution'],self.memory.repository_id)
                self.memory._checkpoint(head,state,tasks)
        else:
            self.change(declare)
        return row

    @staticmethod
    def effect_identity(actions, identifier, logical):
        from .discovery_schema import digest
        if identifier == logical:return True
        return any(a.get('effect',{}).get('logical_step') == logical and (
            aid == identifier or a['effect']['permit'] is not None
                and digest(dict(logical_step=logical,predecessor=a['effect']['permit']['token'])) == identifier)
            for aid,a in actions.items())

    def effect_predecessor(self, identifier, logical):
        from .discovery_schema import digest
        actions = self.inspect()['state']['execution']['actions']
        if identifier in actions:return actions[identifier]['effect']['predecessor']
        parents = [a['effect']['permit']['token'] for a in actions.values()
            if a.get('effect',{}).get('logical_step') == logical and a['effect']['permit'] is not None
            and digest(dict(logical_step=logical,predecessor=a['effect']['permit']['token'])) == identifier]
        require(len(parents) == (0 if identifier == logical else 1), 'Original physical predecessor is missing or ambiguous')
        return parents[0] if parents else None

    def retired_effect(self, identifier, guard):
        row = self.inspect()['state']['execution']['actions'].get(identifier)
        if row is None or 'effect' not in row:return False
        facts = self.effect_prior(identifier, guard)
        return facts is not None and guard.retryable(facts)

    def retire_coordination(self,task_id,assignment_id):
        """Close original nonexecuting M1 bookkeeping from its authentic C facts."""
        from .schema import key
        with self.memory.transaction():
            head,state,tasks=self.memory._start()
            job=state['execution']['tasks'][key(task_id)]['jobs'][assignment_id]
            require(job['role'] == 'COORDINATION' and job['dispatch_state'] == 'PREPARED'
                and job['result'] is None and job.get('facts_checkpoint') is not None,
                'Original nonexecuting coordination is missing')
            original,_=self.memory._read_ref(job['facts_checkpoint'])
            facts=original['progress_guard']['requirements'][job['permit']['decision']['baseline']['requirement_id']]['last']['settlement']['facts']
            require(facts['attempt'] == job['permit']['token'] and facts['stop'] == 'NOT_STARTED'
                and facts['dispatch'] == 'NOT_DISPATCHED' and facts['effect'] == 'NONE',
                'Original coordination was not positively nonexecuted')
            assignment=tasks[key(task_id)]['assignments'][assignment_id]
            require(assignment['worker'] == 'worker:'+job['request_id'] and assignment['result'] is None
                and assignment['status'] in ('pending','incomplete') and assignment['generation'] == job['generation'] == state['generation']
                and not (self.memory.inbox/(key(assignment_id)+'.json')).exists(), 'Original coordination delivery differs')
            job['status']='COMPLETE';assignment['status']='incomplete'
            self.memory._checkpoint(head,state,tasks)

    def ticket_assignment(self,identifier,*,pending=False):
        """Existing ticket assignment only; no result, child or physical allowance."""
        from .schema import key
        from .guard import ProgressGuard
        with self.memory.transaction():
            head,state,tasks=self.memory._start()
            row=state['execution']['ticket_effects'][identifier];effect=row['effect']
            task=tasks[key(row['task_id'])];assignment=task['assignments'][row['assignment']]
            require(row['generation'] == state['generation'] == assignment['generation']
                and assignment['worker'] == 'ticket:'+identifier and assignment['result'] is None
                and assignment['status'] in ('pending','incomplete')
                and not (self.memory.inbox/(key(row['assignment'])+'.json')).exists(), 'Original ticket assignment/delivery differs')
            item=state['progress_guard']['requirements'][row['requirement']]
            if pending:
                require(row['status'] == 'PREPARED' and effect['permit'] is not None
                    and item['active'] is not None and item['active']['id'] == effect['permit']['token']
                    and item['active']['lineage']['logical_step'] == effect['logical_step'], 'Original ticket admission is missing')
            elif effect['permit'] is None:
                require(row['status'] == 'PREPARED' and item['active'] is None
                    and not (self.memory.control/('ticket-intent-'+identifier+'.json')).exists(),
                    'Original ticket declaration may already have dispatched')
            else:
                require(effect['facts_checkpoint'] is not None,'Original ticket settlement is missing')
                original,_=self.memory._read_ref(effect['facts_checkpoint'])
                facts=original['progress_guard']['requirements'][row['requirement']]['last']['settlement']['facts']
                require(facts['attempt'] == effect['permit']['token'] and ProgressGuard.retryable(facts),
                    'Original ticket attempt is not positively settled and retryable')
            desired='pending' if pending else 'incomplete'
            if assignment['status'] != desired:
                assignment['status']=desired;self.memory._checkpoint(head,state,tasks)

    def reserve_effect(self, identifier, guard, proof, *, clock=True, admit=True, _allocation_fence=None):
        try:
            permit=self._reserve_effect(identifier,guard,proof,clock=clock,admit=admit, _allocation_fence=_allocation_fence)
        except ADPError:
            row=self.effect_row(identifier)
            if 'task_key' in row and row['effect']['permit'] is None:
                _,_,item=guard._snapshot(self.effect_task(row),row['effect']['seed']['requirement'])
                seed=row['effect']['seed']
                from .guard import MAX_STEP_ATTEMPTS
                settled=(item['last'] or {}).get('settlement',{})
                exhausted=(item['mode'] == 'operator' and settled.get('lineage',{}).get('ordinal') == MAX_STEP_ATTEMPTS
                    and settled.get('facts',{}).get('attempt') == row['effect']['predecessor']
                    and item['last']['context'] == seed['context'])
                if item['active'] is None and (item['sequence'] == seed['sequence'] or exhausted):
                    from .execution_types import ExternalObservation
                    from .guard_types import data
                    self.change(lambda e,s,t:e['actions'][identifier].update(status='OBSERVED',
                        observation=data(ExternalObservation('UNKNOWN','network:unadmitted',row['revision']))))
            if 'task_id' in row and row['effect']['permit'] is None:
                _,_,item=guard._snapshot(row['task_id'],row['requirement'])
                if item['active'] is None:
                    self.ticket_assignment(identifier)
            raise
        row=self.effect_row(identifier)
        if 'task_id' in row and row['status'] == 'PREPARED':
            self.ticket_assignment(identifier,pending=True)
        return permit

    def _reserve_effect(self, identifier, guard, proof, *, clock=True, admit=True, _allocation_fence=None):
        """Recover original admission gaps; a cold call never dispatches that attempt."""
        from .discovery_schema import typed
        from .guard_types import Action, Permit, data
        row = self.effect_row(identifier)
        effect = row['effect'];seed = effect['seed'];task_id = self.effect_task(row)
        rid = seed['requirement']
        state, task, item = guard._snapshot(task_id, rid)
        require(seed['context'] == guard._context(state, task), 'Original effect source/owner changed')
        if effect['permit'] is None:
            if item['active'] is None:
                require(admit, 'Original effect has no applied admission to recover; observation grants no attempt')
                require(item['sequence'] == seed['sequence'], 'Original effect admission history changed')
                action = typed(Action, seed['action'])
                if effect['predecessor'] is None:
                    subject = guard.logical_stage_subject(task_id, rid, effect['logical_step'], action)
                    guard.begin(task_id, rid, action, logical_step=effect['logical_step'],
                        stage_evidence=proof('logical-stage', subject, {'action_id':identifier}), _allocation_fence=_allocation_fence)
                else:
                    subject = guard.successor_subject(task_id, rid, effect['predecessor'], action)
                    guard.successor(task_id, rid, effect['predecessor'], action,
                        proof('successor', subject, {'action_id':identifier}), _allocation_fence=_allocation_fence)
                state, task, item = guard._snapshot(task_id, rid)
            active = item['active']
            require(active is not None and active.get('lineage', {}).get('logical_step') == effect['logical_step']
                and active['lineage']['predecessor'] == effect['predecessor'] and active['action'] == seed['action']
                and active['context'] == seed['context'] and item['sequence'] == seed['sequence'] + 1,
                'Another admission cannot supply this original external effect')
            permit = Permit(active['id'], guard.inspect(task_id, rid))
            def bind(execution,state,tasks):
                rows=execution['actions'] if identifier in execution['actions'] else execution['ticket_effects']
                current=rows[identifier]
                if current.get('observation',{} ) is not None and (current.get('observation') or {}).get('reference') == 'network:unadmitted':
                    current.update(status='PREPARED',observation=None)
                current['effect'].update(permit=data(permit),clock=active['dispatch_clock'])
            self.change(bind)
            effect = self.effect_row(identifier)['effect']
        permit = typed(Permit, effect['permit'])
        if clock and effect['clock'] is None:
            seconds = seed['action']['seconds']
            subject = guard.dispatch_clock_subject(task_id, rid, permit, 'REQUEST', seconds)
            bound = guard.bind_dispatch_clock(task_id, rid, permit, 'REQUEST', seconds,
                proof('dispatch-clock', subject, {'action_id':identifier}))
            self.set_effect(identifier,clock=bound)
        return typed(Permit, self.effect_row(identifier)['effect']['permit'])

    def effect_prior(self, identifier, guard, *, recover=False):
        row = self.effect_row(identifier);effect = row['effect']
        if effect['permit'] is None:return None
        token = effect['permit']['token']
        task_id=self.effect_task(row)
        _,_,current=guard._snapshot(task_id,effect['seed']['requirement'])
        latest=((current['active'] or {}).get('facts') if (current['active'] or {}).get('id') == token else
            (current['last'] or {}).get('settlement',{}).get('facts'))
        if latest is not None and latest['attempt'] == token:
            recorded=None
            if effect['facts_checkpoint'] is not None:
                original,_=self.memory._read_ref(effect['facts_checkpoint'])
                item=original['progress_guard']['requirements'][effect['seed']['requirement']]
                recorded=((item['active'] or {}).get('facts') if (item['active'] or {}).get('id') == token else
                    (item['last'] or {}).get('settlement',{}).get('facts'))
            if recorded != latest and recover:
                self.set_effect(identifier,facts_checkpoint=self.memory.observation()['checkpoint'])
            return latest
        if effect['facts_checkpoint'] is not None:
            state, _ = self.memory._read_ref(effect['facts_checkpoint'])
            item = state['progress_guard']['requirements'][effect['seed']['requirement']]
        else:
            task_id = self.effect_task(row)
            _, _, item = guard._snapshot(task_id, effect['seed']['requirement'])
        facts = ((item['active'] or {}).get('facts') if (item['active'] or {}).get('id') == token else
            (item['last'] or {}).get('settlement', {}).get('facts'))
        if facts is None or facts['attempt'] != token:return None
        if effect['facts_checkpoint'] is None and recover:
            checkpoint = self.memory.observation()['checkpoint']
            self.set_effect(identifier,facts_checkpoint=checkpoint)
        return facts

    def effect_facts(self, identifier, service, *, observed_at=None):
        """Factual network outcome from original native ownership and native readback.

        TRANSFER proves ref mutation was never armed. A final request with an
        unknown response remains UNKNOWN even if a later listing looks empty.
        """
        from .discovery_schema import digest
        row = self.effect_row(identifier);effect = row['effect']
        permit = effect['permit'];bound = effect['clock']
        require(permit is not None, 'Original physical admission is missing')
        directory = service.effect_path(identifier)
        native = service._effect_record(identifier) if (directory/'owner.json').exists() else None
        confirmed = False
        if native is not None:
            confirmed, native = service.recover_request(identifier)
        prepared = row['status'] == 'PREPARED' and not service.unconfirmed_contexts()
        declared = native is not None and native['phase'] == 'DECLARED' and native['request'] is None
        nonexecution = prepared or declared and confirmed
        observation = (row['observation'] if 'observation' in row else
            dict(status='PRESENT',revision=row['observed_revision'],receipt=row['receipt']) if row['status'] == 'OBSERVED' else None)
        present = observation is not None and observation['status'] == 'PRESENT'
        final = native['final_request'] if native is not None else None
        safe = native is not None and confirmed and (native['phase'] != 'EFFECT'
            or final is not None and final['status'] == 'NOT_LAUNCHED')
        rejected=native is not None and confirmed and not safe and service.rejected(identifier)
        clock = ((native['request'] or {}).get('stop_clock') if native is not None else None)
        elapsed = (max(0, clock['observed_ms'] - bound['started_ms'])
            if clock is not None and bound is not None and clock['domain'] == bound['domain'] else 0)
        operation = native['operation'] if native is not None else None
        if operation is not None and bound is not None and operation['domain'] == bound['domain']:
            elapsed = max(elapsed,max(0,operation['observed_ms']-bound['started_ms']))
        return dict(attempt=permit['token'], logical_step=effect['logical_step'], predecessor=effect['predecessor'],
            dispatch='NOT_DISPATCHED' if nonexecution else 'DISPATCHED' if confirmed else 'UNKNOWN',
            stop='NOT_STARTED' if nonexecution else 'STOPPED' if confirmed else 'UNKNOWN',
            result=None, effect='NONE' if nonexecution else 'ABSENT' if safe else 'REJECTED' if rejected else 'PRESENT' if present and confirmed else 'UNKNOWN',
            verdict=None, outcome='NOTRUN' if nonexecution else 'ERROR' if safe or rejected else 'PASS' if present and confirmed else 'UNKNOWN',
            evidence=['network:owner:' + digest(native), 'network:observation:' + digest(observation)],
            observed_at=self.clock() if observed_at is None else observed_at, stopped_at=None,
            stop_clock=clock if not nonexecution and confirmed else None, elapsed_ms=elapsed, risk=None)

    def settle_effect(self, identifier, guard, service, proof):
        from .discovery_schema import typed
        from .guard_types import Permit
        row = self.effect_row(identifier);effect = row['effect']
        prior = self.effect_prior(identifier, guard,recover=True)
        if prior is not None and prior['stop'] != 'UNKNOWN' and prior['effect'] not in ('UNKNOWN','CONFLICTING'):
            return prior
        facts = self.effect_facts(identifier, service)
        if prior is not None:
            facts['evidence'] = list(dict.fromkeys([*prior['evidence'], *facts['evidence']]))
            facts['elapsed_ms'] = max(prior['elapsed_ms'], facts['elapsed_ms'])
            if all(v == prior[k] for k,v in facts.items() if k != 'observed_at'):return prior
        task_id = self.effect_task(row);rid = effect['seed']['requirement']
        permit = typed(Permit, effect['permit'])
        subject = guard.settlement_subject(task_id, rid, permit, facts)
        guard.settle(task_id, rid, permit, facts, proof('settlement', subject, dict(action_id=identifier, facts=facts)))
        checkpoint = self.memory.observation()['checkpoint']
        self.set_effect(identifier,facts_checkpoint=checkpoint)
        return facts

    def effect_transition(self, guard, service, purpose, subject, payload):
        """Semantic verifier shared by the existing personal/operator proof owners."""
        from .discovery_schema import typed
        from .guard_types import Action, Permit
        row = self.effect_row(payload['action_id']);effect = row['effect']
        task_id = self.effect_task(row);rid = effect['seed']['requirement']
        action = typed(Action, effect['seed']['action'])
        if purpose == 'logical-stage':
            expected = guard.logical_stage_subject(task_id, rid, effect['logical_step'], action)
        elif purpose == 'successor':
            expected = guard.successor_subject(task_id, rid, effect['predecessor'], action)
        elif purpose == 'dispatch-clock':
            expected = guard.dispatch_clock_subject(task_id, rid, typed(Permit,effect['permit']), 'REQUEST', action.seconds)
        elif purpose == 'settlement':
            facts = payload['facts']
            actual = self.effect_facts(payload['action_id'], service, observed_at=facts['observed_at'])
            prior = self.effect_prior(payload['action_id'], guard)
            if prior is not None:
                actual['evidence'] = list(dict.fromkeys([*prior['evidence'], *actual['evidence']]))
                actual['elapsed_ms'] = max(prior['elapsed_ms'], actual['elapsed_ms'])
            require(actual == facts, 'Original external-effect facts differ from authentic native ownership')
            expected = guard.settlement_subject(task_id, rid, typed(Permit,effect['permit']), facts)
        else:
            raise ADPError('Unsupported original effect transition')
        require(expected == subject, 'Original external-effect transition differs')
        return True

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
        if 'effect' in action:
            facts = self.effect_prior(identifier, guard,recover=True)
            action=self.effect_row(identifier)
            require(facts is not None and facts['attempt'] == permit.token and facts['effect'] == 'PRESENT'
                and facts['stop'] == 'STOPPED', 'Original external effect lacks authentic factual settlement')
            # C already owns the exact charge and immutable factual checkpoint.
            # Lateness does not erase native presence or create a product judgment.
            state_at, _ = self.memory._read_ref(action['effect']['facts_checkpoint'])
            original = state_at['progress_guard']['requirements'][baseline.requirement_id]
            actual = original['last']['observation']
            require(original['last']['settlement']['facts'] == facts, 'Original factual checkpoint differs')
            return typed(Observation, actual), guard._decision(baseline.requirement_id, state, task, item)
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
        action = state['execution']['actions'].get(identifier)
        if action is not None and 'effect' in action:
            facts = self.effect_prior(identifier, guard)
            valid = (facts is not None and facts['attempt'] == permit.token and facts['effect'] == 'PRESENT'
                and facts['stop'] == 'STOPPED' and action['status'] == 'OBSERVED'
                and action['revision'] == baseline.revision and action['generation'] == baseline.generation == state['generation']
                and action['effect']['seed']['context'] == guard._context(state, task))
            return ('RECORDED' if valid else 'PENDING'), decision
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
                and job['permit'] is None and job['result'] is None and job.get('facts_checkpoint') is None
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
