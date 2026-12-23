"""Explicit trusted HTTP transport with fixed origin and enforced process deadline.

This is an operator-side transport, never a worker capability or authorization
provider. Only a caller's separately qualified exact operation may use it.
"""
from __future__ import annotations

import base64
import contextvars
from contextlib import contextmanager, nullcontext
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, Protocol
import uuid

from .errors import ADPError
from .guard_types import Attestation
from .execution_ports import UnconfirmedValidation, supervised_validation, validation_stopped
from .network_http_child import (MAX_INPUT_BYTES, MAX_OUTPUT_BYTES, MAX_RESPONSE_BYTES,
    UPDATE_REFS_MUTATION, validate_request)
from .schema import decode, fields, require
from .runtime_limits import (AuthorizationPredicate,authorization_require,BudgetRefusal, DIAGNOSTIC_REASONS, current_request, measured, reached, observation_stage, observe_etag,
    request_allowance, request_remaining, settings_for)


# Only an existing external-effect owner installs this private request binding.
# Ordinary GETs have no canonical transaction or persistent request history.
_native_owner = contextvars.ContextVar('adp-native-http-owner', default=None)


@contextmanager
def native_request_owner(directory):
    token = _native_owner.set(directory)
    try:
        yield
    finally:
        _native_owner.reset(token)


def native_read_stopped(directory,*,required=False):
    """Original current slot only; absence after an inflight read is UNKNOWN."""
    directory=Path(directory)
    files=tuple(directory/name for name in ('http.json','http-stop.json','http-output.bin'))
    if not any(path.exists() for path in files):return not required
    try:
        intent,stop=native_request_facts(directory)
        return intent is not None and (intent['phase'] == 'NOT_LAUNCHED' or stop is not None)
    except (ADPError,OSError,KeyError,TypeError):return False


def require_native_read_stop(directory,*,required=False):
    if not native_read_stopped(directory,required=required):
        raise UnconfirmedValidation('network:original-read',str(Path(directory)/'http-stop.json'))


def bind_native_control(client,directory):
    from .config import safe_path
    from .discovery_schema import digest
    directory=safe_path(Path(directory))
    path=directory/'native-http'/digest({'owner':str(directory)})/'current'
    old=getattr(client,'control',None)
    if old is not None and old != path:require_native_read_stop(old,required=old.exists())
    client.control=path


def native_read_contexts(control):
    from .discovery_schema import digest
    return tuple('http:'+digest({'owner':str(path)}) for path in (Path(control)/'network-reads').rglob('current')
        if not native_read_stopped(path,required=True))


@contextmanager
def native_read_owner(directory):
    """One current request at an existing owner, without request history."""
    from .config import safe_path
    from .storage import mkdir_private
    directory=safe_path(Path(directory));existed=directory.exists()
    mkdir_private(directory,parents=True,exist_ok=True)
    require_native_read_stop(directory,required=existed)
    with native_request_owner(directory):yield


def native_request_facts(directory, role='http'):
    """Original exact native stop/capture, never an elapsed-time inference."""
    from .config import load_json
    directory = Path(directory)
    intent_path = directory / (role + '.json')
    if not intent_path.exists():
        return None, None
    intent = load_json(intent_path, 8192, protected=True)
    require(intent['owner'] == directory.parent.name and intent['request'] == directory.name
        and intent['role'] == role, 'Original native request/parent binding differs')
    stop_path = directory / (role + '-stop.json')
    if intent['phase'] == 'NOT_LAUNCHED':
        require(not stop_path.exists(), 'Positive native nonlaunch conflicts with a stop receipt')
        return intent, None
    try:
        stop = load_json(stop_path, 8192, protected=True)
        pid = intent['pid'] if intent['pid'] is not None else stop.get('pid')
        stop = validation_stopped(stop_path, intent['subject'], pid)
        require(type(pid) is int and pid > 0, 'Original supervisor identity is missing')
        if role == 'http':
            capture = stop.get('capture', {})
            require(capture.get('launch_nonce') == intent['nonce'] and capture.get('domain') == intent['domain']
                and type(capture.get('started_ms')) is int and type(capture.get('stopped_ms')) is int
                and capture['stopped_ms'] >= capture['started_ms'] >= intent['started_ms'],
                'Original native clock or capture identity differs')
        return intent, stop
    except (ADPError, OSError):
        return intent, None


