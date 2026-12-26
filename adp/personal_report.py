"""One separately authorized substantive report using the actual M7 forge."""
from __future__ import annotations

from pathlib import Path
import re
import secrets

from .discovery_github import API, _author, _id
from .discovery_schema import digest, typed
from .discovery_types import Identity, Issue
from .errors import ADPError
from .execution_memory import EffectReceiptError, invocation_lock
from .execution_types import ExternalObservation
from .guard_types import DecisionKind, Permit, data
from .personal_product import PersonalProduct, TOKEN, DECISION
from .policy_types import Operation
from .personal_product_http import PersonalProductTransport
from .personal_product_policy import product_text
from .personal_report_child import validate_report
from .personal_storage import LIMIT, PersonalBlocked, read_private
from .personal_track import PersonalTrack, immutable
from .network_git import GitHubTarget
from .schema import encode, fields, key, require
from .storage import atomic
from .runtime_limits import (check_observation, BudgetRefusal, bind_consent, causal_details, causal_require, network_operation,
    reached, retain_transport_hazard)


class PersonalReportTransport(PersonalProductTransport):
    validator = staticmethod(validate_report)
    http_child = "personal_report_child.py"


def report_target_witness(before, raw, *, contract, policy=None):
    """Post-effect target provenance; never current-work or NEXT authority."""
    from .discovery_schema import contract_digest
    require(contract_digest(before, **(policy or {})) == contract, "Original approved REPORT contract witness changed")
    require(type(raw) is dict and _id(raw) == before.identity.issue_id and raw.get("number") == before.number
            and raw.get("url") == API + "/repos/" + before.url.removeprefix("https://github.com/")
            and raw.get("html_url", before.url) == before.url,
            "Own report target identity is unverified")
    timestamp = raw.get("updated_at")
    return {"schema_version": 2, "identity": data(before.identity), "target": before.url,
        "native_digest": digest(raw), "native_timestamp": timestamp if type(timestamp) is str and len(timestamp) <= 64 else None,
        "state": raw.get("state") if raw.get("state") in ("open", "closed") else "UNKNOWN",
        "work_applicability": "NOT_ASSESSED_BY_EFFECT_SETTLEMENT", "permission_to_continue": "NOT_GRANTED_BY_RESULT"}


def canonical_report_actions(observed, repository, task_id, *, task=None):
    """Select the original logical REPORT and its physical attempts."""
    task = observed["tasks"].get(key(task_id)) if task is None else task
    if task is None:
        return None, {}
    logical = _report_key(repository, task_id, task)
    state = observed["state"]
    return logical, {identifier: action for identifier, action in state["execution"]["actions"].items()
        if action["task_key"] == task["key"] and action["operation"] == "REPORT"
        and (identifier == logical or (action.get("effect") or {}).get("logical_step") == logical)}


def _report_key(repository, task_id, task):
    return digest({"repository": repository, "task": task_id, "iteration": task["iteration"]})


def _attempt_evidence(facts, receipt):
    if facts is not None:
        return {"dispatch": facts["dispatch"], "attempt_stop": facts["stop"]}
    return {"dispatch": "DISPATCHED" if receipt and receipt["response"]["acknowledged"] else "UNKNOWN",
        "attempt_stop": "STOPPED" if receipt and receipt["stop"]["confirmed"] else "UNKNOWN"}


