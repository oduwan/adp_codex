"""One optional operator JSON resource profile; no execution authority.

Configuration failure falls back here only. Product/authority exceptions and
cancellation are never caught by the execution scopes below.
"""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from functools import wraps
import math
import os
from pathlib import Path
import time
from types import MappingProxyType
from .errors import ADPError
from .request_accounting import HTTP_METHODS, RequestAccounting


def clock_record(value):
    """Closed canonical active-task accounting, independent of UTC validity."""
    from .schema import KEY, SHA, fields, integer, require
    fields(value, "schema_version allowance_ms charged_ms sequence open waiting last" + (" reset" if "reset" in value else ""))
    require(type(value["schema_version"]) is int and value["schema_version"] == 1,
            "Unsupported task clock")
    integer(value["allowance_ms"], 1)
    integer(value["charged_ms"])
    integer(value["sequence"])
    if "reset" in value:
        fields(value["reset"], "decision checkpoint")
        _clock_decision(value["reset"])
    require(value["open"] is None or value["waiting"] is None, "Active work cannot be waiting")
    if value["open"] is not None:
        row = value["open"]
        fields(row, "id domain started_ms limit_ms" + (" observed_ms recovery_ms" if "recovery_ms" in row else "")
               + (" decision" if "decision" in row else ""))
        if "decision" in row:
            _clock_decision(row["decision"])
        require(all(type(row[n]) is str and KEY.fullmatch(row[n]) for n in ("id", "domain")),
                "Exact task interval and clock domain required")
        integer(row["started_ms"])
        integer(row["limit_ms"], 1)
        if "recovery_ms" in row:
            integer(row["observed_ms"])
            integer(row["recovery_ms"], 1)
            require(row["recovery_ms"] <= row["limit_ms"], "Recovery bound exceeds the original task interval")
        require(row["id"] == clock_identity(value, row["domain"], row["started_ms"]),
                "Task interval identity has a stale sequence")
        require(row["limit_ms"] <= value["allowance_ms"] - value["charged_ms"],
                "Task interval exceeds cumulative allowance")
    if value["waiting"] is not None:
        row = value["waiting"]
        _clock_decision(row)
    if value["last"] is not None:
        fields(value["last"], "id elapsed_ms" + (" basis" if "basis" in value["last"] else "")
               + (" decision" if "decision" in value["last"] else ""))
        require(value["last"].get("basis", "MONOTONIC") in ("MONOTONIC", "INTERRUPTED_BOUND"), "Unknown clock charge basis")
        if "decision" in value["last"]:
            _clock_decision(value["last"]["decision"])
        require(type(value["last"]["id"]) is str and KEY.fullmatch(value["last"]["id"]),
                "Exact closed task interval required")
        integer(value["last"]["elapsed_ms"])


def _clock_decision(row):
    from .schema import KEY, SHA, fields, integer, require
    fields(row, "decision checkpoint" + (" choice" if "choice" in row else ""))
    require(type(row["decision"]) is str and KEY.fullmatch(row["decision"])
            and type(row["checkpoint"]) is str and SHA.fullmatch(row["checkpoint"]),
            "Exact pending decision/checkpoint required")
    if "choice" in row:
        fields(row["choice"], "seconds github_ci" + (" operation" if "operation" in row["choice"] else ""))
        integer(row["choice"]["seconds"], 60)
        require(row["choice"]["seconds"] <= 3600 and type(row["choice"]["github_ci"]) is bool,
                "Invalid pending continuation choice")
        require("operation" not in row["choice"] or row["choice"]["operation"] in ("run", "resume", "advance"),
                "Invalid pending execution operation")


def clock_new(allowance_ms):
    value = dict(schema_version=1, allowance_ms=allowance_ms, charged_ms=0,
                 sequence=0, open=None, waiting=None, last=None)
    clock_record(value)
    return value


def _clock_copy(value):
    from copy import deepcopy
    clock_record(value)
    return deepcopy(value)


def clock_identity(clock, domain, at_ms):
    from .discovery_schema import digest
    return digest({"sequence": clock["sequence"], "domain": domain, "started_ms": at_ms})


def clock_start(clock, identity, domain, at_ms, limit_ms, recovery_ms=None):
    from .schema import require
    value = _clock_copy(clock)
    require(identity == clock_identity(value, domain, at_ms), "Task interval identity has a stale sequence")
    row = dict(id=identity, domain=domain, started_ms=at_ms, limit_ms=limit_ms)
    if recovery_ms is not None:
        row.update(observed_ms=0, recovery_ms=recovery_ms)
    require(value["waiting"] is None, "Resume the pending material decision first")
    require(value["open"] in (None, row), "Unsettled task interval; no replacement or renewal")
    require(value["last"] is None or value["last"]["id"] != identity,
            "A settled task interval cannot be reused")
    value["open"] = row
    clock_record(value)
    return value


def clock_charge(clock, identity, elapsed_ms):
    from .schema import integer, require
    value = _clock_copy(clock)
    integer(elapsed_ms)
    closed = dict(id=identity, elapsed_ms=elapsed_ms)
    if value["open"] is None:
        require(value["last"] is not None and all(value["last"][n] == v for n, v in closed.items()),
                "Task settlement conflicts with the original interval")
        return value
    require(value["open"]["id"] == identity, "Task settlement names another interval")
    require(elapsed_ms >= value["open"].get("observed_ms", 0), "Known task usage cannot be refunded")
    if "decision" in value["open"]:
        closed["decision"] = value["open"]["decision"]
    value["charged_ms"] += elapsed_ms  # Authentic overrun is retained, never capped/refunded.
    value.update(open=None, last=closed, sequence=value["sequence"] + 1)
    clock_record(value)
    return value


def clock_reset(clock, decision, checkpoint):
    """Explicit stopped reset only; the previous clock remains in M1 history."""
    from .schema import require
    old = _clock_copy(clock)
    require(old['open'] is None, 'Settle the original interval before resetting task time')
    value = clock_new(old['allowance_ms'])
    value.update(sequence=old['sequence'] + 1, reset=dict(decision=decision, checkpoint=checkpoint))
    clock_record(value)
    return value


def clock_wait(clock, decision, checkpoint, choice=None):
    from .schema import require
    value = _clock_copy(clock)
    pending = dict(decision=decision, checkpoint=checkpoint)
    if choice is not None:
        pending["choice"] = dict(choice)
    require(value["open"] is None and value["waiting"] in (None, pending),
            "Active or different pending work cannot be paused")
    value["waiting"] = pending
    clock_record(value)
    return value


def clock_resume(clock, decision, checkpoint, choice=None):
    from .schema import require
    value = _clock_copy(clock)
    pending = dict(decision=decision, checkpoint=checkpoint)
    if choice is not None:
        pending["choice"] = dict(choice)
    require(value["waiting"] == pending,
            "Material decision changed; the old answer cannot authorize it")
    value["waiting"] = None
    return value


def clock_domain():
    """Linux monotonic identity across processes, never across boot/namespace."""
    from .codex_runtime import _host_identity
    from .discovery_schema import digest
    return digest({"host": _host_identity(),
        "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
        "time_namespace": os.readlink("/proc/self/ns/time")})


def clock_elapsed(interval, domain, at_ms):
    """Actual elapsed time only within the original monotonic domain."""
    from .schema import integer, require
    integer(at_ms)
    require(interval["domain"] == domain, "Original clock domain is unavailable; reconcile its interrupted bound")
    require(at_ms >= interval["started_ms"], "Monotonic clock moved backwards")
    return at_ms - interval["started_ms"]