def native_response(directory):
    """Authenticate the original HTTP output; credential output is never saved."""
    intent, stop = native_request_facts(directory)
    require(stop is not None and stop['status'] == 'EXITED' and stop['cli_exit'] == 0,
        'Original HTTP response has no authentic successful native stop')
    from .config import safe_path
    path = safe_path(Path(directory) / 'http-output.bin')
    import stat
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as stream:
        metadata = os.fstat(stream.fileno())
        require(stat.S_ISREG(metadata.st_mode) and metadata.st_uid == os.getuid()
            and stat.S_IMODE(metadata.st_mode) == 0o600 and metadata.st_nlink == 1
            and metadata.st_size <= MAX_OUTPUT_BYTES, 'Unsafe original native HTTP capture')
        raw = stream.read(MAX_OUTPUT_BYTES + 1)
    capture = stop['capture']
    require(type(capture) is dict and type(capture.get('bytes')) is int
        and type(capture.get('sha256')) is str, 'Original HTTP capture metadata is unavailable')
    require(len(raw) <= MAX_OUTPUT_BYTES and capture['bytes'] == len(raw)
        and capture['sha256'] == hashlib.sha256(raw).hexdigest(), 'Original HTTP output differs from stopped capture')
    return raw


def native_nonlaunch(intent, stop):
    """Use authenticated HTTP facts, including a supervisor unable to start HTTP."""
    return intent is not None and (intent['phase'] == 'NOT_LAUNCHED'
        or stop is not None and stop['capture'].get('cli_started') is False)


@contextmanager
def _http_supervision(child_argv, seconds, deadline, payload, role):
    directory = _native_owner.get()
    if directory is None:
        with supervised_validation(child_argv, max(1, math.ceil(seconds)), monotonic_deadline=deadline) as value:
            yield (*value, None)
        return
    from .discovery_schema import digest
    from .runtime_limits import clock_domain
    from .schema import encode
    from .storage import atomic
    nonce = uuid.uuid4().hex
    started_ms = int(time.monotonic() * 1000)
    subject = digest(dict(argv=child_argv, input=hashlib.sha256(payload).hexdigest(), nonce=nonce,
        owner=directory.parent.name, request=directory.name, role=role))
    intent = dict(subject=subject, nonce=nonce, phase='STARTING', pid=None, domain=clock_domain(),
        started_ms=started_ms, deadline_ms=int(deadline * 1000), owner=directory.parent.name, request=directory.name, role=role)
    reusable=directory.name == 'current'  # The existing observation owner's single read slot.
    atomic(directory / (role + '.json'), encode(intent), replace=reusable)
    if role == 'http':
        observation_stage('native.registered')
    if reusable:
        # The new exact STARTING identity is durable before retiring old stopped files.
        # A crash cannot turn the old receipt into this request's stop proof.
        for name in (role+'-stop.json',role+'-output.bin'):
            path=directory/name
            if path.exists():path.unlink()
    stop_path = directory / (role + '-stop.json')
    argv = (sys.executable, '-I', '-B', str(Path(__file__).with_name('execution_supervisor.py')),
        '--receipt', str(stop_path), '--request-digest', subject, '--seconds', str(max(1, math.ceil(seconds))),
        '--monotonic-deadline', str(deadline), '--http-deadline-evidence',
        *(('--output', str(directory / 'http-output.bin'), '--output-bytes', str(MAX_OUTPUT_BYTES),
            '--output-samples', '1000', '--launch-nonce', nonce) if role == 'http' else ()), '--', *child_argv)
    yield argv, stop_path, subject, intent


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes


class HTTPTransport(Protocol):
    def bind_repository(self, node_id: str, database_id: int) -> None: ...
    def request(self, method: str, path: str, body: dict | None, *, seconds: float) -> Response: ...


class NetworkTransportError(ADPError):
    """A transport failure is never proof that a submitted mutation was absent."""

    def __init__(self, message, *, reason="UNKNOWN"):
        super().__init__(message)
        self.reason = reason if type(reason) is str and reason in DIAGNOSTIC_REASONS else "UNKNOWN"
        self.request_ordinal = (current_request() or {}).get("ordinal")


