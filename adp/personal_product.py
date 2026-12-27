"""One personal issue composed with the actual M7 forge, M3 and #21 ports.

Private operator receipts are local trust, not external signatures. Nothing in
this module reports/closes issues, marks a Draft ready or admits another task.
"""
from __future__ import annotations

from dataclasses import replace
from contextlib import contextmanager, nullcontext
from pathlib import Path
import re
import secrets

from .personal_read_frame import qualified as historical_operation
from .config import Config
from .discovery_schema import digest, typed
from .errors import ADPError
from .execution_memory import ExecutionJournal, EffectReceiptError, invocation_lock
from .execution_policy import ReservedSafety
from .execution_types import ExternalObservation
from .github_product import DelegationProfile, GitHubProductForge, delegation_subject
from .guard import ProgressGuard
from .guard_schema import requirement_id
from .guard_types import Action, ActionKind, DecisionKind, Observation, Outcome, Permit, Requirement, data
from .network_git import GitHubCAS, GitHubPolicyAdapter
from .personal_ci import github_ci_required, native_inventory, not_requested, prescribed_checks
from .personal_enrollment import governance
from .personal_github import owned_repository
from .personal_product_http import PersonalProductTransport, PersonalProjectRead
from .personal_product_policy import closing_directive, observe_policy, product_text
from .github_rules import PLAN_ASSENT
from .personal_publication import PersonalPublication, WARRANT, decision_token
from .personal_storage import LIMIT, PersonalBlocked, create_private, read_private, guard_observation
from .policy import PolicyProvider
from .policy_schema import sha, fingerprint
from .policy_types import (Authorization, Effect, Operation, Permission, ProjectCheck, ProjectQualifications,
    Protection, Qualifications, Request, Review, Rules, SourceClaim, SourceKind, Task)
from .project_validation import ProjectValidation, policy_subject, observation_subject
from .project_validation_github import GitHubEvidenceSource
from .project_validation_types import EvidenceGate, EvidencePolicy, Phase, PullIdentity, RequiredCheck
from .schema import encode, fields, key, require, string
from .storage import atomic
from .runtime_limits import (authorize_consent_window, check_consent_window, check_observation, BudgetRefusal,
    bind_consent, causal_details, consent_limits, consent_scope, current_budget, measured, network_operation,
    reached, retain_transport_hazard)

TOKEN = re.compile(r"product[12]\.([0-9]{1,12})\.([0-9]{1,12})\.([0-9a-f]{32})\.([0-9a-f]{64})\Z")
DECISION = re.compile(r"product3\.[0-9a-f]{64}\Z")
ASSENT = "I reviewed the current supplied project governance and approve this exact operation without waiving any project requirement."
ENVELOPE = "HEAD_ATOMIC_BASE_OBSERVED"
CI_REVIEW_INVALIDATION = ("FAIL", "ERROR", "TIMEOUT", "CANCELLED")