def clock_sample(clock, domain, at_ms, recovery_ms):
    """Checkpoint known usage at a logical boundary, with its finite watchdog.

    This does not close, restart or renew the active interval. Network/Worker
    nesting still counts the union once. It supplies no process-stop evidence.
    """
    from .schema import integer, require
    value = _clock_copy(clock)
    row = value["open"]
    require(row is not None, "An active task interval is required")
    elapsed = clock_elapsed(row, domain, at_ms)
    integer(recovery_ms, 1)
    require(elapsed >= row.get("observed_ms", 0), "Known task usage cannot decrease")
    row.update(observed_ms=elapsed, recovery_ms=recovery_ms)
    clock_record(value)
    return value


def clock_recover(clock, identity, domain):
    """Charge established usage plus the interrupted watchdog reservation.

    This is explicitly bounded accounting, not an elapsed-time or stop claim.
    The owning Guard separately requires authentic quiescence. Old intervals
    without a recorded recovery bound cannot acquire invented timing evidence.
    """
    from .schema import KEY, require
    require(type(domain) is str and KEY.fullmatch(domain), "Current clock domain identity required")
    value = _clock_copy(clock)
    row = value["open"]
    if row is None:
        require(value["last"] is not None and value["last"]["id"] == identity
                and value["last"].get("basis") == "INTERRUPTED_BOUND", "Different interrupted interval")
        return value
    require(row["id"] == identity and row["domain"] != domain, "Recovery requires the original interrupted clock domain")
    require("recovery_ms" in row, "Original interval has no recorded interrupted watchdog bound")
    value = clock_charge(value, identity, row["observed_ms"] + row["recovery_ms"])
    value["last"]["basis"] = "INTERRUPTED_BOUND"
    return value


def attempt_remaining(bound):
    """The one shared monotonic dispatch/cleanup predicate; no authority grant."""
    from .guard_schema import attempt_clock
    from .schema import require
    attempt_clock(bound)
    require(bound["domain"] == clock_domain(), "Reconcile the original attempt clock domain")
    now = int(time.monotonic() * 1000)
    require(now >= bound["started_ms"], "Monotonic clock moved backwards")
    remaining = bound["started_ms"] + bound["limit_ms"] - now
    if remaining <= 0:
        code = "TASK_TIME_EXHAUSTED" if bound["limit_source"] == "TASK" else bound["kind"] + "_TIME_EXHAUSTED"
        raise BudgetRefusal(code, "Original physical attempt watchdog exhausted")
    return remaining


class Watchdog:
    """One actual dispatched stage; local time excludes bounded network spans.

    This transient timer grants no authority. The owning task interval stays
    ACTIVE through every network span, including uncertain process termination.
    A resumed physical attempt uses its persisted deadline, never this constructor.
    """
    def __init__(self, kind, seconds, *, deadline=None):
        from .schema import require
        require(kind in ("LOCAL", "WORKER", "REQUEST", "CLEANUP")
                and type(seconds) in (int, float) and math.isfinite(seconds) and 0 < seconds <= 3600,
                "A finite stage watchdog is required")
        require(deadline is None or type(deadline) in (int, float) and math.isfinite(deadline),
                "Invalid absolute task deadline")
        self.kind, self.started, self.seconds = kind, time.monotonic(), seconds
        self.end, self.cap_end = self.started + seconds, deadline
        self.excluded, self._network_started, self._depth = 0.0, None, 0

    def remaining(self):
        from .schema import require
        now = time.monotonic()
        require(now >= self.started, "Monotonic clock moved backwards")
        if self.cap_end is not None and now >= self.cap_end:
            raise BudgetRefusal("TASK_TIME_EXHAUSTED", "Cumulative task watchdog exhausted")
        active_exclusion = now - self._network_started if self._network_started is not None else 0
        remaining = self.end - now + (self.excluded + active_exclusion if self.kind == "LOCAL" else 0)
        if remaining <= 0:
            raise BudgetRefusal(self.kind + "_TIME_EXHAUSTED", "Stage watchdog exhausted")
        return min(remaining, self.cap_end - now) if self.cap_end is not None else remaining

    @contextmanager
    def network(self, request):
        from .schema import require
        require(self.kind == "LOCAL" and type(request) is Watchdog and request.kind == "REQUEST",
                "Only an explicitly bounded request can suspend local-only accounting")
        request.remaining()
        if self._depth == 0:
            self.remaining()
            self._network_started = time.monotonic()
        self._depth += 1
        try:
            yield
        except BaseException:
            raise  # Never replace unknown stop or an original causal exception.
        else:
            request.remaining()
            self.remaining()  # Includes the absolute task fuse during exclusion.
        finally:
            self._depth -= 1
            if self._depth == 0:
                self.excluded += time.monotonic() - self._network_started
                self._network_started = None


@dataclass(frozen=True)
class Parameter:
    minimum: int
    default: int
    maximum: int


PARAMETERS = MappingProxyType({
    "request_timeout_seconds": Parameter(3, 10, 60),
    "operation_timeout_seconds": Parameter(40, 150, 300),
    "request_limit": Parameter(64, 128, 256),
})


def _reason(name, value):
    spec = PARAMETERS[name]
    if type(value) is not int:
        return "expected an integer, excluding boolean"
    if not spec.minimum <= value <= spec.maximum:
        return "outside permitted range"
    return None


@dataclass(frozen=True)
class RuntimeLimits:
    request_timeout_seconds: int = PARAMETERS["request_timeout_seconds"].default
    operation_timeout_seconds: int = PARAMETERS["operation_timeout_seconds"].default
    request_limit: int = PARAMETERS["request_limit"].default

    def __post_init__(self):
        for name in PARAMETERS:
            reason = _reason(name, getattr(self, name))
            if reason:
                raise ValueError(name + ": " + reason)

    def values(self):
        return asdict(self)


DEFAULTS = RuntimeLimits()
# Only for immutable pre-extension consent. Never a configuration fallback.
LEGACY = RuntimeLimits(5, 45, 128)


@dataclass(frozen=True)
class Diagnostic:
    kind: str
    parameter: str | None = None
    rejected: str | None = None
    reason: str | None = None
    fallback: int | None = None
    error_type: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class RuntimeSettings:
    limits: RuntimeLimits = DEFAULTS
    diagnostics: tuple[Diagnostic, ...] = ()
    loading_seconds: float = 0.0


def _error(exc):
    # Private only. Preserve the underlying error without unbounded payloads.
    chain = []
    for _ in range(3):
        try:
            message = str(exc)[:512]
        except Exception:
            message = "unprintable loading error"
        chain.append(type(exc).__name__ + ": " + message)
        exc = exc.__cause__
        if exc is None:
            break
    return " <- ".join(chain)


def load_runtime_limits(path=None):
    """Single external loading/validation entry; returns a frozen snapshot.

    Diagnostics may contain rejected configuration/private paths. They are not
    logged to product output, portable memory, Worker prompts or GitHub.
    """
    started = time.monotonic()
    diagnostics, values = [], DEFAULTS.values()
    try:
        from .config import load_json
        if path is None:
            selected = os.environ.get("ADP_RUNTIME_LIMITS_FILE")
            if selected is None:
                directory = os.environ.get("XDG_CONFIG_HOME")
                if not directory:
                    import pwd  # Only needed for the owning-home fallback.
                    directory = str(Path(pwd.getpwuid(os.getuid()).pw_dir) / ".config")
                selected = str(Path(directory) / "adp-codex" / "runtime-limits.json")
            path = Path(selected)
        payload = load_json(Path(path), protected=True)
        if set(payload) - set(PARAMETERS):
            raise ValueError("unknown runtime configuration keys")
        for name, value in payload.items():
            reason = _reason(name, value)
            if reason:
                diagnostics.append(Diagnostic("INVALID_VALUE", name, repr(value)[:512], reason, values[name]))
            else:
                values[name] = value
        limits = RuntimeLimits(**values)
    except FileNotFoundError as exc:
        limits = DEFAULTS
        diagnostics = [Diagnostic("MISSING_FILE", error_type=type(exc).__name__, error=_error(exc))]
    except Exception as exc:
        limits = DEFAULTS
        diagnostics = [Diagnostic("CONFIGURATION_FAILURE", error_type=type(exc).__name__, error=_error(exc))]
    elapsed = time.monotonic() - started
    current = current_budget()
    if current is not None:
        row = current.work.setdefault("configuration.load", {"calls": 0, "seconds": 0.0})
        row["calls"] += 1; row["seconds"] += elapsed
    return RuntimeSettings(limits, tuple(diagnostics), elapsed)