class RequestNotLaunched(NetworkTransportError):
    """Positive current HTTP nonlaunch, bound to its unchanged owning boundary.

    This never settles an upload predecessor, consumed effect claim or task.
    """
    def __init__(self, predicate):
        from .runtime_limits import AuthorizationPredicate, request_boundary, causal_details
        require(type(predicate) is AuthorizationPredicate, "A completed typed authorization predicate is required")
        boundary = request_boundary()
        require(boundary is not None and predicate.boundary is boundary and boundary["uncertain"] is False,
                "Nested uncertainty or another request prevents current-request nonlaunch settlement")
        super().__init__("Current HTTP request was not launched", reason="AUTHORIZATION_UNVERIFIED")
        self.boundary = boundary
        self.causal = tuple({**causal_details(predicate), "request_ordinal": self.request_ordinal}.items())

    def current(self):
        from .runtime_limits import request_boundary
        return request_boundary() is self.boundary and self.boundary["uncertain"] is False


SCOPE_PURPOSE = "github/installation-token-scope"
REQUIRED_PERMISSIONS = (("contents", "write"), ("metadata", "read"))


@dataclass(frozen=True)
class ScopedInstallationToken:
    """Private operator evidence, never portable state, a worker input or a grant.

    The authority must verify the actual authenticated token-issuance request and
    response, not these caller-supplied labels alone. A token scoped by immutable
    repository database ID prevents an owner/name reuse race from writing to a
    different repository. No PAT, broad installation token or refresh is accepted.
    """
    token: str = field(repr=False)
    installation_id: int
    repository_ids: tuple[int, ...]
    repository_node_id: str
    permissions: tuple[tuple[str, str], ...]
    issued_at: int
    expires_at: int
    issuance_request: str
    issuance_response: str
    kind: str = "installation"
    evidence: Attestation | None = field(default=None, repr=False)


class TokenScopeAuthority(Protocol):
    """Trusted external issuer verifier; no default or permissive implementation.

    A true verdict authenticates exact token bytes, installation, one-repository
    selection, returned permissions/expiry and both issuance provenance records.
    The private subject/proof must never enter argv, worker/runtime receipts,
    portable memory or product reports. This is independent from M3 permission.
    """
    def verify(self, evidence: Attestation, *, purpose: str, subject: str) -> bool: ...


def _scope_fields(value: ScopedInstallationToken, permissions=REQUIRED_PERMISSIONS) -> dict:
    require(type(value) is ScopedInstallationToken, "Unsupported credential type")
    require(type(value.kind) is str and value.kind == "installation"
            and type(value.token) is str and 0 < len(value.token) <= 4096
            and all(33 <= ord(c) < 127 for c in value.token), "Unsupported installation credential")
    require(type(value.installation_id) is int and 0 < value.installation_id < 10**18
            and type(value.repository_ids) is tuple and len(value.repository_ids) == 1
            and type(value.repository_ids[0]) is int and 0 < value.repository_ids[0] < 10**18,
            "One immutable installation repository is required")
    require(type(value.repository_node_id) is str and 0 < len(value.repository_node_id) <= 256
            and all(32 <= ord(c) != 127 for c in value.repository_node_id), "Pinned repository node is required")
    require(type(value.permissions) is tuple and value.permissions == permissions
            and all(type(p) is tuple for p in value.permissions), "Narrow installation permissions are required")
    require(type(value.issued_at) is int and type(value.expires_at) is int
            and 0 <= value.issued_at < value.expires_at < 10**18
            and value.expires_at - value.issued_at <= 3600, "Bounded installation lifetime is required")
    for reference in (value.issuance_request, value.issuance_response):
        require(type(reference) is str and 0 < len(reference) <= 256
                and all(32 <= ord(c) != 127 for c in reference), "Both issuance provenance records are required")
    return {"token_sha256": hashlib.sha256(value.token.encode()).hexdigest(),
            "installation_id": value.installation_id, "repository_ids": value.repository_ids,
            "repository_node_id": value.repository_node_id, "permissions": value.permissions,
            "issued_at": value.issued_at, "expires_at": value.expires_at,
            "issuance_request": value.issuance_request, "issuance_response": value.issuance_response,
            "kind": value.kind}