class PersonalReport(PersonalProduct):
    @classmethod
    def for_next(cls, coordinator, *, transport):
        """Bind the REPORT reader without replacing the caller's ports or authority."""
        from copy import copy
        reader = copy(coordinator)
        reader.clock = lambda: coordinator.clock()
        return cls(reader, transport=transport)

    def __init__(self, coordinator, *, transport=None):
        # REPORT has no checkout, publication, development-policy or review port.
        from .execution_memory import ExecutionJournal
        from .guard import ProgressGuard
        from .github_product import GitHubProductForge
        from .network_git import GitHubCAS
        from .personal_product_http import PersonalProjectRead
        from .personal_product_review import ProductAuthority
        self.c, self.personal, self.clock = coordinator, coordinator.personal, coordinator.clock
        p = self.personal.plan
        self.target = GitHubTarget(self.personal.repository_id, p["repository"]["node_id"],
            p["repository"]["database_id"], *p["repository"]["name"].split("/"), p["feature"]["branch"])
        self.transport = transport or PersonalReportTransport(self.target,
            protected_roots=(self.personal.feature, Path(p['checkout']['path']), self.personal.directory,
                Path(__file__).resolve().parents[1]), authorize_write=self.write_authorized)
        self.journal = ExecutionJournal(coordinator.memory, clock=self.clock)
        self.service = GitHubCAS(self.target, self.transport, clock=self.clock)
        self.service.bind_control(coordinator.memory.control)
        self.read = PersonalProjectRead(self.service)
        coordinator.product = self
        coordinator.transport = self.read
        coordinator.authority = ProductAuthority(coordinator)
        self.guard = coordinator.guard = ProgressGuard(coordinator.memory, authority=coordinator.authority, clock=self.clock)
        self.forge = GitHubProductForge(self.service, self.journal, coordinator.authority, personal=True)
        self.forge.actor_id = p['owner']['account_id']
        self.forge._direct_report_readback = True  # Only this selected transport supports comment-ID GET.
        self.active = self._writing = self._current = None
        self._verified_at = None
        self.report_path = self.personal.state / "report.json"

    @staticmethod
    def completion_path(personal):
        link = read_private(personal.state / 'track-link.json', optional=True)
        if link is None:
            raise PersonalBlocked("ACCEPTED_COMPLETION_UNVERIFIED",
                "Restore the original Track link for this task before verifying COMPLETE for REPORT.")
        causal_require(link['identity'] == personal.intent['original']['identity']
            and link['setup'] == personal.intent['approval'] and link['directory'] == str(personal.directory),
            'Original REPORT task identity changed', invariant="HISTORY_IDENTITY")
        return Path(link['root']) / 'accepted' / (digest(typed(Identity, link['identity'])) + '.json')

    @classmethod
    def has_terminal_evidence(cls, personal, *, _observed=None, task_id=None):
        """Select REPORT or refuse its missing locator before selecting earlier work."""
        linked = (personal.state / "track-link.json").exists()
        if linked and cls.completion_path(personal).exists():
            return True
        terminal = (personal.state / "report.json").exists()
        missing_attachment = False
        if not terminal and personal.intent.get("phase") == "ENROLLED":
            enrolled_task = (personal.task_id if personal.intent["kind"] == "ACCOUNTING_EPISODE" else
                "personal:" + digest({"repository": personal.repository_id, "issue": personal.plan["issue_id"]}))
            if task_id is None:
                task_id = enrolled_task
            # Preparation proves participation even before any grant binds COMPLETE.
            missing_attachment = (not linked and task_id == enrolled_task
                and (personal.state / "prepared-track.json").exists())
            observed = personal.memory().observation() if _observed is None else _observed
            execution = observed.get("state", {}).get("execution", {})
            grant = execution.get("personal_grant") or personal.grant or {}
            task_key = key(task_id)
            terminal = (grant.get("task") == task_id and "completion" in grant.get("subject", {})
                or any(action["task_key"] == task_key and action["operation"] == "REPORT"
                       for action in execution.get("actions", {}).values()))
        if not linked and (terminal or missing_attachment):
            return cls.completion_path(personal).exists() or terminal
        return terminal

    def accepted_result(self):
        """COMPLETE is terminal authority; reporting reads, never requalifies it."""
        identity = typed(Identity, self.personal.intent['original']['identity'])
        result = read_private(self.completion_path(self.personal), optional=True)
        causal_require(result is not None,
            "Only actual accepted completion can produce a product report", invariant="HISTORY_IDENTITY")
        PersonalTrack.validate_acceptance(result, identity, str(self.personal.directory),
            self.personal.intent["approval"], self.personal.plan["repository"], grant=self.personal.grant)
        return result

    def resume_acceptance(self, observed):
        """Bind ordinary resume to the original terminal receipt and task."""
        try:
            accepted = self.accepted_result()
            task = observed["tasks"][key(self.c.task_id)]
            require(accepted["schema_version"] == 1 and task["source_revision"] == accepted["source"],
                    "Accepted completion differs")
            return accepted
        except PersonalBlocked:
            raise
        except (ADPError, OSError, TypeError, ValueError, KeyError) as error:
            raise PersonalBlocked("ACCEPTED_COMPLETION_UNVERIFIED",
                "Restore the exact accepted completion receipt for this task before resuming REPORT.") from error

    def accepted_state(self):
        """Current episode ownership/consent binds the terminal receipt, not its old Workers."""
        from .accounting_policy import entry
        from .personal_episode import FILE
        observed = self.c.memory.observation()
        result = self.accepted_result()
        relation = entry(observed['state'])
        self.c.memory._owner(observed['state'])
        require(observed['health'] == 'SYNCED' and observed['local_owner'] and relation is not None
            and result['schema_version'] == 2 and result['lineage'] == {k:v for k,v in relation.items() if k != 'usage'}
            and relation['child_id'] == self.c.task_id and relation['generation'] == observed['state']['generation']
            and read_private(self.personal.directory / FILE) == self.personal.descriptor
            and read_private(self.personal.root.directory / 'personal.json') == self.personal.root.intent
            and read_private(Path(self.personal.root.plan['effects']['marker'])) == {'schema_version': 1,
                'directory': str(self.personal.root.directory), 'approval': self.personal.root.intent['approval']},
            'Accepted REPORT episode/owner relation changed')
        activation = read_private(self.personal.directory / 'activation.json')
        require(activation == {'schema_version': 1, 'descriptor': digest(self.personal.descriptor),
            'checkpoint': activation['checkpoint'], 'relation': digest(result['lineage'])},
            'Accepted REPORT episode activation changed')
        self.c.episode_fence()
        return observed

    def live(self, *, _observed=None, **kwargs):
        observed = self.c.live() if _observed is None else _observed
        view = self.window()
        accepted = self.accepted_result()
        bind_consent(view, self.clock())
        causal_require(view['operation'] == 'REPORT' and view['completion'] == digest(accepted)
            and view['setup'] == self.personal.intent['approval']
            and view['repository'] == self.personal.plan['repository']
            and view['target'] == self.personal.intent['original']['url']
            and view['revision'] == accepted['source'] and view['source_tree'] == accepted['tree']
            and view['generation'] == observed['state']['generation'],
            'Exact accepted REPORT material or owner changed')
        causal_require(self.credential_binding() == self.active['binding'],
            'Exact REPORT credential changed', invariant="CREDENTIAL_BINDING")
        return view

    def admitted_window(self):
        return self._current if self.active is not None else None

    def credential_binding(self):
        # A new command has a cold native port. Use the existing supervised,
        # accounted request boundary, including its durable unconfirmed-stop fence.
        if isinstance(self.transport, PersonalProductTransport) and self.transport._token is None:
            try:
                account = self.service.request('GET', '/user')
                require(type(account) is dict and type(account.get('id')) is int
                    and account['id'] == self.personal.plan['owner']['account_id'], 'Actual REPORT account changed')
            except BaseException:
                # Loading a credential alone proves no account response. Keep
                # the original request's durable stop/uncertainty evidence.
                self.transport._token = None
                raise
        return self.transport.credential_binding

    def report_record(self, *, _observed=None):
        row, _ = self._report_evidence(_observed=_observed)
        return row

    def clock_stopped_report(self, observed):
        """Bind clock closure to this owner's original stopped REPORT."""
        _, actions = canonical_report_actions(observed, self.personal.repository_id, self.c.task_id)
        task = observed["tasks"][key(self.c.task_id)]
        stopped = [identifier for identifier, action in actions.items()
                   if self.guard.stopped_report_reservation(observed["state"], task, action) is not None]
        if not stopped:
            return None
        row = self.report_record(_observed=observed)
        require(stopped == [row["action"]], "Original stopped REPORT identity differs")
        coordination = self.c.record()["coordination"]
        require(coordination is None or (
            coordination["label"] == "personal-report:" + row["action"]
            and coordination["requirement"] == row["requirement"]
            and coordination["permit"] == row["reservation"]
            and coordination["context"] == self.guard._context(observed["state"], task)
            and coordination["observation"] is None), "Unrelated or contradictory REPORT coordination remains active")
        return row["action"]

    def resume_preview(self, *, _lease):
        row = self.report_record()
        if row is not None and not self.journal.retired_effect(row["action"], self.guard):
            status = self.report_status()
            if status["status"] != "REPORT_INTENT_UNADMITTED":
                return status
        proposal = self.report_preview(_lease=_lease)
        proposal.pop("binding")
        return {**proposal, "execution": "NOT_STARTED", "next_decision": "REVIEW_ORIGINAL_REPORT"}

    def _report_evidence(self, *, _observed=None):
        observed = self.c.memory.observation() if _observed is None else _observed
        require(observed["health"] == "SYNCED", "Original REPORT journal is unavailable")
        if not (self.personal.state / "track-link.json").exists():
            self.has_terminal_evidence(self.personal, _observed=observed, task_id=self.c.task_id)
        logical, actions = canonical_report_actions(observed, self.personal.repository_id, self.c.task_id)
        if not actions and any(a["task_key"] == key(self.c.task_id) and a["operation"] == "REPORT"
                for a in observed["state"]["execution"]["actions"].values()):
            accepted = self.accepted_result()
            from .git import git
            git(self.c.memory.store, "merge-base", "--is-ancestor", accepted["checkpoint"], observed["checkpoint"])
            _, tasks = self.c.memory._read_ref(accepted["checkpoint"])
            logical, actions = canonical_report_actions(observed, self.personal.repository_id, self.c.task_id,
                task=tasks[key(self.c.task_id)])
        # A successor is identified by its parent's original permit. Keep
        # forks or incomplete lineage blocked rather than choosing a row by age.
        tips = set(actions)
        for identifier, action in actions.items():
            attempt = action.get("effect")
            if attempt and attempt["permit"] is not None:
                token = attempt["permit"]["token"]
                successor = digest({"logical_step": logical, "predecessor": token})
                if successor in actions and actions[successor].get("effect", {}).get("predecessor") == token:
                    tips.discard(identifier)
        selected = next(iter(tips)) if logical in actions and len(tips) == 1 else None
        response = None
        try:
            row = read_private(self.report_path, optional=True)
            if row is None:
                if actions:
                    raise self.evidence_blocker("REPORT_RECEIPT_MISSING", observed, selected, actions)
                return None, None
            fields(row, "view approval binding action requirement reservation observation before after comment")
            view, identifier = row["view"], row["action"]
            require(view["operation"] == "REPORT" and row["approval"] == self.token(view, row["binding"],
                        durable=self.c.recoverable() and DECISION.fullmatch(row["approval"]) is not None)
                    and self.journal.effect_identity(actions, identifier, logical), "Original REPORT consent differs")
            accepted = self.accepted_result()
            require(view["completion"] == digest(accepted) and view["setup"] == self.personal.intent["approval"]
                and view["repository"] == self.personal.plan["repository"]
                and view["target"] == self.personal.intent["original"]["url"] and view["source_ref"] == self.target.ref
                and view["revision"] == accepted["source"] and view["source_tree"] == accepted["tree"]
                and view["generation"] == observed["state"]["generation"], "Original REPORT subject differs")
            require(row["reservation"] is None and row["requirement"] is None
                    or row["reservation"] is not None
                    and row["requirement"] == typed(Permit, row["reservation"]).decision.baseline.requirement_id,
                    "Report must retain its exact original M2 requirement/permit")
            before = typed(Issue, row["before"])
            require(data(before.identity) == accepted["identity"] and before.url == view["target"]
                and before.number == self.personal.plan["issue"], "Original REPORT target witness differs")
            action = actions.get(identifier)
            if action is not None:
                # The older observer retained the M3 plan digest and a full
                # Issue witness. Its payload still binds the exact visible
                # text, revision and target.
                legacy_plan = "original_observation" in view and "effect" not in action
                unadmitted = self.unadmitted(action)
                require(identifier == selected and action["revision"] == view["revision"]
                    and action["generation"] == view["generation"]
                    and action["source_ref"] == view["source_ref"] and (legacy_plan or action["plan_digest"] == digest(view))
                    and ((action["status"] == "PREPARED" or unadmitted) and action["payload"] == {}
                         and action["target"] == view["source_ref"]
                         or (action["target"] == view["target"] or legacy_plan and action["target"] is None) and action["payload"] == {
                            k: view[k] for k in ("body", "revision", "target")}), "Original REPORT action differs")
                if "effect" in action:
                    require(action["effect"]["logical_step"] == logical
                        and (row["reservation"] is None or action["effect"]["permit"] == row["reservation"]),
                        "Original REPORT attempt or permit differs")
                if action["observation"] is not None and not unadmitted:
                    require(row["observation"] == action["observation"] and row["comment"] is not None
                        and row["reservation"] is not None, "Original REPORT observation differs")
                    self.journal._claim(identifier, action, self.effect_binding(row, action))
                    response = self.retained_response(row, action, observed)
            else:
                # Keep the existing valid local preadmission states, including
                # an unadmitted successor of the exact stopped predecessor.
                predecessor = self.retained_action(self.c, row, observed, logical=logical) if self.c.recoverable() else None
                require((not actions or selected is not None and predecessor == selected) and row["comment"] is None
                    and row["after"] is None and row["observation"] is None and self.journal.unclaimed_effect(identifier),
                    "REPORT local intent conflicts with the journal")
            if row["comment"] is not None:
                self.validate_comment({**row, "comment": None}, typed(ExternalObservation, row["observation"]), row["comment"])
            if row["after"] is not None:
                require(row["comment"] is not None, "REPORT target readback lacks its original comment")
                after = row["after"]
                require(type(after) is dict, "Malformed REPORT target witness")
                if after.get("schema_version") == 2:
                    fields(after, "schema_version identity target native_digest native_timestamp state work_applicability permission_to_continue")
                    require(after["identity"] == accepted["identity"] and after["target"] == view["target"]
                        and after["state"] in ("open", "closed", "UNKNOWN")
                        and after["work_applicability"] == "NOT_ASSESSED_BY_EFFECT_SETTLEMENT"
                        and after["permission_to_continue"] == "NOT_GRANTED_BY_RESULT", "Retained REPORT target differs")
                    from .policy_schema import fingerprint
                    fingerprint(after["native_digest"])
                else:
                    after = typed(Issue, after)
                    require((after.identity, after.number, after.url) == (before.identity, before.number, before.url),
                        "Historical REPORT target differs")
            if (action is not None and action["status"] == "OBSERVED" and action["observation"]["status"] == "PRESENT"
                    and observed["state"]["execution"]["publications"].get(identifier) == {
                        "action": identifier, "body_digest": digest(view["body"]),
                        "reference": action["observation"]["reference"]}):
                self._check_recorded_report(row, action, response, observed, actions)
        except PersonalBlocked:
            raise
        except (ADPError, OSError, KeyError, TypeError, ValueError) as error:
            raise self.evidence_blocker("REPORT_RECEIPT_UNVERIFIED", observed, selected, actions) from error
        return row, response

    def _check_recorded_report(self, row, action, response, observed, actions):
        identifier = row["action"]
        stop = response["stop"] if response is not None else None
        missing_witness = row["after"] is None
        history = None
        if "effect" in action:
            if stop is not None and not stop["confirmed"]:
                facts = self.journal.effect_prior(identifier, self.guard)
                require(facts is None or facts["stop"] != "STOPPED" or facts["effect"] != "PRESENT",
                    "Retained REPORT response contradicts canonical stop")
        else:
            conflicting_stop = stop is not None and not all(stop[k] for k in ("confirmed", "request_timely", "operation_timely"))
            if missing_witness or conflicting_stop:
                accounting, _ = self.journal.effect_accounting(identifier, self.guard, typed(Permit, row["reservation"]),
                    "personal:report:" + identifier, observed=observed)
                history = (None, accounting)
                # The original legacy Guard PASS required a confirmed, timely response.
                if conflicting_stop and accounting == "RECORDED":
                    raise self.evidence_blocker("REPORT_RECEIPT_UNVERIFIED", observed, identifier, actions, history=history)
        # A writer persists the target witness before committing its publication.
        if missing_witness:
            raise self.evidence_blocker("REPORT_RECEIPT_UNVERIFIED", observed, identifier, actions,
                history=history, receipt=response)

    def unadmitted(self, action):
        return (action["payload"] == {} and "effect" in action and action["effect"]["permit"] is None
            and self.guard.settled_action(action))

    def retained_response(self, row, action, observed):
        """Bind an existing acknowledgement to the original action and context."""
        identifier = row["action"]
        response = read_private(self.journal._response_path(identifier), optional=True)
        if response is None:
            return None  # Canonical stopped presence can survive lost acknowledgement.
        self.journal._validate_response(response)
        state = observed["state"]
        owner = state["owner"]
        if owner is None:
            original, _ = self.c.memory._read_ref(row["view"]["checkpoint"])
            owner = original["owner"]
        _, _, claim = self.effect_binding(row, action)
        require(response["action"] == identifier and response["subject"] == self.journal.effect_subject(action)
            and response["repository"] == self.personal.repository_id and owner is not None
            and response["owner"] == digest(owner)
            and response["context"] == self.guard._context(state, observed["tasks"][action["task_key"]])
            and response["claim"] == digest(claim)
            and (response["guard"] is None or response["guard"]["token"] == row["reservation"]["token"]),
            "Retained REPORT response belongs to another action, owner, context or claim")
        return response

    def evidence_blocker(self, code, observed, identifier, actions, *, cause=None, history=None, receipt=None):
        restore = code.startswith("REPORT_RECEIPT")
        error = PersonalBlocked(code, ("Preserve the original REPORT and accepted completion. Restore the exact "
            "original receipt if unavailable, then verify or reconcile only the original REPORT." if restore else
            "Verify or reconcile only the original REPORT using its exact known evidence. Preserve the accepted completion."),
            cause=cause)
        action = actions.get(identifier)
        facts, accounting = history if history is not None else (None, "UNKNOWN")
        if history is None and action is not None and "effect" in action:
            try:
                facts = self.journal.effect_prior(identifier, self.guard)
                reservation = action["effect"]["permit"]
                if reservation is not None:
                    accounting, _ = self.journal.effect_accounting(identifier, self.guard, typed(Permit, reservation),
                        "personal:report:" + identifier, observed=observed)
            except (ADPError, OSError, KeyError, TypeError, ValueError):
                pass  # The journal observation and accounting remain distinct.
        publication = observed["state"]["execution"]["publications"].get(identifier)
        native = action["observation"] if action else None
        expected = {"action": identifier, "body_digest": native["body_digest"], "reference": native["reference"]} if native else None
        result = {"report": "EVIDENCE_UNVERIFIED", "action": identifier,
            "canonical_status": action["status"] if action else None, "current_verification": "UNKNOWN",
            "effect_evidence": {"delivery": facts["effect"] if facts else native["status"] if native else "UNKNOWN",
                **_attempt_evidence(facts, receipt),
                "next_decision": "RESTORE_EXACT_REPORT_EVIDENCE" if restore else "RECONCILE_ORIGINAL_REPORT"},
            "publication_recording": "RECORDED" if expected is not None and publication == expected else "UNKNOWN",
            "accounting": accounting, "retry": "NOT_AUTHORIZED", "subsequent_operations": "NOT_AUTHORIZED"}
        if native is not None:
            result["reference"], result["revision"] = native["reference"], native["revision"]
        try:
            accepted = self.accepted_result()
        except (ADPError, OSError, KeyError, TypeError, ValueError):
            pass
        else:
            result["product_acceptance"] = accepted["acceptance"]
        error.known_result = result
        return error

    def report_key(self, *, _observed=None):
        task = (self.c.memory.observation() if _observed is None else _observed)["tasks"][key(self.c.task_id)]
        return _report_key(self.personal.repository_id, self.c.task_id, task)

    def save_report(self, row):
        atomic(self.report_path, encode(row, LIMIT))

    @network_operation("product.report_preview")
    def report_preview(self, *, approved=None, _observation=None, _lease=None):
        with invocation_lock(self.c.memory.control, lease=_lease, memory=self.c.memory) as lease:
            retained = self.report_record()
            with self.c.task_clock_boundary(lease, nested=_lease is not None):
                if self.c.recoverable():
                    try:
                        self.c.quiescent()
                    except (ADPError, OSError) as error:
                        self.retain_delivery_refusal(error)
                        raise
                self.c.prepare_task_clock()
                return self._report_preview(retained, approved=approved,_observation=_observation)

    def retain_delivery_refusal(self, error, *, accounting_unconfirmed=False):
        """Describe the original canonical delivery using local evidence."""
        try:
            row = self.report_record()
            action = self.journal.effect_row(row["action"]) if row is not None else None
            facts = self.journal.effect_prior(row["action"], self.guard) if action is not None else None
            acceptance = self.accepted_result()["acceptance"] if facts is not None else None
        except (ADPError, OSError, KeyError, TypeError, ValueError):
            return
        if facts is None or facts["effect"] not in ("UNKNOWN", "CONFLICTING") and facts["stop"] != "UNKNOWN":
            return
        if (causal_details(error) or {}).get("reason", "UNKNOWN") == "UNKNOWN":
            error.causal = (("reason", "EFFECT_UNRECONCILED"), ("phase", "ACCOUNTING"), ("causal_clock", "NONE"))
        if getattr(error, "known_result", None) is None:
            result = {"effect_evidence": {"delivery": facts["effect"], "attempt_stop": facts["stop"],
                "next_decision": "RECONCILE_ORIGINAL_REPORT"}, "action": row["action"],
                "product_acceptance": acceptance}
            if accounting_unconfirmed:
                result["task_accounting"] = "UNCONFIRMED"
            error.known_result = result

    def _report_preview(self, retained, *, approved=None, _observation=None):
        if retained is not None:
            causal_require(retained['view']['completion'] == digest(self.accepted_result()),
                'Retained REPORT material changed', invariant="HISTORY_IDENTITY")
            causal_require(retained['binding'] == self.credential_binding(),
                'Retained REPORT credential changed', invariant="CREDENTIAL_BINDING")
            return {'status': 'REPORT_PROPOSED', 'result': retained['view'],
                'approval': retained['approval'], 'binding': retained['binding']}
        now = self.clock()
        plan = self.personal.plan["window"]
        durable = self.c.recoverable() and (approved is None or DECISION.fullmatch(approved or '') is not None)
        if approved is None or durable:
            issued, expires, nonce = now, self.c.operation_expiry(now, durable=durable), secrets.token_hex(16)
        else:
            match = TOKEN.fullmatch(approved or "")
            causal_require(match is not None, "Exact separate report consent required",
                phase="ADMISSION", invariant="CONSENT_VALIDITY")
            issued, expires, nonce = int(match[1]), int(match[2]), match[3]
            causal_require(0 < expires - issued <= 300 and expires <= plan["expires_at"],
                "REPORT approval has an invalid or superseded window", phase="ADMISSION",
                clock="CONSENT_UTC", invariant="CONSENT_VALIDITY")
        causal_require(plan["issued_at"] <= now and issued <= now, "REPORT approval is not yet valid",
            phase="ADMISSION", clock="CONSENT_UTC", invariant="CONSENT_VALIDITY")
        renew = durable and self.c.renewable_operation() and now >= plan["expires_at"]
        if now >= plan["expires_at"] and not renew:
            # Authenticate the local receipt/owner even when the time boundary
            # refuses. No native observation is needed to prove UTC expiry.
            self.accepted_result()
            if not self.c.episode:
                self.c.factual()
            causal_require(False, "Original report window expired", reason="CONSENT_EXPIRED",
                phase="ADMISSION", clock="CONSENT_UTC", invariant="CONSENT_VALIDITY",
                expires_at_utc=plan["expires_at"])
        causal_require(now < expires, "Presented REPORT approval cannot be verified in its stated window",
            phase="ADMISSION", clock="CONSENT_UTC", invariant="CONSENT_VALIDITY")
        bind_consent({"runtime_limits": self.service.limits.values(), "expires_at": expires}, now)
        with self.service.bounded():
            accepted = self.accepted_result()
            if renew:
                self.c.factual()
            else:
                self.c.live()
            original = self.c.contract_issue()
            if _observation is not None:
                _observation.append(original)
            body = ("Implemented original Issue " + str(self.personal.plan["issue"]) + ": " + self.personal.intent["original"]["title"]
                + "\n\nReviewed source: `" + accepted["source"] + "`. " + accepted["pull"]["url"]
                + "\nRetained project checks: " + accepted["ci"]["status"]
                + ". Independent review approved that exact source."
                + "\nMerged as `" + accepted["merge"] + "` by github-user:" + str(accepted["actor"]) + "."
                + "\nAny next original requires fresh eligibility and separate scope/window approval.")
            product_text("Product outcome", body)
            observed = self.c.memory.observation()
            view = {"operation": "REPORT", "runtime_limits": self.service.limits.values(),
                "setup": self.personal.intent["approval"], "repository": self.personal.plan["repository"],
                "revision": accepted["source"], "source_tree": accepted["tree"], "source_ref": self.target.ref,
                "body": body,
                "target": self.personal.intent["original"]["url"], "completion": digest(accepted),
                "generation": observed["state"]["generation"],
                "checkpoint": observed["checkpoint"], "issued_at": issued, "expires_at": expires, "nonce": nonce}
            binding = self.credential_binding()
            return {"status": "REPORT_PROPOSED", "result": view, "approval": self.token(view, binding,durable=durable),
                "binding": binding}

    @check_observation("REPORT_AUTHORIZATION", final=True)
    def final_boundary(self):
        self.live()

    @network_operation("product.report_observation")
    def observed_report(self, row, *, on_observation=None, _subject=None):
        bind_consent(row["view"])
        subject = self.journal.inspect() if _subject is None else _subject
        action = subject["state"]["execution"]["actions"].get(row["action"])
        require(action is not None, "Durable canonical report intent required")
        if row['comment'] is not None:
            self.forge._native_created[row['action']] = dict(id=row['comment']['id'],
                url=row['comment']['html_url'], actor=row['comment']['user']['id'], body_digest=digest(row['comment']['body']))
        captured = []
        observed = self.forge.observe(row["action"], Operation.REPORT, action["payload"], attempted=True,
            on_observation=lambda observation, comment: captured.append(comment))
        causal_require(not self.service.unconfirmed_contexts(),
            "Unconfirmed REPORT transport stop", reason="TRANSPORT_STOP_UNCONFIRMED")
        causal_require(observed.status == "PRESENT" and len(captured) == 1,
            "UNKNOWN report; observe only, never POST again", reason="EFFECT_UNRECONCILED")
        comment = captured[0]
        self.validate_comment(row, observed, comment)
        if on_observation is not None:
            on_observation(observed, comment)
        return observed, comment

    def validate_comment(self, row, observed, comment):
        expected = "https://github.com/" + self.forge.repository + "/issues/" + str(self.personal.plan["issue"])
        require(type(comment) is dict and type(comment.get("id")) is int and comment["id"] > 0
                and comment.get("html_url") == expected + "#issuecomment-" + str(comment["id"])
                and comment.get("issue_url") == API + self.target.api + "/issues/" + str(self.personal.plan["issue"])
                and type(comment.get("user")) is dict and type(comment["user"].get("id")) is int
                and comment["user"]["id"] == self.personal.plan["owner"]["account_id"]
                and comment.get("body") == row["view"]["body"] + "\n\n" + self.forge.marker(row["action"]),
                "Exact report target/account/identity/body is unknown")
        _id(comment); _author(comment)
        require(observed.reference == comment["html_url"] and observed.revision == row["view"]["revision"]
                and observed.body_digest == digest(row["view"]["body"]), "Consecutive report observations disagree")
        require(all(type(comment.get(name)) is str and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", comment[name])
                for name in ("created_at", "updated_at")), "Report timestamp evidence is missing/malformed")
        if row["comment"] is not None:
            before = row["comment"]
            require(all(comment.get(name) == before.get(name) for name in
                ("id", "node_id", "html_url", "issue_url", "body", "created_at", "updated_at"))
                and _author(comment) == _author(before), "Accepted own report identity or metadata changed")

    def retain_report(self, observed, comment):
        row = self.report_record()
        self.validate_comment(row, observed, comment)
        self._verified_at = self.clock()
        expected = read_private(self.report_path)
        action = self.journal.inspect()["state"]["execution"]["actions"][row["action"]]
        permit = typed(Permit, row["reservation"])
        require(row["observation"] in (None, data(observed)), "Original report observation differs")
        row.update(observation=data(observed), comment=comment)
        def persist():
            require(read_private(self.report_path) == expected, "Report evidence changed before handoff")
            atomic(self.report_path, encode(row, LIMIT))
        self.journal.observe_effect(row["action"], action, observed, permit.decision.baseline,
            binding=self.effect_binding(row, action), witness={"comment": comment, "actor": self.personal.plan["owner"]["account_id"]},
            persist=persist, service=self.service)
        self.active = row

    @network_operation("product.report")
    def report(self, *, reviewed, authorized, authorize_memory, assume_quiescence, confirm_rules,
               reconcile_only=False, _lease=None, _check_retained_binding=False):
        require(reconcile_only is True and authorize_memory is True
                or not reconcile_only and authorized is True and authorize_memory is True and assume_quiescence is True and confirm_rules is True,
                "Separate exact REPORT, memory, rules and administrative-quiescence approvals required")
        self._verified_at = None
        returned_refusal = {}
        refusal = None
        def remember(error):
            nonlocal refusal
            cause = causal_details(error)
            if refusal is None and cause is not None and cause["reason"] != "UNKNOWN":
                refusal = cause

        with invocation_lock(self.c.memory.control, lease=_lease, memory=self.c.memory) as lease, \
                self.c.task_clock_boundary(lease,nested=_lease is not None, refusal=returned_refusal), self.current_admission():
            acceptance = self.accepted_result()["acceptance"]
            row = self.report_record()
            if row is not None and _check_retained_binding:
                # Composed apply retains its credential gate after an uncertain send.
                if isinstance(self.transport, PersonalProductTransport) and self.transport._token is None:
                    self.c.prepare_task_clock()
                self._report_preview(row)
            durable = self.c.recoverable() and DECISION.fullmatch(reviewed or '') is not None
            if row is not None and durable and not reconcile_only:
                now = self.clock()
                self._current = {**row['view'], 'issued_at': now, 'expires_at': self.c.operation_expiry(now, durable=durable)}
            if row is not None and (row["action"] in self.journal.inspect()["state"]["execution"]["actions"]
                    or self.c.recoverable() and reconcile_only):
                causal_require(row["approval"] == reviewed or durable and reviewed == self.token(row['view'],row['binding'],durable=True),
                    "Only the exact original report may reconcile", phase="ADMISSION", invariant="CONSENT_VALIDITY")
                causal_require(reconcile_only or durable or self.clock() < row["view"]["expires_at"],
                    "Expired REPORT needs explicit local accounting authorization", reason="CONSENT_EXPIRED",
                    phase="ADMISSION", clock="CONSENT_UTC", invariant="CONSENT_VALIDITY",
                    expires_at_utc=row["view"]["expires_at"])
                self.active = row
                bind_consent(row["view"])
                result = self.reconcile_report(row)
                result["product_acceptance"] = acceptance
                if reconcile_only or result['status'] not in ('NETWORK_ATTEMPT_STOPPED','NETWORK_UNADMITTED'):
                    returned_refusal.update(result)
                    return result
                if result['status'] == 'NETWORK_ATTEMPT_STOPPED':
                    self.c.prepare_task_clock()  # Eligibility precedes changing the retained successor selector.
                    original = self.journal.inspect()['state']['execution']['actions'][row['action']]
                    successor = digest(dict(logical_step=original['effect']['logical_step'],predecessor=original['effect']['permit']['token']))
                    require(successor not in self.journal.inspect()['state']['execution']['actions'], 'Report predecessor already has a successor')
                    row.update(action=successor,requirement=None,reservation=None,observation=None,after=None,comment=None)
                    self.save_report(row)
            require(not reconcile_only, "Observation-only reconciliation cannot create a report")
            self.c.prepare_task_clock()
            if row is None:
                observation = []
                proposal = self.report_preview(approved=reviewed, _observation=observation,_lease=lease)
                causal_require(proposal["approval"] == reviewed, "Exact report proposal changed",
                    phase="ADMISSION", invariant="CONSENT_VALIDITY")
                if durable:
                    require(row is None or reviewed == self.token(row['view'],row['binding'],durable=True),
                        'Current REPORT material differs from its original intent')
                    self._current = proposal['result']
                if row is None:
                    issue = observation[0]
                    row = {"view": proposal["result"], "approval": reviewed, "binding": proposal["binding"],
                        "action": self.report_key(), "requirement": None, "reservation": None, "observation": None,
                        "before": data(issue), "after": None, "comment": None}
                    immutable(self.report_path, row)
            require(row["approval"] == reviewed or durable and reviewed == self.token(row['view'],row['binding'],durable=True),
                "Only the original report may reconcile")
            bind_consent(self.window(row))
            self.active = row
            actions = self.journal.inspect()["state"]["execution"]["actions"]
            if row["action"] not in actions or 'effect' in actions[row['action']] and actions[row['action']]['effect']['permit'] is None:
                self.live()
                permit = (self.reserve_network(row,self.c.requirement('develop')) if self.c.recoverable()
                    else self.c.reserve("personal-report:" + row["action"]))
                row["reservation"] = data(permit)
                row["requirement"] = permit.decision.baseline.requirement_id
                self.save_report(row)
                with self.service.bounded():
                    payload = {'target': row['view']['target'], 'body': row['view']['body'], 'revision': row['view']['revision']}
                    action = {"task_key": key(self.c.task_id), "generation": row['view']['generation'], "operation": "REPORT",
                        "revision": row['view']['revision'], "source_ref": row['view']['source_ref'], "target": row['view']['target'],
                        "expected_target": None, "payload": payload, "status": "PREPARED", "observation": None,
                        "plan_digest": digest(row['view'])}
                    if self.c.recoverable():
                        self.journal.change(lambda e,s,t:e['actions'][row['action']].update(action))
                        action = self.journal.inspect()['state']['execution']['actions'][row['action']]
                    else:
                        self.journal.change(lambda e, s, t: e["actions"].update({row["action"]: action}))
                    reached("effect.prepared")
                    dispatch = self.forge.prepare_dispatch(row["action"], action)
                    self.journal.change(lambda e, s, t: e["actions"][row["action"]].update(status="SUBMITTED"))
                    reached("effect.submitted")
                    effect = self.proof("execution/effect", digest({"id": row['action'], "plan": action['plan_digest'], "payload": payload}),
                        "effect", {"id": row['action'], "plan": action['plan_digest'], "payload": payload})
                self._writing = (row["action"], {**action, "status": "SUBMITTED"}, self.c.memory.observation())
                try:
                    self.forge.submit(row["action"], Operation.REPORT, payload, authorization=effect,
                        plan_digest=action["plan_digest"], dispatch=dispatch, validate=self.final_boundary,
                        on_observation=self.retain_report, on_refusal=remember,
                        baseline=typed(Permit, row["reservation"]).decision.baseline)
                except (BudgetRefusal, EffectReceiptError):
                    raise
                except (ADPError, OSError) as error:
                    remember(error)
                finally:
                    self._writing = None
            try:
                result = self.reconcile_report(self.report_record())
            except (ADPError, OSError) as error:
                if refusal is not None:
                    fenced = bool(self.service.unconfirmed_contexts())
                    cause = retain_transport_hazard(refusal, error, fenced=fenced)
                    error.causal = tuple(cause.items())
                    self.retain_delivery_refusal(error, accounting_unconfirmed=fenced)
                raise
            if refusal is not None and result['status'] in ('NETWORK_ATTEMPT_STOPPED', 'NETWORK_UNRESOLVED'):
                result['cause'] = retain_transport_hazard(refusal, tuple(result.get('cause', {}).items()),
                    fenced=bool(self.service.unconfirmed_contexts()))
            result["product_acceptance"] = acceptance
            returned_refusal.update(result)
            return result

    def reconcile_report(self, row):
        """Exact comment observation/accounting is not new REPORT permission."""
        def readback_clock():
            if self.c.recoverable():
                clock = self.c.memory.observation()['tasks'][key(self.c.task_id)]['execution_clock']
                if clock['open'] is None:self.c.prepare_task_clock()
        recovery=self.network_recovery(row)
        if recovery is not None:return recovery
        original=self.journal.inspect()['state']['execution']['actions'][row['action']]
        if 'effect' in original and original['effect']['permit'] is not None:
            self.journal.settle_effect(row['action'],self.guard,self.service,self.attempt_proof)
        recovery = self.network_recovery(row)
        if recovery is not None:return recovery
        with self.service.bounded():
            action = self.journal.inspect()["state"]["execution"]["actions"][row["action"]]
            if 'effect' in action and (action['status'] == 'PREPARED'
                    or self.journal.retired_effect(row['action'],self.guard)):
                return self.stopped_network(row)
            if action["status"] == "OBSERVED" and row["comment"] is not None and row["observation"] == action["observation"]:
                observed, comment = typed(ExternalObservation, action["observation"]), row["comment"]
            else:
                readback_clock()
                try:
                    observed, comment = self.observed_report(row, on_observation=self.retain_report)
                except ADPError as error:
                    if 'effect' in action:
                        cause = causal_details(error)
                        try:
                            result = self.stopped_network(row)
                        except (ADPError, OSError) as settlement_error:
                            if cause is not None and cause["reason"] != "UNKNOWN":
                                details = retain_transport_hazard(cause, settlement_error,
                                    fenced=bool(self.service.unconfirmed_contexts()))
                                settlement_error.causal = tuple(details.items())
                            raise
                        if cause is not None:
                            result['cause'] = cause
                        return result
                    raise
            row = self.report_record()
            action = self.journal.inspect()["state"]["execution"]["actions"][row["action"]]
            permit = typed(Permit, row["reservation"])
            facts = self.journal.settle_effect(row['action'],self.guard,self.service,self.attempt_proof) if 'effect' in action else None
            binding = self.effect_binding(row, action)
            receipt = self.journal.response(row["action"], action, binding[1], binding[2], target=self.target, baseline=permit.decision.baseline)
            evidence = self.comment_evidence(row, observed, comment, facts=facts, receipt=receipt)
            measured, decision = self.account_coordination(row, action, observed, permit, receipt,
                "personal:report:" + row["action"])
            canonical = self.journal.inspect()["state"]["execution"]
            publication = {"action": row["action"], "body_digest": digest(row["view"]["body"]), "reference": observed.reference}
            if (row["after"] is not None and row["observation"] == data(observed)
                    and canonical["actions"][row["action"]]["status"] == "OBSERVED"
                    and canonical["publications"].get(row["action"]) == publication
                    and self.c.record()["coordination"] is None):
                return {"status": "REPORTED" if decision.kind == DecisionKind.ALLOW else "REPORT_PRESENT_GUARD_STOPPED",
                    **evidence, "accounting": "ALREADY_RECONCILED", "runtime_qualification": "NOTRUN",
                    "next_decision": "OBSERVE_TRACK_STATUS" if decision.kind == DecisionKind.ALLOW else None}
            # Only the selected native Issue identity; no original/dependency discovery.
            from .discovery_schema import contract_digest
            before = typed(Issue, row['before'])
            readback_clock()
            raw = self.service.request('GET', self.target.api + '/issues/' + str(before.number))
            after = report_target_witness(before, raw, contract=contract_digest(before))
            expected = read_private(self.report_path)
            row.update(observation=data(observed), comment=comment, after=after)
            def persist():
                require(read_private(self.report_path) == expected, "Report accounting evidence changed")
                atomic(self.report_path, encode(row, LIMIT))
            self.journal.update_effect(row["action"], action, observed, permit.decision.baseline, persist, binding=binding)
            self.journal.change(lambda e, s, t: e["publications"].update({row["action"]:
                {"action": row["action"], "body_digest": digest(row["view"]["body"]), "reference": observed.reference}}))
            if measured is not None:
                reached("effect.settled")
            return {"status": "REPORTED" if decision.kind == DecisionKind.ALLOW else "REPORT_PRESENT_GUARD_STOPPED",
                **evidence, "runtime_qualification": "NOTRUN",
                "next_decision": "OBSERVE_TRACK_STATUS" if decision.kind == DecisionKind.ALLOW else None,
                "progress_guard": decision.kind, "accounting": "RECORDED" if measured is not None else "UNRESOLVED_TERMINAL",
                "accounted_outcome": str(measured.outcome) if measured is not None else "UNKNOWN",
                "accounted_risk": measured.risk if measured is not None else None}

    def comment_evidence(self, row, observed, comment, *, facts=None, receipt=None):
        source = "GITHUB_COMMENT_READBACK" if self._verified_at is not None else "RETAINED_VERIFIED_COMMENT"
        return {"action": row["action"], "reference": observed.reference, "revision": observed.revision,
            "external_observation": "PRESENT",
            "effect_evidence": {"delivery": "PRESENT", **_attempt_evidence(facts, receipt)},
            "native_evidence": {"source": source, "observed_at_utc": self._verified_at,
                "native_updated_at": comment["updated_at"], "action": row["action"], "verification": "EXACT"}}

    def _verified_accounting(self, row, action, subject):
        """Read accounting of the original evidence already bound by _report_evidence."""
        if action["status"] != "OBSERVED":
            return self.effect_state(row, observed=subject)
        if action["observation"]["status"] != "PRESENT":
            return "UNKNOWN", None
        return self.journal.effect_accounting(row["action"], self.guard, typed(Permit, row["reservation"]),
            "personal:report:" + row["action"], observed=subject)

    @network_operation("product.report_status")
    def report_status(self, *, _for_next=False):
        subject = self.journal.inspect()
        row, response = self._report_evidence(_observed=subject)
        if row is None:
            return {"status": "NOT_DELEGATED", "result": {"report": "NOT_DELEGATED"}}
        execution = subject["state"]["execution"]
        action = execution["actions"].get(row["action"])
        if action is None or self.unadmitted(action):
            return {"status": "REPORT_INTENT_UNADMITTED", "result": {"report": "REPORT_INTENT_UNADMITTED",
                "action": row["action"], "canonical_status": action["status"] if action else None,
                "effect_evidence": {"dispatch": "NOT_DISPATCHED", "attempt_stop": "NOT_STARTED", "delivery": "NONE"},
                "next_decision": "REVIEW_ORIGINAL_REPORT_INTENT", "subsequent_operations": "NOT_AUTHORIZED"}}
        if action["payload"] == {}:
            raise self.evidence_blocker("REPORT_ADMISSION_UNVERIFIED", subject, row["action"], execution["actions"])
        try:
            accounting, decision = self._verified_accounting(row, action, subject)
            facts = self.journal.effect_prior(row["action"], self.guard) if "effect" in action else None
        except (ADPError, OSError, KeyError, TypeError, ValueError) as error:
            raise self.evidence_blocker("REPORT_ACCOUNTING_UNVERIFIED", subject, row["action"],
                execution["actions"], cause=error) from error
        try:
            observed, comment = self.observed_report(row, _subject=subject)  # Fenced below after the GET.
        except (ADPError, OSError, KeyError, TypeError, ValueError) as error:
            raise self.evidence_blocker("REPORT_COMMENT_UNVERIFIED", subject, row["action"],
                execution["actions"], cause=error, history=(facts, accounting), receipt=response) from error
        try:
            self.c.memory._view_boundary(subject)
        except (ADPError, OSError) as error:
            raise self.evidence_blocker("REPORT_OBSERVATION_INCOHERENT", subject, row["action"],
                execution["actions"], cause=error) from error
        self._verified_at = self.clock()
        projection = (row["after"] is not None and row["comment"] is not None and row["observation"] == data(observed)
            and action["status"] == "OBSERVED" and action["observation"] == data(observed)
            and execution["publications"].get(row["action"]) == {"action": row["action"],
                "body_digest": digest(row["view"]["body"]), "reference": observed.reference}
            and self.c.record()["coordination"] is None)
        status = "REPORTED" if projection and accounting == "RECORDED" and decision == DecisionKind.ALLOW else (
            "REPORT_PRESENT_GUARD_STOPPED" if accounting == "UNRESOLVED_TERMINAL" or accounting == "RECORDED" and decision != DecisionKind.ALLOW
            else "REPORT_OBSERVED_UNACCOUNTED")
        if _for_next and status == "REPORTED":
            # The GET can outlive a local evidence or credential change. Keep
            # the original causal refusal for a missing/damaged witness.
            if self.report_record(_observed=subject) != row:
                raise self.evidence_blocker("REPORT_OBSERVATION_INCOHERENT", subject, row["action"],
                    execution["actions"], history=(facts, accounting), receipt=response)
            require(row["binding"] == self.transport.credential_binding, "Original REPORT credential changed")
            return {"status": status, "witness": digest(row)}
        return {"status": status, "result": {**self.comment_evidence(row, observed, comment, facts=facts, receipt=response),
            "canonical_status": action["status"], "accounting": accounting,
            "publication_recording": "RECORDED" if projection else "PENDING", "progress_guard": decision,
            "next_decision": "OBSERVE_TRACK_STATUS" if status == "REPORTED" else "RECONCILE_ORIGINAL_REPORT",
            "retry": "NOT_AUTHORIZED", "subsequent_operations": "NOT_AUTHORIZED",
            "product_acceptance": self.accepted_result()["acceptance"]}}

    def require_settled(self):
        result = self.report_status(_for_next=True)
        if result["status"] != "REPORTED":
            blocker = PersonalBlocked("ORIGINAL_REPORT_UNSETTLED", "NEXT requires the settled original REPORT")
            blocker.known_result = {"next_decision": "REVIEW_ORIGINAL_REPORT", **result["result"]}
            raise blocker
        return result["witness"]

    def require_unchanged(self, witness, subject):
        """Local fence after the final NEXT reads, without another comment GET."""
        row = self.report_record(_observed=subject)
        require(row is not None and digest(row) == witness and row["binding"] == self.transport.credential_binding
                and self.c.record()["coordination"] is None, "Original REPORT settlement changed before release")