def request_allowance(seconds):
    """Validate a derived allowance, whose remainder may be below the minimum."""
    if (type(seconds) not in (int, float) or not math.isfinite(seconds)
            or not 0 < seconds <= PARAMETERS["request_timeout_seconds"].maximum):
        raise ValueError("Invalid bounded request allowance")
    return seconds


_CURRENT = ContextVar("adp_runtime_operation", default=None)
_CONSENT_CAPS = ContextVar("adp_runtime_consent_caps", default=())
_MEASUREMENTS = ContextVar("adp_runtime_measurements", default=None)
_REQUEST = ContextVar("adp_runtime_request_observation", default=None)
_SPAN = ContextVar("adp_runtime_measurement_span", default=None)
_CHECK = ContextVar("adp_runtime_check_purpose", default=None)
_ADAPTER_READ = ContextVar("adp_runtime_adapter_read", default=None)
_EVIDENCE_TAIL = 16
_REQUEST_BOUNDARIES = ContextVar("adp_runtime_request_boundaries", default=())
BUDGET_REFUSALS = frozenset({"OPERATION_AND_REQUEST_COUNT_EXHAUSTED", "OPERATION_TIME_EXHAUSTED",
    "REQUEST_COUNT_EXHAUSTED", "REQUEST_DEADLINE_EXHAUSTED", "CONSENT_EXPIRED",
    "LOCAL_TIME_EXHAUSTED", "WORKER_TIME_EXHAUSTED", "REQUEST_TIME_EXHAUSTED", "CLEANUP_TIME_EXHAUSTED", "TASK_TIME_EXHAUSTED",
    "ATTEMPT_LIMIT_EXHAUSTED", "RESOURCE_LIMIT_EXHAUSTED", "PREPARATION_TIME_EXHAUSTED"})
DIAGNOSTIC_REASONS = BUDGET_REFUSALS | {"REQUEST_INVALID", "RECIPIENT_UNVERIFIED", "AUTHORIZATION_UNVERIFIED",
    "TICKET_FILE_CAPACITY_EXHAUSTED", "TICKET_BYTE_CAPACITY_EXHAUSTED",
    "CREDENTIAL_UNAVAILABLE", "TRANSPORT_UNSUPPORTED", "TRANSPORT_LAUNCH_FAILED", "TRANSPORT_STOP_UNCONFIRMED",
    "RESPONSE_UNVERIFIED", "GITHUB_RESPONSE_REFUSED", "GITHUB_CONTROL_UNVERIFIED",
    "PROGRESS_GUARD_STOPPED", "PERSONAL_FORENSIC_RECOVERY_UNSUPPORTED", "EFFECT_UNRECONCILED"}
EFFECT_STAGES = frozenset({"object.requested", "object.acknowledged", "object.acknowledgement_reused",
    "cas.requested", "cas.acknowledged", "intent.prepared", "intent.submitted", "dispatch.claimed",
    "target.present", "effect.settled", "effect.prepared", "effect.submitted"})
ACCOUNTING_STAGES = frozenset({"adapter.entered", "adapter.returned", "adapter.validated", "http.child_started", "http.child_not_started", "http.client_entered",
    "git.local.started", "git.remote.started", "git.local.exited", "git.remote.exited",
    "transport.invoked", "transport.returned"})
REQUEST_STAGES = frozenset({"request.admitted", "request.registered", "request.refused", "transport.entered",
    "response.received", "response.validated", "http.authorization_checked", "http.supervision_returned",
    "supervisor.probe_requested", "supervisor.probe_returned",
    "transport.stop_confirmed", "transport.stop_unconfirmed",
    *(role + "." + stage for role in ("http", "credential") for stage in
        ("supervision_requested", "supervisor_launched", "child_exit_observed", "stop_confirmed", "stop_unconfirmed", "response_validated")),
    "effect.dispatch_requested", "effect.acknowledged", "effect.response_retained", "effect.observed", "effect.accounted"})
# Keep newly sampled evidence out of the accepted first-cause event sequence.
OBSERVATION_STAGES = frozenset({"native.registered", "response.decoded", "http.response_received", "credential.requested",
    "credential.reused", "http.child_started", "http.child_not_started", "http.client_entered",
    "transport.invoked", "transport.returned", "http.supervisor_process_started", "credential.supervisor_process_started"})
ROUTE_CATEGORIES = frozenset({"GRAPHQL", "ACCOUNT", "GIT_OBJECT", "COMMENT", "PULL", "ISSUE", "RULE", "REF", "CHECK", "REPOSITORY", "UNKNOWN"})
CREDENTIAL_STAGES = frozenset(s for s in REQUEST_STAGES if s.startswith("credential.")) | {"UNKNOWN"}
HTTP_STAGES = frozenset(s for s in REQUEST_STAGES if s.startswith("http.")) | {"UNKNOWN"}
AUTHORIZATION_INVARIANTS = frozenset({"INVOCATION", "HISTORY_IDENTITY", "PRIVATE_INTENT", "CANONICAL_OWNER", "CANONICAL_SUBJECT",
    "SUBMITTED_CLAIM", "REQUEST_BOUNDARY", "RESOURCE_BINDING", "CREDENTIAL_BINDING", "CONSENT_VALIDITY", "CALLBACK_DENIED"})
CAUSAL_PHASES = frozenset({"WRITE_AUTHORIZATION", "CREDENTIAL", "HTTP_LAUNCH", "REF_DISPATCH", "ACCOUNTING", "PROOF", "ADMISSION", "BUDGET"})
CAUSAL_CLOCKS = frozenset({"OPERATION_MONOTONIC", "TASK_ACTIVE", "ATTEMPT_MONOTONIC", "CONSENT_UTC", "NONE"})


class AuthorizationPredicate(ADPError):
    """One fixed synchronous predicate; the HTTP owner proves nonlaunch separately."""
    def __init__(self, message, invariant, *, clock="NONE", phase="WRITE_AUTHORIZATION", expires_at_utc=None):
        require_label = invariant in AUTHORIZATION_INVARIANTS and clock in CAUSAL_CLOCKS and phase in CAUSAL_PHASES
        if not require_label:raise ValueError("Unsupported authorization classification")
        super().__init__(message)
        self.reason = "AUTHORIZATION_UNVERIFIED" if expires_at_utc is None else "CONSENT_EXPIRED"
        self.boundary = request_boundary()
        self.causal = (("reason", self.reason), ("invariant", invariant), ("phase", phase), ("causal_clock", clock),
                       ("expires_at_utc", expires_at_utc))


def causal_require(condition, message, *, reason="AUTHORIZATION_UNVERIFIED", phase="PROOF", clock="NONE",
                   invariant="CANONICAL_SUBJECT", expires_at_utc=None):
    """Label an explicit rejection without changing ordinary ADPError semantics.

    Reporting metadata is never the transport's typed nonlaunch proof. Unknown
    helper exceptions are deliberately not caught or classified here.
    """
    if not condition:
        if reason not in DIAGNOSTIC_REASONS or phase not in CAUSAL_PHASES or clock not in CAUSAL_CLOCKS or invariant not in AUTHORIZATION_INVARIANTS:
            raise ValueError("Unsupported diagnostic classification")
        error = ADPError(message)
        error.causal = (("reason", reason), ("phase", phase), ("causal_clock", clock),
                        ("invariant", invariant), ("expires_at_utc", expires_at_utc))
        observe_refusal(error)
        raise error