class PersonalProduct:
    def __init__(self, coordinator, *, transport=None):
        self.c, self.personal, self.clock = coordinator, coordinator.personal, coordinator.clock
        self.publication = PersonalPublication(coordinator, transport=transport) if transport is not None else PersonalPublication(coordinator)
        self.target = self.publication.target
        self.journal = ExecutionJournal(self.c.memory, clock=self.clock)
        self.path = self.personal.state / "product.json"
        self._writing = None
        self.active = None
        self._current = None
        self._admitted = None
        self.transport = transport or PersonalProductTransport(self.target,
            protected_roots=(self.personal.feature, Path(self.personal.plan["checkout"]["path"]),
                self.personal.directory, Path(__file__).resolve().parents[1]), authorize_write=self.write_authorized)
        self.service = GitHubCAS(self.target, self.transport, clock=self.clock)
        self.service.bind_control(self.c.memory.control)
        self.read = PersonalProjectRead(self.service)
        self.c.transport = self.read
        self.c.product = self
        from .personal_product_review import ProductAuthority
        self.c.authority = ProductAuthority(self.c)
        self.c.guard = ProgressGuard(self.c.memory, authority=self.c.authority, clock=self.clock)
        self.guard = ProgressGuard(self.c.memory, authority=self.c.authority, clock=self.clock)
        self.forge = GitHubProductForge(self.service, self.journal, self.c.authority, personal=True)
        self.forge.actor_id = self.personal.plan['owner']['account_id']
        self.cfg = Config.discover(self.personal.feature, remote=self.personal.plan["checkout"]["remote"], repository_id=self.personal.repository_id)
        self.port = self.publication.port
        self.specification = Requirement(self.c.task_id, "personal-product-effects", ("exact-effects-observed",))
        self.ci_specification = Requirement(self.c.task_id, "personal-post-pr-validation", ("prescribed-ci-qualified",))

    @staticmethod
    def retained_record(c, *, _observed=None):
        row = read_private(c.personal.state / "product.json", optional=True)
        observed = c.memory.observation() if _observed is None else _observed
        if row is None:
            require(observed["health"] == "SYNCED" and observed["state"]["schema_version"] == 3,
                    "Execution needs synchronized explicitly upgraded memory")
            require(not any(a["operation"] in (Operation.PR, Operation.MERGE) and a["task_key"] == key(c.task_id)
                for a in observed["state"]["execution"]["actions"].values()),
                "Missing product intent history cannot authorize replacement effects")
            return None
        fields(row, "schema_version setup generation intents pull gates review execution correction publications")
        require(type(row["schema_version"]) is int and row["schema_version"] == (2 if c.episode else 1)
                and row["setup"] == c.personal.intent["approval"]
                and row["generation"] == observed["state"]["generation"]
                and type(row["intents"]) is list
                and type(row["execution"]) is list
                and type(row["gates"]) is list and len(row["gates"]) <= c.personal.plan["window"]["maximum_check_observations"]
                and type(row["publications"]) is list and len(row["publications"]) <= 2,
                "Product identity, generation or finite history differs")
        for intent in row["intents"]:
            fields(intent, "view approval binding action requirement reservation observation")
            require(intent["view"]["operation"] in ("PR", "MERGE")
                    and intent["approval"] == PersonalProduct.token(intent["view"], intent["binding"],
                        durable=c.recoverable() and DECISION.fullmatch(intent['approval']) is not None)
                    and ExecutionJournal.effect_identity(observed["state"]["execution"]["actions"],
                        intent["action"], digest({"personal-product":intent["view"]})), "Product consent changed")
            require("availability" not in intent["view"]["facts"]["policy"]
                    or intent["view"].get("plan_disabled_rules_assent") == PLAN_ASSENT,
                    "Exact product plan-disabled rules warrant is missing")
            if c.recoverable():PersonalProduct.retained_action(c,intent,observed)
        for execution in row["execution"]:
            fields(execution, "view approval binding phase checks result reservation" +
                (" seed_discard" if "seed_discard" in execution else ""))
            if (discard := execution.get('seed_discard')) is not None:
                fields(discard, "request worker requirement reason")
                require(discard["reason"] in ("CONSENT_EXPIRED", "TASK_TIME_EXHAUSTED"), "Unexpected REVIEW seed refusal")
                for name in ('request', 'worker', 'requirement'):
                    fingerprint(discard[name])
                require(not c.episode and execution['phase'] == 'PREPARED'
                        and execution['view']['operation'] == 'REVIEW' and execution is row['execution'][-1],
                        "Original unallocated REVIEW discard changed")
            require(execution["view"]["operation"] in ("CI", "REVIEW", "CORRECT")
                    and execution["approval"] == PersonalProduct.token(execution["view"], execution["binding"])
                    and execution["phase"] in ("PREPARED", "SUBMITTED", "COMPLETE", "INTERRUPTED")
                    and type(execution["checks"]) is list and len(execution["checks"]) <= 32, "Malformed retained execution")
            for check in execution["checks"]:
                typed(RequiredCheck, check)
            if execution["phase"] == "INTERRUPTED":
                if execution["reservation"] is None:
                    expected = PersonalProduct.unallocated_review_result(execution, execution["result"]["status"])
                else:
                    worker = c.worker(execution["reservation"]["request_id"])
                    expected = PersonalProduct.nonexecution_result(c, worker, execution, row)
                require(execution["result"] == expected,
                        "Retained interrupted execution differs")
        for publication in row["publications"]:
            fields(publication, "revision action legacy")
            sha(publication["revision"]); fingerprint(publication["action"])
            require(type(publication["legacy"]) is bool, "Malformed publication history")
        return row

    @staticmethod
    def retained_action(c,intent,observed,*,logical=None):
        """Existing exact private intent selects facts, never an admission."""
        journal = ExecutionJournal(c.memory,clock=c.clock)
        actions = observed['state']['execution']['actions'];identifier = intent['action']
        view = intent['view']
        require(view['operation'] in (('REPORT',) if logical is not None else ('PR','MERGE'))
            and intent['approval'] == PersonalProduct.token(view,intent['binding'],
                durable=c.recoverable() and DECISION.fullmatch(intent['approval']) is not None),
            'Original product intent approval or operation changed')
        logical = logical or digest({'personal-product':view})
        require(journal.effect_identity(actions,identifier,logical),'Original product effect identity changed')
        if identifier in actions:return identifier
        task = observed['tasks'][key(c.task_id)]
        require(journal.effect_identity(actions,identifier,logical) and intent['reservation'] is None
            and intent['observation'] is None and journal.unclaimed_effect(identifier)
            and view['setup'] == c.personal.intent['approval'] and view['generation'] == observed['state']['generation']
            and view['revision'] == task['source_revision'], 'Undeclared product intent or native ownership changed')
        if identifier == logical:
            require(not any(a['task_key'] == task['key'] and a['operation'] == view['operation']
                for a in actions.values()), 'Initial product intent contradicts retained history')
            return None
        predecessor = journal.effect_predecessor(identifier,logical)
        parent = next((aid for aid,a in actions.items() if a.get('effect',{}).get('permit') is not None
            and a['task_key'] == task['key'] and a['generation'] == observed['state']['generation']
            and a['operation'] == view['operation'] and a['effect']['logical_step'] == logical
            and a['effect']['permit']['token'] == predecessor),None)
        require(parent is not None and journal.retired_effect(parent,c.guard),'Reconcile the original effect predecessor first')
        return parent

    def record(self, *, _observed=None):
        return self.retained_record(self.c, _observed=_observed)

    @staticmethod
    def require_resume_review_pointer(c, row, observed, *, workers=None):
        """An accounted current review needs its projection until a later invalidation."""
        if c.episode or row["review"] is not None:
            return
        task = observed["tasks"].get(key(c.task_id))
        if task is None:
            return
        for entry in reversed(row["execution"]):
            view, result = entry["view"], entry["result"]
            if view["revision"] != task["source_revision"]:
                continue
            if (view["operation"] == "CI" and result is not None
                    and result["status"] in CI_REVIEW_INVALIDATION and result in row["gates"]):
                return  # retain_ci deliberately cleared the pointer.
            correction = row["correction"]
            if (view["operation"] == "CORRECT" and correction is not None
                    and correction["from"] == view["revision"] and correction["approval"] == entry["approval"]):
                return  # correct deliberately cleared the pointer before changing source.
            if view["operation"] != "REVIEW" or entry["phase"] != "COMPLETE":
                continue
            try:
                worker = c.worker(entry["reservation"]["request_id"], _records=workers)
                assignment = task["assignments"][worker["assignment"]["assignment_id"]]
                require(worker["purpose"] == "product" and worker["phase"] == "ACCOUNTED"
                        and worker["request"]["revision"] == view["revision"]
                        and worker["request"]["generation"] == view["generation"] == row["generation"]
                        and worker["context"]["pull"] == view["pull"] == row["pull"]
                        and worker["context"]["validation_binding"] == view["validation"]
                        and entry["reservation"] == PersonalProduct.review_binding(worker)
                        and assignment["status"] == "accepted" and assignment["result"] == c.workers.result(worker)
                        and result == PersonalProduct.review_result(worker), "Current Product result binding differs")
            except (ADPError, OSError, TypeError, ValueError, KeyError) as error:
                raise PersonalBlocked("PRODUCT_REVIEW_UNVERIFIED",
                    "Restore the original current Product review and its accounted Worker evidence.") from error
            raise PersonalBlocked("PRODUCT_REVIEW_UNVERIFIED",
                "Restore the retained pointer for the accounted current Product verdict.")

    def resume_subject(self, observed):
        """Bind an ordinary resume to the retained Product decision and effects."""
        row = self.record(_observed=observed)
        actions = {identifier: action for identifier, action in observed["state"]["execution"]["actions"].items()
            if action["task_key"] == key(self.c.task_id) and action["operation"] in ("PR", "MERGE")}
        if row is None:
            if actions:
                raise PersonalBlocked("PRODUCT_RECEIPT_MISSING", "Restore the original Product receipt before resuming.")
            return None
        self.require_resume_review_pointer(self.c, row, observed)
        revision = observed["tasks"][key(self.c.task_id)]["source_revision"]
        if (row["review"] is not None
                or any(entry["view"]["operation"] == "REVIEW" and entry["view"]["revision"] == revision
                       and entry["phase"] not in ("COMPLETE", "INTERRUPTED")
                       for entry in row["execution"])
                or any((action["operation"] == "MERGE" and action["revision"] == revision)
                       or not self.guard.settled_action(action)
                       for action in actions.values())):
            return digest({"product": row, "actions": actions})
        return None

    @network_operation("product.resume_reviewed")
    def resume_reviewed(self, subject):
        """Observe the original Product phase under the enclosing resume lease."""
        observed = self.c.live()
        require(subject == self.resume_subject(observed), "Original Product resume evidence changed")
        self.c.quiescent(_observed=observed)
        self.c.prepare_task_clock()
        self.c.fresh()
        current = self.c.live()
        require(subject == self.resume_subject(current), "Current Product resume evidence changed")
        row = self.record(_observed=current)
        recovery = self.settled_review(self.c, row, current)
        result = self.status()
        if result["status"] == "MERGED_DELEGATED_VERIFIED":
            intent, at = self.settled_merge()
            if result["revision"] != intent["observation"]["revision"]:
                raise PersonalBlocked("MERGE_RECEIPT_CONFLICT",
                    "Verify the current native merge against the original settled revision before acceptance.")
            self.merge_ci(intent, at)
        elif result["status"] in ("PR_DRAFT", "WAITING_HUMAN_APPROVAL"):
            if recovery is not None:
                worker = self.c.worker(recovery["request_id"])
                result.update(status="PRODUCT_NONLAUNCH_SETTLED", recovery=recovery,
                    settled_attempt={name: worker["attempt"]["facts"][name] for name in
                        ("dispatch", "stop", "effect", "outcome", "verdict")},
                    next_decision="REVIEW_ORIGINAL_ATTEMPT_DISPOSITION")
            else:
                reviews = [entry for entry in row["execution"] if entry["view"]["operation"] == "REVIEW"
                           and entry["view"]["revision"] == self.c.revision()]
                require(reviews and reviews[-1]["phase"] == "COMPLETE" and reviews[-1]["reservation"] is not None
                    and reviews[-1]["reservation"]["request_id"] == row["review"],
                    "Reconcile the original Product review before any new decision")
                review = self.review_response(reviews[-1])
                if review["status"] == "PRODUCT_REVIEWED":
                    result["next_decision"] = "ASSESS_EXACT_MERGE"
                else:
                    return review
        self.c.live()
        return result

    @staticmethod
    def settled_review(c, row, observed, *, workers=None):
        """Select the exact cold successor subject from authenticated nonlaunch facts."""
        if not c.recoverable() or c.personal.plan['execution_semantics']['version'] != 3 or row is None:
            return None
        pending = [e for e in row['execution'] if e['phase'] not in ('COMPLETE', 'INTERRUPTED')]
        if len(pending) != 1 or pending[0] is not row['execution'][-1]:
            return None
        entry = pending[0]
        view, reservation = entry['view'], entry['reservation']
        if view['operation'] != 'REVIEW' or entry['phase'] != 'PREPARED' or entry['result'] is not None or not reservation:
            return None
        task = observed['tasks'][key(c.task_id)]
        worker = c.worker(reservation['request_id'], _records=workers)
        facts = worker.get('attempt', {}).get('facts')
        if (worker['purpose'] != 'product' or worker['phase'] != 'SETTLED' or facts is None
                or tuple(facts[k] for k in ('dispatch', 'stop', 'effect', 'outcome', 'verdict', 'risk'))
                != ('NOT_DISPATCHED', 'NOT_STARTED', 'NONE', 'NOTRUN', None, None)):
            return None
        item = c.guard._get(observed['state'], task, worker['requirement'])
        last = item['last'] or {}
        settlement = last.get('settlement', {})
        lineage = settlement.get('lineage', {})
        roster = c.workers.records() if workers is None else workers
        require(observed['local_owner'] and PersonalProduct.review_binding(worker) == reservation
                and view['setup'] == c.personal.intent['approval']
                and view['generation'] == worker['request']['generation'] == observed['state']['generation']
                and view['revision'] == worker['request']['revision'] == task['source_revision']
                and view['pull'] == row['pull'] == worker['context']['pull']
                and view['validation'] == worker['context']['validation_binding']
                and view.get('reassessment') == worker['context'].get('reassessment')
                and (view.get('reassessment') is None or view['reassessment']['request_id'] == row['review'])
                and item['active'] is None and last.get('context') == c.guard._context(observed['state'], task)
                and last['action']['hypothesis'] == 'worker:' + worker['request']['id']
                and settlement.get('facts') == facts and settlement.get('accepted') is False
                and lineage.get('logical_step') == facts['logical_step']
                and c.workers.physical_tail([w for w in roster if w['purpose'] == 'product'
                    and w['context'] == worker['context']]) == worker
                and c.workers.settled(worker, _observed=observed), "Original Product nonlaunch ownership changed")
        from .guard import MAX_STEP_ATTEMPTS
        from .personal_storage import PersonalBlocked
        if lineage['ordinal'] >= MAX_STEP_ATTEMPTS:
            raise PersonalBlocked('PROGRESS_GUARD_STOPPED', 'Original Product physical attempts exhausted',
                subreason='OPERATOR_DECISION_REQUIRED')
        if c.workers.role_usage(roster, _observed=observed)['code_reviewers'] >= c.personal.plan['window']['code_reviewers']:
            raise PersonalBlocked('PERSONAL_ROLE_BUDGET_EXHAUSTED', 'Original Product role budget exhausted',
                subreason='ROLE_BUDGET_EXHAUSTED')
        return {'request_id': worker['request']['id'], 'attempt': lineage['ordinal'], 'logical_step': facts['logical_step'],
                'binding': digest({'entry': entry, 'worker': worker, 'settlement': settlement})}

    def _recover_review(self, subject, *, validate, reassess_review, _lease):
        """Enter the existing physical owner under the newly reviewed advance."""
        require(_lease is not None, 'Product recovery requires the owning advance')
        with invocation_lock(self.c.memory.control, lease=_lease, memory=self.c.memory):
            current = self.c.live()
            row = self.record(_observed=current)
            require(subject is not None and subject == self.settled_review(self.c, row, current),
                    'Original Product nonlaunch changed')
            entry = row['execution'][-1]
            with self.service.bounded(name='product.execution_preview'):
                self.c.prepare_task_clock()
                proposal = self._execution_preview('REVIEW', reassess_review=reassess_review, _recovering=True)
            validate(proposal['result'])
            view, original = proposal['result'], entry['view']
            material = ('setup', 'revision', 'source_ref', 'source_tree', 'generation', 'administration',
                        'facts', 'pull', 'validation', 'review_binding', 'reassessment', 'runtime_limits',
                        'original_relation_delta')
            require(all(view.get(name) == original.get(name) for name in material)
                    and proposal['binding'] == entry['binding'] == self.transport.credential_binding,
                    'Current Product material differs from the original nonlaunch')
            current = self.c.live()
            require(view['checkpoint'] == current['checkpoint'] and view['journal'] == digest(self.record(_observed=current))
                    and view['workers'] == digest(self.c.workers.records())
                    and view['issued_at'] <= self.clock() < view['expires_at'], 'Product recovery proposal changed or expired')

            reassessment = view.get('reassessment')
            predecessor = self.c.worker(subject['request_id'])

            def dispatch_fence(worker):
                observed = self.c.live()
                check_consent_window(view, self.clock(), boundary='review_' +
                    ('allocation' if worker['phase'] == 'SEED' else 'dispatch'))
                require(proposal['binding'] == self.transport.credential_binding, 'Current Product recovery credential changed')
                if worker['phase'] == 'PREPARED' and github_ci_required(self.personal.plan):
                    require(self.validation_binding() == view['validation'], 'Current Product recovery CI binding changed')
                attempt = worker['attempt']
                require(worker['purpose'] == 'product' and worker['phase'] in ('SEED', 'PREPARED')
                        and worker['requirement'] == predecessor['requirement']
                        and worker['context'] == predecessor['context']
                        and worker['request']['revision'] == view['revision']
                        and worker['request']['generation'] == view['generation']
                        and attempt['predecessor'] == subject['request_id']
                        and attempt['logical_step'] == subject['logical_step'],
                        'Current approval requires the exact Product successor')
                reservation = entry['reservation']
                if worker['phase'] == 'PREPARED':
                    state, task = observed['state'], observed['tasks'][key(self.c.task_id)]
                    item = self.guard._get(state, task, worker['requirement'])
                    active = self.guard._active(state, task, item, worker['permit']['token'])
                    require(active['action']['hypothesis'] == 'worker:' + worker['request']['id']
                            and active['lineage'] == {'logical_step': subject['logical_step'],
                                'predecessor': predecessor['permit']['token'], 'ordinal': subject['attempt'] + 1},
                            'Current Product successor reservation changed')
                    reservation = self.review_binding(worker)
                retained = self.record(_observed=observed)
                require(retained['execution'][-1] == {**entry, 'reservation': reservation}
                        and (reassessment is None or retained['review'] == reassessment['request_id']),
                        'Original Product approval or prior verdict changed')

            with consent_scope(view):
                return self._execute_selected('REVIEW', entry, entry['approval'],
                    _dispatch_fence=dispatch_fence, _dispatch_window=view)

    @staticmethod
    def unallocated_review_result(entry, reason='CONSENT_EXPIRED'):
        require(entry['view']['operation'] == 'REVIEW' and entry['reservation'] is None and not entry['checks'],
                'Only an unallocated REVIEW can retain this admission refusal')
        require(reason in ('CONSENT_EXPIRED', 'TASK_TIME_EXHAUSTED'), 'Unexpected REVIEW admission refusal')
        return {'status': reason, 'execution_completion': 'INTERRUPTED',
                'revision': entry['view']['revision'], 'accounting': 'NO_ATTEMPT_ALLOCATED'}

    def review_dispatch_fence(self, entry, worker, *, original=None):
        view = entry['view']
        observed = self.c.live()
        check_consent_window(view, self.clock(), boundary='review_' +
            ('allocation' if worker['phase'] == 'SEED' else 'dispatch'))
        row = self.record(_observed=observed)
        retained = row['execution'][-1]
        context, request = worker['context'], worker['request']
        binding = self.review_binding(worker)
        reassessment = view.get('reassessment')
        if worker['phase'] == 'PREPARED' and github_ci_required(self.personal.plan):
            require(self.validation_binding() == view['validation'], 'Current Product review CI binding changed')
        before = entry['reservation']
        allowed = (before, binding) if worker['phase'] == 'SEED' else (binding,)
        if original is None:
            require(worker['attempt']['predecessor'] is None, 'Fresh REVIEW cannot adopt a physical successor')
        elif original['phase'] == 'SETTLED':
            require(worker['attempt']['predecessor'] == original['request']['id']
                    and worker['attempt']['logical_step'] == original['attempt']['logical_step']
                    and context == original['context'], 'Original REVIEW successor changed')
        else:
            require(binding == before, 'Original prepared REVIEW request changed')
        require(entry['phase'] == 'PREPARED' and retained == {**entry, 'reservation': retained['reservation']}
                and retained['reservation'] in allowed
                and entry['binding'] == self.transport.credential_binding
                and view['setup'] == self.personal.intent['approval']
                and view['revision'] == request['revision'] == self.c.revision()
                and view['generation'] == request['generation'] == observed['state']['generation']
                and view['pull'] == context['pull'] == row['pull']
                and view['validation'] == context['validation_binding']
                and reassessment == context.get('reassessment')
                and (reassessment is None or row['review'] == reassessment['request_id']),
                'Original Product review permit subject or selection changed')

    @staticmethod
    def finish_review_seed_discard(c):
        """Finish the positively proved, unallocated seed discard after a cold gap."""
        product = PersonalProduct.retained_record(c)
        if not product or not product['execution']:
            return
        entry = product['execution'][-1]
        discard = entry.get('seed_discard')
        cold_seed = None
        if discard is None:
            view = entry['view']
            if (not c.recoverable() or c.personal.plan['execution_semantics']['version'] != 3
                    or view['operation'] != 'REVIEW' or entry['phase'] != 'PREPARED'
                    or c.clock() < view['expires_at']):
                return
            bound = entry['reservation']
            workers = c.workers.records(_observation_only=True)
            if bound is not None:
                selected = next((w for w in workers if PersonalProduct.review_binding(w) == bound), None)
                if selected is not None and selected['phase'] == 'SETTLED':
                    matches = [w for w in workers if w['phase'] == 'SEED' and w['purpose'] == 'product'
                        and w.get('attempt', {}).get('predecessor') == selected['request']['id']
                        and w['attempt']['logical_step'] == selected['attempt']['logical_step']
                        and w['context'] == selected['context']]
                    if matches:
                        require(c.workers.settled(selected) and c.guard.retryable(selected['attempt']['facts']),
                                'The unallocated REVIEW successor has no eligible original predecessor')
                else:
                    matches = [selected] if selected is not None and selected['phase'] == 'SEED' else []
            else:
                matches = [w for w in workers if w['phase'] == 'SEED' and w['purpose'] == 'product'
                    and w['attempt']['predecessor'] is None and w['context']['pull'] == view['pull']
                    and w['context']['validation_binding'] == view['validation']
                    and w['context'].get('reassessment') == view.get('reassessment')
                    and digest([r for r in workers if r != w]) == view['workers']]
            if not matches:
                if (bound is None and digest(workers) == view['workers']
                        and digest({**product, 'execution': product['execution'][:-1]}) == view['journal']):
                    factual = c.factual()
                    task = factual['tasks'][key(c.task_id)]
                    if c.workers.mapped(workers, task) and all(g['active'] is None
                            for g in factual['state']['progress_guard']['requirements'].values()):
                        entry.update(phase='INTERRUPTED', result=PersonalProduct.unallocated_review_result(entry))
                        PersonalProduct.save_record(c, product)
                return
            require(len(matches) == 1, 'Original unallocated REVIEW seed is ambiguous')
            cold_seed = matches[0]
            require(cold_seed['purpose'] == 'product'
                    and (cold_seed['request']['revision'], cold_seed['request']['generation']) ==
                    (view['revision'], view['generation']) and cold_seed['context']['pull'] == view['pull']
                    and cold_seed['context']['validation_binding'] == view['validation']
                    and cold_seed['context'].get('reassessment') == view.get('reassessment'),
                    'Original unallocated REVIEW seed subject changed')
            discard = {'request': cold_seed['request']['id'], 'worker': digest(cold_seed),
                'requirement': cold_seed['requirement'], 'reason': 'CONSENT_EXPIRED'}
        observed = c.factual()
        task = observed['tasks'][key(c.task_id)]
        require(discard['requirement'] == c.requirement('product')
                and entry['view']['generation'] == observed['state']['generation'],
                "Original unallocated REVIEW task or owner changed")
        item = c.guard._get(observed['state'], task, discard['requirement'])
        request = discard['request']
        actual = c.runtime.observe(request)
        require(item['active'] is None and not any(a['worker'] == 'worker:' + request for a in task['assignments'].values())
                and actual.status == 'NOT_STARTED' and actual.request_digest is None,
                "Original REVIEW seed cannot be shown unallocated")
        matches = [w for w in c.workers.records(_observation_only=True) if w['request']['id'] == request]
        if matches:
            seed, = matches
            require(seed['phase'] == 'SEED' and seed['permit'] is None and digest(seed) == discard['worker'],
                    "Original unallocated REVIEW seed changed")
            c.workers._not_started(seed)
            if cold_seed is not None:
                predecessor = seed['attempt']['predecessor']
                entry['reservation'] = PersonalProduct.review_binding(c.worker(predecessor)) if predecessor is not None else None
                entry['seed_discard'] = discard
                PersonalProduct.save_record(c, product)
            c.workers.remove_unallocated_seed(request)
        del entry['seed_discard']
        if entry['reservation'] is None:
            entry.update(phase='INTERRUPTED', result=PersonalProduct.unallocated_review_result(entry, discard['reason']))
        PersonalProduct.save_record(c, product)

    @staticmethod
    def save_record(c, row):
        from .personal_read_frame import forbid_writes
        forbid_writes()
        create_private(c.personal.state)
        atomic(c.personal.state / "product.json", encode(row, LIMIT))

    def save(self, row):
        self.save_record(self.c, row)

    @staticmethod
    def nonexecution_result(c, worker, entry, row):
        require(worker["phase"] == "RETIRED" and c.workers.settled(worker)
                and entry["reservation"] == PersonalProduct.review_binding(worker)
                and entry["view"]["operation"] in ("REVIEW", "CORRECT")
                and entry["view"]["setup"] == c.personal.intent["approval"]
                and entry["view"]["generation"] == worker["request"]["generation"]
                and entry["approval"] == PersonalProduct.token(entry["view"], entry["binding"]),
                "Exact interrupted operation/Worker binding differs")
        if entry["view"]["operation"] == "REVIEW":
            require(worker["purpose"] == "product" and entry["view"]["revision"] == worker["request"]["revision"]
                    and entry["view"]["validation"] == worker["context"]["validation_binding"]
                    and entry["view"]["pull"] == worker["context"]["pull"]
                    and entry["view"].get("reassessment") == worker["context"].get("reassessment"),
                    "Original interrupted REVIEW selection differs")
        else:
            correction = row["correction"]
            require(worker["purpose"] in ("develop", "candidate", "code") and correction is not None
                    and correction["approval"] == entry["approval"]
                    and correction["from"] == entry["view"]["revision"]
                    and correction["feedback"] in worker["context"]["feedback"],
                    "Original CORRECT intent/nested Worker differs")
            nested = worker
            if worker["purpose"] != "develop":
                nested = c.worker(worker["context"]["developer"])
                require(nested["purpose"] == "develop" and nested["phase"] == "ACCOUNTED"
                        and nested["observation"]["result"] == worker["context"]["developer_local_result"]
                        and correction["feedback"] in nested["context"]["feedback"],
                        "CORRECT nested source author differs")
            attempt = nested["context"]["development_attempt"]
            require(attempt["kind"] == "CORRECTION" and attempt["finding"] == digest(correction["feedback"])
                    and nested["request"]["revision"] == correction["from"],
                    "Original CORRECT source/finding differs")
            if worker["purpose"] == "code":
                commit = c.record()["actions"].get("commit:" + nested["request"]["id"])
                require(commit is not None and commit["status"] == "OBSERVED"
                        and commit["operation"] == Operation.COMMIT
                        and commit["observation"]["revision"] == worker["request"]["revision"],
                        "CORRECT committed source differs")
            else:
                require(worker["request"]["revision"] == nested["request"]["revision"], "CORRECT uncommitted source differs")
        return {"status": "INTERRUPTED_NONEXECUTION", "operation": entry["view"]["operation"],
            "revision": worker["request"]["revision"], "request_id": worker["request"]["id"],
            "settlement": worker["retirement"]["settlement"], "accounting": "SETTLED_NONEXECUTION",
            "execution_completion": "INTERRUPTED", "permission_to_continue": "NOT_GRANTED_BY_RESULT"}

    @staticmethod
    def retire_worker(c, worker):
        """Local owner projection; cold recovery constructs no network ports."""
        row = PersonalProduct.retained_record(c)
        entries = [e for e in row["execution"] if e["view"]["operation"] == "REVIEW"
            and e["reservation"] == PersonalProduct.review_binding(worker)]
        correction = row["correction"]
        if correction is not None and worker["purpose"] in ("develop", "candidate", "code"):
            entries += [e for e in row["execution"] if e["view"]["operation"] == "CORRECT"
                and e["approval"] == correction["approval"] and e["phase"] != "COMPLETE"
                and correction["feedback"] in worker["context"]["feedback"]]
        if not entries:
            require(worker["purpose"] != "product", "Original Product Worker has no exact owning execution")
            return
        require(len(entries) == 1, "Ambiguous interrupted Product operation")
        entry = entries[0]
        if entry["phase"] == "INTERRUPTED":
            return  # retained_record already authenticates the exact settlement.
        require(entry is row["execution"][-1] and entry["phase"] == "PREPARED" and entry["result"] is None
                and c.actions_settled()
                and c.record()["coordination"] is None,
                "Original Product operation or surrounding effects remain unsettled")
        if entry["view"]["operation"] == "CORRECT":
            require(entry["reservation"] is None and entry["view"]["revision"] == correction["from"]
                    and worker["context"]["original"] == data(c.contract_issue())
                    and worker["request"]["revision"] == c.record()["revision"],
                    "Original interrupted CORRECT intent/context differs")
            entry["reservation"] = PersonalProduct.review_binding(worker)
        else:
            require(digest({**row, "execution": row["execution"][:-1]}) == entry["view"]["journal"]
                    and (entry["view"].get("reassessment") is None
                        or row["review"] == entry["view"]["reassessment"]["request_id"]),
                    "Original interrupted REVIEW journal/predecessor differs")
        entry.update(phase="INTERRUPTED", result=PersonalProduct.nonexecution_result(c, worker, entry, row))
        PersonalProduct.save_record(c, row)

    @staticmethod
    def review_binding(worker):
        return {"request_id": worker["request"]["id"], "request_digest": digest(worker["request"]),
            "context_digest": digest(worker["context"])}

    def review_selection(self, view, worker):
        return (view.get("reassessment") == worker["context"].get("reassessment")
            or (view.get("reassessment") is None and worker["phase"] == "ACCOUNTED"
                and self.record()["review"] == worker["request"]["id"]))

    @staticmethod
    def review_result(worker):
        observed = worker["observation"]
        result = observed["result"]
        approved = result["approved"] and result["outcome"] == Outcome.PASS and result["criteria"] == ["product"]
        return {"status": "PRODUCT_REVIEWED" if approved else "REQUIRES_CORRECTION" if result["outcome"] == Outcome.FAIL else "UNKNOWN",
            "revision": worker["request"]["revision"], "request_id": worker["request"]["id"],
            "receipt": observed["receipt"], "verdict": result, "stopped": observed["stopped"],
            "accounting": "ACCOUNTED", "execution_completion": "COMPLETE"}

    def bind_review_execution(self, approval, worker):
        """Bind the selected original operation before dispatch/accounting."""
        row = self.record()
        entries = [e for e in row["execution"] if e["approval"] == approval]
        require(len(entries) == 1, "Original Product execution is missing or ambiguous")
        entry = entries[0]
        view = entry["view"]
        require(worker["purpose"] == "product" and view["operation"] == "REVIEW"
                and entry["phase"] == "PREPARED" and entry["result"] is None
                and view["revision"] == worker["request"]["revision"] == worker["context"]["revision"]
                and view["generation"] == worker["request"]["generation"]
                and view["validation"] == worker["context"]["validation_binding"]
                and view["pull"] == worker["context"]["pull"]
                and self.review_selection(view, worker),
                "Selected original Product execution/context differs")
        binding = self.review_binding(worker)
        if worker["context"]["prompt_version"] in (7, 9, 11):
            policy = worker["context"]["acceptance_policy"]
            require(policy["native_policy"] == view["facts"]["policy"]
                    and policy["base"] == {"ref": view["facts"]["base_ref"], "sha": view["facts"]["base_sha"]},
                    "Original Product stage policy/base changed")
        previous = entry['reservation']
        if previous not in (None, binding):
            predecessor = self.c.worker(previous['request_id'])
            require(self.c.recoverable() and worker['phase'] == 'SEED'
                and worker.get('attempt',{}).get('predecessor') == predecessor['request']['id']
                and predecessor['phase'] == 'SETTLED' and self.c.workers.settled(predecessor)
                and self.c.guard.retryable(predecessor['attempt']['facts'])
                and self.review_binding(predecessor) == previous
                and worker['context'] == predecessor['context'],
                'Original Product request can select only its eligible physical successor')
        if previous != binding:
            entry["reservation"] = binding
            self.save(row)

    def accounted_review(self, worker, entry, *, original_last):
        """Authenticate a completed fact without asking for future Guard ALLOW."""
        observed = self.c.workers.actual(worker)
        current = self.c.memory.observation()
        state, task = current["state"], current["tasks"][key(self.c.task_id)]
        assignment = task["assignments"].get(worker["assignment"]["assignment_id"])
        view = entry["view"]
        require(worker["purpose"] == "product" and worker["phase"] == "ACCOUNTED"
                and entry["reservation"] == self.review_binding(worker)
                and view["operation"] == "REVIEW" and entry["approval"] == self.token(view, entry["binding"])
                and view["setup"] == self.personal.intent["approval"]
                and view["generation"] == worker["request"]["generation"] == state["generation"]
                and view["revision"] == worker["request"]["revision"]
                and (not original_last or view["revision"] == task["source_revision"] == self.c.revision())
                and view["validation"] == worker["context"]["validation_binding"]
                and view["pull"] == worker["context"]["pull"]
                and (self.review_selection(view, worker) or (not original_last and entry["phase"] == "COMPLETE"
                    and view.get("reassessment") is None))
                and current["health"] == "SYNCED" and current["local_owner"]
                and assignment is not None and assignment["status"] == "accepted"
                and assignment["result"] == self.c.workers.result(worker),
                "Exact accepted Product execution/result binding differs")
        item = self.guard._get(state, task, worker["requirement"])
        if original_last:
            last = item["last"]
            require(item["active"] is None and last is not None
                    and last["context"] == worker["guard_context"]
                    and last["action"]["hypothesis"] == "worker:" + worker["request"]["id"]
                    and last["action"]["kind"] == ActionKind.REVIEW
                    and last["observation"]["evidence"] == [observed.receipt]
                    and last["observation"]["outcome"] == (Outcome.FAIL if observed.result.outcome == Outcome.PASS and not (observed.result.approved
                            and observed.result.criteria == ("product",)) else observed.result.outcome),
                    "Original Product Guard accounting differs")
        return observed, self.guard._decision(worker["requirement"], state, task, item), guard_observation(item, self.clock())["disposition"]

    def finalize_review(self, worker):
        """Existing accounting hook: one save for pointer and exact completion."""
        row = self.record()
        if row is None:
            return False
        binding = self.review_binding(worker)
        matches = [e for e in row["execution"] if e["view"]["operation"] == "REVIEW"
            and e["reservation"] == binding and e["phase"] == "PREPARED"]
        if not matches:
            return False  # Old/unbound records are readable, never migrated here.
        require(len(matches) == 1 and matches[0] is row["execution"][-1], "Unrelated or newer Product execution exists")
        entry = matches[0]
        observed, _, _ = self.accounted_review(worker, entry, original_last=True)
        predecessor = (entry["view"].get("reassessment") or {}).get("request_id")
        require(digest({**row, "execution": row["execution"][:-1]}) == entry["view"]["journal"],
                "Approved original Product journal changed; a newer result cannot be rewound")
        if predecessor is not None:
            require(self.reassessment(predecessor) == entry["view"]["reassessment"], "Original reassessment predecessor differs")
        require(entry["result"] is None, "Incomplete Product projection has a conflicting result")
        result = self.review_result(worker)
        row["review"] = worker["request"]["id"]
        entry.update(phase="COMPLETE", result=result)
        self.save(row)
        return True

    def review_response(self, entry):
        worker = self.c.worker(entry["reservation"]["request_id"])
        _, decision, disposition = self.accounted_review(worker, entry, original_last=False)
        require(entry["phase"] == "COMPLETE" and entry["result"] == self.review_result(worker), "Retained Product result differs")
        blockers = []
        if decision.kind != DecisionKind.ALLOW:
            blockers.append({"code": "PERSONAL_FORENSIC_RECOVERY_UNSUPPORTED" if decision.kind == DecisionKind.FORENSIC_REQUIRED
                else "PROGRESS_GUARD_STOPPED", "subreason": disposition})
        if self.clock() >= self.personal.plan["window"]["expires_at"]:
            blockers.append({"code": "WINDOW_EXPIRED"})
        if worker["request"]["revision"] != self.c.revision():
            blockers.append({"code": "SOURCE_CHANGED"})
        result = {**entry["result"], "progress_guard": decision.kind, "blockers": blockers,
            "permission_to_continue": "NOT_GRANTED_BY_RESULT"}
        if blockers:
            result["status"] = blockers[0]["code"]
        elif result["status"] == "PRODUCT_REVIEWED":
            result["next_decision"] = "ASSESS_EXACT_MERGE"
        return result

    def review_status(self):
        """Read-only retained result and local projection, including after expiry."""
        observed = self.c.memory.observation()
        result = self._review_status(observed)
        self.c.memory._view_boundary(observed)
        return result

    def _review_status(self, observed):
        row = self.record(_observed=observed)
        entries = [e for e in row["execution"] if e["view"]["operation"] == "REVIEW"] if row else []
        if not entries:
            return {"status": "NOT_RECORDED"}
        entry = entries[-1]
        if entry["reservation"] is None:
            if entry["phase"] == "INTERRUPTED":
                return {**entry["result"], "review_pointer": row["review"],
                        "permission_to_continue": "NOT_GRANTED_BY_RESULT"}
            return {"status": "HISTORICAL_UNBOUND_EXECUTION", "phase": entry["phase"], "review_pointer": row["review"],
                "permission_to_continue": "NOT_GRANTED_BY_RESULT"}
        worker = self.c.worker(entry["reservation"]["request_id"])
        if entry["phase"] == "INTERRUPTED":
            return {**self.nonexecution_result(self.c, worker, entry, row), "review_pointer": row["review"]}
        if worker["phase"] != "ACCOUNTED":
            return {"status": "UNACCOUNTED", "phase": entry["phase"], "request_id": worker["request"]["id"]}
        observed, decision, _ = self.accounted_review(worker, entry, original_last=entry["phase"] != "COMPLETE")
        require(entry["phase"] != "COMPLETE" or entry["result"] == self.review_result(worker), "Retained Product result differs")
        return {"status": "RETAINED_OBSERVATION", "verdict": data(observed.result), "receipt": observed.receipt,
            "request_id": worker["request"]["id"], "revision": worker["request"]["revision"], "stopped": observed.stopped,
            "accounting": "ACCOUNTED", "execution_completion": entry["phase"], "review_pointer": row["review"],
            "projection": ("COMPLETE" if row["review"] == worker["request"]["id"] else "HISTORICAL") if entry["phase"] == "COMPLETE" else "INCOMPLETE",
            "source_relation": "CURRENT" if worker["request"]["revision"] == self.c.revision() else "HISTORICAL",
            "progress_guard": decision.kind, "window": "EXPIRED" if self.clock() >= self.personal.plan["window"]["expires_at"] else "ACTIVE",
            "permission_to_continue": "NOT_GRANTED_BY_RESULT"}

    def initialize(self):
        row = self.record()
        if row is None:
            row = {"schema_version": 2 if self.c.episode else 1, "setup": self.personal.intent["approval"],
                "generation": self.c.memory.observation()["state"]["generation"], "intents": [], "pull": None,
                "gates": [], "review": None, "execution": [], "correction": None, "publications": []}
            self.save(row)
        require(not self.c.episode or row["schema_version"] == 2, "Legacy Product history is observation-only")
        return row

    @staticmethod
    def token(view, binding, *, durable=False):
        if durable:return decision_token(view,binding,prefix='product3')
        names = ("historical_basis",)
        present = [name in view for name in names]
        require(not any(present) or all(present), "Incomplete accounting writer binding")
        return ".".join(("product2" if all(present) else "product1", str(view["issued_at"]), str(view["expires_at"]), view["nonce"], digest({"view": view, "credential": binding})))

    def local(self, *, genuine=True, _history_capture=None, _observed=None):
        if genuine:
            from .personal_read_frame import forbid_writes
            forbid_writes()  # Cold admission may verify/admit canonical approval.
        observed = _observed
        if observed is None or genuine:
            observed = self.c.live(_history_capture=_history_capture) if _history_capture is not None else self.c.live()
        run = self.c.record()
        require(run["phase"] == "LOCAL_DRAFT_CODE_REVIEWED" and run["feature_administration"] is not None,
                "Finish the exact reviewed local draft and admitted worktree first")
        if genuine:  # Explicit cold consent/execution entry, never nested live.
            self.c.workers.fence()
            self.c.original_approval()
            self.c.verify_local_review()
            observed = self.c.memory.observation()  # These cold callbacks may checkpoint.
        require(observed["tasks"][key(self.c.task_id)]["source_revision"] == self.c.revision(),
                "Accepted canonical source and run revision differ")
        return self.review_seal(_observed=observed)

    def effect_state(self, intent, *, publication=False, observed=None, current=None):
        """Original external accounting is neither presence nor new authority."""
        observed = self.journal.inspect() if observed is None else observed
        identifier = intent["action_id" if publication else "action"]
        action = observed["state"]["execution"]["actions"].get(identifier)
        reservation = intent["reservation"]
        if reservation is None or publication and reservation["permit"] is None:
            if intent["requirement"] is None:
                return "PENDING", None
            task = observed["tasks"][key(self.c.task_id)]
            item = self.guard._get(observed["state"], task, intent["requirement"])
            return ("UNRESOLVED_TERMINAL" if item["mode"] in ("unsafe", "operator") else "PENDING",
                self.guard._decision(intent["requirement"], observed["state"], task, item).kind)
        permit = typed(Permit, reservation["permit"] if publication else reservation)
        if action is not None:
            require(action["revision"] == intent["view"]["revision"] and action["source_ref"] == intent["view"]["source_ref"]
                    and action["operation"] == intent["view"]["operation"], "Original predecessor source/operation differs")
            if action["status"] == "OBSERVED":
                binding = self.publication.effect_binding(intent, action) if publication else self.effect_binding(intent, action)
                self.journal._claim(identifier, action, binding)
                native = action["observation"]
                expected = {"status": "PRESENT", "revision": action["revision"],
                    "reference": action["target"] if publication else native["reference"],
                    "body_digest": None if publication else digest(action["payload"]["body"])}
                if native != expected or not publication and intent["observation"] not in (None, native):
                    return "UNKNOWN", None
                if not publication:
                    row = self.report_record() if action["operation"] == "REPORT" else self.record(_observed=observed)
                    identity = row["comment"] if action["operation"] == "REPORT" else row["pull"]
                    if identity is None or native["reference"] != (identity["html_url"] if action["operation"] == "REPORT" else identity["url"]):
                        return "UNKNOWN", None
        return self.journal.effect_accounting(identifier, self.guard, permit,
            "personal:published:" + identifier if publication else "personal:" + ("report" if intent["view"]["operation"] == "REPORT" else "pr") + ":" + identifier,
            observed=observed, current=current, expected_action=reservation["action"] if publication else None)

    def predecessors(self, *, current=None, _observed=None):
        """One forward boundary over known PUSH/PR attempts, never a writer.

        Current dispatch is excluded only by its exact original id/permit.
        Historical source contexts remain valid for an ordinary correction.
        Missing legacy attempts are not invented; known incomplete attempts stop.
        """
        observed = self.journal.inspect() if _observed is None else _observed
        require(observed["local_owner"], "Current predecessor owner required")
        row, pubs = self.record(_observed=observed), []
        path = self.personal.state / "publication.json"
        if path.exists():
            pubs.append(self.publication.record(_observed=observed, _path=path))
        for ref in row["publications"] if row else ():
            path = self.personal.state / ("publication.json" if ref["legacy"] else "publication-revisions/" + ref["revision"] + ".json")
            receipt = self.publication.record(_observed=observed, _path=path)
            require(receipt is not None and receipt["action_id"] == ref["action"] and receipt["view"]["revision"] == ref["revision"],
                    "PREDECESSOR_EVIDENCE_UNVERIFIED: publication history changed")
            if not any(p["action_id"] == receipt["action_id"] for p in pubs):pubs.append(receipt)
        actions = observed["state"]["execution"]["actions"]
        require(all(a["operation"] != "PUSH" or a["task_key"] != key(self.c.task_id)
                    or any(p["action_id"] == identifier for p in pubs) or self.journal.retired_effect(identifier,self.guard) for identifier, a in actions.items()),
                "PREDECESSOR_EVIDENCE_UNVERIFIED: retain original PUSH intent")
        current_id, permit = current if current is not None else (None, None)
        intents = row["intents"] if row else []
        coordination = self.c.record()["coordination"]
        if coordination is not None and coordination["label"].startswith("personal-merge:"):
            require(coordination["label"] == "personal-merge:" + str(current_id)
                    and any(i["action"] == current_id and i["view"]["operation"] == "MERGE" for i in intents)
                    and (permit is None or coordination["permit"] == data(permit)),
                    "PREDECESSOR_ACCOUNTING_PENDING: MERGE")
        require(all(a["operation"] != "PR" or a["task_key"] != key(self.c.task_id)
                    or any(i["action"] == identifier for i in intents) for identifier, a in actions.items()),
                "PREDECESSOR_EVIDENCE_UNVERIFIED: retain original PR intent")
        for spec, receipts in ((self.publication.specification, pubs),
                (self.specification, [i for i in intents if i["view"]["operation"] == "PR"])):
            identifier = requirement_id(spec.contract, spec.gate)
            item = observed["state"]["progress_guard"]["requirements"].get(identifier)
            require(item is None or key(self.c.task_id) not in item["tasks"] or receipts
                    or item["mode"] == "normal" and item["active"] is None and item["last"] is None,
                    "PREDECESSOR_EVIDENCE_UNVERIFIED: retain original effect reservation")
        if current is not None:
            matches = [(p["action_id"], p["reservation"]["permit"] if p["reservation"] else None) for p in pubs]
            matches += [(p["action"], p["reservation"]) for p in intents]
            require((current_id, data(permit) if permit else None) in matches, "Current operation is not its exact original reservation")
            if permit is None:
                original = next((p for p in pubs if p["action_id"] == current_id), None)
                publication = original is not None
                original = original or next(p for p in intents if p["action"] == current_id)
                if original["requirement"] is not None:
                    task = observed["tasks"][key(self.c.task_id)]
                    item = self.guard._get(observed["state"], task, original["requirement"])
                    require(item["mode"] == "normal" and (item["active"] is not None
                            or self.guard._decision(original["requirement"], observed["state"], task, item).kind == DecisionKind.ALLOW),
                            "Current effect reservation stopped or expired")
                    if item["active"] is not None:
                        active = item["active"]
                        reservation = original["reservation"]
                        require((publication and reservation is not None and active["context"] == reservation["context"]
                                and active["action"] == reservation["action"] and item["sequence"] == reservation["sequence"] + 1)
                                or (not publication and active["action"]["hypothesis"] == (current_id if original["view"]["operation"] == "PR"
                                        else "personal:personal-merge:" + current_id)
                                    and active["action"]["actor"] == "personal:coordinator" and active["action"]["kind"] == "CHECK"),
                                "Unrelated original effect reservation")
                        if original["view"]["operation"] == "MERGE":
                            require(active["action"] == coordination["action"] and active["context"] == coordination["context"]
                                    and item["sequence"] == coordination["sequence"] + 1, "Unrelated original MERGE reservation")
                        permit = Permit(active["id"], self.guard._decision(original["requirement"], observed["state"], task, item))
            if permit is not None:
                baseline = permit.decision.baseline
                task = observed["tasks"][baseline.task_key]
                item = self.guard._get(observed["state"], task, baseline.requirement_id)
                active = self.guard._active(observed["state"], task, item, permit.token)
                require(item['mode'] == 'normal', 'Current effect reservation stopped')
                if 'lineage' in active:
                    remaining = min(self.guard._attempt_remaining(active['dispatch_clock'] or active['preparation_clock']),
                        self.guard._task_remaining(task,require_active=True)) / 1000
                    if current_budget() is not None:current_budget().tighten(seconds=remaining)
                else:
                    require(item["sequence"] == baseline.sequence and active["started"] <= self.clock() < active["deadline"],
                        "Current effect reservation stopped or expired")
            current_action=actions.get(current_id)
            unadmitted=(current_action is not None and 'effect' in current_action and current_action['effect']['permit'] is None
                and permit is None and (current_action['status'] == 'PREPARED' or
                    current_action['status'] == 'OBSERVED' and (current_action.get('observation') or {}).get('reference') == 'network:unadmitted')
                and not self.forge._claim_path(current_id).exists())
            require(current_action is None or current_action['status'] == 'SUBMITTED' or unadmitted,
                "Only the exact unadmitted or submitted effect may be excluded")
        selected = [(p, True) for p in pubs if p["action_id"] != current_id][-1:]
        selected += [(p, False) for p in intents if p["view"]["operation"] == "PR" and p["action"] != current_id]
        for intent, publication in selected:
            if self.journal.retired_effect(intent["action_id" if publication else "action"],self.guard):continue
            disposition, decision = self.effect_state(intent, publication=publication, observed=observed, current=permit)
            require(disposition == "RECORDED" and decision == DecisionKind.ALLOW,
                    "PREDECESSOR_ACCOUNTING_" + (disposition if disposition != "RECORDED" else str(decision)) + ": " + intent["view"]["operation"])
        return observed

    def history_binding(self, *, capture=None, view=None, _observed=None):
        if not getattr(self.c, "episode", False):
            return {}
        from .personal_history import _reader_binding
        if capture is None:
            capture = {}
            self.c.live(_history_capture=capture)
        binding = _reader_binding(capture)
        if view is not None:
            row = self.record(_observed=_observed)
            require(row is None or row["schema_version"] == 2, "Legacy Product history is observation-only")
            require(all(view.get(k) == v for k, v in binding.items()), "Legacy or changed accounting writer; observe only")
        return binding

    def review_seal(self, *, review_worker=None, _observed=None):
        state = self.c.memory.observation() if _observed is None else _observed
        require(state["health"] == "SYNCED" and state["local_owner"], "Current owning review observation required")
        task, run = state["tasks"][key(self.c.task_id)], self.c.record()
        workers = self.c.workers.records()
        reviews = []
        for name in ("original_review", "code_review"):
            worker = self.c.worker(run[name], _records=workers)
            require(name != "code_review" or worker["request"]["revision"] == task["source_revision"],
                    "Independent code review is for a different canonical SHA")
            assignment = task["assignments"].get(worker["assignment"]["assignment_id"])
            require(assignment is not None and assignment["status"] == "accepted"
                    and assignment["result"] == self.c.workers.result(worker)
                    and assignment["generation"] == state["state"]["generation"], "Canonical review assignment changed")
            s, t = state["state"], task
            guard = self.c.guard._get(s, t, worker["requirement"])
            if guard["active"] is None:
                self.c.allowed(worker["requirement"], _observed=state)
            else:
                coordination = run["coordination"]
                if coordination is None and review_worker is not None:
                    require(review_worker["purpose"] == "product" and review_worker["phase"] in ("SUBMITTED", "STOPPED")
                            and review_worker["requirement"] == worker["requirement"]
                            and review_worker["permit"]["token"] == guard["active"]["id"]
                            and guard["active"]["action"]["kind"] == "REVIEW"
                            and guard["active"]["action"]["hypothesis"] == "worker:" + review_worker["request"]["id"],
                            "Only this exact stopped product review may inspect its prior approval seal")
                else:
                    require(coordination is not None and coordination["permit"]["token"] == guard["active"]["id"], "Unrelated active guard")
                self.c.guard._active(s, t, guard, guard["active"]["id"])
                require(self.clock() < guard["active"]["deadline"] and guard["mode"] in ("normal", "running"), "Guard deadline/stop")
            reviews.append({"request": worker["request"], "assignment": assignment, "observation": worker["observation"], "approval": guard["approval"]})
        return digest({"reviews": reviews, "source": task["source_revision"], "generation": state["state"]["generation"],
            "epoch": state["state"]["progress_guard"]["task_epochs"][key(self.c.task_id)]})

    def original(self, *, _capture=None, _qualified=None, _dispatch=False):
        return self.publication.original(_capture=_capture, _qualified=_qualified, _dispatch=_dispatch)

    @staticmethod
    def material_policy(c):
        if not c.recoverable():return False
        row = PersonalProduct.retained_record(c)
        return row is None or not row['intents'] or 'material' in row['intents'][0]['view']['facts']['policy']

    @measured("product.facts")
    def facts(self, *, merge=False):
        p = self.personal.plan
        repo = {}
        owner = owned_repository(self.read, p["repository"]["name"], self.personal.repository_id, _repository=repo)
        require(type(repo) is dict and owner == p["owner"] and owner["push_access"]
                and repo.get("node_id") == self.target.node_id and repo.get("default_branch") == p["repository"]["default_branch"],
                "Repository, account, permissions or default branch changed")
        base_ref = "refs/heads/" + p["repository"]["default_branch"]
        from .personal_rules import product_refs
        refs = product_refs(self.service, base_ref)
        require(refs.get(self.target.ref) == self.c.revision() and base_ref in refs,
                "Exact published HEAD and current base required")
        policy = observe_policy(self.read, self.target, base_ref, personal=(p["repository"], p["owner"]),
            expected_sha=refs[base_ref], service=self.service, expected_head=self.c.revision(), _identity=(repo, owner),
            material=self.material_policy(self.c))
        names = sorted((set(p["required_check_names"]) if github_ci_required(p) else set()) | set(policy["checks"]))
        require(len(names) <= 32, "Project checks exceed accepted capacity")
        methods = []
        if merge:
            require(all(type(repo.get(k)) is bool for k in ("allow_merge_commit", "allow_squash_merge")),
                    "Current repository merge methods unknown")
            methods = [m for m, k in (("merge", "allow_merge_commit"), ("squash", "allow_squash_merge"))
                if repo[k] and m in policy["methods"]]
        return {"base_ref": base_ref, "base_sha": refs[base_ref], "policy": policy, "checks": names, "methods": methods}

    def pr_intent(self, row=None):
        rows = [i for i in (row or self.record())['intents'] if i['view']['operation'] == 'PR'
            and not self.journal.retired_effect(i['action'],self.guard)]
        require(len(rows) == 1, 'Exact contributing PR intent is missing or ambiguous')
        return rows[0]

    @staticmethod
    def _pull_unverified(identity, explanation=""):
        blocker = PersonalBlocked("REQUIRED_PR_OBSERVATION_UNVERIFIED",
            explanation + "Verify the original linked pull request, source, base and disposition in GitHub before proceeding. "
            "Preserve the original publication and review evidence.")
        blocker.known_result = {"pull": identity, "current_pr_verification": "UNKNOWN",
            "next_decision": "VERIFY_ORIGINAL_PULL_REQUEST"}
        return blocker

    def pull(self, *, expected_base=None, allow_merged=False, published_revision=None, _match_inventory=False):
        row = self.record()
        require(row is not None and row["pull"] is not None, "Existing exact PR identity required")
        identity = row["pull"]
        item = self.forge.pull({k: identity[k] for k in ("id", "number", "repository_id", "url")},
            revision=published_revision or self.c.revision(), source_ref=self.target.ref,
            base_ref="refs/heads/" + self.personal.plan["repository"]["default_branch"], expected_base=expected_base)
        if (item is None or item.get("node_id") != identity["node_id"]
                or not (item["state"] == "open" and not item["merged"] or allow_merged and item["merged"])):
            raise self._pull_unverified(identity)
        original = self.pr_intent(row)
        require(item.get("title") == original["view"]["title"]
                and item.get("body") == original["view"]["body"] + "\n\n" + self.forge.marker(original["action"]),
                "Current PR text differs from exact publication consent")
        inventory = self.forge.inventory(Operation.PR, {"body": original["view"]["body"]})
        require(inventory is not None and all(type(p.get("head")) is dict for p in inventory), "Ambiguous PR inventory")
        matches = [p for p in inventory if p["head"].get("ref") == self.target.branch]
        require(len(matches) == 1 and type(matches[0].get("id")) is int
                and str(matches[0]["id"]) == identity["id"], "Alternate or duplicate source PR")
        if (_match_inventory or item["merged"]) and not self._inventory_matches(item, matches[0]):
            raise self._pull_unverified(identity, "Current pull request detail and inventory differ. ")
        return item

    @staticmethod
    def _inventory_matches(item: dict, listed: dict) -> bool:
        """Reconcile the scoped row with the linked detail before REVIEW or acceptance."""
        # The unique listed REST id already matched the saved link above.
        if (type(item["id"]) is not int or type(item["number"]) is not int or type(listed.get("number")) is not int
                or any(listed.get(k) != item[k] for k in ("number", "node_id", "html_url", "state", "title", "body"))
                or listed.get("merged", item["merged"]) is not item["merged"]
                or "draft" in listed and listed["draft"] is not item["draft"]):
            return False
        for side in ("head", "base"):
            part = listed.get(side)
            if type(part) is not dict or any(k not in part or part[k] != item[side].get(k) for k in ("ref", "sha")):
                return False
            if "repo" in part:
                repo = part["repo"]
                expected = item[side]["repo"]
                if (type(repo) is not dict or type(expected["id"]) is not int
                        or "id" in repo and (type(repo["id"]) is not int or repo["id"] != expected["id"])
                        or "node_id" in repo and repo["node_id"] != expected["node_id"]
                        or "full_name" in repo and (type(repo["full_name"]) is not str
                            or repo["full_name"].lower() != expected["full_name"].lower())):
                    return False
        if any(item[k] != listed[k] for k in ("url", "closed_at") if k in item and k in listed):
            return False
        for field in (("user", "merged_by") if item["merged"] else ("user",)):
            if field in listed:
                actor, original = listed[field], item.get(field)
                if (type(actor) is not dict or type(actor.get("id")) is not int
                        or type(original) is not dict or type(original.get("id")) is not int or actor["id"] != original["id"]):
                    return False
        if not item["merged"]:
            # The test merge SHA can still be null while GitHub computes it.
            return (all(row.get(k) is None for row in (item, listed) for k in ("closed_at", "merged_at", "merged_by"))
                    and (listed.get("merge_commit_sha") is None or item.get("merge_commit_sha") is None
                        or listed["merge_commit_sha"] == item["merge_commit_sha"]))
        if ("draft" not in listed or not listed.get("merge_commit_sha")
                or listed["merge_commit_sha"] != item.get("merge_commit_sha")):
            return False
        if "merged_at" in listed:
            at = listed["merged_at"]
            if (type(at) is not str or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", at)
                    or "merged_at" in item and at != item["merged_at"]):
                return False
        return True

    def merge_ready(self, item, facts):
        # GitHub's unstable state is mergeable with non-passing commit status.
        # It is not a waiver of required native checks or unknown mergeability.
        states = ("clean", "unstable") if not github_ci_required(self.personal.plan) and not facts["policy"]["checks"] else ("clean",)
        return item["draft"] is False and item.get("mergeable") is True and item.get("mergeable_state") in states

    @network_operation("product.proposed")
    @historical_operation
    def proposed(self, operation, *, approved=None, title=None, body=None, method=None, delegate=False, _original=None, _lease=None):
        with invocation_lock(self.c.memory.control, lease=_lease, memory=self.c.memory) as lease, \
                self.c.task_clock_boundary(lease,nested=_lease is not None):
            if self.c.recoverable():self.c.quiescent()
            self.c.prepare_task_clock()
            return self._proposed(operation,approved=approved,title=title,body=body,method=method,delegate=delegate,_original=_original)

    def _proposed(self, operation, *, approved=None, title=None, body=None, method=None, delegate=False, _original=None):
        require(operation in ("PR", "MERGE"), "Unsupported product operation")
        retained = next((i for i in reversed((self.record() or {}).get('intents',[]))
            if i['view']['operation'] == operation),None)
        current = None
        if self.c.recoverable() and retained is not None:
            action = self.journal.inspect()['state']['execution']['actions'].get(retained['action'])
            if action is None:current = (retained['action'],None)
            if action is not None and not self.journal.retired_effect(retained['action'],self.guard):
                if action.get('effect',{}).get('permit') is not None or not self.guard.settled_action(action):
                    return dict(status='PRODUCT_INTENT_EXISTS',approval=None,result=dict(action=retained['action'],next='RECONCILE_ORIGINAL'))
                current = (retained['action'],None)
        self.predecessors(current=current)
        now = self.clock()
        durable = self.c.recoverable() and (approved is None or DECISION.fullmatch(approved or '') is not None)
        renewed = durable and self.c.renewable_operation() and now >= self.personal.plan["window"]["expires_at"]
        if approved is None or durable:
            issued, expires, nonce = now, self.c.operation_expiry(now, durable=durable), secrets.token_hex(16)
        else:
            match = TOKEN.fullmatch(approved or "")
            require(match is not None, "Use the exact separate product proposal")
            issued, expires, nonce = int(match[1]), int(match[2]), match[3]
        require(0 <= issued <= now < expires and 0 < expires - issued <= 300
                and (renewed or expires <= self.personal.plan["window"]["expires_at"]), "Original product window expired")
        bind_consent({"runtime_limits": self.service.limits.values(), "expires_at": expires}, now)
        with self.service.bounded(), self.c.operation_validation({"issued_at": issued, "expires_at": expires}, after_expiry=renewed):
            capture = {} if self.c.episode else None
            seal = self.local(_history_capture=capture)
            facts = self.facts(merge=operation == "MERGE")
            original = self.original(_capture=_original)
            retained = self.record()
            if operation == "PR":
                product_text(title, body)
                require(retained is None or retained["pull"] is None, "One original PR only")
                payload = {"body": body}
                inventory = self.forge.inventory(Operation.PR, payload)
                require(inventory is not None and not any(type(r.get("head")) is not dict
                    or r["head"].get("ref") == self.target.branch for r in inventory),
                    "Alternate/ambiguous PR for the admitted feature; do not POST a replacement")
            else:
                require(type(delegate) is bool and method in ("merge", "squash"), "Explicit supported merge method required")
                item = self.pull(expected_base=facts["base_sha"])
                # The material decision retains the authentic prior result.
                # refresh_merge_ci still requires fresh evidence before PUT.
                at = retained['gates'][-1]['observed_at'] if durable and retained['gates'] else None
                latest = self.qualified(_at=at)
                if not github_ci_required(self.personal.plan):
                    if facts["policy"]["checks"]:
                        raise PersonalBlocked("NATIVE_CI_REQUIRED", "GitHub branch protection independently requires CI; the optional selection cannot waive it.")
                    require(latest["native_policy"] == facts["policy"]["digest"], "Native policy changed; reassess approved review scope")
                self.verify_review(_latest=latest)
                require(not closing_directive(self.port._value("log", "--format=%B", facts["base_sha"] + "..HEAD")),
                        "Merge would cause undelegated issue closure")
                self.native_reviews(item, facts)
                require(method in facts["methods"], "Current project forbids this merge method")
                require(self.port._value("merge-base", facts["base_sha"], self.c.revision()) == facts["base_sha"],
                        "Native merge requires observed base ancestry; no fetch or rewrite")
                if not self.merge_ready(item, facts):
                    return {"status": "WAITING_HUMAN_APPROVAL", "reason": "PR_READINESS_OR_NATIVE_MERGEABILITY",
                        "next_decision": "WAIT_FOR_EXPLICIT_DECISION", "approval": None}
            view = {"operation": operation, "runtime_limits": self.service.limits.values(),
                "setup": self.personal.intent["approval"], "repository": self.personal.plan["repository"],
                "issue_id": self.personal.plan["issue_id"], "original_digest": self.personal.plan["original_digest"],
                "original_observation": original, "revision": self.c.revision(), "source_ref": self.target.ref,
                "source_tree": self.port._value("--no-replace-objects", "rev-parse", self.c.revision() + "^{tree}"), "review_binding": seal,
                "administration": digest(self.c.record()["feature_administration"]), "facts": facts,
                "title": title if operation == "PR" else None, "body": body if operation == "PR" else None,
                "method": method if operation == "MERGE" else None, "merge_mode": "DELEGATED" if delegate else "MANUAL",
                "pull": retained["pull"] if retained is not None else None,
                "validation": self.validation_binding(_latest=latest) if operation == "MERGE" else None,
                "product_review": retained["review"] if operation == "MERGE" else None,
                "policy_assent": ASSENT, "administrative_quiescence_warrant": WARRANT,
                "merge_envelope": ENVELOPE}
            # Observe after all preceding callbacks, at the original first-read
            # position. Generation and checkpoint belong to this same snapshot.
            observed = self.c.memory.observation()
            view.update(generation=observed["state"]["generation"], checkpoint=observed["checkpoint"],
                issued_at=issued, expires_at=expires, nonce=nonce)
            if "availability" in facts["policy"]:
                view["plan_disabled_rules_assent"] = PLAN_ASSENT
            if capture is not None:
                from .personal_episode import same_observation
                same_observation(capture["subject"], observed)
                view.update(self.history_binding(capture=capture))
            binding = self.transport.credential_binding
            require(self.clock() < expires, "Proposal expired during observation")
        manual = operation == "MERGE" and not delegate
        return {"status": "WAITING_HUMAN_APPROVAL" if manual else operation + "_PROPOSED",
            "next_decision": "WAIT_FOR_EXPLICIT_DECISION" if manual else None,
            "result": view, "approval": self.token(view, binding,durable=durable), "binding": binding}

    @contextmanager
    def current_admission(self):
        require(self._current is None,'Product admission is already owned')
        try:yield
        finally:
            self._current = self._admitted = None

    def admitted_window(self):
        return self._admitted

    def window(self, intent=None):
        return self._current if self._current is not None else (intent or self.active)['view']

    @measured("product.live")
    @historical_operation
    def live(self, *, _observed=None, _history_capture=None):
        if self.c.episode:
            from .personal_read_frame import product_live
            return product_live(self, _observed=_observed, _history_capture=_history_capture)
        from .personal_read_frame import forbid_writes
        forbid_writes()
        return self._live_current(_observed=_observed, _history_capture=_history_capture)

    def _live_current(self, *, _observed=None, _history_capture=None):
        require(self.active is not None, "Exact operation consent required")
        view = self.window()
        bind_consent(view, self.clock())
        capture = _history_capture if _history_capture is not None else ({} if self.c.episode else None)
        observed = _observed
        if observed is None:
            observed = self.c.live(_history_capture=capture) if capture is not None else self.c.live()
        elif self.c.episode and _history_capture is None:
            # A caller without the actual historical capture cannot replace
            # that live qualification by supplying a canonical dictionary.
            observed = self.c.live(_history_capture=capture)
        seal = self.local(genuine=False, _observed=observed)
        self.history_binding(capture=capture, view=view, _observed=observed)
        require(view["issued_at"] <= self.clock() < view["expires_at"]
                and view["generation"] == observed["state"]["generation"]
                and view["revision"] == self.c.revision()
                and view["source_ref"] == "refs/heads/" + self.personal.plan["feature"]["branch"]
                and view["review_binding"] == seal
                and self.transport.credential_binding == self.active["binding"], "Exact operation owner/source/review/credential/consent changed")
        return view

    def write_authorized(self):
        from .personal_read_frame import forbid_writes
        forbid_writes()
        # Only the actual transport callback owns an in-flight request. Final
        # pre-effect completion verification runs before this marker exists.
        require(self.service._live_unknown is True and read_private(self.service._hazard_path(), optional=True) ==
                self.service.request_marker(), "Current request stop boundary changed")
        return self._submitted_authorized()

    def _submitted_authorized(self, *, _observed=None):
        """Exact current dispatch reservation, not authority to start a POST."""
        if self.c.episode and not callable(getattr(self, 'accepted_state', None)):
            from .personal_read_frame import _CURRENT
            require(_CURRENT.get() is not None and _CURRENT.get()["c"] is self.c, "No active historical invocation")
        require(self.active is not None, "Exact operation consent required")
        view = self.window()
        now = authorize_consent_window(view, self.clock, "product_write")
        bind_consent(view, now)
        require(type(self._writing) is tuple and len(self._writing) == 3
                and self._writing[0] == self.active["action"], "Fresh one-use product dispatch required")
        identifier, expected, subject = self._writing
        require(self.target == self.service.target and self.forge.service is self.service
                and self.service.transport is self.transport
                and view["repository"] == self.personal.plan["repository"]
                and (self.target.node_id, self.target.database_id, self.target.memory_id, self.target.ref)
                == (view["repository"]["node_id"], view["repository"]["database_id"], self.personal.repository_id, view["source_ref"])
                and view["revision"] == self.c.revision(), "Current effect recipient/source/transport differs")
        original = (self.report_record(_observed=subject) if view["operation"] == "REPORT" else
            next((i for i in self.record(_observed=subject)["intents"] if i["action"] == identifier), None))
        require(original == self.active, "Current product intent changed")
        claim = {"intent": identifier, "generation": expected["generation"], "payload": digest(expected["payload"]),
                 "operation": expected["operation"], "repository": self.forge.repository_id}
        require(read_private(self.forge._claim_path(identifier)) == claim, "Original forge dispatch claim changed")
        require(self.transport.credential_binding == self.active["binding"], "Current effect credential changed")
        if self.c.episode:
            self.c.episode_fence()
            if not callable(getattr(self, 'accepted_state', None)):
                from .personal_read_frame import _identity
                require(_identity(self.c) == _CURRENT.get()["identity"], "Historical invocation identity changed")
        # The transport takes its single late snapshot after all callbacks.
        # Historical acceptance shares its actual same-stage canonical subject;
        # the subsequent changing request still requires a fresh late read.
        observed = self.c.memory.observation() if _observed is None else _observed
        from .personal_episode import same_observation
        same_observation(subject, observed)
        state, task = observed["state"], observed["tasks"][key(self.c.task_id)]
        row = state["execution"]["actions"].get(identifier)
        require(observed["health"] == "SYNCED" and observed["local_owner"]
                and state["generation"] == view["generation"] and task["source_revision"] == view["revision"]
                and row == expected and row["status"] == "SUBMITTED" and row["operation"] == view["operation"],
                "Current canonical submitted effect/owner/source differs")
        permit = typed(Permit, self.active["reservation"])
        item = self.guard._get(state, task, self.active["requirement"])
        active = self.guard._active(state, task, item, permit.token)
        if self.c.episode:
            self.c.episode_fence()
        now = authorize_consent_window(view, self.clock, "product_write")
        bind_consent(view, now)
        require(item["mode"] in ("normal", "running"), "Effect stop changed")
        if 'lineage' in active:
            remaining = min(self.guard._attempt_remaining(active['dispatch_clock'] or active['preparation_clock']),
                self.guard._task_remaining(task,require_active=True)) / 1000
            current_budget().tighten(seconds=remaining)
        else:require(active['started'] <= now < active['deadline'], 'Legacy effect reservation expired')
        budget = self.service._budget.get()
        require(budget is not None and budget is current_budget(), "Original effect operation budget required")
        budget.check()
        return True

    def rules(self):
        v = self.active["view"]
        return Rules(permissions=tuple(Permission(op, Effect.ALLOW) for op in sorted({Operation(v["operation"]), Operation.VALIDATE})),
            base_branch=v["facts"]["base_ref"].removeprefix("refs/heads/"), branch_template=self.c.rules().branch_template,
            pr_title_template="{summary}", pr_draft=True, merge_method=v["method"],
            checks=tuple(v["facts"]["checks"]), reviews=1)

    def proof(self, purpose, subject, kind, payload, *, principal="personal:operator", _authority=None, _observed=None):
        return (_authority or self.c.authority)._proof(purpose, subject, "product-" + kind, payload, principal, _observed=_observed)

    def attempt_proof(self, purpose, subject, payload):
        return self.proof(purpose, subject, 'attempt', payload)

    def reserve_network(self, intent, requirement):
        """Existing product/report intent plus the shared C attempt/clock."""
        self.c.open_task_clock()
        operation = intent['view']['operation']
        logical = self.report_key() if operation == 'REPORT' else digest({'personal-product':intent['view']})
        predecessor = self.journal.effect_predecessor(intent['action'], logical)
        if operation in ('MERGE','REPORT'):
            coordination = self.c.reserve('personal-' + operation.lower() + ':' + intent['action'], allocate=False)
            proposal = typed(Action,coordination['action'])
        else:
            proposal = Action('personal:coordinator', ActionKind.CHECK, intent['action'],
                'One authenticated exact product effect', seconds=min(consent_limits(intent['view']).operation_timeout_seconds,
                    self.window(intent)['expires_at'] - self.clock()))
        actions = self.journal.inspect()['state']['execution']['actions']
        if intent['action'] not in actions:
            view = intent['view']
            stub = dict(task_key=key(self.c.task_id), generation=view['generation'], operation=operation,
                revision=view['revision'], source_ref=view['source_ref'], target=view['source_ref'],
                expected_target=None, payload={}, status='PREPARED', observation=None, plan_digest=digest(view))
            self.journal.declare_effect(intent['action'],stub,self.guard,self.c.task_id,requirement,logical,proposal,
                predecessor=predecessor)
        def allocation_fence():
            check_consent_window(self.window(intent), self.clock(), boundary="product_allocation")

        allocation_fence()
        permit = self.journal.reserve_effect(intent['action'], self.guard, self.attempt_proof,
            _allocation_fence=allocation_fence)
        intent['requirement'] = requirement
        intent['reservation'] = data(permit)
        if operation == 'REPORT':self.save_report(intent)
        else:self.save_intent(intent)
        if operation in ('MERGE','REPORT'):
            run = self.c.record()
            require(run['coordination']['permit'] in (None,data(permit)), 'Original network coordination permit differs')
            run['coordination']['permit'] = data(permit);self.c.save(run)
        return permit

    def network_recovery(self, intent):
        """Original physical facts only; caller decides whether to seek a successor."""
        identifier = intent['action']
        observed = self.journal.inspect()
        action = observed['state']['execution']['actions'].get(identifier)
        unadmitted = action is None
        if unadmitted:
            require(self.c.recoverable(),'Original canonical effect is missing')
            self.retained_action(self.c,intent,observed,logical=self.report_key() if intent['view']['operation'] == 'REPORT' else None)
        elif 'effect' not in action:return None
        elif action['effect']['permit'] is None:
            effect = action['effect']
            _,_,item = self.guard._snapshot(self.c.task_id,effect['seed']['requirement'])
            if item['active'] is None:
                require(item['sequence'] == effect['seed']['sequence'], 'Original unadmitted effect history changed')
                require(self.guard.settled_action(action),'Original unadmitted effect is not quiescent')
                unadmitted = True
            else:
                self.journal.reserve_effect(identifier,self.guard,self.attempt_proof,clock=False,admit=False)
                action = self.journal.inspect()['state']['execution']['actions'][identifier]
        if unadmitted:
            run = self.c.record();coordination = run['coordination']
            if coordination is not None:
                state,task,item = self.guard._snapshot(self.c.task_id,coordination['requirement'])
                require(intent['view']['operation'] in ('MERGE','REPORT') and coordination['permit'] is None
                    and coordination['label'] == 'personal-'+intent['view']['operation'].lower()+':'+identifier
                    and coordination['context'] == self.guard._context(state,task)
                    and coordination['sequence'] == item['sequence'] and item['active'] is None,
                    'Unadmitted effect has contradictory coordination')
                if self.c.recoverable():self.c.factual()
                run['coordination'] = None;self.c.save(run,_factual=self.c.recoverable())
            return dict(status='NETWORK_UNADMITTED')
        effect = action['effect']
        if intent['reservation'] is None:
            intent['reservation'] = effect['permit']
            intent['requirement'] = effect['seed']['requirement']
            if intent['view']['operation'] == 'REPORT':self.save_report(intent)
            else:self.save_intent(intent)
        if (self.service.effect_path(identifier)/'owner.json').exists():self.service.recover_request(identifier)
        return None

    def stopped_network(self, intent):
        facts = self.journal.settle_effect(intent['action'],self.guard,self.service,self.attempt_proof)
        safe = self.guard.retryable(facts)
        if safe:
            run = self.c.record();coordination = run['coordination']
            if coordination is not None:
                require(coordination['label'] == 'personal-' + intent['view']['operation'].lower()+':'+intent['action']
                    and coordination['permit'] in (None,intent['reservation']), 'Another coordination retains its original fence')
                if self.c.recoverable():self.c.factual()
                run['coordination'] = None;self.c.save(run,_factual=self.c.recoverable())
        return dict(status='NETWORK_ATTEMPT_STOPPED' if safe else 'NETWORK_UNRESOLVED',facts=facts,
            next_decision='REVIEW_ORIGINAL_ATTEMPT_DISPOSITION' if safe else 'RECONCILE_ORIGINAL_EFFECT',
            attempt=facts['attempt'],product_acceptance='NOT_ACCEPTED',
            factual_settlement='RECORDED',
            operation_succeeded=False if facts['effect'] in ('NONE', 'ABSENT', 'REJECTED') else None)

    def provider(self, permit, request):
        v = self.live()
        adapter = GitHubPolicyAdapter(self.cfg, self.service, product_base=v["facts"]["base_ref"],
            governance=tuple(d["path"] for d in self.personal.intent["governance"]))
        provider = PolicyProvider(adapter, authority=self.c.authority, safety=ReservedSafety(self.c.guard, permit), clock=self.clock)
        snapshot = adapter.inspect()
        claims = [SourceClaim(SourceKind.OPERATOR, "personal:exact-product-policy", digest(v), self.rules(), v["issued_at"], v["expires_at"])]
        claims += [SourceClaim(d.kind, d.reference, d.digest, self.rules(), v["issued_at"], v["expires_at"]) for d in snapshot.documents]
        provider.sources = tuple(replace(s, evidence=self.proof("policy/" + s.kind.lower(), provider.source_subject(s, snapshot), "source",
            {"source": data(s), "snapshot": data(snapshot)})) for s in claims)
        f = v["facts"]
        protection = Protection(f["base_ref"], f["base_sha"], True, False, True, tuple(f["checks"]),
            max(1, f["policy"]["native_reviews"]), tuple(f["methods"]), (),
            "personal:operator-plan-disabled-base-policy" if "availability" in f["policy"] else "personal:actual-native-base-policy",
            v["issued_at"], v["expires_at"], mergeable_methods=tuple(f["methods"]))
        provider.protections = (replace(protection, evidence=self.proof("policy/protection", provider.protection_subject(protection, snapshot),
            "protection", {"protection": data(protection), "snapshot": data(snapshot)})),)
        state = self.c.memory.observation()
        task = Task(self.personal.repository_id, self.c.task_id, self.target.branch.split("/")[-1], self.c.revision(), self.target.ref,
            permit.decision.baseline.requirement_id, state["state"]["generation"], state["state"]["progress_guard"]["task_epochs"][key(self.c.task_id)],
            state["tasks"][key(self.c.task_id)]["iteration"], self.c.source_authors())
        return provider, provider.plan(task, request, _snapshot=snapshot)

    def authorize(self, provider, plan, qualifications=Qualifications()):
        return Authorization(self.proof("policy/operation", provider.authorization_subject(plan, qualifications), "operation",
            {"plan": data(plan), "qualifications": data(qualifications)}), qualifications)

    @check_observation("PRODUCT_AUTHORIZATION", final=True)
    def final_boundary(self, *, _original=None):
        self.predecessors(current=(self.active["action"], typed(Permit, self.active["reservation"])))
        v = self.live()
        require(self.original(_qualified=_original, _dispatch=True) == v["original_observation"]
                and self.facts(merge=v["operation"] == "MERGE") == v["facts"], "Current original ticket/project policy/head/base changed")
        self.publication.require_current_dispatch()
        if v["operation"] == "MERGE":
            item = self.pull(expected_base=v["facts"]["base_sha"])
            require(self.merge_ready(item, v["facts"]), "PR readiness changed")
            latest = self.qualified()
            self.verify_review(_latest=latest); self.native_reviews(item, v["facts"])
        else:
            inventory = self.forge.inventory(Operation.PR, {"body": v["body"]})
            require(inventory is not None and not any(type(r.get("head")) is not dict
                    or r["head"].get("ref") == self.target.branch for r in inventory), "Concurrent alternate PR; observe only")
        require(callable(getattr(self, "_policy_final", None)) and self._policy_final() is True,
                "Current exact M3 final authorization required")

    def create_pr(self, **choices):
        """One actual PR operation and its existing optional post-accounting hook."""
        return self._create_pr(lambda: self.intent('PR', **choices), reconcile_only=choices.get('reconcile_only', False))

    def _create_pr_stage(self, *, validate, _lease, title, body, **choices):
        require(_lease is not None, 'Composed PR requires the advance lease')
        with invocation_lock(self.c.memory.control, lease=_lease):
            row = self.record()
            fresh = self.c.recoverable() and (row is None or not row['intents'] and row['pull'] is None)
            original = {} if fresh else None
            proposal = self.proposed('PR', title=title, body=body, _original=original, _lease=_lease)
            journal = digest(self.record()) if fresh else None
            validate(proposal['result'])
            if not fresh:
                return self.create_pr(reviewed=proposal['approval'], title=title, body=body, _lease=_lease, **choices)
            return self._create_pr(lambda: self._intent('PR', reviewed=proposal['approval'], title=title, body=body,
                _lease=_lease, _staged=(proposal, original, journal), **choices))

    def _create_pr(self, execute, *, reconcile_only=False):
        prior = (self.record() or {}).get("pull")
        result = execute()
        if (prior is None and not reconcile_only
                and result["status"] == "PR_PRESENT" and result.get("accounting") == "RECORDED"):
            from .backup import personal as export
            backup = export(self.c, "PR_OPEN")
            if backup is not None:
                result["backup"] = backup
        return result

    def intent(self, operation, *, reviewed, authorized, authorize_memory, assume_quiescence, confirm_rules,
               title=None, body=None, method=None, delegate=False, accept_envelope=False, accept_plan_unavailable=False,
               reconcile_only=False, _lease=None):
        return self._intent(operation, reviewed=reviewed, authorized=authorized, authorize_memory=authorize_memory,
            assume_quiescence=assume_quiescence, confirm_rules=confirm_rules, title=title, body=body, method=method,
            delegate=delegate, accept_envelope=accept_envelope, accept_plan_unavailable=accept_plan_unavailable,
            reconcile_only=reconcile_only, _lease=_lease)

    @network_operation('product.intent')
    @historical_operation
    def _intent(self, operation, *, reviewed, authorized, authorize_memory, assume_quiescence, confirm_rules,
                title=None, body=None, method=None, delegate=False, accept_envelope=False, accept_plan_unavailable=False,
                reconcile_only=False, _lease=None, _staged=None):
        require(reconcile_only is True and authorize_memory is True
                or not reconcile_only and authorized is True and authorize_memory is True and assume_quiescence is True and confirm_rules is True,
                "Separate exact operator effect, memory migration, project rules and quiescence approvals required")
        require(reconcile_only or operation != "MERGE" or delegate is True and accept_envelope is True,
                "Merge defaults MANUAL; separately delegate the observed-base envelope")
        with invocation_lock(self.c.memory.control, lease=_lease, memory=self.c.memory) as lease, \
                self.c.task_clock_boundary(lease,nested=_lease is not None), self.current_admission():
            original = {}
            row = self.record()
            durable = self.c.recoverable() and DECISION.fullmatch(reviewed or '') is not None
            old = next((r for r in reversed(row["intents"]) if r["approval"] == reviewed or durable
                and r['view']['operation'] == operation and self.token(r['view'],r['binding'],durable=True) == reviewed), None) if row else None
            if old is not None:
                require(old["view"]["operation"] == operation and title in (None, old["view"]["title"])
                        and body in (None, old["view"]["body"]) and method in (None, old["view"]["method"]),
                        "Resume cannot change approved effect operands")
                title = old['view']['title'] if title is None else title
                body = old['view']['body'] if body is None else body
                method = old['view']['method'] if method is None else method
            if old is not None and (old["action"] in self.journal.inspect()["state"]["execution"]["actions"]
                    or self.c.recoverable() and reconcile_only):
                require(reconcile_only or durable or self.clock() < old["view"]["expires_at"],
                        "Expired effect needs explicit observation-only local accounting authorization")
                require(old["view"]["operation"] == operation, "Original effect operation changed")
                self.active = old
                bind_consent(old["view"])
                result = self.reconcile(old)
                if reconcile_only or result['status'] not in ('NETWORK_ATTEMPT_STOPPED','NETWORK_UNADMITTED'):return result
                if result['status'] == 'NETWORK_ATTEMPT_STOPPED':
                    old_action = self.journal.inspect()['state']['execution']['actions'][old['action']]
                    logical = old_action['effect']['logical_step']
                    successor = digest(dict(logical_step=logical,predecessor=old_action['effect']['permit']['token']))
                    require(not any(i['action'] == successor for i in row['intents']), 'Successor already owns the predecessor')
                    old = {**old,'action':successor,'reservation':None,'observation':None}
                    row['intents'].append(old);self.save(row)
            require(not reconcile_only, "Observation-only reconciliation cannot create an intent")
            self.c.prepare_task_clock()
            self.predecessors(current=(old["action"], typed(Permit, old["reservation"]) if old["reservation"] else None) if old else None)
            require(not self.c.episode or row is None or row["schema_version"] == 2, "Legacy Product effects are observation-only")
            previous = [r for r in row["intents"] if r["view"]["operation"] == operation] if row else []
            if old is None and previous:
                require(operation == "MERGE" and all(r["action"] not in self.journal.inspect()["state"]["execution"]["actions"] for r in previous)
                        and self.c.record()["coordination"] is None, "Observe original effect only; no replacement authorization")
            retained = old is not None
            if old is None or durable:
                if _staged is None:
                    proposed = self.proposed(operation, approved=reviewed, title=title, body=body, method=method, delegate=delegate,
                        _original=original,_lease=lease)
                else:
                    proposed, original, journal = _staged
                    observed = self.c.live()
                    v = proposed['result']
                    require(operation == 'PR' and _lease is not None and durable and old is None and not previous
                        and v['operation'] == 'PR' and (v['title'], v['body']) == (title, body)
                        and v['checkpoint'] == observed['checkpoint'] and v['generation'] == observed['state']['generation']
                        and v['runtime_limits'] == self.service.limits.values()
                        and journal == digest(self.record(_observed=observed))
                        and v['original_observation'] == original['observations']
                        and v['issued_at'] <= self.clock() < v['expires_at']
                        and proposed['binding'] == self.transport.credential_binding
                        and reviewed == self.token(v, proposed['binding'], durable=True), 'PR proposal changed')
                require(proposed["approval"] == reviewed and proposed.get("result") is not None, "Product proposal changed")
                require("plan_disabled_rules_assent" not in proposed["result"] or accept_plan_unavailable is True,
                        "PLAN_UNAVAILABLE: separately accept this exact operation's plan-disabled rules warrant")
                if durable:
                    view = proposed['result']
                    if view['issued_at'] >= self.personal.plan['window']['expires_at']:
                        now = self.clock()
                        view = {**view, 'issued_at': now, 'expires_at': self.c.operation_expiry(now, durable=True)}
                        self._admitted = view
                    self._current = view
                if old is None:
                    row = self.initialize()
                    view = self._current if durable else proposed["result"]
                    old = {"view": view, "approval": reviewed, "binding": proposed["binding"],
                        "action": digest({"personal-product": view}), "requirement": None, "reservation": None, "observation": None}
                    row["intents"].append(old); self.save(row)
            else:
                require(old["approval"] == reviewed, "Only observation of the original intent is supported")
            self.active = old
            bind_consent(self.window(old))
            with self.service.bounded():
                self.live()
                if retained:
                    self.local()  # Explicit cold/restart review qualification.
                    # A durable action can only be observed below, never sent
                    # again. Legacy wider receipt maps must not block that
                    # reconciliation or be rewritten into new write authority.
                    if old["action"] not in self.journal.inspect()["state"]["execution"]["actions"]:
                        require(self.original() == old["view"]["original_observation"]
                                and self.facts(merge=operation == "MERGE") == old["view"]["facts"], "Retained product subject changed")
            observed = self.journal.inspect()
            if operation == "PR":
                requirement = self.guard._registered(observed["state"], observed["tasks"][key(self.c.task_id)], self.specification)
                if requirement is None:
                    require(old["requirement"] is None and old["reservation"] is None
                            and not any(i["requirement"] is not None and i["view"]["operation"] == "PR" for i in row["intents"])
                            and not any(a["task_key"] == key(self.c.task_id) and a["operation"] == Operation.PR
                                        for a in observed["state"]["execution"]["actions"].values()), "Original PR requirement is missing")
                    admission = self.proof("admission", self.guard.admission_subject(self.c.task_id, self.specification), "admission", data(self.specification))
                    requirement = self.guard.register(self.c.task_id, self.specification, admission)
            else:
                requirement = self.c.requirement("develop")
            require(old["requirement"] in (None, requirement), "Original product requirement changed")
            if old["requirement"] is None:
                old["requirement"] = requirement
                self.save_intent(old)
            pending = self.journal.inspect()['state']['execution']['actions'].get(old['action'])
            require(pending is None or 'effect' in pending and pending['effect']['permit'] is None
                    and (pending['status'] == 'PREPARED' or pending['status'] == 'OBSERVED'
                        and (pending.get('observation') or {}).get('reference') == 'network:unadmitted'),
                    "An original action appeared before preparation; observe only")
            if old["reservation"] is None:
                if self.c.recoverable():
                    permit = self.reserve_network(old,requirement)
                elif operation == "MERGE":
                    permit = self.c.reserve("personal-merge:" + old["action"])
                else:
                    state, task, item = self.guard._snapshot(self.c.task_id, old["requirement"])
                    if item["active"] is not None:
                        require(item["active"]["action"]["hypothesis"] == old["action"], "Unrelated effect reservation")
                        permit = Permit(item["active"]["id"], self.guard.inspect(self.c.task_id, old["requirement"]))
                    else:
                        permit = self.guard.begin(self.c.task_id, old["requirement"], Action("personal:coordinator", ActionKind.CHECK,
                            old["action"], "One authenticated exact product effect", seconds=min(consent_limits(old["view"]).operation_timeout_seconds, old["view"]["expires_at"] - self.clock())))
                old["reservation"] = data(permit); self.save_intent(old)
            permit = typed(Permit, old["reservation"])
            if operation == "MERGE":
                self.refresh_merge_ci(permit)
                if retained:
                    # Fresh proposed() already observed these native operands
                    # in this invocation. Restart has no such qualification.
                    with self.service.bounded():
                        self.native_reviews(self.pull(expected_base=old["view"]["facts"]["base_sha"]), old["view"]["facts"])
            with self.service.bounded():
                provider, plan = self.provider(permit, Request(Operation(operation), summary=old["view"]["title"] or ""))
                task = plan.task
                qualifications = self.qualifications(provider, plan) if operation == "MERGE" else Qualifications()
                authorization = self.authorize(provider, plan, qualifications)
                require(provider._decide(plan, replace(plan, safety=provider._safety(task)), authorization).effect == Effect.ALLOW,
                        "Actual M3 refused product operation")
                payload = data(plan.payload)
                if operation == "PR":
                    payload.update(body=old["view"]["body"], revision=task.revision)
                else:
                    profile = self.delegation(plan)
                    require(self.c.authority.verify(profile.evidence, purpose="github-product/delegation", subject=delegation_subject(profile)), "Unverified exact merge delegation")
                    payload.update(pull={k: old["view"]["pull"][k] for k in ("id", "number", "repository_id", "url")},
                        source_tree=old["view"]["source_tree"], envelope=ENVELOPE)
                action = {"task_key": key(self.c.task_id), "generation": task.generation, "operation": operation,
                    "revision": task.revision, "source_ref": task.source_ref, "target": plan.target_ref,
                    "expected_target": plan.expected_target, "payload": payload, "status": "PREPARED", "observation": None, "plan_digest": digest(plan)}
                if self.c.recoverable():
                    self.journal.change(lambda e,s,t:e['actions'][old['action']].update(action))
                    action = self.journal.inspect()['state']['execution']['actions'][old['action']]
                else:
                    self.journal.change(lambda e, s, t: e["actions"].update({old["action"]: action}))
                reached("intent.prepared")
                dispatch = self.forge.prepare_dispatch(old["action"], action)
                reached("dispatch.claimed")
                self.journal.change(lambda e, s, t: e["actions"][old["action"]].update(status="SUBMITTED"))
                reached("intent.submitted")
                current = provider.plan(task, plan.request)
                require(replace(current, safety=plan.safety) == plan, "Product plan changed after durable checkpoint")
                plan = current
                authorization = self.authorize(provider, plan, qualifications)
                # The new checkpoint has its own actual plan and exact auth.
                # Final default decide independently reobserves it after the
                # forge prechecks, immediately before the external mutation.
                require(plan.policy_effect == Effect.ALLOW, "Fresh checkpoint-bound M3 refused effect")
                effect = self.proof("execution/effect", digest({"id": old["action"], "plan": digest(plan), "payload": payload}),
                    "effect", {"id": old["action"], "plan": digest(plan), "payload": payload})
                self._policy_final = lambda: provider.decide(plan, authorization).effect == Effect.ALLOW
            from .personal_read_frame import current_source
            current_source(self, old, product=True)  # One immutable handoff.
            self._writing = (old["action"], {**action, "status": "SUBMITTED"}, self.c.memory.observation())
            refusal = None

            def remember(error):
                nonlocal refusal
                details = causal_details(error)
                if refusal is None and details is not None and details['reason'] != 'UNKNOWN':
                    refusal = details

            try:
                # Accepted forge owns its unchanged dispatch bound.
                observation = self.forge.submit(old["action"], Operation(operation), payload, authorization=effect,
                    plan_digest=digest(plan), dispatch=dispatch, validate=lambda: self.final_boundary(_original=original or None),
                    baseline=permit.decision.baseline, on_observation=self.retain_observation, on_refusal=remember)
            except (BudgetRefusal, EffectReceiptError):
                raise
            except (ADPError, OSError) as error:
                remember(error)
                observation = None
            finally:
                self._writing = None
                if 'effect' in action:self.journal.settle_effect(old['action'],self.guard,self.service,self.attempt_proof)
            try:
                with self.service.bounded():
                    if observation is None:
                        observation = self.forge.observe(old["action"], operation, payload, attempted=True,
                            on_observation=self.retain_observation)
                    return self.settle(observation)
            except (ADPError, OSError) as error:
                if refusal is not None:
                    error.causal = tuple(retain_transport_hazard(refusal, error,
                        fenced=bool(self.service.unconfirmed_contexts())).items())
                raise

    def save_intent(self, intent):
        row = self.record()
        row["intents"] = [intent if i["action"] == intent["action"] else i for i in row["intents"]]
        self.save(row)
        self.active = intent

    def settle(self, observation):
        require(self._writing is None, "Observation carries no write authority")
        intent, v = self.active, self.active["view"]
        require(observation.status == "PRESENT" and not self.service.unconfirmed_contexts(),
                "UNKNOWN_PRODUCT_EFFECT: observe only; never retry the write")
        action = self.journal.inspect()["state"]["execution"]["actions"][intent["action"]]
        require(action["status"] == "OBSERVED" and action["observation"] == data(observation),
                "Retain the independently qualified native effect before accounting")
        permit = typed(Permit, intent["reservation"])
        if 'effect' in action:
            self.journal.settle_effect(intent['action'],self.guard,self.service,self.attempt_proof)
        binding = self.effect_binding(intent, action)
        receipt = self.journal.response(intent["action"], action, binding[1], binding[2], target=self.target, baseline=permit.decision.baseline)
        if v["operation"] == "MERGE":
            measured, decision = self.account_coordination(intent, action, observation, permit, receipt,
                "personal:merge:" + observation.revision)
        else:
            measured, decision = self.journal.account_effect(intent["action"], action, observation, self.guard, permit,
                "personal:pr:" + intent["action"], receipt, binding=binding)
        if measured is not None:
            reached("effect.settled")
        disposition = decision.kind
        return {"status": ("PR_PRESENT" if disposition == DecisionKind.ALLOW else "PR_PRESENT_GUARD_STOPPED") if v["operation"] == "PR" else
                ("MERGED_DELEGATED_VERIFIED" if disposition == DecisionKind.ALLOW else "MERGE_PRESENT_GUARD_STOPPED"),
            "next_decision": ("OBSERVE_PRODUCT_AND_CHECK_REQUIREMENTS" if v["operation"] == "PR"
                else "REVIEW_PROJECT_ACCEPTANCE") if disposition == DecisionKind.ALLOW else None,
            "progress_guard": disposition,
            "pull": self.record()["pull"], "revision": observation.revision, "next_issue": "NOT_AUTHORIZED", "runtime_qualification": "NOTRUN",
            "product_acceptance": "NOT_ASSESSED", "accounting": "RECORDED" if measured is not None else "UNRESOLVED_TERMINAL",
            "accounted_outcome": str(measured.outcome) if measured is not None else "UNKNOWN",
            "accounted_risk": measured.risk if measured is not None else None}

    def effect_binding(self, intent, action):
        claim = {"intent": intent["action"], "generation": action["generation"], "payload": digest(action["payload"]),
            "operation": action["operation"], "repository": self.forge.repository_id}
        return self.target, self.forge._claim_path(intent["action"]), claim

    def retain_observation(self, observation, witness):
        intent = self.active
        action = self.journal.inspect()["state"]["execution"]["actions"][intent["action"]]
        permit = typed(Permit, intent["reservation"])
        row = self.record()
        expected = read_private(self.path)
        if intent["view"]["operation"] == "PR":
            identity = {"id": str(witness["id"]), "node_id": witness["node_id"], "number": witness["number"],
                "repository_id": self.personal.repository_id, "url": observation.reference}
            require(row["pull"] in (None, identity), "Original observed PR identity changed")
            row["pull"] = identity
        selected = next(i for i in row["intents"] if i["action"] == intent["action"])
        require(selected["observation"] in (None, data(observation)), "Original native observation changed")
        selected["observation"] = data(observation)
        def persist():
            require(read_private(self.path) == expected, "Product evidence changed before native handoff")
            atomic(self.path, encode(row, LIMIT))
        self.journal.observe_effect(intent["action"], action, observation, permit.decision.baseline,
            binding=self.effect_binding(intent, action), witness=witness, persist=persist,
            actor=self.personal.plan['owner']['account_id'], service=self.service)
        self.active = selected

    def account_coordination(self, intent, action, observation, permit, receipt, reference):
        row = self.c.record()
        coordination = row["coordination"]
        binding = self.effect_binding(intent, action)
        if coordination is not None:
            require(coordination["permit"] == data(permit)
                    and coordination["label"] == "personal-" + intent["view"]["operation"].lower() + ":" + intent["action"],
                    "Original coordinator accounting reservation differs")
        def pending(value):
            require(self.c.record() == row, "Coordinator changed before accounting handoff")
            coordination["observation"] = value
            atomic(self.c.path, encode(row, LIMIT))
        result = self.journal.account_effect(intent["action"], action, observation, self.c.guard, permit, reference, receipt,
            pending=coordination["observation"] if coordination else None,
            persist_pending=pending if coordination else None, expected_action=coordination["action"] if coordination else None,
            binding=binding)
        if result[0] is not None and coordination is not None:
            expected = read_private(self.c.path)
            require(self.c.record() == row, "Coordinator changed after accounting")
            row["coordination"] = None
            def complete():
                require(read_private(self.c.path) == expected, "Original coordinator accounting changed")
                atomic(self.c.path, encode(row, LIMIT))
            self.journal.update_effect(intent["action"], action, observation, permit.decision.baseline, complete, binding=binding)
        return result

    def reconcile(self, intent):
        recovery=self.network_recovery(intent)
        if recovery is not None:return recovery
        original=self.journal.inspect()['state']['execution']['actions'][intent['action']]
        if 'effect' in original and original['effect']['permit'] is not None:
            self.journal.settle_effect(intent['action'],self.guard,self.service,self.attempt_proof)
        self.c.check_administration(self.c.record())
        from .personal_read_frame import source_checkout
        source_checkout(self, intent["view"], intent["view"]["source_tree"])
        action = self.journal.inspect()["state"]["execution"]["actions"][intent["action"]]
        recovery = self.network_recovery(intent)
        if recovery is not None:return recovery
        if 'effect' in action and (action['status'] == 'PREPARED'
                or self.journal.retired_effect(intent['action'],self.guard)):
            return self.stopped_network(intent)
        require(action["status"] in ("SUBMITTED", "OBSERVED"), "Only the original submitted effect can reconcile")
        if action["status"] == "OBSERVED" and intent["observation"] is not None and (intent["view"]["operation"] != "PR" or self.record()["pull"] is not None):
            observation = typed(ExternalObservation, action["observation"])
        else:
            if self.c.recoverable():
                clock = self.c.memory.observation()['tasks'][key(self.c.task_id)]['execution_clock']
                if clock['open'] is None:self.c.prepare_task_clock()
            observation = self.forge.observe(intent["action"], intent["view"]["operation"], action["payload"],
                attempted=True, on_observation=self.retain_observation)
        if observation.status != 'PRESENT' and 'effect' in action:return self.stopped_network(intent)
        return self.settle(observation)

    def ci_identity(self, *, _observed=None):
        pull = self.record(_observed=_observed)["pull"]
        return PullIdentity(pull["node_id"], pull["number"], pull["repository_id"])

    def checks(self):
        row = self.record()
        execution = next((r for r in reversed(row["execution"]) if r["view"]["operation"] == "CI"), None)
        return tuple(typed(RequiredCheck, c) for c in execution["checks"]) if execution is not None else ()

    def execution_preview(self, operation, *, approved=None, accept_native=False, confirm_no_checks=False, reassess_review=None, _checkpoint=None):
        return self._execution_preview(operation, approved=approved, accept_native=accept_native,
            confirm_no_checks=confirm_no_checks, reassess_review=reassess_review, _checkpoint=_checkpoint)

    @network_operation("product.execution_preview")
    @historical_operation
    def _execution_preview(self, operation, *, approved=None, accept_native=False, confirm_no_checks=False,
                           reassess_review=None, _checkpoint=None, _recovering=False):
        require(operation in ("CI", "REVIEW", "CORRECT"), "Unsupported one-issue execution")
        require(reassess_review is None or operation == "REVIEW", "Reassessment requires explicit REVIEW")
        self.predecessors()
        if operation == 'CI' and github_ci_required(self.personal.plan):
            require(self.c.record()['observations'] < self.personal.plan['window']['maximum_check_observations'],
                'Original check-observation allowance exhausted; retain completed work for an operator decision')
        now = self.clock()
        if approved:
            m = TOKEN.fullmatch(approved)
            require(m is not None, "Exact execution proposal required")
            issued, expires, nonce = int(m[1]), int(m[2]), m[3]
        else:
            issued, expires, nonce = now, min(now + 300, self.personal.plan["window"]["expires_at"]), secrets.token_hex(16)
        require(0 <= issued <= now < expires and 0 < expires - issued <= 300
                and expires <= self.personal.plan["window"]["expires_at"], "Original execution window expired")
        bind_consent({"runtime_limits": self.service.limits.values(), "expires_at": expires}, now)
        with self.service.bounded():
            capture = {} if self.c.episode else None
            seal = self.local(_history_capture=capture)
            self.original()  # Scope/dependency consent boundary, not local re-admission.
            facts = self.facts()
            item = self.pull(allow_merged=operation == 'CI')
            require(item['base']['sha'] == facts['base_sha'] or operation == 'CI' and item['merged'],
                'Current unmerged PR base changed')
            if operation == "REVIEW":
                latest = self.qualified()
                if not github_ci_required(self.personal.plan):
                    require(latest["native_policy"] == facts["policy"]["digest"], "Native policy changed; reassess approved review scope")
                if reassess_review is not None:
                    reassessment = self.reassessment(reassess_review, proposing=not _recovering)
            if operation == "CORRECT":
                require(self.correction_feedback() is not None, "Only actual in-scope failure/rejection permits correction")
            observed = self.c.memory.observation()
            view = {"operation": operation, "runtime_limits": self.service.limits.values(),
                "setup": self.personal.intent["approval"], "revision": self.c.revision(),
                "source_tree": self.port._value("--no-replace-objects", "rev-parse", self.c.revision() + "^{tree}"), "source_ref": self.target.ref,
                "facts": facts, "review_binding": seal, "generation": observed["state"]["generation"],
                "administration": digest(self.c.record()["feature_administration"]), "pull": self.record()["pull"],
                "journal": digest(self.record()), "workers": digest(self.c.workers.records()),
                "checkpoint": observed["checkpoint"] if _checkpoint is None else _checkpoint, "accept_native_records": accept_native,
                "confirm_no_required_checks": confirm_no_checks,
                "validation": self.validation_binding() if operation == "REVIEW" else None,
                "original_relation_delta": getattr(self.c, "original_relation_delta", []),
                "issued_at": issued, "expires_at": expires, "nonce": nonce}
            if reassess_review is not None:
                view["reassessment"] = reassessment
            if capture is not None:
                from .personal_episode import same_observation
                same_observation(capture["subject"], observed)
                view.update(self.history_binding(capture=capture))
            binding = self.transport.credential_binding
        return {"status": operation + "_PROPOSED", "result": view, "binding": binding, "approval": self.token(view, binding)}

    @network_operation("product.execute_ci", enabled=lambda self, operation, **k: operation == "CI")
    @historical_operation
    def execute(self, operation, *, reviewed, authorized, accept_native=False, confirm_no_checks=False, reassess_review=None, _lease=None):
        return self._execute(operation, reviewed=reviewed, authorized=authorized, accept_native=accept_native,
            confirm_no_checks=confirm_no_checks, reassess_review=reassess_review, _lease=_lease)

    @historical_operation
    def _execute_review_stage(self, *, authorized, reassess_review, validate, _lease):
        """Prepare and admit the composed REVIEW under its existing owner."""
        require(_lease is not None, "Composed REVIEW requires the advance lease")
        with invocation_lock(self.c.memory.control, lease=_lease):
            return self._execute("REVIEW", reviewed=None, authorized=authorized, reassess_review=reassess_review,
                _lease=_lease, _validate_stage=validate)

    def _execute(self, operation, *, reviewed, authorized, accept_native=False, confirm_no_checks=False,
                 reassess_review=None, _lease=None, _validate_stage=None):
        require(authorized is True, "Separately authorize this finite personal execution")
        proposal = None
        if _validate_stage is not None:
            row = self.record()
            require(row is not None and row["pull"] is not None, "Original PR required")
            first_review = (reassess_review is None and row["review"] is None
                and all(e["view"]["operation"] != "REVIEW" for e in row["execution"]))
            fresh = (self.c.recoverable()
                and all(e["phase"] in ("COMPLETE", "INTERRUPTED") for e in row["execution"])
                and (first_review or (reassess_review is not None
                    and self.personal.plan["execution_semantics"]["version"] == 3)))
            if fresh:
                with self.service.bounded(name="product.execution_preview"):
                    self.c.prepare_task_clock()
                    proposal = self.execution_preview(operation, reassess_review=reassess_review)
                stage = proposal
            else:
                stage = self.execution_preview(operation, reassess_review=reassess_review)
            _validate_stage(stage["result"])
            reviewed = stage["approval"]

        with invocation_lock(self.c.memory.control, lease=_lease, memory=self.c.memory) as lease, \
                self.c.task_clock_boundary(lease,nested=_lease is not None):
            if operation == 'REVIEW':
                self.finish_review_seed_discard(self.c)
            row = self.record()
            require(row is not None and row["pull"] is not None, "Original PR required")
            reused_reassessment = proposal is not None and reassess_review is not None
            if proposal is not None:
                # The proposal shares this lease and checkpoint. Reobserve
                # current inputs under one deadline before durable admission.
                view = proposal["result"]
                scope = self.service.bounded(name="product.review_admission") if reused_reassessment else nullcontext()
                with scope:
                    if reused_reassessment:
                        self.c.prepare_task_clock()
                        bind_consent(view, self.clock())
                        self.c.verify_local_review()
                        self.original()
                        require(self.facts() == view["facts"], "Current product policy or base changed")
                        self.pull(expected_base=view["facts"]["base_sha"], _match_inventory=True)
                        require(self.validation_binding() == view["validation"], "Approved CI binding changed")
                    observed = self.c.live()
                    require(view["checkpoint"] == observed["checkpoint"] and view["generation"] == observed["state"]["generation"]
                        and view["journal"] == digest(row) and view["workers"] == digest(self.c.workers.records())
                        and view["runtime_limits"] == self.service.limits.values()
                        and proposal["binding"] == self.transport.credential_binding, "Execution proposal changed")
            entry = next((r for r in row["execution"] if r["approval"] == reviewed), None)
            admitted = entry is None
            deferred_admission = admitted and reused_reassessment
            if entry is None:
                require(not self.c.episode or row["schema_version"] == 2, "Legacy execution is observation-only")
                if proposal is None:
                    with self.service.bounded():
                        # Preserve a legacy full-view answer across only this
                        # invocation's own clock-admission checkpoint.
                        checkpoint = self.c.prepare_task_clock()
                        proposal = self.execution_preview(operation, approved=reviewed, accept_native=accept_native,
                            confirm_no_checks=confirm_no_checks, reassess_review=reassess_review,_checkpoint=checkpoint)
                require(proposal["approval"] == reviewed == self.token(proposal["result"], proposal["binding"]),
                        "Execution proposal changed")
                if operation == 'REVIEW' and reassess_review is None and row['review'] is not None:
                    selected = self.c.worker(row['review'])
                    existing = [e for e in row['execution'] if e['view']['operation'] == 'REVIEW'
                        and e['phase'] == 'COMPLETE' and e['reservation'] == self.review_binding(selected)]
                    if (len(existing) == 1 and selected['request']['revision'] == self.c.revision()
                            and selected['context']['validation_binding'] == proposal['result']['validation']
                            and selected['context'] == self.review_context(_worker=selected)):
                        return self.review_response(existing[0])  # Same judgment, not another execution journal row.
                require(all(e["phase"] in ("COMPLETE", "INTERRUPTED") for e in row["execution"]), "Reconcile the original local execution first")
                entry = {"view": proposal["result"], "approval": reviewed, "binding": proposal["binding"],
                    "phase": "PREPARED", "checks": [], "result": None, "reservation": None}
                if not deferred_admission:
                    row["execution"].append(entry); self.save(row)
            require(entry["view"]["operation"] == operation and entry["approval"] == self.token(entry["view"], entry["binding"]), "Execution identity changed")
            require((entry["view"].get("reassessment") or {}).get("request_id") == reassess_review,
                    "Original reassessment selection changed")
            if not admitted and entry["phase"] not in ("COMPLETE", "INTERRUPTED"):
                self.c.workers.fence()  # Original factual recovery precedes forward authority.
                entry = next(e for e in self.record()["execution"] if e["approval"] == reviewed)
            if entry["phase"] == "INTERRUPTED":
                return {"status": "RETAINED_OBSERVATION", "observation": entry["result"],
                    "freshness": "NOT_REOBSERVED", "execution": "NOT_REPEATED"}
            if entry["phase"] == "COMPLETE":
                observation = self.review_response(entry) if operation == "REVIEW" and entry["reservation"] is not None else entry["result"]
                return {"status": "RETAINED_OBSERVATION", "observation": observation,
                    "freshness": "NOT_REOBSERVED", "observed_revision": entry["view"]["revision"],
                    "execution": "NOT_REPEATED"}
            accounting_review = False
            if operation == "REVIEW" and entry["reservation"] is not None:
                worker = self.c.worker(entry["reservation"]["request_id"])
                if worker["phase"] == "ACCOUNTED":
                    self.finalize_review(worker)
                    entry = next(e for e in self.record()["execution"] if e["approval"] == reviewed)
                    return self.review_response(entry)
                # The Worker fence authenticated the stop on this original request.
                # A submitted or stopped request cannot dispatch or take a successor.
                accounting_review = (worker["purpose"] == "product"
                    and worker["phase"] in ("SUBMITTED", "STOPPED")
                    and entry["reservation"] == self.review_binding(worker))
                if accounting_review and not self.c.recoverable():
                    # The legacy owner resumes only its exact active permit.
                    active = self.guard._snapshot(self.c.task_id, worker["requirement"])[2]["active"]
                    accounting_review = active is not None and active["id"] == worker["permit"]["token"]
            if operation == 'CI' and entry['phase'] == 'SUBMITTED':
                result = self.observe_ci(entry)  # Original facts; no new observation.
                observed = self.c.memory.observation()
                row = self.record(_observed=observed)
                retained = next(e for e in row['execution'] if e['approval'] == reviewed)
                retained.update(phase='COMPLETE', result=result);self.save(row)
                if retained['reservation'] is not None:self.c.allowed(retained['reservation']['requirement'])
                if result["status"] == "NOT_REQUIRED" and result.get("verified_absence") is True:
                    task = observed["tasks"][key(self.c.task_id)]
                    applicable = (result.get("revision") == task["source_revision"]
                        and result.get("policy") == retained["view"]["facts"]["policy"]["digest"]
                        and 0 <= self.clock() - result.get("observed_at", -1000) <= 300)
                    return {**result, "next_decision": (self.ci_next_decision(result) if applicable
                        else "OBSERVE_CURRENT_ACTION_BOUNDARY")}
                return result
            self.c.prepare_task_clock()
            self.predecessors()
            self.history_binding(view=entry["view"])
            if operation == "REVIEW" and admitted and self.c.recoverable() and self.personal.plan['execution_semantics']['version'] == 3:
                try:
                    check_consent_window(entry["view"], self.clock(), boundary="review_admission")
                except ADPError:
                    if not deferred_admission:
                        self.interrupt_unallocated_review(entry)
                    raise
            else:
                require(entry["view"]["issued_at"] <= self.clock() < entry["view"]["expires_at"], "Original execution consent expired")
            with consent_scope(entry["view"]):
                if deferred_admission:
                    row["execution"].append(entry)
                    self.save(row)
                return self._execute_selected(operation, entry, reviewed, _admitted=admitted,
                    _accounting_review=accounting_review)

    def _execute_selected(self, operation, entry, reviewed, *, _admitted=False, _accounting_review=False,
                          _dispatch_fence=None, _dispatch_window=None):
        if operation == "CI":
            if entry["phase"] == "PREPARED" and not _admitted:
                self.local()
                self.original()  # A new check consumes current original scope.
            require(entry["view"]["revision"] == self.c.revision(), "Original CI consent source changed")
            result = self.observe_ci(entry)
        else:
            original_failure = None
            try:
                if operation == "REVIEW":
                    require(entry["view"]["revision"] == self.c.revision(), "Original review consent source changed")
                    # The external repository can change across the journal write.
                    with self.service.bounded():
                        self.c.prepare_task_clock()
                        require(self.facts() == entry["view"]["facts"], "Current product policy or base changed")
                        self.pull(expected_base=entry["view"]["facts"]["base_sha"], _match_inventory=not _accounting_review)
                    require(self.validation_binding() == entry["view"]["validation"], "Approved CI binding changed")
                    worker = (self.c.resume_product_review(entry) if _dispatch_fence is None else
                        self.c.resume_product_review(entry, _dispatch_fence=_dispatch_fence, _dispatch_window=_dispatch_window))
                    if worker is None:
                        require(not _accounting_review, "Original stopped Product request is unavailable")
                        if not _admitted:
                            with self.service.bounded():
                                self.c.prepare_task_clock()
                                self.local()  # Restart needs its own cold qualification.
                                self.original()
                        context = self.review_context(_facts=entry["view"]["facts"],
                            reassess_review=(entry["view"].get("reassessment") or {}).get("request_id"))
                        if context.get("reassessment") != entry["view"].get("reassessment"):
                            retained = self.c.worker(self.record()["review"])
                            require(entry["view"].get("reassessment") is None and retained["phase"] == "ACCOUNTED"
                                    and retained["context"] == context, "Original reassessment evidence changed")
                            # Default REVIEW may retain this exact prior request;
                            # it cannot authorize a fresh reassessment dispatch.
                        authority = {"execution": reviewed} if not self.c.episode else {}
                        if self.c.recoverable() and self.personal.plan['execution_semantics']['version'] == 3:
                            authority.update(_dispatch_fence=lambda worker: self.review_dispatch_fence(entry, worker),
                                _dispatch_window=entry['view'])
                        elif not self.c.recoverable():
                            authority['deadline'] = entry['view']['expires_at']
                        worker = self.c.workers.execute("product", context, self.personal.feature, **authority)
                    if self.c.episode:
                        # Preserve the existing historical episode execution
                        # contract; this repair qualifies ordinary current work.
                        self.local(genuine=False)
                        observed = self.c.workers.actual(worker, accounted=True)
                        row = self.record()
                        row["review"] = worker["request"]["id"]; self.save(row)
                        result = {"status": "PRODUCT_REVIEWED" if observed.result.approved else "REQUIRES_CORRECTION", "revision": self.c.revision()}
                    else:
                        retained = next(e for e in self.record()["execution"] if e["approval"] == reviewed)
                        require(retained["phase"] == "COMPLETE" and retained["reservation"] == self.review_binding(worker),
                                "Original Product result projection is incomplete")
                        return self.review_response(retained)
                else:
                    if self.record()["correction"] is None and not _admitted:
                        with self.service.bounded():
                            self.c.prepare_task_clock()
                            self.local()
                            self.original()
                    result = self.correct(entry)
            except (ADPError, OSError) as error:
                original_failure = error
                cause = causal_details(error)
                if (operation == 'REVIEW' and _admitted
                        and cause is not None and cause['reason'] in ('CONSENT_EXPIRED', 'TASK_TIME_EXHAUSTED')
                        and self.c.recoverable() and self.personal.plan['execution_semantics']['version'] == 3):
                    self.interrupt_unallocated_review(entry, cause['reason'])
                raise
            finally:
                try:
                    self.c.stop_workers()
                except (ADPError, OSError) as stop_failure:
                    if original_failure is not None:
                        raise stop_failure from original_failure
                    raise
        row = self.record()
        retained = next(r for r in row["execution"] if r["approval"] == reviewed)
        retained.update(phase="COMPLETE", result=result); self.save(row)
        if operation == 'CI':
            if retained['reservation'] is not None:
                self.c.allowed(retained['reservation']['requirement'])
            return {**result, "next_decision": self.ci_next_decision(result)}
        if operation == "REVIEW" and result["status"] == "PRODUCT_REVIEWED":
            return {**result, "next_decision": "ASSESS_EXACT_MERGE"}
        return result

    @staticmethod
    def ci_next_decision(result):
        """Project the disposition of an applicable post-PR CI result."""
        if result["status"] == "NOT_REQUIRED" or result["status"] == "PASS" and result.get("qualified") is True:
            return "REVIEW_PRODUCT_PREVIEW"
        return None

    def interrupt_unallocated_review(self, entry, reason='CONSENT_EXPIRED'):
        retained = self.record()['execution'][-1]
        if (retained == entry and retained['reservation'] is None
                and digest(self.c.workers.records(_observation_only=True)) == entry['view']['workers']):
            retained.update(phase='INTERRUPTED', result=self.unallocated_review_result(entry, reason))
            self.save_execution(retained)

    def validation_context(self, entry, permit, *, _observation=None):
        # A local observation receives no forge mutation capability. Reuse M3
        # against the exact newly approved current published source and policy.
        v = entry["view"]
        bind_consent(v, self.clock())
        view = {**v, "operation": "VALIDATE", "method": None}
        self.active = {"view": view, "binding": entry["binding"], "action": None}
        provider, plan = self.provider(permit, Request(Operation.VALIDATE))
        task = plan.task
        auth = self.authorize(provider, plan)
        rules = self.checks()
        policy = EvidencePolicy(plan.policy_digest, rules, v["issued_at"], v["expires_at"])
        policy = replace(policy, evidence=self.proof("project-validation/policy", policy_subject(plan, policy), "check-policy",
            {"plan": data(plan), "policy": data(policy)}))
        def attest(query, observed):
            return self.proof("project-validation/observation", observation_subject(query, observed), "native",
                {"query": data(query), "observation": data(observed)}, principal="personal:native-github")
        source = GitHubEvidenceSource(self.personal.plan["repository"]["name"], self.personal.repository_id,
            str(self.target.database_id), rules, self.read, attest=attest, clock=self.clock)
        validation = ProjectValidation(provider, task, policy, source, directory=self.personal.state / "product-checks",
            protected_roots=(self.personal.feature,), maximum_observations=self.personal.plan["window"]["maximum_check_observations"],
            clock=self.clock, retain_requests=True)
        if _observation is not None:
            from .personal_product_review import ProductAuthority
            _observation.append((current_budget(), provider, plan) if type(provider.authority) is ProductAuthority else None)
        return validation, auth

    def reserve_ci(self, entry):
        recovering = entry['phase'] == 'SUBMITTED'
        observed = self.c.factual() if recovering and self.c.recoverable() else self.c.live()
        state, task = observed["state"], observed["tasks"][key(self.c.task_id)]
        requirement = self.guard._registered(state, task, self.ci_specification)
        if requirement is None:
            row = self.record(_observed=observed)
            require(not recovering and entry["reservation"] is None and not row["gates"]
                    and not any(e["view"]["operation"] == "CI" and e["reservation"] is not None
                                for e in row["execution"]), "Original CI requirement is missing")
            proof = self.proof("admission", self.guard.admission_subject(self.c.task_id, self.ci_specification), "admission", data(self.ci_specification))
            requirement = self.guard.register(self.c.task_id, self.ci_specification, proof)
            state, task, _ = self.guard._snapshot(self.c.task_id, requirement)
        item = self.guard._get(state, task, requirement)
        if entry["reservation"] is None:
            entry["reservation"] = {"requirement": requirement, "context": self.guard._context(state, task), "sequence": item["sequence"], "permit": None, "observation": None}
            self.save_execution(entry)
        reservation = entry["reservation"]
        require(reservation["requirement"] == requirement and reservation["context"] == self.guard._context(state, task), "Original CI reservation context changed")
        if reservation["permit"] is None:
            if item["active"] is not None:
                require(item["active"]["action"]["hypothesis"] == digest(entry["view"]), "Unrelated CI reservation")
                permit = Permit(item["active"]["id"], self.guard.inspect(self.c.task_id, requirement))
            else:
                require(item["sequence"] == reservation["sequence"], "CI guard history changed")
                permit = self.guard.begin(self.c.task_id, requirement, Action("personal:coordinator", ActionKind.CHECK,
                    digest(entry["view"]), "One actual project CI disposition", seconds=min(consent_limits(entry["view"]).operation_timeout_seconds, entry["view"]["expires_at"] - self.clock())))
            reservation["permit"] = data(permit); self.save_execution(entry)
            state, task, item = self.guard._snapshot(self.c.task_id, requirement)
        permit = typed(Permit, reservation["permit"])
        current = item
        if current["active"] is None:
            require(entry["phase"] == "SUBMITTED" and reservation["observation"] is not None
                    and current["last"] is not None and current["last"]["context"] == reservation["context"]
                    and current["last"]["observation"] == reservation["observation"], "Original CI accounting missing")
        else:
            active = self.guard._active(state, task, current, permit.token)
            require(current["mode"] in ("normal", "running") and (recovering or active["started"] <= self.clock() < active["deadline"])
                    and active["action"]["hypothesis"] == digest(entry["view"]), "Original CI permit expired or changed")
        return permit

    def charge_ci(self, entry):
        if getattr(self.c, "episode", False):
            self.c.charge_check("post-pr:" + digest(entry["view"]))
        run = self.c.record()
        reservation = entry["reservation"]
        if "observation_before" not in reservation:
            reservation["observation_before"] = run["observations"]
            self.save_execution(entry)  # Recover the same charge across either file checkpoint.
        before = reservation["observation_before"]
        require(type(before) is int and 0 <= before < self.personal.plan["window"]["maximum_check_observations"]
                and run["observations"] in (before, before + 1), "Original check-observation charge differs")
        if run["observations"] == before:
            run["observations"] += 1
            self.c.save(run)
        entry["phase"] = "SUBMITTED"
        self.save_execution(entry)  # Before the first identity read; no replay after lost delivery.

    def conclude_ci(self, entry, result):
        reservation = entry["reservation"]
        _, _, item = self.guard._snapshot(self.c.task_id, reservation["requirement"])
        if reservation["observation"] is None:
            outcome = Outcome.FAIL if result["status"] in ("FAIL", "ERROR", "TIMEOUT", "CANCELLED") else Outcome.PASS if result["status"] in ("PASS", "NOT_REQUIRED") else Outcome.UNKNOWN
            reservation["observation"] = data(Observation(outcome, ("personal:post-pr-ci:" + digest(result),), tuple(item["unresolved"])))
            self.save_execution(entry)
        if item["active"] is not None:
            measured = typed(Observation, reservation['observation'])
            neutral = self.c.recoverable() and (measured.outcome == Outcome.UNKNOWN
                or self.clock() > item['active']['deadline'] or self.clock() >= entry['view']['expires_at'])
            observe = (self.guard.observe_stage if neutral or not self.c.episode and result["status"] == "PASS"
                and result.get("qualified") is True else self.guard.observe)
            observe(self.c.task_id, reservation["requirement"], typed(Permit, reservation["permit"]), typed(Observation, reservation["observation"]), **({"factual":True} if neutral else {}))
        else:
            require(item["last"] is not None and item["last"]["observation"] == reservation["observation"], "Original CI accounting missing")

    def observe_ci(self, entry):
        v = entry["view"]
        if entry['phase'] != 'SUBMITTED':bind_consent(v)
        if not github_ci_required(self.personal.plan):
            self.c.live()
            require(entry["reservation"] is None, "An original CI reservation must be reconciled")
            return self.qualified()
        permit = self.reserve_ci(entry)
        if entry["phase"] == "SUBMITTED":
            self.service._check_stop()
            from .network_http import native_read_contexts
            require(not native_read_contexts(self.c.memory.control), 'Original CI native stop remains unknown')
            self.charge_ci(entry)  # Finish the original before/before+1 projection exactly once.
            # A consumed observation is never restarted, even when its caller
            # result was lost. Already-accounted results may reconcile locally.
            result = entry["result"] or {"status": "UNKNOWN", "qualified": False, "reason": "LOST_CHECK_DELIVERY",
                "revision": self.c.revision(), "observed_at": self.clock(), "policy": v["facts"]["policy"]["digest"]}
            self.retain_ci(entry, result)
            self.conclude_ci(entry, result)
            return result
        with self.service.bounded():
            facts = self.facts()
            require(facts["policy"] == v["facts"]["policy"] and facts["base_sha"] == v["facts"]["base_sha"], "CI project policy/base changed")
            item = self.pull(allow_merged=True)
            require(item['base']['sha'] == v['facts']['base_sha'] or item['merged'],'Current unmerged PR base changed')
            self.charge_ci(entry)  # Every admitted required-CI disposition has one durable charge.
            if not v["facts"]["checks"]:
                require(not self.personal.plan["required_check_names"], "Unknown original check requirements")
                if (self.personal.plan["check_requirements"] == "PRESENT"
                    or (self.personal.plan["check_requirements"] != "VERIFIED_ABSENT" and v.get("confirm_no_required_checks") is not True)):
                    result = {"status": "UNKNOWN", "qualified": False, "reason": "PROJECT_CHECK_REQUIREMENTS_UNVERIFIED",
                        "revision": self.c.revision(), "policy": v["facts"]["policy"]["digest"], "observed_at": self.clock()}
                else:
                    result = {"status": "NOT_REQUIRED", "qualified": False, "verified_absence": True,
                        "revision": self.c.revision(), "policy": v["facts"]["policy"]["digest"], "observed_at": self.clock(),
                        "interpretation": "VERIFIED_ABSENT" if self.personal.plan["check_requirements"] == "VERIFIED_ABSENT" else "EXACT_OPERATOR_INTERPRETATION_PENDING_INDEPENDENT_PRODUCT_REVIEW"}
                entry["phase"] = "SUBMITTED"
                self.retain_ci(entry, result)
                self.conclude_ci(entry, result)
                return result
            try:
                inventory = native_inventory(self.personal.plan["repository"]["name"], self.personal.repository_id,
                    self.target.ref, self.c.revision(), self.read)
                checks = prescribed_checks(v["facts"]["checks"], inventory,
                    accept_native_job_records=v["accept_native_records"])
                for check in checks:
                    required_origin = v["facts"]["policy"]["origins"].get(check.name)
                    require(required_origin is None or check.origin == "github-app:" + str(required_origin), "Native required check origin differs")
            except (ADPError, OSError):
                self.service._check_stop()  # Unknown process stop is a hard fence, not availability feedback.
                result = {"status": "UNKNOWN", "qualified": False, "reason": "NATIVE_CHECK_IDENTITY_UNAVAILABLE",
                    "revision": self.c.revision(), "observed_at": self.clock(), "policy": v["facts"]["policy"]["digest"]}
                self.retain_ci(entry, result)
                self.conclude_ci(entry, result)
                return result
            entry["checks"] = [data(replace(check, phase=Phase.AFTER_PR)) for check in checks]
            self.save_execution(entry)
        with self.service.bounded():
            observed = []
            validation, authorization = self.validation_context(entry, permit, _observation=observed)
            gate = validation.observe(Phase.AFTER_PR, authorization=authorization, pull=self.ci_identity(), budget_ms=5000,
                _plan=observed[0])
        result = {"status": str(gate.status), "qualified": gate.qualified, "gate": data(gate), "observed_at": self.clock(), "policy": v["facts"]["policy"]["digest"]}
        self.retain_ci(entry, result)
        self.conclude_ci(entry, result)
        return result

    def retain_ci(self, entry, result):
        entry["result"] = result
        self.save_execution(entry)  # Preserve disposition before concluding its permit.
        row = self.record()
        if not row["gates"] or row["gates"][-1] != result:
            require(len(row["gates"]) < self.personal.plan["window"]["maximum_check_observations"], "Original CI disposition history exhausted")
            row["gates"].append(result)
        if result["status"] in CI_REVIEW_INVALIDATION:
            row["review"] = None
        self.save(row)

    def save_execution(self, entry):
        row = self.record()
        row["execution"] = [entry if e["approval"] == entry["approval"] else e for e in row["execution"]]
        self.save(row)

    def qualified(self, *, _at=None):
        observed = self.c.memory.observation()
        row = self.record(_observed=observed)
        if not github_ci_required(self.personal.plan):
            require(row is not None and row["pull"] is not None, "Exact published PR identity required")
            original = self.pr_intent(row)
            return {**not_requested(self.personal.plan, self.c.revision(), selection=self.personal.ci_selection if not self.c.episode else None), "pull": row["pull"],
                    "native_policy": original["view"]["facts"]["policy"]["digest"]}
        require(row is not None and row["gates"], "Actual current post-PR evidence missing")
        latest = row["gates"][-1]
        self.c.allowed(requirement_id(self.ci_specification.contract, self.ci_specification.gate), _observed=observed)
        at = self.clock() if _at is None else _at
        require(0 <= at - latest.get("observed_at", -1000) <= 300, "Project evidence is stale")
        if latest["status"] == "NOT_REQUIRED":
            require(latest["verified_absence"] is True and latest["revision"] == self.c.revision(), "No-check policy is not verified")
            return latest
        self.qualified_ci_receipt(latest, observed, _at=_at)
        return latest

    def qualified_ci_receipt(self, latest, observed, *, _at=None):
        """Authenticate retained positive #21 evidence, without CI ALLOW recursion."""
        require(latest["status"] == "PASS" and latest.get("qualified") is True, "Current exact PR CI is not qualified")
        gate = self.ci_receipt(latest, observed, _at=_at)
        require(gate.qualified, "Current exact PR CI is not qualified")
        return gate

    def ci_receipt(self, latest, observed, *, _at=None):
        """Original #21 receipt identity, distinct from current qualification."""
        at = self.clock() if _at is None else _at
        gate = typed(EvidenceGate, latest["gate"])
        require(gate.status == latest['status'] and gate.request.revision == self.c.revision() and gate.request.pull == self.ci_identity(_observed=observed)
                and gate.request.repository_id == self.personal.repository_id, "Current exact PR CI is not qualified")
        state = read_private(self.personal.state / "product-checks" / (digest(gate.request) + ".json"))
        ProjectValidation._validate_state(state)
        require(state["inflight"] is False and state["last_digest"] == gate.evidence.split(":", 1)[1]
                and state["request"] == digest(gate.request) and state["original_request"] == data(gate.request), "Actual #21 evidence receipt differs")
        require(1 <= state["observations"] <= state["maximum_observations"]
                == self.personal.plan["window"]["maximum_check_observations"]
                and 0 <= at - state["last_observed"] <= 300
                and state["last_observed"] <= latest["observed_at"] <= at,
                "Actual #21 observation is unfinished or stale")
        return gate

    def settled_merge(self, *, _observed=None):
        """Authenticate one completed ordinary MERGE, without reviving its permit.

        The accepted-completion reader may supply its already authenticated M1
        checkpoint. This is a bounded receipt read, not historical execution.
        Current authority and fresh native presence remain the caller's gates.
        """
        require(not self.c.episode, "Accounting episodes retain current completion qualification")
        observed = self.journal.inspect() if _observed is None else _observed
        row = self.record(_observed=observed)
        intents = [i for i in row["intents"] if i["view"]["operation"] == "MERGE"
            and not self.journal.retired_effect(i["action"],self.guard)]
        require(len(intents) == 1, "Exact original settled MERGE required")
        intent = intents[0]; view = intent["view"]
        action = observed["state"]["execution"]["actions"].get(intent["action"])
        require(action is not None and action["status"] == "OBSERVED"
                and type(intent["observation"]) is dict
                and action["observation"] == intent["observation"] and intent["observation"]["status"] == "PRESENT"
                and view["revision"] == action["revision"] == self.c.revision()
                and view["product_review"] == row["review"], "Original merge presence/source/review is unqualified")
        permit = typed(Permit, intent["reservation"])
        baseline = permit.decision.baseline
        task = observed["tasks"][baseline.task_key]
        item = self.guard._get(observed["state"], task, baseline.requirement_id)
        last = item["last"]
        require(last is not None and last["action"]["actor"] == "personal:coordinator"
                and last["action"]["kind"] == "CHECK"
                and last["action"]["hypothesis"] == "personal:personal-merge:" + intent["action"],
                "Original MERGE accounting action differs")
        accounting, decision = self.journal.effect_accounting(intent["action"], self.guard, permit,
            "personal:merge:" + intent["observation"]["revision"], observed=observed, expected_action=last["action"])
        require(accounting == "RECORDED" and decision == DecisionKind.ALLOW, "Original MERGE accounting is unsettled")
        binding = self.effect_binding(intent, action)
        self.journal._claim(intent["action"], action, binding)
        receipt = read_private(self.journal._response_path(intent["action"]))
        self.journal._validate_response(receipt)
        if 'effect' in action:
            facts=self.journal.effect_prior(intent['action'],self.guard)
            require(action['effect']['permit'] == intent['reservation'] and facts is not None
                and facts['attempt'] == permit.token and facts['stop'] == 'STOPPED' and facts['effect'] == 'PRESENT'
                and receipt['action'] == intent['action'] and receipt['subject'] == self.journal.effect_subject(action)
                and receipt['repository'] == self.personal.repository_id and receipt['owner'] == digest(observed['state']['owner'])
                and receipt['context'] == self.guard._context(observed['state'],task) and receipt['claim'] == digest(binding[2])
                and receipt['stop']['confirmed'], 'Original C-bound MERGE facts/response differ')
            # Keep the original stop/observation witness used by CI-at-merge;
            # later factual accounting time cannot replace missing historical time.
            return intent,receipt['stop']['observed_at']
        from .codex_runtime import _host_identity
        stop = receipt["stop"]
        require(receipt["action"] == intent["action"] and receipt["subject"] == self.journal.effect_subject(action)
                and receipt["repository"] == self.personal.repository_id
                and receipt["owner"] == digest(observed["state"]["owner"])
                and receipt["context"] == self.guard._context(observed["state"], task)
                and receipt["claim"] == digest(binding[2])
                and receipt["guard"] is not None and receipt["guard"]["token"] == permit.token
                and receipt["guard"]["requirement"] == baseline.requirement_id
                and receipt["guard"]["sequence"] == baseline.sequence
                and receipt["guard"]["started"] <= stop["observed_at"] <= receipt["guard"]["deadline"]
                and stop["domain"] == digest(_host_identity()) and stop["confirmed"]
                and stop["request_timely"] and stop["operation_timely"]
                and view["issued_at"] <= stop["observed_at"] <= view["expires_at"],
                "Original MERGE response/stop/window differs")
        return intent, stop["observed_at"]

    def merge_ci(self, intent, at, *, _observed=None):
        """Retained CI at the authenticated completed merge, never fresh ALLOW."""
        observed = self.journal.inspect() if _observed is None else _observed
        row = self.record(_observed=observed)
        latest = row["gates"][-1] if github_ci_required(self.personal.plan) else self.qualified()
        if github_ci_required(self.personal.plan):
            require(0 <= at - latest.get("observed_at", -1000) <= 300, "CI was stale at the original MERGE")
            if latest["status"] == "NOT_REQUIRED":
                require(latest["verified_absence"] is True and latest["revision"] == self.c.revision(), "Original no-check policy unverified")
            else:
                self.qualified_ci_receipt(latest, observed, _at=at)
        require(self.validation_binding(_latest=latest) == intent["view"]["validation"],
                "Original MERGE CI selection/provenance changed")
        return latest

    def completion_ci(self):
        row = self.record()
        if not self.c.episode and any(i["view"]["operation"] == "MERGE" for i in row["intents"]):
            intent, at = self.settled_merge()
            latest = self.merge_ci(intent, at)
        else:
            latest = self.qualified()  # Existing external/manual and episode contract.
        return latest, self.verify_review(_latest=latest)

    def validation_binding(self, *, _latest=None):
        latest = self.qualified() if _latest is None else _latest
        if latest["status"] == "NOT_REQUIRED":
            if not github_ci_required(self.personal.plan):
                return digest(latest)
            return digest({"status": "NOT_REQUIRED", "policy": self.validation_policy(latest), "revision": latest["revision"]})
        gate = typed(EvidenceGate, latest["gate"])
        return digest({"policy": self.validation_policy(latest), "revision": gate.request.revision, "pull": data(gate.request.pull),
            "results": [data(result) for result in gate.results], "checks": [data(c) for c in self.checks()]})

    def validation_policy(self, latest):
        if not github_ci_required(self.personal.plan):
            policy = self.pr_intent()['view']['facts']['policy']
            require(policy['digest'] == latest['native_policy'],'Original PR native policy binding differs')
            return policy.get('material',policy['digest'])
        if not self.material_policy(self.c):return latest['policy']
        policies = [e['view']['facts']['policy'] for e in self.record()['execution']
            if e['view']['operation'] == 'CI' and e['result'] == latest]
        require(policies and all(p == policies[0] for p in policies)
            and policies[0]['digest'] == latest['policy'],'Original CI native policy binding differs')
        policy = policies[0]
        return policy.get('material',policy['digest'])

    def reassessment(self, request_id, *, proposing=False):
        """Authenticate the stopped predecessor; this supplies no new approval."""
        require(not self.c.episode, "Accounting episodes cannot authorize a fresh reassessment")
        worker = self.c.worker(request_id)
        observed = self.c.workers.actual(worker)
        current = self.c.memory.observation()
        task = current["tasks"][key(self.c.task_id)]
        assignment = task["assignments"].get(worker["assignment"]["assignment_id"])
        # This is the old accepted fact, not an old ALLOW. The new review may
        # legitimately own the shared Guard reservation while reading it.
        require(current["health"] == "SYNCED" and current["local_owner"] and worker["phase"] == "ACCOUNTED"
                and task["source_revision"] == worker["request"]["revision"]
                and assignment is not None and assignment["status"] == "accepted"
                and assignment["worker"] == "worker:" + request_id
                and assignment["generation"] == worker["request"]["generation"] == current["state"]["generation"]
                and assignment["source_revision"] == worker["request"]["revision"]
                and assignment["result"] == self.c.workers.result(worker), "Original Product delivery is not accepted")
        require(worker["purpose"] == "product" and worker["request"]["revision"] == self.c.revision()
                and not observed.result.approved and observed.result.outcome in (Outcome.FAIL, Outcome.UNKNOWN),
                "Only an actual unsuccessful stopped same-SHA Product Review can be reassessed")
        if proposing:
            row = self.record()
            require(row["review"] == request_id, "Select the current unsuccessful Product Review")
            require(all(e["phase"] in ("COMPLETE", "INTERRUPTED") for e in row["execution"]), "Reconcile the original local execution first")
            require(self.c.workers.role_usage()["code_reviewers"]
                    < self.personal.plan["window"]["code_reviewers"], "Original review capacity exhausted")
            self.c.allowed(worker["requirement"])
        return {"request_id": request_id, "revision": worker["request"]["revision"], "result": worker["observation"]["result"],
            "receipt": worker["observation"]["receipt"],
            "binding": digest({"request": worker["request"], "observation": worker["observation"]})}

    def review_stage_facts(self, latest, worker=None):
        """Reuse admitted facts, never rescan GitHub or create policy authority.

        Dispatch supplies its exact admitted view. Reconstruction of v7 must
        authenticate the same immutable request/context reservation. A standalone
        prospective projection can use retained facts but grants no dispatch.
        """
        row = self.record()
        if worker is not None:
            binding = self.review_binding(worker)
            candidates = [e["view"]["facts"] for e in row["execution"]
                if e["view"]["operation"] == "REVIEW" and e.get("reservation") == binding]
            require(candidates and all(f == candidates[0] for f in candidates),
                    "Original Product stage facts missing or ambiguous")
            return candidates[0]
        policy = latest.get("native_policy", latest.get("policy"))
        candidates = [e["view"]["facts"] for e in [*row["intents"], *row["execution"]]
            if e["view"]["revision"] == self.c.revision() and e["view"]["facts"]["policy"]["digest"] == policy]
        require(candidates, "Admitted Product stage facts missing")
        return candidates[-1]

    def review_context(self, *, _latest=None, _worker=None, _facts=None, reassess_review=None):
        code = self.c.worker(self.c.record()["code_review"])
        latest = self.qualified() if _latest is None else _latest
        if _worker is None and reassess_review is None and self.record()["review"] is not None:
            selected = self.c.worker(self.record()["review"])
            if (selected["request"]["revision"] == self.c.revision()
                    and selected["context"]["validation_binding"] == self.validation_binding(_latest=latest)):
                # A template release is never a new attempt. Ordinary repeated
                # REVIEW retains the existing exact context/request.
                _worker = selected
        context = self.c.context("code", _worker=_worker)
        if not self.c.episode and self.personal.grant is not None and not github_ci_required(self.personal.plan):
            # Waiving a CI gate does not hide actual retained failed-check facts
            # from the independent product judgment.
            context["feedback"] = [*context["feedback"], *(gate for gate in self.record()["gates"]
                if gate["status"] in ("FAIL", "ERROR", "TIMEOUT", "CANCELLED") and gate not in context["feedback"])]
        result = {**context, "purpose": "product", "criterion": self.personal.plan["criterion"],
            "source_base": self.personal.plan["checkout"]["head"],
            "prior_code_review": {"request_id": code["request"]["id"], "revision": code["request"]["revision"],
                "purpose": code["purpose"], "result": code["observation"]["result"],
                "receipt": code["observation"]["receipt"],
                "binding": digest({"request": code["request"], "observation": code["observation"]})},
            "pull": self.record()["pull"], "validation_binding": self.validation_binding(_latest=latest),
            "actual_post_pr_evidence": latest,
            "original_relation_delta": getattr(self.c, "original_relation_delta", [])}
        from .personal_workers import PRODUCT_PROMPT_VERSION
        version = _worker["context"]["prompt_version"] if _worker is not None else (5 if self.c.episode else PRODUCT_PROMPT_VERSION)
        result["prompt_version"] = version
        if version in (6, 7, 9, PRODUCT_PROMPT_VERSION):
            result["acceptance_policy"] = {"github_ci": "REQUIRED" if github_ci_required(self.personal.plan) else "NOT_REQUIRED",
                "prescribed_checks": context["prescribed_checks"],
                "historical_project_gates": "Retained historical observations; missing CI under superseded operator policy is not a current requirement or PASS.",
                "local_validation": "Mandatory; assess actual failures and original acceptance requirements.",
                "native_restrictions": "Binding; PLAN_UNAVAILABLE is not verified absence."}
            if version in (7, 9, PRODUCT_PROMPT_VERSION):
                facts = self.review_stage_facts(latest, _worker) if _worker is not None or _facts is None else _facts
                require(_facts is None or facts == _facts, "Original Product stage facts changed")
                history = list(context["project_gates"])
                for gate in self.record()["gates"]:
                    if gate not in history:
                        history.append(gate)
                if _worker is not None:
                    retained = _worker["context"]["project_gates"]
                    require(history[:len(retained)] == retained, "Original Product gate history changed")
                    history = retained  # Later same-source CI reobservations did not inform this judgment.
                result["project_gates"] = history
                result["evidence_limit"] = (
                    "Assess complete original requirements at pre-merge Product REVIEW using mandatory stage evidence. "
                    "Explicit original/governance prerequisites before Product approval and actual local failures remain binding. "
                    "Current CI REQUIRED needs qualified evidence; NOT_REQUIRED is neither PASS nor absence, including after an earlier "
                    "REQUIRED-CI UNKNOWN. Retain historical/adverse observations. Qualified personal plan-disabled policy permits "
                    "independent product judgment with its observation limitation; it proves no native absence. Generic unavailable "
                    "policy has no fallback. Known merge-only checks, approvals, Draft readiness, mergeability, method and exact-operation "
                    "assent remain requirements of MERGE; Product PASS supplies none of them or actual post-merge acceptance.")
                result["acceptance_policy"].update(
                    stage="EXACT_SHA_PRE_MERGE_PRODUCT_REVIEW",
                    native_policy=facts["policy"], base={"ref": facts["base_ref"], "sha": facts["base_sha"]},
                    native_profile="SUPPORTED_PERSONAL_PLAN_DISABLED" if "availability" in facts["policy"] else "OBSERVED_NATIVE_POLICY",
                    product_prerequisites="All explicit original/governance requirements before Product approval and mandatory local validation remain binding.",
                    native_restrictions="Retain observed requirements and observation limitations. Known merge-only requirements bind MERGE; Product PASS grants no operation assent or native absence.",
                    post_merge_acceptance="Separate actual completion qualification required.")
            if _worker is not None:
                reassess_review = (_worker["context"].get("reassessment") or {}).get("request_id")
            if reassess_review is not None:
                result["reassessment"] = self.reassessment(reassess_review)
        else:
            require(version == 5 and reassess_review is None, "Unsupported historical Product prompt")
        return result

    def verify_review(self, *, _latest=None):
        row = self.record()
        require(row is not None and row["review"] is not None, "Independent current product review missing")
        worker = self.c.worker(row["review"])
        current = self.review_context(_latest=_latest, _worker=worker)
        # A reobservation may have a new query nonce but must prove identical
        # native result identities/provenance/outcomes and current policy.
        require(worker["purpose"] == "product" and worker["request"]["revision"] == self.c.revision()
                and {k: v for k, v in worker["context"].items() if k != "actual_post_pr_evidence"}
                == {k: v for k, v in current.items() if k != "actual_post_pr_evidence"}, "Changed SHA/checks invalidate independent review")
        self.c.workers.actual(worker, approval=True, accounted=True)
        return worker

    def native_reviews(self, item, facts):
        rows = self.forge.reviews(self.record()["pull"], self.c.revision())
        require(rows is not None and not any(r["state"] in ("CHANGES_REQUESTED", "PENDING") for r in rows), "Incomplete or rejected native review")
        require(type(item.get("user")) is dict, "Actual PR author unknown")
        author = item["user"].get("id")
        require(type(author) is int and author > 0, "Actual PR author unknown")
        candidates = [r for r in rows if r["state"] == "APPROVED" and r.get("commit_id") == self.c.revision()
                    and r["user"]["id"] not in (author, self.personal.plan["owner"]["account_id"])]
        eligible = []
        require(len(candidates) <= 16, "Native eligible review inventory exceeds bounds")
        if facts["policy"]["native_reviews"]:
            for row in candidates:
                login = row["user"].get("login")
                require(type(login) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", login), "Native reviewer login unavailable")
                response = self.read.get(self.target.api + "/collaborators/" + login + "/permission")
                permission = response.body
                if response.status != 200 or type(permission) is not dict:
                    response.raise_cause()
                require(response.status == 200 and type(permission) is dict
                        and type(permission.get("user")) is dict and type(permission["user"].get("id")) is int
                        and permission["user"]["id"] > 0 and permission["user"]["id"] == row["user"]["id"], "Native reviewer eligibility unknown")
                if permission.get("permission") in ("write", "maintain", "admin"):
                    eligible.append(row)
        require(len(eligible) >= facts["policy"]["native_reviews"], "Required independent native approvals missing")
        self._native = eligible
        return eligible

    def review_principals(self):
        row = self.record()
        return {"worker:" + row["review"]} | {"github-user:" + str(r["user"]["id"]) for r in getattr(self, "_native", [])}

    def check_matches(self, check, *, _latest=None):
        latest = self.qualified() if _latest is None else _latest
        if latest["status"] == "NOT_REQUIRED":
            return False
        gate = typed(EvidenceGate, latest["gate"])
        return any(check.name == r.name and check.revision == r.revision and check.provider == r.provider
            and check.origin == r.origin and check.run_id == r.run_id and check.attempt_id == r.attempt_id
            and check.status == str(r.status) and check.denominator == r.denominator and check.counts == r.counts
            and check.quarantined == r.quarantined and check.request_digest == digest(gate.request)
            and check.observation_digest == gate.evidence.split(":", 1)[1] for r in gate.results)

    def qualifications(self, provider, plan):
        latest = self.qualified()
        worker = self.verify_review(_latest=latest)
        # Only typed evidence operands, never an ALLOW or persistent authority.
        from .personal_product_review import ProductAuthority
        provider.authority = ProductAuthority(self.c, qualification=(digest(self.window()), latest, worker))
        observed = self.c.live()  # One actual subject for these immutable proof writes only.
        now = self.clock()
        reviews = []
        for principal in sorted(self.review_principals()):
            r = Review(principal, self.c.revision(), True, now, min(now + 300, self.window()["expires_at"]))
            reviews.append(replace(r, evidence=self.proof("policy/review", provider.review_subject(plan, r), "review",
                {"plan": data(plan), "value": data(r)}, principal=principal, _authority=provider.authority, _observed=observed)))
        if latest["status"] == "NOT_REQUIRED":
            return Qualifications(reviews=tuple(reviews))
        gate = typed(EvidenceGate, latest["gate"])
        results = []
        for r in gate.results:
            c = ProjectCheck(r.name, r.revision, str(gate.request.phase), digest(gate.request), gate.evidence.split(":", 1)[1],
                r.provider, r.origin, r.run_id, r.attempt_id, str(r.status), r.denominator, r.counts, r.quarantined,
                latest["observed_at"], min(latest["observed_at"] + 300, self.window()["expires_at"]))
            results.append(replace(c, evidence=self.proof("policy/project-check", provider.project_check_subject(plan, c), "project-check", {"plan": data(plan), "value": data(c)}, _authority=provider.authority, _observed=observed)))
        q = ProjectQualifications(tuple(results), tuple(reviews), tuple((c.name, str(c.phase)) for c in self.checks()))
        return replace(q, policy_evidence=self.proof("policy/project-validation", provider.project_policy_subject(plan, q), "project-policy", {"plan": data(plan), "value": data(q)}, _authority=provider.authority, _observed=observed))

    def delegation(self, plan):
        v = self.window()
        p = DelegationProfile(self.personal.repository_id, self.personal.plan["issue_id"], self.c.task_id, plan.task.iteration,
            self.target.ref, v["facts"]["base_ref"], self.c.revision(), plan.policy_digest, self.personal.plan["original_digest"],
            ("MERGE",), "DELEGATED", (v["method"],), ENVELOPE, v["issued_at"], v["expires_at"])
        return replace(p, evidence=self.proof("github-product/delegation", delegation_subject(p), "delegation", data(p)))

    def correction_feedback(self):
        row = self.record()
        if github_ci_required(self.personal.plan) and row["gates"] and row["gates"][-1]["status"] == "FAIL":
            return row["gates"][-1]
        if row["review"] is not None:
            worker = self.c.worker(row["review"])
            result = worker["observation"]["result"]
            if result["approved"] is False and result["outcome"] in (Outcome.FAIL, Outcome.PASS):
                entries = [e for e in row["execution"] if e["view"]["operation"] == "REVIEW"]
                require(entries and entries[-1]["phase"] == "COMPLETE"
                    and entries[-1]["reservation"] == self.review_binding(worker),
                    "Current latest Product finding is not projected/accounted")
                self.accounted_review(worker, entries[-1], original_last=False)
                require(worker["request"]["revision"] == self.c.revision(), "Product finding belongs to another source")
                return result
        return None

    def correct(self, entry):
        self.predecessors()
        row = self.record()
        if row["correction"] is None:
            feedback = self.correction_feedback()
            require(feedback is not None and self.c.record()["coordination"] is None
                    and self.c.actions_settled(), "Reconcile uncertain effects before correction")
            require(self.c.workers.role_usage()["developers"] < self.personal.plan["window"]["developers"], "Original Developer budget exhausted")
            require(self.c.workers.role_usage()["code_reviewers"]
                    < self.personal.plan["window"]["code_reviewers"], "Original independent role budget exhausted before correction")
            row["correction"] = {"from": self.c.revision(), "feedback": feedback, "approval": entry["approval"]}
            original = read_private(self.personal.state / "publication.json")
            require(original["view"]["revision"] == self.c.revision(), "Original publication receipt differs")
            row["publications"] = [{"revision": self.c.revision(), "action": original["action_id"], "legacy": True}]
            row["review"] = None; self.save(row)
        require(row["correction"]["approval"] == entry["approval"], "Retain the original correction intent")
        run = self.c.record()
        if run["phase"] == "LOCAL_DRAFT_CODE_REVIEWED" and run["revision"] == row["correction"]["from"]:
            run["feedback"].append(row["correction"]["feedback"])
            run.update(phase="DEVELOP", code_review=None)
            self.c.save(run)
        result = self.c._run()
        return {"status": "CORRECTED_REQUIRES_NEW_PUBLICATION" if self.c.revision() != row["correction"]["from"] else result["status"],
            "revision": self.c.revision(), "old_review_and_ci": "HISTORICAL", "next_issue": "NOT_AUTHORIZED"}

    def publication_backend(self, *, transport=None):
        original = read_private(self.personal.state / "publication.json")
        if original["view"]["revision"] == self.c.revision():
            return PersonalPublication(self.c, transport=transport)
        from .personal_republication import RevisionPublication
        return RevisionPublication(self, transport=transport)

    def refresh_merge_ci(self, permit):
        """Exactly one fresh #21 observation, charged to the original budget."""
        original_active = self.active
        v = self.window()
        row = self.record()
        if not github_ci_required(self.personal.plan) or not v["facts"]["checks"]:
            self.qualified()
            return
        previous = next(e for e in reversed(row["execution"]) if e["view"]["operation"] == "CI")
        view = {**v, "operation": "CI", "accept_native_records": previous["view"]["accept_native_records"]}
        approval = self.token(view, original_active["binding"])
        entry = next((e for e in row["execution"] if e["approval"] == approval), None)
        if entry is None:
            entry = {"view": view, "approval": approval, "binding": original_active["binding"],
                "phase": "PREPARED", "checks": [], "result": None, "reservation": None}
            row["execution"].append(entry); self.save(row)
        current_window = self._current
        try:
            self._current = None  # The new CI entry already has its current finite view.
            require(entry["phase"] == "PREPARED", "A cached merge CI result cannot authorize a later dispatch")
            result = self.observe_ci(entry)
            entry.update(phase="COMPLETE", result=result); self.save_execution(entry)
        finally:
            self.active = original_active
            self._current = current_window
        if result["status"] != "PASS":
            self.c.conclude(permit, "personal:merge-ci:" + digest(result), Outcome.FAIL if result["status"] in ("FAIL", "ERROR", "TIMEOUT", "CANCELLED") else Outcome.UNKNOWN)
            raise PersonalBlocked("CURRENT_CI_NOT_QUALIFIED", "Retain the actual current project result and original limits. Only concrete FAIL justifies source correction; unavailable observation needs its bounded evidence disposition. No merge was submitted.", status="REQUIRES_CORRECTION" if result["status"] == "FAIL" else "PENDING_VALIDATION")
        require(self.validation_binding() == v["validation"], "Changed current CI invalidates product review and merge approval")

    @staticmethod
    def merged_pull_binding(item):
        actor = item.get("merged_by")
        author = item.get("user")
        require(item["merged"] is True and item["state"] == "closed"
                and type(actor) is dict and type(actor.get("id")) is int and actor["id"] > 0,
                "Exact merged PR disposition and actor required")
        return {"actor": actor["id"], "merge": item.get("merge_commit_sha"), "node": item.get("node_id"),
            "author": author.get("id") if type(author) is dict else None, "draft": item["draft"],
            "title": item.get("title"), "body": item.get("body"), "base": item["base"].get("sha")}

    @network_operation("product.status")
    @historical_operation
    def status(self, *, manual_method="merge", _completion=None):
        row = self.record()
        if row is None:
            return {"status": "NOT_DELEGATED", "merge": "MANUAL", "runtime_qualification": "NOTRUN"}
        # Resource caps only, before choosing a current native observation.
        # Do not reinterpret expired historical facts as fresh authorization.
        for intent in row["intents"]:
            bind_consent(intent["view"])
        with self.service.bounded():
            self.c.check_administration(self.c.record())
            self.service._check_stop()
            from .personal_rules import inspect_ref
            require(inspect_ref(self.service, writable=False) == self.c.revision(), "Published current ref unavailable")
            if row["pull"] is None:
                return {"status": "PRODUCT_EFFECT_UNCERTAIN", "mutation_retry": "NOT_AUTHORIZED"}
            item = self.pull(allow_merged=True)
            if item["merged"]:
                require(manual_method in ("merge", "squash"), "Supported manual merge method required")
                actions = self.journal.inspect()["state"]["execution"]["actions"]
                intent = next((r for r in reversed(row["intents"]) if r["view"]["operation"] == "MERGE" and r["action"] in actions), None)
                original = self.pr_intent(row)
                v = intent["view"] if intent else original["view"]
                payload = {"pull": {k: row["pull"][k] for k in ("id", "number", "repository_id", "url")},
                    "revision": self.c.revision(), "head_ref": self.target.ref, "base_ref": v["facts"]["base_ref"],
                    "expected_base": v["facts"]["base_sha"], "source_tree": self.port._value("--no-replace-objects", "rev-parse", self.c.revision() + "^{tree}"),
                    "method": v["method"] if intent else manual_method, "envelope": ENVELOPE}
                material = {}
                observed = self.forge.observe(intent["action"] if intent else original["action"], Operation.MERGE, payload,
                    attempted=True, on_observation=lambda _, verified: material.update(verified))
                require(observed.status == "PRESENT" and material, "External merge result/actor is UNKNOWN")
                pull_binding = self.merged_pull_binding(material["pull"])
                require(pull_binding == self.merged_pull_binding(item) and pull_binding["merge"] == observed.revision,
                        "Current PR observations disagree on the exact merge or disposition")
                actor = pull_binding["actor"]
                unresolved = intent is not None and (intent["observation"] is None or actions[intent["action"]]["status"] != "OBSERVED")
                qualified = intent is not None
                guard_kind = None
                if intent is not None:
                    typed(Permit, intent["reservation"])  # Authenticate the original reservation schema.
                    _, _, item_guard = self.guard._snapshot(self.c.task_id, intent["requirement"])
                    unresolved = unresolved or item_guard["active"] is not None
                    guard_kind = self.guard.inspect(self.c.task_id, intent["requirement"]).kind
                    if not unresolved:
                        require(intent["observation"]["revision"] == observed.revision,
                                "Current merge differs from the original delegated result")
                if intent is None:
                    try:
                        latest = self.qualified(); self.verify_review(_latest=latest)
                        facts = self.facts(merge=True)
                        require(self.validation_policy(latest) == facts['policy'].get('material',facts['policy']['digest']),
                            'Current native policy invalidates retained CI/Product review')
                        require(github_ci_required(self.personal.plan) or not facts['policy']['checks'],
                            'Native required CI cannot be waived at manual acceptance')
                        require(manual_method in facts['methods'],'Current project forbids the observed merge method')
                        self.native_reviews(item,facts)
                        qualified = True
                    except (ADPError, OSError, KeyError, TypeError, ValueError):
                        qualified = False
                if _completion is not None and not unresolved and qualified and (intent is None or guard_kind == DecisionKind.ALLOW):
                    # Completion also binds current authority and policy. A
                    # delegated merge's CI remains qualified at the original effect.
                    if intent is not None:
                        facts = self.facts(merge=True)
                    require(payload["method"] in facts["methods"], "Current project forbids the observed merge method")
                    _completion.update(payload=payload, parents=[parent["sha"] for parent in material["commit"]["parents"]],
                        pull=pull_binding, policy=facts["policy"], current_base=facts["base_sha"])
                return {"status": "MERGED_WITH_UNRESOLVED_DELEGATED_INTENT" if unresolved else
                        "MERGE_PRESENT_GUARD_STOPPED" if intent and guard_kind != DecisionKind.ALLOW else
                        "MERGED_DELEGATED_VERIFIED" if intent else "MERGED_EXTERNALLY_VERIFIED" if qualified else "EXTERNAL_MERGE_OBSERVED_UNQUALIFIED",
                    "qualification": "ORIGINAL_EFFECT_ACCOUNTING_ONLY" if intent else "CURRENT_BOUND_RECEIPTS" if qualified else "UNKNOWN",
                    "next_decision": "REVIEW_PROJECT_ACCEPTANCE" if not unresolved and (
                        guard_kind == DecisionKind.ALLOW if intent else qualified) else None,
                    "accounting": "PENDING" if unresolved else "RECORDED", "progress_guard": guard_kind, "product_acceptance": "NOT_ASSESSED",
                    "attribution": "UNKNOWN" if unresolved else "RECORDED_DELEGATED_EFFECT" if intent else "EXTERNAL_EFFECT",
                    "actor": "github-user:" + str(actor), "physical_human_identity": "NOT_ASSERTED", "revision": observed.revision,
                    "pull": row["pull"], "next_issue": "NOT_AUTHORIZED", "runtime_qualification": "NOTRUN"}
            state = "PR_DRAFT" if item["draft"] else "WAITING_HUMAN_APPROVAL"
            intent = self.pr_intent(row)
            observed = self.journal.inspect()
            accounting, decision = self.effect_state(intent, observed=observed)
            action = observed["state"]["execution"]["actions"].get(intent["action"])
            status = state if accounting == "RECORDED" and decision == DecisionKind.ALLOW else (
                "PR_PRESENT_GUARD_STOPPED" if accounting == "UNRESOLVED_TERMINAL" or accounting == "RECORDED" else "PRODUCT_EFFECT_UNCERTAIN")
            return {"status": status, "native_state": state, "pull": row["pull"], "revision": self.c.revision(),
                "next_decision": "WAIT_FOR_EXPLICIT_DECISION" if status == "WAITING_HUMAN_APPROVAL" else None,
                "external_observation": "PRESENT", "canonical_status": action["status"] if action else "NOT_SUBMITTED",
                "accounting": accounting, "progress_guard": decision, "subsequent_operations": "NOT_AUTHORIZED", "product_acceptance": "NOT_ASSESSED",
                "ci": "NOT_REQUIRED" if not github_ci_required(self.personal.plan) else row["gates"][-1]["status"] if row["gates"] else "NOTRUN", "merge": "MANUAL",
                "mutation_retry": "NOT_AUTHORIZED", "runtime_qualification": "NOTRUN"}
