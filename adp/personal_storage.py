"""Protected, explicit-consent state for the opt-in personal backend.

These are local operator records, not signed provider documents or portable
authority. Product workers never receive this directory or its contents.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import stat
import time

from .config import load_json, safe_path
from .discovery_schema import digest
from .errors import ADPError
from .execution_privacy import credential_shaped
from .execution_schema import local_readbacks
from .git import value
from .schema import encode, fields, require
from .storage import atomic, locked, mkdir_private, require_creation_access

LIMIT = 131072
INTENT = "personal.json"
_ROOT_BINDING = "ROOT"
TOKEN = re.compile(r"p1\.([0-9]{1,12})\.([0-9]{1,12})\.([0-9a-f]{32})\.([0-9a-f]{64})\Z")
ROLE_LIMITS = {"maximum_tasks": 1, "maximum_rounds": 1, "maximum_parallel": 1,
               "scope_reviewers": 1, "developers": 2, "candidate_reviewers": 2,
               "code_reviewers": 2, "forensic_reviewers": 2,
               "maximum_check_observations": 3, "worker_seconds": 300}

# Public wording is selected by known domain facts, never exception text.
REFUSALS = {
    "LEGACY_PROTOCOL": "Preserve the original window and receipts. Changed development instructions require separate prospective consent; do not replay or upgrade old grants.",
    "ACTIVE_RESERVATION": "Reconcile the original active reservation and confirmed stop before new work; do not allocate a replacement.",
    "EXPIRED_RESERVATION": "The original reservation is overdue. Preserve its deadline and stop evidence for supported accounting; do not backdate, renew or redispatch it.",
    "FORENSIC_REQUIRED": "Independent bounded forensic disposition is required. Preserve the failed evaluations and original counters; do not retry development.",
    "STOP_UNSAFE": "The original safety stop is terminal. Preserve its evidence and obtain the supported operator disposition; do not reset budgets.",
    "OPERATOR_DECISION_REQUIRED": "The guard requires an explicit operator decision. Preserve its original disposition, evidence and finite budgets; do not reset or retry.",
    "ACTIVE_CAMPAIGN": "Finish or reconcile the original finite diagnostic campaign before ordinary development; preserve all outcomes and limits.",
    "UNSETTLED_GUARD": "Historical acceptance has an unfinished or terminal guard. Observe its original disposition; do not infer accepted completion or advance dependencies.",
    "ROLE_BUDGET_EXHAUSTED": "The original finite role allowance is consumed. Preserve all requests and results; do not allocate a replacement or renew the window.",
    "REVIEW_PURPOSE_MISMATCH": "The stopped Reviewer did not approve this exact code-review purpose. Preserve the original result and accounting; do not advance checks or allocate a replacement.",
    "UNSAFE_PERMISSIONS": "Restore the original owning account and protected path permissions under operator control; ADP does not change permissions automatically.",
    "STALE_SOURCE_OR_REVIEW": "The selected source or exact-SHA review no longer matches. Preserve the original receipt and obtain the required current review; do not reuse approval.",
    "UNSETTLED_EFFECT": "The original effect is not canonically observed/accounted. Inspect its exact status and authorized reconciliation; do not submit a replacement.",
    "NETWORK_BOUNDARY_UNRESOLVED": "An original transport boundary is in flight or unresolved. Inspect its stop evidence; status alone is not a reason to cancel foreground work or repeat delivery.",
}


def guard_observation(item, now):
    """Read-only disposition, never a substitute for the actual Guard decision."""
    active, mode = item["active"], item["mode"]
    disposition = ("STOP_UNSAFE" if mode == "unsafe" else "OPERATOR_DECISION_REQUIRED" if mode == "operator" else
        ("EXPIRED_RESERVATION" if now > active["deadline"] else "ACTIVE_RESERVATION") if active is not None else
        "ACTIVE_CAMPAIGN" if item["campaign"] and item["campaign"]["stopped"] is None and None in item["campaign"]["results"] else
        "FORENSIC_REQUIRED" if mode == "forensic" else "BOUNDED_RECOVERY_READY" if mode == "ready" else "NO_ACTIVE_RESERVATION")
    exhausted = [name for name, limit in item["limits"].items()
        if (item["counters"][name] > limit if name == "explorations" else item["counters"][name] >= limit)]
    return {"disposition": disposition, "exhausted_counters": exhausted,
        "reservation_remaining_seconds": active["deadline"] - now if active else None, "reservation_clock": "UTC_UNIX_SECONDS"}


class PersonalBlocked(ADPError):
    def __init__(self, code, action, *, status="BLOCKED", subreason=None, cause=None):
        require(subreason is None or subreason in REFUSALS, "Unsupported public refusal detail")
        super().__init__(REFUSALS[subreason] if subreason is not None else action)
        self.reason, self.status = code, status
        self.subreason = subreason
        from .runtime_limits import causal_details
        details = causal_details(cause)
        self.causal = tuple(details.items()) if details else None


def disjoint(a: Path, b: Path) -> bool:
    return not a.is_relative_to(b) and not b.is_relative_to(a)


def private_directory(path: Path, *, missing=False) -> Path:
    require(path.is_absolute() and safe_path(path) == path and path != Path("/"),
            "Select an absolute normalized personal-state directory")
    current = path
    while not current.exists():
        require(missing, "Retained personal state is unavailable")
        current = current.parent
    info = current.stat()
    if not (stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o022):
        raise PersonalBlocked("LOCAL_PATH_PROTECTION_UNVERIFIED", "", subreason="UNSAFE_PERMISSIONS")
    if current == path:
        if stat.S_IMODE(info.st_mode) != 0o700:
            raise PersonalBlocked("LOCAL_PATH_PROTECTION_UNVERIFIED", "", subreason="UNSAFE_PERMISSIONS")
    else:
        require_creation_access(info)
    return path


def create_private(path: Path) -> None:
    private_directory(path, missing=True)
    missing = []
    current = path
    while not current.exists():
        missing.append(current)
        current = current.parent
    for directory in reversed(missing):
        mkdir_private(directory)
    private_directory(path)


def read_private(path: Path, *, optional=False):
    safe_path(path)
    if not path.exists() and optional:
        return None
    return load_json(path, LIMIT, protected=True)


def evidence_identity(path: Path, *, limit=LIMIT):
    """Current protected-file metadata, never an authentication verdict.

    Immutable bytes may be reused only in the qualified owning lifetime. The
    cooperative local-storage contract excludes malicious same-signature ABA.
    Directory timestamps bind inventory membership; a file's parent identity
    excludes timestamps so adding another runtime receipt does not replace it.
    """
    safe_path(path)
    info = path.lstat()
    directory = stat.S_ISDIR(info.st_mode)
    private_directory(path if directory else path.parent)
    require(directory or stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077 and info.st_nlink == 1 and info.st_size <= limit,
            "Worker/runtime evidence is not a protected regular file")
    parent = path.parent.stat()
    return (str(path), info.st_dev, info.st_ino, info.st_uid, info.st_mode, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            parent.st_dev, parent.st_ino, parent.st_uid, parent.st_mode)


def runtime_identity(path: Path):
    # Native runtime validates the request-bound output size and digest first;
    # its bounded binary artifact is larger than a personal JSON record.
    return evidence_identity(path, limit=1048577 if path.suffix == ".output" else LIMIT)


def token_parts(token: str, now: int, *, admitted=False):
    match = TOKEN.fullmatch(token or "")
    require(match is not None, "Review the current personal plan or invocation")
    issued, expires = int(match[1]), int(match[2])
    require(0 <= issued <= now and (admitted or now < expires) and 0 < expires - issued <= 3600,
            "Personal approval window is expired or invalid")
    return issued, expires, match[3], match[4]


def approval(plan: dict) -> str:
    window = plan["window"]
    # Raw observations authenticate provenance, not a second work contract.
    require(type(plan["schema_version"]) is int and plan["schema_version"] == 3, "Unsupported personal plan")
    subject = {k: v for k, v in plan.items() if k not in ("original_digest", "discovery_digest")}
    return ".".join(("p1", str(window["issued_at"]), str(window["expires_at"]),
                     window["nonce"], digest(subject)))


def assert_public(value_) -> None:
    require(not credential_shaped(value_), "Private credential-shaped data cannot enter personal output")
    encode(value_, LIMIT)


def local_execution_record(row):
    """Closed prospective fields in the existing personal operation journal."""
    from . import guard_schema as g
    from .discovery_schema import typed
    from .execution_schema import fingerprint
    from .execution_types import ExternalObservation
    from .guard_types import Permit
    from .schema import integer
    require(type(row['actions']) is dict and len(row['actions']) <= 128, 'Original local action capacity exhausted')
    for label, action in row['actions'].items():
        if 'local_attempt' not in action:continue
        base = 'operation revision status observation local_attempt logical_label local_predecessor native'
        fields(action, base + (' pre_effect' if 'pre_effect' in action else ' source_ref target expected_target payload')
            + (' settlement' if 'settlement' in action else '') + (' readbacks' if 'readbacks' in action else ''))
        fingerprint(action['local_attempt'])
        if action['local_predecessor'] is not None:fingerprint(action['local_predecessor'])
        logical = action['logical_label']
        require(type(logical) is str and logical.startswith(('stage:', 'commit:'))
            and label in (logical, logical + ':' + action['local_attempt'])
            and action['operation'] == logical.split(':', 1)[0].upper()
            and action['status'] in ('PREPARED', 'OBSERVED', 'SETTLED'), 'Original local attempt identity changed')
        g.sha(action['revision'])
        if 'pre_effect' in action:
            require(action['pre_effect'] is True and action['status'] == 'SETTLED', 'A pre-effect nonlaunch cannot claim an effect')
        native = action['native'];fields(native, 'clock samples payload_bytes logical_step')
        if native['clock'] is None:
            require(action.get('pre_effect') is True and not action.get('readbacks'),
                'Only positively unbound preparation may lack a local clock')
        else:
            g.attempt_clock(native['clock'])
            require(native['clock']['kind'] == 'LOCAL', 'Original local containment differs')
        fingerprint(native['logical_step'])
        integer(native['samples'], 1);integer(native['payload_bytes'], 1)
        require(native['samples'] <= 1000 and native['payload_bytes'] <= 1048576,
            'Original local containment differs')
        if action['observation'] is not None:
            observed = typed(ExternalObservation, action['observation'])
            require(observed.status == ('PRESENT' if action['status'] == 'OBSERVED' else 'ABSENT'), 'Local factual disposition differs')
        else:require(action['status'] == 'PREPARED', 'Original local effect observation is missing')
        if 'settlement' in action:
            fields(action['settlement'], 'facts checkpoint' if 'checkpoint' in action['settlement'] else 'facts')
            if 'checkpoint' in action['settlement']:require(re.fullmatch(r'[0-9a-f]{40}', action['settlement']['checkpoint']) is not None, 'Invalid local settlement checkpoint')
            facts = action['settlement']['facts'];g.attempt_facts(facts)
            require(facts['attempt'] == action['local_attempt'] and facts['logical_step'] == native['logical_step']
                and facts['predecessor'] == action['local_predecessor'], 'Original local settled lineage differs')
        local_readbacks(action.get('readbacks', []), action['local_attempt'])
    coordination = row['coordination']
    if coordination is not None and coordination['label'].startswith(('stage:', 'commit:')):
        fields(coordination, 'label requirement permit action context sequence observation next_phase check_state'
            + ''.join(' ' + k for k in ('predecessor', 'local_execution', 'dispatch_clock', 'readbacks', 'facts') if k in coordination))
        fingerprint(coordination['requirement']);g.action(coordination['action']);g.context(coordination['context'])
        integer(coordination['sequence'])
        if coordination['permit'] is not None:typed(Permit, coordination['permit'])
        if coordination['observation'] is not None:g.observation(coordination['observation'])
        if 'predecessor' in coordination:fingerprint(coordination['predecessor'])
        if 'local_execution' in coordination:
            require(coordination['permit'] is not None and coordination['local_execution'] == coordination['permit']['token'], 'Original local owner differs')
            g.attempt_clock(coordination['dispatch_clock'])
        if 'facts' in coordination:g.attempt_facts(coordination['facts'])
        readbacks = coordination.get('readbacks', [])
        if readbacks:
            local_readbacks(readbacks, coordination['permit']['token'])
            matches = [a for a in row['actions'].values() if a.get('local_attempt') == coordination['permit']['token']]
            require(len(matches) == 1 and matches[0].get('readbacks') == readbacks, 'Original local readback projection differs')


def validate_evidence_digests(plan):
    """Validate the stored digest shapes without reopening the checkout."""
    for name in ("original_digest", "discovery_digest", "governance_digest", "contract_digest"):
        require(type(plan[name]) is str and re.fullmatch("[0-9a-f]{64}", plan[name]), "Invalid personal evidence digest")


def require_plan_evidence(plan, original, governance):
    """Match the plan to its own saved inputs, independently of semantic consent."""
    require(plan["original_digest"] == digest(original) and plan["governance_digest"] == digest(governance),
            "Retained original or governance evidence changed")


def validate_plan(plan, directory):
    """Closed personal data never widens an existing signed or M2 contract."""
    from .discovery_schema import typed
    from .git import SHA
    from .policy_schema import branch, product_path
    from .project_validation_types import RequiredCheck, Phase
    from .enrollment import installer_root
    from .schema import integer, string
    fields(plan, "schema_version mode repository owner checkout administration issue issue_id original_digest discovery_digest "
        "governance_digest governance native_prerequisites admission feature paths criterion commit_message commit_body "
        "checks check_requirements required_check_names check_identity_status unresolved_check_names accept_native_job_records "
        "branch_rules operations merge_mode publication author window guard effects backup_repository contract_digest contract_policy" +
        (" execution_semantics" if "execution_semantics" in plan else ""))
    require(type(plan["schema_version"]) is int and plan["schema_version"] == 3 and plan["mode"] == "PERSONAL",
            "Unsupported personal plan")
    repository, checkout, feature, window, effects = (plan[name] for name in ("repository", "checkout", "feature", "window", "effects"))
    fields(repository, "repository_id database_id node_id name default_branch")
    integer(repository["database_id"], 1)
    require(repository["repository_id"] == str(repository["database_id"]), "Personal repository identity differs")
    fields(plan["owner"], "account_id repository_id read_access push_access admin_access")
    integer(plan["owner"]["account_id"], 1)
    require(plan["owner"]["repository_id"] == repository["repository_id"]
            and plan["owner"]["read_access"] is True, "Personal owner/access identity differs")
    fields(checkout, "path remote repository ref head")
    from .personal_git import administration
    require(plan["administration"] == administration(Path(checkout["path"])), "Original product Git administration changed")
    require(repository["name"] == checkout["repository"] and SHA.fullmatch(checkout["head"])
            and checkout["ref"].startswith("refs/heads/"), "Invalid personal source binding")
    fields(feature, "workspace branch prepare preparation")
    require(type(feature["prepare"]) is bool and feature["branch"] != repository["default_branch"],
            "Personal features cannot target the default branch")
    require(feature["preparation"] == ("AFTER_INDEPENDENT_POLICY_REVIEW" if feature["prepare"] else "EXISTING"),
            "Feature preparation cannot bypass independent policy review")
    branch(feature["branch"])
    fields(window, "issued_at expires_at nonce " + " ".join(ROLE_LIMITS))
    integer(window["issued_at"])
    integer(window["expires_at"], 1)
    require(60 <= window["expires_at"] - window["issued_at"] <= 3600
            and type(window["nonce"]) is str and re.fullmatch("[0-9a-f]{32}", window["nonce"]), "Invalid personal finite window")
    if "execution_semantics" in plan:
        semantics = plan["execution_semantics"]
        require(type(semantics) is dict and type(semantics.get('version')) is int
            and semantics['version'] in (1, 2, 3), "Unsupported prospective execution contract")
        expected = {"version": semantics['version'], "task_ms": (window["expires_at"] - window["issued_at"]) * 1000,
            "attempts": 128, "samples": 128000, "payload_bytes": 134217728}
        if semantics['version'] == 3:
            for name in ('attempts', 'samples', 'payload_bytes'):del expected[name]
        if semantics['version'] in (2, 3):
            from .runtime_limits import consent_limits
            profile = consent_limits({'runtime_limits': semantics.get('runtime_limits')})
            expected.update(runtime_limits=profile.values(), reconciliations=128)
        require(all(type(amount) is int for name,amount in semantics.items() if name != 'runtime_limits') and semantics == expected,
            "Unsupported prospective active-task/attempt contract")
    # Existing protected grants keep their actual2/3; only fresh ordinary plans
    # issue approved4/4. The episode shadow still uses original ROLE_LIMITS.
    require(all(type(window[name]) is int for name in ROLE_LIMITS)
            and all(window[name] == maximum for name, maximum in ROLE_LIMITS.items()
                    if name not in ("code_reviewers", "maximum_check_observations"))
            and (window["code_reviewers"], window["maximum_check_observations"]) in ((2, 3), (4, 4)),
            "Unrecognized personal role/resource limits")
    fields(effects, "directory store control inbox private marker memory_ref")
    from .guard_types import Limits, data
    require(plan["guard"] == {"limits": data(Limits()), "forensic_backend": "UNSUPPORTED_STOP", "budget_reset": "NOT_PERMITTED"}
            and effects["memory_ref"] == "refs/heads/adp/personal", "Accepted guard limits or original coordination ref changed")
    require(effects["directory"] == str(directory) and effects["store"] == str(directory / "coordination.git")
            and effects["control"] == str(directory / "control") and effects["inbox"] == str(directory / "inbox") and effects["private"] == str(directory / "private"),
            "Personal coordination destinations changed")
    common = Path(value(Path(checkout["path"]), "rev-parse", "--path-format=absolute", "--git-common-dir"))
    require(disjoint(directory, Path(checkout["path"])) and disjoint(directory, common)
            and disjoint(directory, Path(__file__).resolve().parents[1]) and disjoint(directory, installer_root()),
            "Personal state cannot overlap source, Git administration or engine")
    expected_marker = common / "adp-personal" / (digest({"repository": repository["repository_id"],
                                                       "issue": plan["issue_id"]}) + ".json")
    require(effects["marker"] == str(expected_marker), "Personal enrollment marker destination changed")
    for name in ("path",):
        path = Path(checkout[name])
        require(path.is_absolute() and safe_path(path) == path, "Invalid source location")
    workspace = Path(feature["workspace"])
    require(workspace.is_absolute() and safe_path(workspace) == workspace and disjoint(workspace, directory)
            and disjoint(workspace, installer_root()),
            "Feature and private state overlap")
    require(type(plan["paths"]) is list and 0 < len(plan["paths"]) <= 32
            and len(set(plan["paths"])) == len(plan["paths"]), "Bounded unique original source paths are required")
    for path in plan["paths"]:
        product_path(path)
    integer(plan["issue"], 1)
    string(plan["issue_id"])
    validate_evidence_digests(plan)
    fields(plan["contract_policy"], "governing_labels governing_assignees")
    from .discovery_schema import compact
    require(type(plan["contract_policy"]["governing_labels"]) is list, "Invalid governing-label configuration")
    compact(tuple(plan["contract_policy"]["governing_labels"]), 64, 128)
    require(type(plan["contract_policy"]["governing_assignees"]) is bool, "Invalid governing assignee selection")
    expected_ops = ["INSPECT", "EDIT", "STAGE", "COMMIT", "VALIDATE"] + (["BRANCH"] if feature["prepare"] else [])
    require(plan["operations"] == expected_ops and plan["merge_mode"] == "MANUAL"
            and plan["publication"] == "NOT_DELEGATED", "Personal mode has no implicit external effects")
    require(plan["check_requirements"] in ("PRESENT", "VERIFIED_ABSENT", "UNKNOWN", "NOT_REQUIRED")
            and plan["check_identity_status"] in ("NOT_REQUESTED", "OBSERVED", "UNKNOWN")
            and type(plan["accept_native_job_records"]) is bool, "Invalid check knowledge or provenance choice")
    checks = tuple(typed(RequiredCheck, row) for row in plan["checks"])
    require(len(checks) <= 32 and len({row.name for row in checks}) == len(checks)
            and all(row.phase == Phase.BEFORE_PR and row.provider in ("github-check", "github-status") for row in checks),
            "Invalid native personal check policy")
    for name in ("required_check_names", "unresolved_check_names"):
        require(type(plan[name]) is list and len(plan[name]) <= 32 and len(set(plan[name])) == len(plan[name]),
                "Invalid check identity inventory")
        for item in plan[name]:
            string(item, 128)
    require(set(plan["required_check_names"]) == {row.name for row in checks} | set(plan["unresolved_check_names"]),
            "Prescribed check names cannot disappear")
    if plan["check_requirements"] == "NOT_REQUIRED":
        require(not checks and not plan["required_check_names"] and not plan["unresolved_check_names"]
                and plan["accept_native_job_records"] is False and plan["check_identity_status"] == "NOT_REQUESTED",
                "Optional GitHub CI cannot claim an observed check identity")
    if plan["check_requirements"] == "VERIFIED_ABSENT":
        require(not plan["required_check_names"] and not plan["governance"] and not feature["prepare"]
                and plan["branch_rules"] and all(row["rules"] == "OBSERVED" for row in plan["branch_rules"]),
                "Unknown requirements cannot become an absence claim")
    require(type(plan["author"]) is list and len(plan["author"]) == 2, "Approved Git author required")
    for item in plan["author"]:
        string(item, 256)
    from .backup import validate_selection
    validate_selection(plan["backup_repository"])
    assert_public(plan)


@dataclass(frozen=True)
class PersonalState:
    directory: Path
    intent: dict
    grant: dict | None = field(default=None, kw_only=True)

    @property
    def is_successor(self):
        return self.intent["successor"]

    @property
    def admission_plan(self):
        return self.intent["plan"]

    @property
    def plan(self):
        if self.grant is None:
            return self.admission_plan
        from .personal_continuation import effective
        return effective(self, self.grant)

    @property
    def ci_selection(self):
        from .personal_continuation import selection
        return selection(self)

    @property
    def repository_id(self):
        return self.admission_plan["repository"]["repository_id"]

    @property
    def state(self):
        return self.directory / "private"

    @property
    def feature(self):
        return Path(self.plan["feature"]["workspace"])

    def memory(self):
        from .memory import Memory
        return Memory(self.directory, self.repository_id, ref=self.admission_plan["effects"]["memory_ref"], author=tuple(self.admission_plan["author"]))

    def live(self, now, *, owner=False):
        current = load_state(self.directory)
        require(current.intent == self.intent and current.grant == self.grant, "Personal enrollment changed; preserve the original intent")
        window = self.plan["window"]
        require(window["issued_at"] <= now < window["expires_at"], "Personal window expired")
        if owner:
            observed = self.memory().inspect()
            require(observed["health"] == "SYNCED" and observed["local_owner"],
                    "The original synchronized M1 owner is required")
            if self.grant is not None:
                require(self.grant["generation"] == observed["state"]["generation"]
                        and self.grant["subject"]["owner"] == digest(observed["state"]["owner"]),
                        "Continuation owner/generation changed")
        return self


def matches_marker(record: dict | None, directory: Path, approved: str | None) -> bool:
    return (approved is not None and record is not None and type(record.get("schema_version")) is int
            and record == {"schema_version": 1, "directory": str(directory), "approval": approved})


def original_marker(personal: PersonalState) -> bool:
    marker = read_private(Path(personal.admission_plan["effects"]["marker"]))
    return matches_marker(marker, personal.directory, personal.intent["approval"])


def load_state(directory: Path) -> PersonalState:
    return load_with_observation(directory)[0]


def load_with_observation(directory: Path) -> tuple[PersonalState, dict | None]:
    """Return the same M1 observation used to resolve an enrolled personal grant."""
    private_directory(directory)
    if (directory / "episode.json").exists():
        from .personal_episode import load_episode
        return load_episode(directory), None
    row = read_private(directory / INTENT)
    if type(row) is not dict or type(row.get("schema_version")) is not int or row["schema_version"] != 2:
        raise PersonalBlocked("FRESH_ENROLLMENT_REQUIRED",
            "Preserve the unsupported enrollment. Use a separate current enrollment for new work.")
    fields(row, "schema_version kind phase plan original governance approval successor track_binding")
    # Losing a local link and substituting ROOT for a digest must not
    # reclassify a child. Check the original route independently.
    _require_binding(row["successor"], row["track_binding"])
    require(row["kind"] == "PERSONAL" and row["phase"] in ("PREPARED", "ENROLLED")
            and type(row["plan"]) is dict and row["approval"] == approval(row["plan"]),
            "Unsupported or changed personal enrollment")
    require(row["plan"]["effects"]["directory"] == str(directory),
            "Personal enrollment cannot move or adopt another state directory")
    validate_plan(row["plan"], directory)
    marker = read_private(Path(row["plan"]["effects"]["marker"]), optional=True)
    require(matches_marker(marker, directory, row["approval"]),
            "The original personal enrollment marker is missing or changed")
    require_plan_evidence(row["plan"], row["original"], row["governance"])
    require(row["original"]["identity"]["repository_id"] == row["plan"]["repository"]["repository_id"]
            and row["original"]["identity"]["issue_id"] == row["plan"]["issue_id"]
            and row["original"]["number"] == row["plan"]["issue"]
            and row["plan"]["criterion"] == "original-ticket:" + row["plan"]["contract_digest"],
            "Original ticket and personal scope identity differ")
    from .discovery_schema import contract_digest, typed
    from .discovery_types import Issue
    require(row["plan"]["contract_digest"] == contract_digest(typed(Issue, row["original"]), **row["plan"]["contract_policy"]), "Retained work contract changed")
    personal = PersonalState(directory, row)
    observed = None
    if row["phase"] == "ENROLLED":
        observed = personal.memory().inspect()
        if observed["health"] == "SYNCED":
            personal = PersonalState(directory, row, grant=observed["state"]["execution"].get("personal_grant"))
    return personal, observed


def _require_binding(successor, binding):
    from .policy_schema import fingerprint
    require(type(successor) is bool, "Invalid personal enrollment route")
    if successor:
        fingerprint(binding)
    else:
        require(binding == _ROOT_BINDING, "Invalid root enrollment binding")


def persist_intent(directory, plan, original, governance, *, successor=False, track_binding=_ROOT_BINDING):
    """The caller already reobserved and compared explicit operator consent."""
    _require_binding(successor, track_binding)
    validate_plan(plan, directory)
    require_plan_evidence(plan, original, governance)
    create_private(directory)
    with locked(directory):
        path = directory / INTENT
        row = {"schema_version": 2, "kind": "PERSONAL", "phase": "PREPARED", "plan": plan,
               "original": original, "governance": governance, "approval": approval(plan),
               "successor": successor, "track_binding": track_binding}
        if path.exists():
            current = load_state(directory)
            require({**current.intent, "phase": "PREPARED"} == row,
                    "An existing personal enrollment cannot be replaced or renewed")
            return current
        require(set(p.name for p in directory.iterdir()) <= {"lock"},
                "Do not adopt unrelated private files or an interrupted unknown intent")
        atomic(path, encode(row, LIMIT), replace=False)
        return PersonalState(directory, row)


def initialize_coordination(personal: PersonalState, *, clock=None):
    read_clock = clock or (lambda: int(time.time()))
    validate_plan(personal.plan, personal.directory)
    _setup_identity(personal)
    create_private(personal.state)
    # The accepted Memory core initializes its single store/control/inbox.
    return personal.memory()


def _setup_identity(personal):
    """Finish an admitted immutable setup; this grants no execution window."""
    require(read_private(personal.directory / INTENT) == personal.intent
            and original_marker(personal),
            'Original admitted setup changed')


def require_track_setup(personal: PersonalState, expected: dict, *, allow_unwritten=False) -> None:
    require(personal.is_successor, "NEXT requires its original admission binding")
    local = read_private(personal.state / "track-link.json", optional=True)
    if local is None:
        require(personal.intent["phase"] == "PREPARED", "Do not adopt an enrolled standalone task into a track intent")
        require(allow_unwritten, "Restore the original local Track link before continuing setup")
    else:
        private_directory(personal.state)
        require(digest(local) == digest(expected), "Conflicting successor attachment; no adoption")


def complete_setup(personal: PersonalState, *, clock=None, _track_link=None):
    from .execution_memory import ExecutionJournal
    read_clock = clock or (lambda: int(time.time()))
    _setup_identity(personal)
    with locked(personal.directory):
        require((_track_link is not None) == personal.is_successor,
                "Finish the original NEXT setup through its parent")
        if _track_link is not None:
            require_track_setup(personal, _track_link)
        initialize_coordination(personal, clock=read_clock)
        _setup_identity(personal)
        memory = personal.memory()
        # A first claim can outlive an interrupted setup. Check its history
        # here even when NEXT already released the parent on a previous call.
        prepared = personal.intent["phase"] == "PREPARED"
        observed = memory.inspect(initial_only=prepared)
        if observed["health"] == "UNINITIALIZED":
            _setup_identity(personal)
            memory.initialize(authorized=True, initial_only=True)
            observed = memory.inspect(initial_only=prepared)
        if observed['health'] == 'RECOVERY_REQUIRED' and prepared:
            def pristine(previous, current):
                memory.require_initial_setup(current, previous)
                _setup_identity(personal)
            observed = memory.recover(expected_checkpoint=observed.get('checkpoint'), validate_states=pristine)
        require(observed["health"] == "SYNCED", "Use retained M1 recovery; never reset personal memory")
        if observed["state"]["owner"] is None:
            _setup_identity(personal)
            # Only the pristine, never-claimed original namespace is recoverable.
            # M1's initial_only CAS rejects released, foreign and advanced state.
            require(prepared, "Released enrollment cannot reclaim ownership")
            memory.claim("personal-operator", initial_only=True)
        else:
            require(observed["local_owner"], "A foreign M1 owner cannot be adopted")
        _setup_identity(personal)
        current = load_state(personal.directory)
        if current.intent["phase"] != "ENROLLED":
            _setup_identity(personal)
            if _track_link is not None:
                require_track_setup(current, _track_link)
            atomic(personal.directory / INTENT, encode({**current.intent, "phase": "ENROLLED"}, LIMIT))
    return load_state(personal.directory)