def authorization_require(condition, message, invariant, *, clock="NONE", phase="WRITE_AUTHORIZATION"):
    if not condition:raise AuthorizationPredicate(message, invariant, clock=clock,phase=phase)


@contextmanager
def authorization_phase(invariant, *, clock="NONE"):
    """Annotate an actual failing helper without changing its execution facts."""
    if invariant not in AUTHORIZATION_INVARIANTS or clock not in CAUSAL_CLOCKS:
        raise ValueError("Unsupported authorization classification")
    try:
        yield
    except (ADPError, OSError) as error:
        details = causal_details(error) or {"reason": "AUTHORIZATION_UNVERIFIED"}
        details.setdefault("invariant", invariant);details.setdefault("phase", "WRITE_AUTHORIZATION");details.setdefault("causal_clock", clock)
        error.causal = tuple(details.items())
        raise


def request_boundary():
    values = _REQUEST_BOUNDARIES.get()
    return values[-1] if values else None


def uncertain_request():
    # Also latch parents: catching a nested exception cannot erase its fence.
    for boundary in _REQUEST_BOUNDARIES.get():boundary["uncertain"] = True


def stale_request_refusal(error):
    budget = current_budget()
    bound = getattr(error, "_diagnostic_budget", None)
    if bound is not None and budget is not None and bound is not budget:
        return True
    boundary = request_boundary()
    ancestry = getattr(error, "_diagnostic_requests", ())
    return boundary is not None and bool(ancestry) and not any(item is boundary for item in ancestry)


def causal_details(value):
    """Closed observational metadata from this value, never a last-error lookup.

    Explicit exception causes may carry an associated domain refusal. Implicit
    exception contexts and previously observed Budget refusals are never used.
    Stop metadata here is not the live transport_stopped control flag.
    """
    for _ in range(4):
        if stale_request_refusal(value):
            return {"reason": "UNKNOWN", "request_ordinal": None, "last_reached_stage": None, "http_status": None}
        raw = value if type(value) is tuple else getattr(value, "causal", None)
        if raw is None:
            raw = tuple((name, getattr(value, name, None)) for name in
                ("reason", "request_ordinal", "last_reached_stage", "http_status", "phase", "causal_clock", "expires_at_utc"))
        keys = {"reason", "request_ordinal", "last_reached_stage", "http_status", "stop_disposition", "method", "route_category", "clock",
            "deadline_seconds", "elapsed_seconds", "request_remaining_seconds", "operation_remaining_seconds",
            "invariant", "phase", "causal_clock", "expires_at_utc", "registration", "credential_stage",
            "http_stage", "http_client", "response", "enclosing_stop", "additional_stop"}
        if (type(raw) is not tuple or len(raw) > len(keys) or any(type(p) is not tuple or len(p) != 2 or type(p[0]) is not str for p in raw)
                or len({p[0] for p in raw}) != len(raw) or any(p[0] not in keys for p in raw)):
            return None
        raw = dict(raw)
        reason = raw.get("reason")
        result = {"reason": reason if type(reason) is str and reason in DIAGNOSTIC_REASONS else "UNKNOWN"}
        ordinal, stage, status = (raw.get(n) for n in ("request_ordinal", "last_reached_stage", "http_status"))
        result.update(request_ordinal=ordinal if type(ordinal) is int and 0 < ordinal <= PARAMETERS["request_limit"].maximum + 1 else None,
            last_reached_stage=stage if type(stage) is str and stage in REQUEST_STAGES else None,
            http_status=status if type(status) is int and 100 <= status <= 599 else None)
        for name, allowed in (("stop_disposition", ("CONFIRMED", "UNCONFIRMED")), ("method", HTTP_METHODS),
                ("route_category", ROUTE_CATEGORIES), ("clock", CAUSAL_CLOCKS),
                ("invariant", AUTHORIZATION_INVARIANTS), ("phase", CAUSAL_PHASES), ("causal_clock", CAUSAL_CLOCKS),
                ("registration", ("REGISTERED", "UNKNOWN")),
                ("credential_stage", CREDENTIAL_STAGES), ("http_stage", HTTP_STAGES),
                ("http_client", ("STARTED", "NOT_STARTED", "UNKNOWN")),
                ("response", ("RECEIVED", "VALIDATED", "UNKNOWN")), ("enclosing_stop", ("UNCONFIRMED",)),
                ("additional_stop", ("UNCONFIRMED",))):
            if type(raw.get(name)) is str and raw[name] in allowed:
                result[name] = raw[name]
        if result.get("clock") == "OPERATION_MONOTONIC":
            for name in ("deadline_seconds", "elapsed_seconds", "request_remaining_seconds", "operation_remaining_seconds"):
                n = raw.get(name)
                if type(n) in (int, float) and abs(n) < 10**18 and math.isfinite(n):
                    result[name] = n
        expires = raw.get("expires_at_utc")
        if result["reason"] == "CONSENT_EXPIRED" and result.get("causal_clock") == "CONSENT_UTC" and type(expires) is int and 0 <= expires < 10**12:
            result["expires_at_utc"] = expires
        if result["reason"] != "UNKNOWN" or any(v is not None for k, v in result.items() if k != "reason"):
            return result
        value = getattr(value, "__cause__", None)
        if value is None:
            return None
    return None


def retain_transport_hazard(cause, later, *, fenced):
    """Keep the original request evidence and any separately binding stop hazard."""
    details = causal_details(later) or {}
    if cause.get("stop_disposition") != "UNCONFIRMED" and (
            fenced or details.get("reason") == "TRANSPORT_STOP_UNCONFIRMED"
            or details.get("stop_disposition") == "UNCONFIRMED" or details.get("enclosing_stop") == "UNCONFIRMED"):
        return {**cause, "additional_stop": "UNCONFIRMED"}
    return cause


class BudgetRefusal(ADPError):
    """A known resource predicate; never a claim about external delivery."""

    def __init__(self, code, message):
        super().__init__(message)
        self.reason = code if type(code) is str and code in BUDGET_REFUSALS else "UNKNOWN"
        self.request_ordinal = (current_request() or {}).get("ordinal")
        self.phase = "BUDGET"
        self.causal_clock = ("CONSENT_UTC" if self.reason == "CONSENT_EXPIRED" else
            "TASK_ACTIVE" if self.reason == "TASK_TIME_EXHAUSTED" else
            "ATTEMPT_MONOTONIC" if self.reason in {k + "_TIME_EXHAUSTED" for k in ("LOCAL", "WORKER", "REQUEST", "CLEANUP", "PREPARATION")} else
            "OPERATION_MONOTONIC" if self.reason in ("OPERATION_TIME_EXHAUSTED", "REQUEST_DEADLINE_EXHAUSTED", "OPERATION_AND_REQUEST_COUNT_EXHAUSTED") else "NONE")


def _refuse(budget, code, message, *, transport_stopped=None, expires_at_utc=None, now=None, deadline=None):
    error = BudgetRefusal(code, message)
    if expires_at_utc is not None:
        error.expires_at_utc = expires_at_utc
    if transport_stopped is not None:
        error.transport_stopped = transport_stopped
    if now is not None:
        stamp_request_time(error, now, deadline)
    observe_refusal(error, budget=budget)
    raise error


def settings_for(owner=None, settings=None):
    candidate = settings or getattr(owner, "runtime_settings", None)
    current = _CURRENT.get()
    candidate = candidate or (current.settings if current is not None else None)
    if candidate is None:
        return load_runtime_limits()
    if type(candidate) is not RuntimeSettings or type(candidate.limits) is not RuntimeLimits:
        raise TypeError("Use the validated runtime settings snapshot")
    return candidate