def installation_scope_subject(value: ScopedInstallationToken, *, permissions=REQUIRED_PERMISSIONS) -> str:
    """Private issuer-verification digest; not a portable evidence reference."""
    fields = _scope_fields(value, permissions)
    raw = json.dumps({"purpose": SCOPE_PURPOSE, "scope": fields}, sort_keys=True,
                     separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def _environment() -> dict[str, str]:
    return {name: os.environ[name] for name in ("LANG", "LC_ALL") if name in os.environ}


@measured("network.supervisor_probe")
def _supported() -> bool:
    if sys.platform != "linux" or not Path("/proc/self/stat").is_file():
        return False
    try:
        reached("supervisor.probe_requested")
        result = subprocess.run((sys.executable, "-I", "-B",
            str(Path(__file__).with_name("execution_supervisor.py")), "--probe"),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=_environment(), timeout=1, check=False)
        reached("supervisor.probe_returned")
        return result.returncode == 0 and result.stdout == b"SUBREAPER_OK\n"
    except (OSError, subprocess.TimeoutExpired):
        return False


def _child_argv(filename="network_http_child.py") -> tuple[str, ...]:
    # Nonce binds the private receipt to this particular launch, not its token.
    return (sys.executable, "-I", "-B", str(Path(__file__).with_name(filename)), uuid.uuid4().hex)


def _stop(process, path, subject):
    if process.poll() is None:
        try:
            process.send_signal(signal.SIGTERM)
        except ProcessLookupError:
            pass
    try:
        process.communicate(timeout=8)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            raise UnconfirmedValidation("validation:" + subject, str(path.parent)) from None
    return validation_stopped(path, subject, process.pid)


class GitHubHTTPTransport:
    """One bounded request to api.github.com:443 using private stdin credentials.

    The single pinned credential requires an independently verified GitHub App
    installation issuance restricted to exactly one immutable repository and
    narrow permissions. It cannot be replaced or refreshed in this instance.
    DNS/TLS/response reads happen only in the supervised child. Runtime budget is
    the validated request allowance plus bounded cancellation/reaping, with no retry. A lost
    stop receipt is UnconfirmedValidation and retains private forensic evidence.
    """
    permissions = REQUIRED_PERMISSIONS
    validator = staticmethod(validate_request)
    child = "network_http_child.py"

    def __init__(self, token: ScopedInstallationToken, *, authority: TokenScopeAuthority,
                 clock: Callable[[], int] | None = None, runtime_settings=None):
        self.runtime_settings = settings_for(settings=runtime_settings)
        self._credential = token
        self._authority = authority
        self._clock = clock or (lambda: int(time.time()))
        self._binding: tuple[str, int] | None = None
        self._scope_subject = None
        self._last_clock = None
        self._verified_scope()

    def _verified_scope(self) -> ScopedInstallationToken:
        from .network_git import NetworkUncertain
        try:
            value = self._credential
            subject = installation_scope_subject(value, permissions=self.permissions)
            require(self._scope_subject is None or subject == self._scope_subject,
                    "Pinned credential cannot be changed")
            now = self._clock()
            authorization_require(type(now) is int and value.issued_at <= now < value.expires_at
                    and (self._last_clock is None or now >= self._last_clock), "Installation credential is not current",
                    'CREDENTIAL_BINDING',phase='CREDENTIAL',clock='CONSENT_UTC')
            evidence = value.evidence
            require(type(evidence) is Attestation and evidence.subject == subject
                    and self._authority is not None and callable(getattr(self._authority, "verify", None)),
                    "Authenticated issuance scope is required")
            try:
                verified = self._authority.verify(evidence, purpose=SCOPE_PURPOSE, subject=subject)
            except (BudgetRefusal, UnconfirmedValidation, NetworkUncertain):
                raise
            except Exception as error:
                raise NetworkUncertain("Credential verification did not complete", reason="CREDENTIAL_UNAVAILABLE", cause=error) from None
            authorization_require(verified is True, "Authenticated issuance scope is required",'CREDENTIAL_BINDING',phase='CREDENTIAL')
            self._scope_subject = subject
            self._last_clock = now
            return value
        except (BudgetRefusal, UnconfirmedValidation, NetworkUncertain):
            raise
        except AuthorizationPredicate as predicate:
            if predicate.boundary is not None:raise
            raise NetworkTransportError('Verified installation credential is unavailable',reason='CREDENTIAL_UNAVAILABLE') from None
        except Exception:
            # Never include token, private proof/subject, issuer response or a
            # verifier exception in an error. A credential proves no M3 rights.
            raise NetworkTransportError("UNSUPPORTED_ATOMIC_REF: verified single-repository installation credential required", reason="CREDENTIAL_UNAVAILABLE") from None

    def bind_repository(self, node_id: str, database_id: int) -> None:
        value = self._verified_scope()
        expected = (value.repository_node_id, value.repository_ids[0])
        require(type(node_id) is str and type(database_id) is int
                and (node_id, database_id) == expected and (self._binding is None or self._binding == expected),
                "HTTP repository identity does not match the pinned installation scope")
        self._binding = expected

    def request(self, method: str, path: str, body: dict | None, *, seconds: float) -> Response:
        from .network_git import NetworkUncertain
        started = time.monotonic()
        reason = "REQUEST_INVALID"
        try:
            request_allowance(seconds)
            seconds = min(seconds, self.runtime_settings.limits.request_timeout_seconds)
            raw_body = self.validator(method, path, body, seconds)
            reason = "TRANSPORT_UNSUPPORTED"
            authorization_require(_supported() is True,"Bounded HTTPS supervisor unavailable",'REQUEST_BOUNDARY',phase='HTTP_LAUNCH')
            value = self._verified_scope()
            reason = "RECIPIENT_UNVERIFIED"
            require(self._binding == (value.repository_node_id, value.repository_ids[0]),
                    "Bind the immutable installation repository before requests")
            checked_body = json.loads(raw_body)
            if path == "/graphql" and checked_body["query"] == UPDATE_REFS_MUTATION:
                require(checked_body["variables"]["input"]["repositoryId"] == value.repository_node_id,
                        "CAS repository differs from scoped installation identity")
            # Clone input through JSON so a concurrent caller cannot change the
            # request after validation. No token enters argv, environment or log.
            remaining = request_remaining(started + seconds, no_transport=True)
            # The child socket and the whole-process supervisor share the same
            # remaining allowance; auth/probe time never renews the request.
            payload = json.dumps({"method": method, "path": path, "body": checked_body,
                "seconds": remaining, "token": value.token}, separators=(",", ":"), allow_nan=False).encode()
            require(len(payload) <= MAX_INPUT_BYTES, "Private request exceeds bound")
            output = supervised_output(payload, remaining, child=self.child)
            reason = "RESPONSE_UNVERIFIED"
            reply = decode(output, MAX_OUTPUT_BYTES)
            fields(reply, "status body_base64")
            require(type(reply["status"]) is int and 100 <= reply["status"] <= 599
                    and not 300 <= reply["status"] <= 399 and type(reply["body_base64"]) is str,
                    "Invalid trusted HTTP response")
            raw = base64.b64decode(reply["body_base64"], validate=True)
            require(len(raw) <= MAX_RESPONSE_BYTES, "HTTP response exceeds bound")
            observation_stage("response.decoded")
            reached("http.response_validated")
            return Response(reply["status"], raw)
        except BudgetRefusal:
            raise
        except AuthorizationPredicate as predicate:
            if predicate.boundary is not None:
                try:nonlaunch=RequestNotLaunched(predicate)
                except ADPError:raise NetworkUncertain('Original preflight has unresolved nested provenance',cause=predicate) from None
                raise nonlaunch from None
            raise NetworkTransportError('Current native HTTP preflight refused',reason=reason) from None
        except (UnconfirmedValidation, NetworkTransportError, NetworkUncertain):
            raise
        except (ADPError, ValueError, TypeError, OSError, RecursionError, UnicodeError):
            raise NetworkTransportError("UNKNOWN_NETWORK_OUTCOME: trusted HTTP request unavailable", reason=reason) from None


@measured("network.supervised_execution", execution=True)
def supervised_output(payload: bytes, seconds: float, *, child="network_http_child.py", environment=None, role="http") -> bytes:
    """Shared bounded private pipe/stop primitive; supplies no credential authority.

    Each trusted child bounds its own output; the caller validates its closed
    response grammar. Signed credential verification stays in the original port.
    """
    request_allowance(seconds)
    require(role in ("http", "credential"), "Unsupported supervised request role")
    deadline = time.monotonic() + seconds
    from .runtime_limits import authorize_http_launch, current_budget, current_request, stamp_request_time
    budget, request = current_budget(), current_request()
    if budget is not None:deadline = min(deadline, budget.end)
    if budget is not None and request is not None and request.get('deadline_seconds') is not None:
        deadline = min(deadline,budget.started + request['deadline_seconds'])
    if environment is not None:
        require(type(environment) is dict and set(environment) <= {"LANG", "LC_ALL", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR"}
                and all(type(v) is str and len(v) <= 4096 and "\0" not in v for v in environment.values()),
                "Unsupported private credential environment")
    timeout_reason = ("OPERATION_TIME_EXHAUSTED" if budget is not None and deadline >= budget.end
                      else "REQUEST_DEADLINE_EXHAUSTED")
    def timeout_refusal(observed_at):
        refusal = NetworkTransportError("UNKNOWN_NETWORK_OUTCOME: whole-request deadline reached", reason=timeout_reason)
        refusal.phase, refusal.causal_clock = "BUDGET", "OPERATION_MONOTONIC"
        stamp_request_time(refusal, observed_at, deadline)
        return refusal
    child_argv = _child_argv() if child == "network_http_child.py" else _child_argv(child)
    observe_http = role == "http" and request is not None and "stages" in request
    with _http_supervision(child_argv, seconds, deadline, payload, role) as (argv, stop_path, subject, native):
        reached(role + ".supervision_requested")
        process = None
        deadline_refusal = None
        try:
            remaining = request_remaining(deadline, no_transport=True)
            # The supervisor must survive cancellation during interpreter
            # startup, before it can install handlers and write its stop proof.
            # The child inherits this thread's mask; the parent restores its
            # exact mask immediately, without changing the request deadline.
            from .execution_supervisor import launch_mask
            launch_environment = _environment() if environment is None else environment
            if observe_http:
                launch_environment = {**launch_environment, "ADP_HTTP_OBSERVATION": "1"}
            try:
                with launch_mask():
                    if role == 'http':
                        authorize_http_launch()
                    process = subprocess.Popen(argv, stdin=subprocess.PIPE,
                        stdout=subprocess.DEVNULL if native is not None and role == 'http' else subprocess.PIPE,
                        stderr=subprocess.DEVNULL, env=launch_environment, start_new_session=True)
                    observation_stage(role + ".supervisor_process_started")
            except (OSError, AuthorizationPredicate):
                if native is not None and process is None:
                    from .schema import encode
                    from .storage import atomic
                    native.update(phase='NOT_LAUNCHED')
                    atomic(_native_owner.get() / (role + '.json'), encode(native))
                raise
            if native is not None:
                from .schema import encode
                from .storage import atomic
                native.update(phase='RUNNING', pid=process.pid)
                atomic(_native_owner.get() / (role + '.json'), encode(native))
            reached(role + ".supervisor_launched")
            try:
                # Popen and interpreter startup spend the same allowance.
                remaining = request_remaining(deadline)
                output, _ = process.communicate(input=payload, timeout=remaining)
            except subprocess.TimeoutExpired as timeout:
                # The limiting bound at I/O admission owns the timeout.
                # Cleanup elapsed time cannot turn it into another timeout.
                deadline_refusal = timeout_refusal(time.monotonic())
                try:
                    stopped = _stop(process, stop_path, subject)
                except UnconfirmedValidation as error:
                    raise error from deadline_refusal
                _observe_supervised_stop(role, stopped)
                if native is None and observe_http and timeout.output is not None:
                    _observe_http_prelude(timeout.output)
                raise deadline_refusal from None
            observed = validation_stopped(stop_path, subject, process.pid)
            _observe_supervised_stop(role, observed)
            if native is None and observe_http:
                output = _observe_http_prelude(output)
            observed_at = observed.get("monotonic_deadline_observed")
            if observed["status"] == "TIMEOUT" and type(observed_at) in (float, int) and deadline <= observed_at <= time.monotonic():
                raise timeout_refusal(observed_at) from None
            if type(observed.get("cli_exit")) is int:
                reached(role + ".child_exit_observed")  # No launch-time/on-wire inference.
            require(observed["status"] == "EXITED" and observed["cli_exit"] == 0
                    and process.returncode == 0, "Trusted HTTP request did not return a confirmed result")
            if native is not None and role == 'http':
                output = native_response(_native_owner.get())
            require(len(output) <= MAX_OUTPUT_BYTES, "Trusted HTTP output exceeds bound")
            return output
        except BudgetRefusal as error:
            deadline_refusal = error
            if process is None and native is not None:
                from .schema import encode
                from .storage import atomic
                native.update(phase='NOT_LAUNCHED')
                atomic(_native_owner.get() / (role + '.json'), encode(native))
            if process is not None:
                try:
                    stopped = _stop(process, stop_path, subject)
                except UnconfirmedValidation as stop_error:
                    reached(role + ".stop_unconfirmed", reason="TRANSPORT_STOP_UNCONFIRMED")
                    raise stop_error from error

                _observe_supervised_stop(role, stopped)
                error.transport_stopped = True  # This exact supervisor's authenticated stop only.
            raise
        except UnconfirmedValidation:
            reached(role + ".stop_unconfirmed", reason="TRANSPORT_STOP_UNCONFIRMED")
            raise
        except (NetworkTransportError, AuthorizationPredicate):
            raise
        except (ADPError, ValueError, TypeError, OSError):
            if process is not None:
                # Even a failed parent mask restoration cannot claim that a
                # successfully launched supervisor never existed or stopped.
                _observe_supervised_stop(role, _stop(process, stop_path, subject))
            raise NetworkTransportError("UNKNOWN_NETWORK_OUTCOME: trusted HTTP response unavailable",
                reason="TRANSPORT_LAUNCH_FAILED" if process is None else "RESPONSE_UNVERIFIED") from None
        finally:
            if process is not None and process.poll() is None:
                try:
                    _observe_supervised_stop(role, _stop(process, stop_path, subject))
                except UnconfirmedValidation as error:
                    reached(role + ".stop_unconfirmed", reason="TRANSPORT_STOP_UNCONFIRMED")
                    if deadline_refusal is not None:
                        raise error from deadline_refusal
                    raise


def _observe_http_prelude(output):
    """Project native facts carried by the existing unbound stdout pipe."""
    if output.startswith(b"\x01"):
        row = current_request()
        if row is not None:
            row["http_client"] = "STARTED"
        observation_stage("http.client_entered")
        output = output[1:]
        if output.startswith(b"\x02"):
            observation_stage("http.response_received")
            output = output[1:]
    return output


def _observe_supervised_stop(role, stopped):
    from .runtime_limits import current_request
    reached(role + ".stop_confirmed")
    row = current_request()
    if role == "http" and row is not None and isinstance(stopped, dict):
        capture = stopped.get("capture", {})
        started = capture.get("cli_started")
        if capture.get("http_client_entered") is True:
            row["http_client"] = "STARTED"
            observation_stage("http.client_entered")
        if capture.get("http_response_received") is True:
            observation_stage("http.response_received")
        if started is True:
            observation_stage("http.child_started")
        elif started is False:
            row["http_client"] = "NOT_STARTED"
            observation_stage("http.child_not_started")


def bounded_http(profile, token, method, path, body, seconds, *, control=None):
    """Finite native boundary for the four existing synchronous HTTP ports.

    Their callers retain their original admission, route validation and response
    semantics. A missing authenticated stop propagates; it is never unavailable
    success or authority to retry a mutation.
    """
    payload = json.dumps(dict(kind='http', profile=profile, token=token, method=method,
        path=path, body=body, seconds=seconds), separators=(',', ':')).encode()
    require(len(payload) <= MAX_INPUT_BYTES, 'Private HTTP input exceeds bounds')
    try:
        with native_read_owner(control) if control is not None else nullcontext():
            output = supervised_output(payload, seconds, child='bounded_http_child.py')
    except NetworkTransportError:
        return 0, b'', ()  # This primitive raises this only with established stop/nonlaunch.
    value = decode(output, MAX_OUTPUT_BYTES)
    fields(value, 'status body_base64 headers')
    require(type(value['status']) is int and 100 <= value['status'] <= 599
        and not 300 <= value['status'] <= 399, 'Unsupported native HTTP status')
    try:
        raw = base64.b64decode(value['body_base64'], validate=True)
    except (ValueError, TypeError):
        raise ADPError('Invalid native HTTP response') from None
    require(len(raw) <= MAX_RESPONSE_BYTES, 'Native HTTP response exceeds bounds')
    headers = value['headers']
    require(type(headers) is list and len(headers) <= 128 and all(type(h) is list and len(h) == 2
        and all(type(v) is str for v in h) for h in headers)
        and sum(len(k) + len(v) for k,v in headers) <= 65536, 'Invalid native HTTP headers')
    observation_stage("response.decoded")
    headers = tuple((k.lower(), v) for k, v in headers)
    observe_etag(headers)
    return value['status'], raw, headers