@dataclass
class Budget:
    end: float
    calls: int = 0
    settings: RuntimeSettings = field(default_factory=RuntimeSettings)
    started: float = field(default_factory=time.monotonic)
    name: str = "network"
    request_seconds: float | None = None
    maximum_calls: int | None = None
    latencies: deque = field(default_factory=lambda: deque(maxlen=256))
    work: dict = field(default_factory=dict)
    execution_seconds: float = 0.0
    execution_depth: int = 0
    transport_calls: int = 0
    refusals: deque = field(default_factory=lambda: deque(maxlen=16))
    refusal_count: int = 0
    boundaries: dict = field(default_factory=dict)
    cpu_started: float = field(default_factory=time.process_time)
    failure_stage: str | None = None
    final_refusal: str | None = None
    requests: deque = field(default_factory=lambda: deque(maxlen=16))
    request_records: int = 0
    request_events: int = 0
    request_event_drops: int = 0
    span_records: int = 0
    spans: deque = field(default_factory=lambda: deque(maxlen=_EVIDENCE_TAIL))
    measurement: dict | None = field(default=None, repr=False)
    root_number: int | None = None
    terminal_request_ordinal: int | None = None
    terminal_last_reached_stage: str | None = None
    terminal_cause: dict | None = None

    def __post_init__(self):
        if self.request_seconds is None:
            self.request_seconds = self.settings.limits.request_timeout_seconds
        if self.maximum_calls is None:
            self.maximum_calls = self.settings.limits.request_limit

    def check(self):
        time_exhausted = time.monotonic() >= self.end
        count_exhausted = self.calls > self.maximum_calls
        if time_exhausted or count_exhausted:
            code = ("OPERATION_AND_REQUEST_COUNT_EXHAUSTED" if time_exhausted and count_exhausted else
                    "OPERATION_TIME_EXHAUSTED" if time_exhausted else "REQUEST_COUNT_EXHAUSTED")
            _refuse(self, code, "Network operation exhausted its fixed budget")

    def check_request(self, deadline, *, now=None, transport_stopped=None):
        now = time.monotonic() if now is None else now
        if now >= deadline:
            code = "OPERATION_TIME_EXHAUSTED" if now >= self.end else "REQUEST_DEADLINE_EXHAUSTED"
            _refuse(self, code, "Network request exhausted its fixed budget",
                transport_stopped=transport_stopped, now=now, deadline=deadline)

    def request_deadline(self, seconds=None):
        self.calls += 1
        row = current_request()
        if row is not None:
            row["ordinal"] = self.calls
        self.check()
        deadline = min(self.end, time.monotonic() + self.request_cap(seconds))
        reached("request.admitted", deadline=deadline)
        return deadline

    def request_cap(self, seconds=None):
        return self.request_seconds if seconds is None else min(self.request_seconds, request_allowance(seconds))

    def tighten(self, limits=None, seconds=None):
        from .schema import require
        if limits is not None:
            require(type(limits) is RuntimeLimits, "Validated runtime limits required")
            self.end = min(self.end, self.started + limits.operation_timeout_seconds)
            self.request_seconds = min(self.request_seconds, limits.request_timeout_seconds)
            self.maximum_calls = min(self.maximum_calls, limits.request_limit)
        if seconds is not None:
            require(type(seconds) in (int, float) and math.isfinite(seconds) and seconds > 0,
                    "Original runtime allowance is expired")
            self.end = min(self.end, time.monotonic() + seconds)
        self.check()

    def summary(self, outcome):
        elapsed = time.monotonic() - self.started
        return {"name": self.name, "outcome": outcome, "wall_seconds": elapsed,
                "request_attempts": self.calls, "transport_calls": self.transport_calls,
                "parent_cpu_seconds": max(0.0, time.process_time() - self.cpu_started),
                "operation_allowance_seconds": self.end - self.started,
                "operation_remaining_seconds": self.end - time.monotonic(),
                "request_timeout_seconds": self.request_seconds, "request_limit": self.maximum_calls,
                "requests_remaining": self.maximum_calls - self.calls,
                "observed_refusals": tuple(self.refusals),
                "refusals_dropped": max(0, self.refusal_count - len(self.refusals)),
                "final_refusal": self.final_refusal, "failure_stage": self.failure_stage,
                "failure_stage_role": "FIRST_OBSERVED_EXCEPTION_SPAN",
                "terminal_request_ordinal": self.terminal_request_ordinal,
                "terminal_last_reached_stage": self.terminal_last_reached_stage,
                "terminal_cause": self.terminal_cause,
                "boundaries": dict(self.boundaries),
                "root": self.root_number,
                "clock": "INVOCATION_MONOTONIC",
                "invocation_offset_seconds": self.started - self.measurement["started"] if self.measurement else None,
                "request_records": self.request_records, "request_events": self.request_events,
                "request_event_tail_omitted": self.request_event_drops,
                "spans": tuple(self.spans), "span_records_dropped": self.span_records - len(self.spans),
                "requests": tuple(self.requests), "request_records_dropped": max(0, self.request_records - len(self.requests)),
                "request_latencies_seconds": tuple(self.latencies),
                "configuration_loading_seconds": self.work.get("configuration.load", {}).get("seconds", 0.0),
                "profile_initial_loading_seconds": self.settings.loading_seconds,
                "configuration_events": tuple(d.kind for d in self.settings.diagnostics),
                "substantive_execution_seconds": self.execution_seconds,
                "orchestration_seconds": max(0.0, elapsed - self.execution_seconds),
                "work": {name: dict(row) for name, row in self.work.items()}}


def current_budget():
    return _CURRENT.get()


def current_request():
    value = _REQUEST.get()
    return value[1] if value is not None and value[0] is current_budget() else None


def stamp_request_time(error, now, deadline):
    """Sample the refusing monotonic predicate before cleanup or translation."""
    budget, row = current_budget(), current_request()
    if budget is None or row is None:
        return
    details = causal_details(error) or {}
    details.update(clock="OPERATION_MONOTONIC", elapsed_seconds=now - budget.started,
        operation_remaining_seconds=budget.end - now)
    if deadline is not None:
        details.update(deadline_seconds=deadline - budget.started,
            request_remaining_seconds=deadline - now)
    error.causal = tuple(details.items())


def observe_refusal(error, *, budget=None):
    """An observed typed cause is not necessarily the terminal operation cause."""
    budget = current_budget() if budget is None else budget
    reason = (causal_details(error) or {}).get("reason")
    if budget is not None and type(reason) is str and reason in DIAGNOSTIC_REASONS and getattr(error, "_diagnostic_budget", None) is not budget:
        budget.refusals.append(reason); budget.refusal_count += 1
        error._diagnostic_budget = budget
    if budget is current_budget():
        reached("request.refused", reason=reason)


def _measurement_error(capture):
    capture["accounting_errors"] += 1


def _account_request(capture, row, stages):
    try:
        return capture["accounting"].request(row, stages)
    except Exception:
        _measurement_error(capture)


def link_request_stages(evidence, stages):
    """Attach facts only through the owning call's completed observation."""
    if evidence is None:
        return
    try:
        row, counts = evidence.get("row"), evidence.get("counts")
        if row is not None:
            added = stages.difference(row["stages"])
            if counts is not None:
                counts.update(added)
            row["stages"] = tuple(sorted(set(row["stages"]) | added))
    except Exception:
        capture = _MEASUREMENTS.get()
        if capture is not None:
            _measurement_error(capture)


def observe_version(kind, value, *, evidence=None):
    """Project a version from a response fact the existing owner already has."""
    if evidence is None:
        budget, row = current_budget(), current_request()
        capture = budget.measurement if budget is not None else None
    else:
        row, capture = evidence.get("row"), _MEASUREMENTS.get()
    if row is not None and capture is not None:
        try:
            version = capture["accounting"].version(row.get("target"), kind, value)
            if version is not None:
                if kind == "BASE_REF_OID":
                    row["observed_base_version"] = version
                else:
                    row["observed_version"] = version
                    row["version_basis"] = kind
        except Exception:
            _measurement_error(capture)


def observe_etag(headers):
    found = [value for name, value in headers if type(name) is str and name.lower() == "etag"]
    if len(found) == 1:
        observe_version("ETAG", found[0])


def observation_stage(name):
    """Count additional evidence without replacing the accepted causal stages."""
    if name not in ACCOUNTING_STAGES | OBSERVATION_STAGES | EFFECT_STAGES:
        return
    current, row = current_budget(), current_request()
    capture = _MEASUREMENTS.get()
    if current is not None and current.measurement is not None:
        if row is not None and name in OBSERVATION_STAGES:
            if name in row["stages"]:
                return
            row["stages"].add(name)
        current.boundaries[name] = current.boundaries.get(name, 0) + 1
    elif capture is not None:
        capture["accounting"].unscoped_stages[name] += 1


@contextmanager
def adapter_read(project, path, *, enabled=True):
    """Measure an existing discovery adapter call, with explicit fallback coverage."""
    capture = _MEASUREMENTS.get()
    if capture is None or not enabled:
        yield None
        return
    started = time.monotonic()
    budget, frame = current_budget(), _SPAN.get()
    marker = {"path": path, "parent": current_request(), "project": project, "delegated": False}
    token = _ADAPTER_READ.set(marker)
    try:
        yield marker
    finally:
        _ADAPTER_READ.reset(token)
        try:
            accounting = capture["accounting"]
            stages = {"adapter.entered"}
            if marker.get("returned"):
                stages.add("adapter.returned")
            if marker.get("validated"):
                stages.add("adapter.validated")
            accounting.stages.update(stages)
            row = marker.get("row")
            if row is None:
                accounting.roots["adapter_only_records"] += 1
                row = accounting.identify("GET", path, None, project, None)
                parent = marker["parent"]
                purpose, authorization = _CHECK.get() or ("DISCOVERY", None)
                row.update(method="GET", route_category=route_category(path), events=[], events_dropped=0,
                    clock="OPERATION_MONOTONIC" if budget else "INVOCATION_MONOTONIC",
                    root=budget.root_number if budget else None, parent_request=parent.get("observation") if parent else None,
                    caller="DISCOVERY_ADAPTER", span=frame["span"] if frame else None,
                    scope=frame["name"] if frame else None, purpose=purpose, authorization_fence=authorization,
                    fence_role="FINAL_CHECK" if authorization else None,
                    reuse_or_fresh="ADAPTER_ENTRY", stages=tuple(sorted(stages)),
                    started_offset_seconds=started - (budget.started if budget else capture["started"]),
                    parent_offset_seconds=started - parent["started_at"] if parent else started - frame["started_at"] if frame else None,
                    wall_seconds=time.monotonic() - started)
                capture["adapter_reads"].append(row)
                _account_request(capture, row, stages)
            else:
                link_request_stages(marker, stages)
            if "issue_revision" in marker:
                row.pop("observed_version", None)
                row.pop("version_basis", None)
                observe_version("ISSUE_REVISION", marker["issue_revision"], evidence={"row": row})
            elif row.get("observed_version") is None:
                version = accounting.version(row.get("target"), "ETAG", marker.get("etag"))
                if version is not None:
                    row.update(observed_version=version, version_basis="ETAG")
        except Exception:
            _measurement_error(capture)


@contextmanager
def observation_check(purpose, *, final=False):
    """Keep the particular check and its enclosing final authorization distinct."""
    if _MEASUREMENTS.get() is None:
        yield
        return
    _, authorization = _CHECK.get() or (None, None)
    token = _CHECK.set((purpose, purpose if final else authorization))
    try:
        yield
    finally:
        _CHECK.reset(token)


def check_observation(purpose, *, final=False):
    """Label an existing check at its owner. Timing and execution stay lexical."""
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            if _MEASUREMENTS.get() is None:
                return function(*args, **kwargs)
            with observation_check(purpose, final=final):
                return function(*args, **kwargs)
        return wrapped
    return decorate


def route_category(path):
    path = path.partition("?")[0] if type(path) is str else ""
    return ("GRAPHQL" if path == "/graphql" else "ACCOUNT" if path == "/user" else
        next((name for part, name in (("/git/", "GIT_OBJECT"), ("/comments", "COMMENT"), ("/pulls", "PULL"),
            ("/issues", "ISSUE"), ("/rules", "RULE"), ("/protection", "RULE"), ("/branches", "REF"),
            ("/check-", "CHECK"), ("/actions", "CHECK")) if part in path), "REPOSITORY" if path.startswith("/repos/") else "UNKNOWN"))


@contextmanager
def request_observation(method, path, body=None, *, project=None, operand=None, caller=None,
                        final_effect=False, evidence=None):
    """Existing Budget evidence only; no payload, route text, rights or store."""
    budget = current_budget()
    if budget is None:
        yield
        return
    row = {"ordinal": None, "method": method if type(method) is str and method in HTTP_METHODS else "UNKNOWN",
        "route_category": route_category(path), "clock": "OPERATION_MONOTONIC", "deadline_seconds": None, "events": [], "events_dropped": 0}
    parent = current_request()
    capture = budget.measurement
    delegated = None
    if capture is not None:
        adapter = _ADAPTER_READ.get()
        if (adapter is not None and not adapter["delegated"] and adapter["parent"] is parent
                and method == "GET" and adapter["path"] == path):
            delegated = adapter
            adapter["delegated"] = True
            adapter["row"] = row
            project = project or adapter["project"]
        frame = _SPAN.get()
        purpose, authorization = _CHECK.get() or (None, None)
        now = time.monotonic()
        row.update(observation=budget.request_records + 1, parent_request=parent.get("observation") if parent else None,
            caller=caller, span=frame["span"] if frame else None, scope=frame["name"] if frame else None,
            parent_scope=frame["parent_name"] if frame else None,
            purpose=purpose or ("DISCOVERY" if delegated is not None else None), authorization_fence=authorization,
            fence_role="FINAL_CHECK" if authorization else "FINAL_EFFECT" if final_effect else None,
            started_offset_seconds=now - budget.started,
            parent_offset_seconds=now - parent["started_at"] if parent else now - frame["started_at"] if frame else None,
            started_at=now, stages=set())
        try:
            row.update(capture["accounting"].identify(method, path, body, project, operand))
        except (ValueError, TypeError):
            pass  # Invalid/unsupported private operands do not establish identity.
        except Exception:
            _measurement_error(capture)
    budget.requests.append(row); budget.request_records += 1
    token = _REQUEST.set((budget, row))
    boundary_token = _REQUEST_BOUNDARIES.set((*_REQUEST_BOUNDARIES.get(), {"uncertain": False}))
    try:
        yield
    except (ADPError, OSError) as error:
        stale = stale_request_refusal(error)
        details = {"reason": "UNKNOWN"} if stale else causal_details(error) or {}
        ordinal = row["ordinal"] if stale else details.get("request_ordinal", getattr(error, "request_ordinal", row["ordinal"]))
        row["cause_ordinal"] = ordinal
        if (details.get("last_reached_stage") is None and getattr(error, "last_reached_stage", None) is None
                and ordinal == row["ordinal"]):
            error.last_reached_stage = row["events"][-1]["stage"] if row["events"] else None
            details["last_reached_stage"] = error.last_reached_stage
        # A previously projected request keeps its original stage and clock.
        # An enclosing uncertain request still retains its own stop fence.
        if ordinal == row["ordinal"] and "route_category" not in details:
            details.setdefault("reason", "UNKNOWN")
            now = time.monotonic()
            details.update(request_ordinal=row["ordinal"], method=row["method"], route_category=row["route_category"])
            details.setdefault("clock", "OPERATION_MONOTONIC")
            details.setdefault("elapsed_seconds", now - budget.started)
            details.setdefault("operation_remaining_seconds", budget.end - now)
            if row["deadline_seconds"] is not None:
                details.setdefault("deadline_seconds", row["deadline_seconds"])
                details.setdefault("request_remaining_seconds", budget.started + row["deadline_seconds"] - now)
            if "stop_disposition" in row:
                details["stop_disposition"] = row["stop_disposition"]
            details.update(registration=row.get("registration", "UNKNOWN"),
                http_client=row.get("http_client", "UNKNOWN"), response=row.get("response", "UNKNOWN"))
            for name in ("credential_stage", "http_stage"):
                details[name] = row.get(name, "UNKNOWN")
            error.causal = tuple(details.items())
            if stale:
                error._diagnostic_budget = budget
                error._diagnostic_requests = _REQUEST_BOUNDARIES.get()
        elif request_boundary()["uncertain"] and details:
            error.causal = tuple({**details, "enclosing_stop": "UNCONFIRMED"}.items())
        observe_refusal(error)
        if ordinal == row["ordinal"] or "route_category" in details:
            error._diagnostic_budget = budget
            if stale or not getattr(error, "_diagnostic_requests", ()):
                error._diagnostic_requests = _REQUEST_BOUNDARIES.get()
        raise
    finally:
        _REQUEST_BOUNDARIES.reset(boundary_token)
        _REQUEST.reset(token)
        if capture is not None:
            try:
                row["wall_seconds"] = time.monotonic() - row.pop("started_at")
                if "transport.invoked" in row["stages"]:
                    row["reuse_or_fresh"] = "CURRENT_TRANSPORT_INVOCATION"
                counts = _account_request(capture, row, row["stages"])
                if delegated is not None:
                    delegated["counts"] = counts
                if evidence is not None:
                    evidence.update(row=row, counts=counts)
                row["stages"] = tuple(sorted(row["stages"]))
            except Exception:
                _measurement_error(capture)


def request_remaining(deadline, *, no_transport=False):
    """Use the original same-clock request/operation deadline, never renew it."""
    budget, row = current_budget(), current_request()
    if budget is not None:
        deadline = min(deadline, budget.end,
            budget.started + row["deadline_seconds"] if row is not None and row["deadline_seconds"] is not None else deadline)
    now = time.monotonic()
    try:
        if budget is not None:
            budget.check_request(deadline, now=now, transport_stopped=True if no_transport else None)
        if now >= deadline:
            error = BudgetRefusal("REQUEST_DEADLINE_EXHAUSTED", "Original request allowance exhausted before launch")
            if no_transport:error.transport_stopped = True
            raise error
    except BudgetRefusal as error:
        if no_transport:
            # Completed pre-HTTP check on this exact boundary. Keep the original
            # budget refusal; the existing typed proof cannot clear nested uncertainty.
            raise error from AuthorizationPredicate('Original allowance refused before HTTP launch',
                'REQUEST_BOUNDARY', phase='HTTP_LAUNCH', clock='OPERATION_MONOTONIC')
        raise
    return deadline - now


def measurements_for(owner):
    """Private per-client bounded evidence, never source/authority state."""
    history = getattr(owner, "runtime_measurements", None)
    if history is None:
        history = deque(maxlen=64)
        owner.runtime_measurements = history
    return history


def observe_task_charge(previous, updated):
    capture = _MEASUREMENTS.get()
    if capture is None or previous is None or updated is None:
        return
    try:
        increase = updated["charged_ms"] - previous["charged_ms"]
        if updated["last"] is not None and updated["last"] != previous["last"] and increase >= 0:
            basis = updated["last"].get("basis", "MONOTONIC")
            capture["accounting"].task_charge_samples[basis] += 1
            capture["accounting"].task_charge_ms[basis] += increase
    except Exception:
        _measurement_error(capture)


@contextmanager
def capture_measurements():
    """One invocation's existing summaries, selected at scope entry, not authority.

    Does not start a clock or attach a collector to an injected/long-lived port.
    """
    capture = {"rows": deque(maxlen=64), "dropped": 0, "errors": 0, "accounting_errors": 0,
        "started": time.monotonic(), "accounting": RequestAccounting(), "roots_started": 0,
        "adapter_reads": deque(maxlen=_EVIDENCE_TAIL), "permit_checks": {}}
    token = _MEASUREMENTS.set(capture)
    try:
        yield capture
    finally:
        _MEASUREMENTS.reset(token)


def reached(name, *, deadline=None, reason=None):
    """Count an actually reached internal boundary, never infer a remote effect."""
    current = current_budget()
    if current is None and name in EFFECT_STAGES | REQUEST_STAGES:
        capture = _MEASUREMENTS.get()
        if capture is not None:
            capture["accounting"].unscoped_stages[name] += 1
    if current is not None:
        current.boundaries[name] = current.boundaries.get(name, 0) + 1
        row = current_request()
        if row is not None and current.measurement is not None and name == "cas.acknowledged":
            row["stages"].add(name)
        if row is not None and name in REQUEST_STAGES:
            current.request_events += 1
            if current.measurement is not None:
                row["stages"].add(name)
            if name in ("transport.stop_confirmed", "transport.stop_unconfirmed"):
                row["stop_disposition"] = "CONFIRMED" if name.endswith("stop_confirmed") else "UNCONFIRMED"
            if deadline is not None:
                row["deadline_seconds"] = deadline - current.started
            if name == "request.registered":
                row["registration"] = "REGISTERED"
            if name == "http.response_validated" or name == "response.validated":
                row["response"] = "VALIDATED"
            elif name == "response.received":
                row.setdefault("response", "RECEIVED")
            # Keep the last actual execution boundary independently of stop.
            if name.startswith(("http.", "credential.")) and ".stop_" not in name:
                row[name.partition(".")[0] + "_stage"] = name
            now = time.monotonic()
            event = {"stage": name, "elapsed_seconds": now - current.started,
                "operation_remaining_seconds": current.end - now,
                "request_remaining_seconds": None if row["deadline_seconds"] is None else current.started + row["deadline_seconds"] - now}
            if current.measurement is not None:
                event["request_offset_seconds"] = now - row["started_at"]
            if type(reason) is str and reason in DIAGNOSTIC_REASONS:
                event["reason"] = reason
            if len(row["events"]) == 16:
                row["events"].pop(0); row["events_dropped"] += 1
                current.request_event_drops += 1
            row["events"].append(event)


@contextmanager
def operation_scope(settings, *, name="network", seconds=None, budget=None, measurements=None):
    parent = _CURRENT.get()
    current = budget or parent
    root = current is None
    capture = _MEASUREMENTS.get()
    if root:
        started = time.monotonic()
        current = Budget(started + settings.limits.operation_timeout_seconds,
                         settings=settings, started=started, name=name, measurement=capture)
        if capture is not None:
            capture["roots_started"] += 1
            current.root_number = capture["roots_started"]
    token = _CURRENT.set(current)
    span_token = _start_span(current, name, started=started if root else None, root=root)
    outcome = "ERROR"
    try:
        current.tighten(settings.limits, seconds)
        for profile in _CONSENT_CAPS.get():
            current.tighten(profile)
        yield current
        current.check()
        outcome = "RETURNED"
    except (ADPError, OSError) as error:
        details = causal_details(error) or {}
        if root and (bound := getattr(error, "_diagnostic_budget", None)) is not None and bound is not current:
            error.causal = tuple(details.items())
            error._diagnostic_budget = current
        if root and details.get("reason") in DIAGNOSTIC_REASONS:
            current.final_refusal = details["reason"]
        if root:
            current.terminal_cause = details or None
            current.terminal_request_ordinal = details.get("request_ordinal")
            current.terminal_last_reached_stage = details.get("last_reached_stage")
        raise
    finally:
        _finish_span(current, span_token)
        _CURRENT.reset(token)
        capture = current.measurement
        if root and capture is not None:
            try:
                capture["accounting"].completed(current)
            except Exception:
                _measurement_error(capture)
        selected = measurements if capture is None else capture["rows"]
        if root and selected is not None:
            try:
                summary = current.summary(outcome)
                if capture is not None and len(selected) == selected.maxlen:
                    capture["dropped"] += 1
                selected.append(summary)
            except Exception:
                # Observational failure cannot replace a product exception,
                # cancellation or its original result. No authority is changed.
                if capture is not None:
                    capture["errors"] += 1
        if root:
            current.measurement = None


def network_operation(name, *, service=lambda self, *a, **k: self.service,
                      enabled=lambda self, *a, **k: True):
    """One synchronous outer budget; contains no operation exception fallback."""
    def decorate(function):
        @wraps(function)
        def wrapped(self, *args, **kwargs):
            if not enabled(self, *args, **kwargs):
                return function(self, *args, **kwargs)
            selected = service(self, *args, **kwargs)
            with selected.bounded(name=name):
                return function(self, *args, **kwargs)
        return wrapped
    return decorate


def read_operation(name, *, transport=lambda self, *a, **k: self.transport):
    """Aggregate GET inventory scope; fixtures need no HTTP implementation."""
    def decorate(function):
        @wraps(function)
        def wrapped(self, *args, **kwargs):
            with operation_scope(settings_for(transport(self, *args, **kwargs)), name=name,
                                 measurements=measurements_for(self)):
                return function(self, *args, **kwargs)
        return wrapped
    return decorate


def http_request(function):
    """Existing urllib ports share resource accounting, never route authority."""
    @wraps(function)
    def wrapped(self, *args, seconds=None, **kwargs):
        with operation_scope(self.runtime_settings, name="http.request", measurements=measurements_for(self)) as budget:
            # Existing ports expose get(path) and request(method, path, body).
            # Observe their actual signature without changing dispatch arguments.
            mutation = function.__name__ == "request"
            method = (args[0] if args else kwargs.get("method")) if mutation else "GET"
            path = (args[1] if len(args) > 1 else kwargs.get("path")) if mutation else (args[0] if args else kwargs.get("path"))
            body = (args[2] if len(args) > 2 else kwargs.get("payload")) if mutation else None
            with request_observation(method, path, body, caller="DECORATED_HTTP"):
                deadline = budget.request_deadline(seconds)
                started = time.monotonic()
                budget.transport_calls += 1
                try:
                    reached("transport.entered")
                    remaining = request_remaining(deadline)
                    observation_stage("transport.invoked")
                    result = function(self, *args, seconds=remaining, **kwargs)
                    observation_stage("transport.returned")
                    budget.check_request(deadline)
                    return result
                finally:
                    budget.latencies.append(time.monotonic() - started)
    return wrapped


def consent_limits(view):
    """Private consent is authority data: malformed data never defaults."""
    from .schema import require
    raw = view.get("runtime_limits")
    if raw is None and "runtime_limits" not in view:
        return LEGACY
    require(type(raw) is dict and set(raw) == set(PARAMETERS), "Invalid exact runtime consent")
    require(all(_reason(name, value) is None for name, value in raw.items()), "Invalid exact runtime consent")
    return RuntimeLimits(**raw)


def bind_consent(view, now=None):
    profile = consent_limits(view)
    current = current_budget()
    if current is not None:
        if now is not None and view["expires_at"] <= now:
            _refuse(current, "CONSENT_EXPIRED", "Original runtime allowance is expired", expires_at_utc=view["expires_at"])
        current.tighten(profile, view["expires_at"] - now if now is not None else None)
    return profile


def observe_consent_window(window, now, boundary):
    capture = _MEASUREMENTS.get()
    if capture is not None:
        capture["permit_checks"][boundary] = {
            "age_seconds": min(10**12, max(-10**12, now - window["issued_at"])),
            "remaining_seconds": min(10**12, max(-10**12, window["expires_at"] - now)),
        }


def check_consent_window(window, now, *, boundary, phase="ADMISSION"):
    """Check a UTC permit without replacing any running watchdog."""
    issued, expires = window["issued_at"], window["expires_at"]
    observe_consent_window(window, now, boundary)
    causal_require(issued <= now < expires, "Current technical permit is outside its validity interval",
        reason="CONSENT_EXPIRED" if now >= expires else "AUTHORIZATION_UNVERIFIED",
        phase=phase, clock="CONSENT_UTC", invariant="CONSENT_VALIDITY", expires_at_utc=expires)


def _write_consent(window, now, boundary, phase):
    observe_consent_window(window, now, boundary)
    if now >= window["expires_at"]:
        raise AuthorizationPredicate("Technical permit expired before write", "CONSENT_VALIDITY",
            clock="CONSENT_UTC", phase=phase, expires_at_utc=window["expires_at"])
    authorization_require(window["issued_at"] <= now, "Technical permit is not yet valid",
        "CONSENT_VALIDITY", clock="CONSENT_UTC", phase=phase)


def authorize_consent_window(window, clock, boundary):
    """Carry an exact completed write predicate through credential preparation."""
    now = clock()
    _write_consent(window, now, boundary, "WRITE_AUTHORIZATION")
    request = request_boundary()
    if request is not None:
        exact = {name: window[name] for name in ("issued_at", "expires_at")}
        bound = request.get("write_consent")
        authorization_require(bound is None or bound[:2] == (exact, clock),
            "Current request technical permit changed", "CONSENT_VALIDITY")
        request["write_consent"] = exact, clock, boundary
    return now


def authorize_http_launch():
    request = request_boundary()
    bound = request.get("write_consent") if request is not None else None
    if bound is not None:
        window, clock, boundary = bound
        _write_consent(window, clock(), boundary + "_launch", "HTTP_LAUNCH")


@contextmanager
def consent_scope(view):
    """Resource caps only: no clock, counter, cached approval or Worker budget."""
    profile = consent_limits(view)
    token = _CONSENT_CAPS.set((*_CONSENT_CAPS.get(), profile))
    try:
        bind_consent(view)
        yield
    finally:
        _CONSENT_CAPS.reset(token)


def _start_span(budget, name, *, started=None, root=False):
    if budget.measurement is None:
        return None
    try:
        now = time.monotonic() if started is None else started
        parent = None if root else _SPAN.get()
        budget.span_records += 1
        return _SPAN.set(dict(span=budget.span_records, parent=parent["span"] if parent else None,
            parent_name=parent["name"] if parent else None, name=name, started_at=now,
            started_offset_seconds=now - budget.started,
            parent_offset_seconds=now - parent["started_at"] if parent else None))
    except Exception:
        _measurement_error(budget.measurement)
        return None


def _finish_span(budget, token, *, stopped_at=None):
    if token is not None:
        frame = _SPAN.get()
        _SPAN.reset(token)
        try:
            now = time.monotonic() if stopped_at is None else stopped_at
            frame["wall_seconds"] = now - frame.pop("started_at")
            budget.spans.append(frame)
        except Exception:
            _measurement_error(budget.measurement)


@contextmanager
def work_span(name, *, execution=False):
    current = current_budget()
    if current is None:
        yield
        return
    started = time.monotonic()
    span_token = _start_span(current, name, started=started)
    top = execution and current.execution_depth == 0
    if execution:
        current.execution_depth += 1
    try:
        yield
    except BaseException:
        if current.failure_stage is None:
            current.failure_stage = name
        raise
    finally:
        stopped_at = time.monotonic()
        elapsed = stopped_at - started
        _finish_span(current, span_token, stopped_at=stopped_at)
        row = current.work.setdefault(name, {"calls": 0, "seconds": 0.0})
        row["calls"] += 1
        row["seconds"] += elapsed
        if execution:
            current.execution_depth -= 1
        if top:
            current.execution_seconds += elapsed


def measured(name, *, execution=False):
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            with work_span(name, execution=execution):
                return function(*args, **kwargs)
        return wrapped
    return decorate
