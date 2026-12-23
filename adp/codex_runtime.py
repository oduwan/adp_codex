"""Supported codex exec adapter: fresh contexts, bounded IO and observed stops."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import selectors
import secrets
import shutil
import signal
import sys
import subprocess
import stat
import threading
import tempfile
import time
from dataclasses import fields as dc_fields, is_dataclass
from enum import Enum
from pathlib import Path
from typing import get_args, get_origin, get_type_hints

from .config import load_json, safe_path
from .discovery_schema import digest, typed
from .errors import ADPError
from .execution_schema import fingerprint, worker_result
from .execution_types import (Capabilities, Role, RuntimeObservation, RuntimeStatus,
    WorkerRequest, WorkerResult)
from .guard_types import Outcome, data
from .schema import decode, encode, require, string
from .storage import atomic, locked


def output_schema(cls):
    origin, args = get_origin(cls), get_args(cls)
    if origin is tuple:
        return {"type": "array", "items": output_schema(args[0])}
    if args:
        return {"anyOf": [output_schema(v) for v in args]}
    if cls is type(None):
        return {"type": "null"}
    if isinstance(cls, type) and issubclass(cls, Enum):
        return {"type": "string", "enum": [v.value for v in cls]}
    if is_dataclass(cls):
        hints = get_type_hints(cls)
        return {"type": "object", "properties": {f.name: output_schema(hints[f.name]) for f in dc_fields(cls)},
                "required": [f.name for f in dc_fields(cls)], "additionalProperties": False}
    return {"type": {str: "string", bool: "boolean", int: "integer"}[cls]}


def _start_time(pid):
    try:
        # comm can contain spaces and parentheses; fields after the last ')'
        # start at state (field 3). starttime is field 22.
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def _group_alive(group):
    """Observe live process-group members, including children after leader exit."""
    for path in Path("/proc").glob("[0-9]*/stat"):
        try:
            parts = path.read_text().rsplit(")", 1)[1].split()
            if parts[0] != "Z" and int(parts[2]) == group:
                return True
        except (OSError, ValueError, IndexError):
            continue
    return False


def frontend_environment():
    """Only model frontend authentication/settings, never mutation credentials."""
    names = {"PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TZ", "TERM", "TMPDIR", "TEMP", "TMP",
        "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
        "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "CODEX_HOME", "CODEX_CA_CERTIFICATE",
        "OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID"}
    return {name: os.environ[name] for name in names if name in os.environ}


def _host_identity():
    """Actual existing host fingerprint; observation never launches a worker."""
    machine = Path("/etc/machine-id")
    identity = machine.read_bytes() if machine.exists() else platform.node().encode()
    try:
        namespace = os.readlink('/proc/self/ns/pid').encode()
    except OSError:
        namespace = b'unsupported'
    return hashlib.sha256(identity + str(getattr(os, 'getuid', lambda: 'unsupported')()).encode() + namespace).hexdigest()


class CodexExecRuntime:
    """One foreground CLI process per request. No daemon or blind redispatch.

    Local launch/result receipts live outside worker roots. A STARTING receipt
    with no observed child identity is UNKNOWN after a crash. We never retry it.
    Auth/config administration and supported CLI sandbox enforcement are trusted.
    """
    def __init__(self, directory: Path, *, executable="codex", clock=None):
        self.directory = safe_path(directory)
        self.executable = shutil.which(executable) or executable
        self.clock = clock or time.monotonic
        self._live = {}
        self._prepared = {}
        self._mutex = threading.RLock()
        self.host = _host_identity()
        self._capabilities = None
        self.supervisor = Path(__file__).with_name("execution_supervisor.py")

    def capabilities(self):
        if self._capabilities is not None:
            return self._capabilities
        supported, version, reason = False, "UNKNOWN", "Codex CLI capability probe unavailable"
        try:
            version = subprocess.check_output([self.executable, "--version"], stderr=subprocess.DEVNULL, timeout=10, env=frontend_environment()).decode().strip()
            help_text = subprocess.check_output([self.executable, "exec", "--help"], stderr=subprocess.DEVNULL, timeout=10, env=frontend_environment()).decode()
            supported = (os.name == "posix" and Path("/proc/self/stat").exists()
                and all(flag in help_text for flag in ("--json", "--output-schema", "--ephemeral", "--ignore-user-config", "--sandbox")))
            supported = supported and subprocess.check_output([sys.executable, str(self.supervisor), "--probe"],
                stderr=subprocess.DEVNULL, timeout=5, env=frontend_environment()).strip() == b"SUBREAPER_OK"
            reason = "" if supported else "UNSUPPORTED_RUNTIME: required CLI/sandbox/process-observation capabilities missing"
        except (OSError, subprocess.SubprocessError, UnicodeError):
            supported = False
            reason = "UNSUPPORTED_RUNTIME: Codex/supervisor capability probe failed"
        self._capabilities = Capabilities("codex-exec", self.host, version, supported, supported, supported, supported, 4 if supported else 0, reason)
        return self._capabilities

    def _path(self, request_id):
        fingerprint(request_id)
        return self.directory / (request_id + ".json")

    def _read(self, request_id):
        path = self._path(request_id)
        from .personal_read_frame import protected_runtime
        protected = protected_runtime(self.directory)
        if not path.exists():
            return None
        return load_json(path, 32768, protected=protected)

    def _save(self, request_id, record):
        atomic(self._path(request_id), encode(record, 32768))

    @staticmethod
    def _owned_paths(paths):
        from .policy_schema import product_path
        require(type(paths) is tuple and len(paths) <= 32 and all(type(path) is str for path in paths)
                and len(set(paths)) == len(paths), "Bounded owned Worker paths required")
        for path in paths:product_path(path)
        return list(paths)

    def _reap_launched(self, request_id, process):
        """Bound cleanup from the actual Popen identity even if saving failed."""
        try:os.kill(process.pid, signal.SIGTERM)
        except ProcessLookupError:pass
        try:process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            raise ADPError("Worker supervisor stop is unconfirmed") from None
        process.stdout.close()
        with self._mutex:self._live.pop(request_id, None)

    def _observation(self, request_id, record):
        if record is None:
            return RuntimeObservation(request_id, self.host, RuntimeStatus.NOT_STARTED, None, None, "runtime:not-started", 0)
        require(record["host"] == self.host, "Runtime receipt belongs to another host")
        if record["status"] == "PREPARED":record = {**record, "status": RuntimeStatus.NOT_STARTED, "stopped": True}
        result = typed(WorkerResult, record["result"]) if record["result"] is not None else None
        return RuntimeObservation(request_id, self.host, RuntimeStatus(record["status"]), record["context"], result,
                                  "runtime:" + request_id + ":" + digest(record), record["elapsed"], record["request_digest"],
                                  record.get("samples", 0), record.get("payload_bytes", 0), record.get("stopped"))

    def _stop_receipt(self, request_id, record):
        path = self.directory / (request_id + ".stop.json")
        from .personal_read_frame import protected_runtime
        protected = protected_runtime(self.directory)
        if not path.exists():
            return None
        observed = load_json(path, 8192, protected=protected)
        from .schema import fields
        fields(observed, "request_digest pid status stopped cli_exit" + (" diagnostics" if "diagnostics" in observed else "")
            + (" capture" if "capture" in observed else ""))
        if "diagnostics" in observed:
            require(observed["status"] in ("UNKNOWN", "UNSUPPORTED_RUNTIME")
                    and type(observed["diagnostics"]) is list and 1 <= len(observed["diagnostics"]) <= 2
                    and all(type(row) is dict for row in observed["diagnostics"]), "Invalid supervisor diagnostics")
        require(observed["request_digest"] == record["request_digest"] and (observed["pid"] == record["pid"]
                or record["status"] == "STARTING" and record["pid"] is None and "launch_nonce" in record)
                and type(observed["stopped"]) is bool, "Invalid supervisor stop binding")
        require(observed["status"] in ("EXITED", "TIMEOUT", "CANCELLED", "UNSUPPORTED_RUNTIME", "OUTPUT_LIMIT", "UNKNOWN")
                and (observed["cli_exit"] is None or type(observed["cli_exit"]) is int), "Invalid supervisor result facts")
        if "capture" in observed:
            capture = observed["capture"]
            fields(capture, "sha256 bytes samples cli_started launch_nonce domain started_ms stopped_ms"
                + (" workspace" if "workspace" in capture else ""))
            if capture.get("workspace") is not None:
                workspace = capture["workspace"]
                fields(workspace, "source administration revision" + (" outside admitted" if "outside" in workspace else ""))
                for name in ("source", "administration"):fingerprint(capture["workspace"][name])
                from .policy_schema import sha
                sha(capture["workspace"]["revision"])
                if "owned_paths" in record:
                    require(workspace.get("admitted") == record["owned_paths"], "Stopped workspace scope differs from original dispatch")
                    fingerprint(workspace["outside"])
            from .schema import integer
            for name in ("sha256", "domain"):fingerprint(capture[name])
            for name in ("bytes", "samples", "started_ms", "stopped_ms"):integer(capture[name])
            require(type(capture["cli_started"]) is bool and type(observed["pid"]) is int and observed["pid"] > 0
                    and "dispatch_clock" in record and "output_limits" in record
                    and capture["launch_nonce"] == record["launch_nonce"]
                    and capture["domain"] == record["dispatch_clock"]["domain"]
                    and capture["stopped_ms"] >= capture["started_ms"] >= record["dispatch_clock"]["started_ms"]
                    and capture["bytes"] <= record["output_limits"]["payload_bytes"] + 1,
                    "Invalid supervisor output capture binding")
        return observed

    @staticmethod
    def _events(raw):
        context, last_message, complete, runtime_error = None, None, False, False
        for line in raw.splitlines():
            try:event = json.loads(line)
            except (ValueError, UnicodeError, RecursionError):continue
            if type(event) is not dict:continue
            if type(event.get("type")) is not str:continue
            if event.get("type") == "thread.started":
                candidate = event.get("thread_id")
                if type(candidate) is str and 0 < len(candidate) <= 128:context = candidate
            if event.get("type") == "item.completed" and type(event.get("item")) is dict and event["item"].get("type") == "agent_message":
                last_message = event["item"].get("text")
            complete |= event.get("type") == "turn.completed"
            runtime_error |= event.get("type") in {"error", "turn.failed"}
        result = None
        if context and complete and not runtime_error:
            try:
                result = typed(WorkerResult, decode(last_message.encode(), 16384))
                worker_result(result)
            except (ADPError, AttributeError, UnicodeError):pass
        return context, result, complete, runtime_error

    def _captured(self, request_id, record, stop):
        """Recover original supervised output; no dispatch or canonical write."""
        capture = stop["capture"]
        path = safe_path(self.directory / (request_id + ".output"))
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            metadata = os.fstat(descriptor)
            require(stat.S_ISREG(metadata.st_mode) and metadata.st_uid == os.getuid()
                    and metadata.st_nlink == 1 and not metadata.st_mode & 0o077
                    and metadata.st_size == capture["bytes"], "Invalid protected supervised output")
            raw = os.read(descriptor, record["output_limits"]["payload_bytes"] + 2)
        finally:os.close(descriptor)
        require(hashlib.sha256(raw).hexdigest() == capture["sha256"] and len(raw) == capture["bytes"]
                and raw.count(b"\n") == capture["samples"], "Supervised output differs from stopped receipt")
        context, result, _, _ = self._events(raw)
        status = RuntimeStatus.UNKNOWN
        if stop["status"] == "EXITED" and stop["cli_exit"] == 0 and result is not None:
            status = RuntimeStatus.COMPLETED
        elif stop["status"] == "TIMEOUT":status = RuntimeStatus.TIMEOUT
        elif stop["status"] == "CANCELLED":status = RuntimeStatus.CANCELLED
        elif stop["status"] == "UNSUPPORTED_RUNTIME":status = RuntimeStatus.UNSUPPORTED_RUNTIME
        elapsed_ms = capture["stopped_ms"] - record["dispatch_clock"]["started_ms"]
        return {**record, "pid": stop["pid"], "status": status, "context": context,
            "result": data(result) if status == RuntimeStatus.COMPLETED else None,
            "elapsed": elapsed_ms // 1000, "elapsed_ms": elapsed_ms,
            "samples": capture["samples"], "payload_bytes": capture["bytes"], "stopped": True,
            "stop_clock": {"domain": capture["domain"], "observed_ms": capture["stopped_ms"]}}

    def observe(self, request_id, *, _capture=None):
        # Only the personal owning reader asks for immutable receipt operands.
        # Ordinary/signed observations retain their original read semantics.
        identities = None
        if _capture is not None:
            from .personal_storage import runtime_identity
            _capture.clear()
            paths = (self._path(request_id),)
            if (self.directory / (request_id + ".stop.json")).exists():paths += (self.directory / (request_id + ".stop.json"),)
            if (self.directory / (request_id + ".output")).exists():paths += (self.directory / (request_id + ".output"),)
            if all(path.exists() for path in paths):
                identities = tuple(runtime_identity(path) for path in paths)
        record = self._read(request_id)
        stop = None
        if record is not None and "launch_nonce" in record:
            stop = self._stop_receipt(request_id, record)
            if stop is not None and stop["stopped"] and "capture" in stop:
                record = self._captured(request_id, record, stop)
        if record is not None and record["status"] == RuntimeStatus.RUNNING:
            if _start_time(record["pid"]) != record["start_time"]:
                # A process exit without a durable terminal receipt proves no
                # worker result or successful cancellation.
                record = {**record, "status": RuntimeStatus.UNKNOWN}
        if record is not None and record["status"] == "STARTING":
            record = {**record, "status": RuntimeStatus.UNKNOWN}
        if record is not None and record["pid"] is not None:
            stop = self._stop_receipt(request_id, record)
            if stop and stop["stopped"]:
                record = {**record, "stopped": True}
            elif record["status"] != RuntimeStatus.RUNNING:
                record = {**record, "status": RuntimeStatus.UNKNOWN, "stopped": False}
        observed = self._observation(request_id, record)
        if _capture is not None and observed.stopped is True:
            if record["status"] in ("PREPARED", RuntimeStatus.NOT_STARTED) and record["pid"] is None:
                require(identities is not None and paths == (self._path(request_id),), "Native nonlaunch files changed")
                require(record["status"] == "PREPARED" or record.get("nonlaunch") in ("PRELAUNCH_REFUSAL", "NATIVE_EXEC_FAILED"),
                        "Native nonlaunch fact is missing")
            else:
                require(identities is not None and stop is not None and stop["stopped"] is True
                        and type(record["pid"]) is int and record["pid"] > 0 and type(stop["pid"]) is int,
                        "Runtime has no matching supervisor stop")
                require(self.directory / (request_id + ".stop.json") in paths
                        and ("capture" not in stop or self.directory / (request_id + ".output") in paths),
                        "Stopped runtime files changed during observation")
            if observed.status == RuntimeStatus.COMPLETED:
                require(stop["status"] == "EXITED" and type(stop["cli_exit"]) is int and stop["cli_exit"] == 0,
                        "Completed runtime has no matching successful supervisor stop")
            require(identities == tuple(runtime_identity(path) for path in paths),
                    "Runtime receipt changed during observation")
            _capture.update(paths=paths, identities=identities, record=record, stop=stop)
        return observed

    def prepare_dispatch(self, request, dispatch_clock, *, owned_paths=()):
        """Persist positive prelaunch state before the enclosing consumed claim.

        Only this process receives the one-use transient launch capability. A
        restarted reader can settle PREPARED as nonexecution, never relaunch it.
        """
        from .personal_read_frame import forbid_writes
        from .runtime_limits import attempt_remaining
        forbid_writes()
        require(type(request) is WorkerRequest, "Original typed Worker request required")
        admitted = self._owned_paths(owned_paths)
        attempt_remaining(dispatch_clock)
        require(dispatch_clock["kind"] == "WORKER" and dispatch_clock["limit_ms"] <= request.seconds * 1000,
                "Actual Worker dispatch exceeds its original request allowance")
        with locked(self.directory):
            old = self._read(request.id)
            if old is not None:
                require(old["request_digest"] == digest(request) and old.get("dispatch_clock") == dispatch_clock
                        and old.get("owned_paths", []) == admitted,
                        "Prepared physical Worker identity differs")
                return None
            require(len(list(self.directory.glob("*.json"))) < 256, "Runtime receipt capacity exhausted")
            record = {"host": self.host, "request_digest": digest(request), "status": "PREPARED", "pid": None,
                "start_time": None, "context": None, "result": None, "elapsed": 0,
                "dispatch_clock": dict(dispatch_clock), "launch_nonce": secrets.token_hex(32),
                "owned_paths": admitted,
                "output_limits": {"samples": request.samples, "payload_bytes": request.payload_bytes}}
            self._save(request.id, record)
            capability = object()
            self._prepared[request.id] = capability
            return capability

    def discard_prepared(self, request_id):
        """Revoke a transient prelaunch capability without rewriting its proof."""
        from .personal_read_frame import forbid_writes
        forbid_writes()
        fingerprint(request_id)
        with locked(self.directory):self._prepared.pop(request_id, None)

    def dispatch(self, request: WorkerRequest, *, dispatch_clock=None, prepared=None, owned_paths=(), _launch_fence=None):
        from .personal_read_frame import forbid_writes
        forbid_writes()
        require(type(request) is WorkerRequest and 1 <= request.seconds <= 300, "Invalid bounded worker request")
        require(_launch_fence is None or dispatch_clock is not None and prepared is not None,
                "A launch fence requires its original native preparation")
        admitted = self._owned_paths(owned_paths)
        if dispatch_clock is None:
            require(request.deadline is None or type(request.deadline) is int and request.deadline > time.time(),
                    "Worker reservation deadline is absent or expired")
        else:
            from .runtime_limits import attempt_remaining
            from .guard_schema import attempt_clock
            attempt_clock(dispatch_clock)
            require(dispatch_clock["kind"] == "WORKER" and dispatch_clock["limit_ms"] <= request.seconds * 1000,
                    "Actual Worker dispatch exceeds its original request allowance")
        require(request.role in (Role.RESEARCH, Role.DEVELOPER, Role.REVIEWER, Role.FORENSIC), "Coordination records are not worker contexts")
        require(type(request.samples) is int and 0 < request.samples <= 1000 and type(request.payload_bytes) is int
                and 0 < request.payload_bytes <= 1048576, "Invalid worker IO containment")
        fingerprint(request.id)
        string(request.task_id)
        require(type(request.prompt) is str and len(request.prompt.encode()) <= 32768, "Worker input exceeds bounds")
        workspace = safe_path(Path(request.workspace))
        require(workspace.is_dir() and not self.directory.is_relative_to(workspace), "Runtime controls must be outside the worker root")
        with locked(self.directory):
            record = None
            if self._path(request.id).exists():
                existing = self._read(request.id)
                require(existing["request_digest"] == digest(request), "Request ID reused with different input")
                require(dispatch_clock is None or existing.get("dispatch_clock") == dispatch_clock,
                        "A physical Worker cannot replace its original dispatch clock")
                if existing["status"] == "PREPARED" and prepared is not None:
                    require(dispatch_clock == existing.get("dispatch_clock") and dispatch_clock is not None,
                            "Prepared dispatch requires its original actual clock")
                    require(existing.get("owned_paths", []) == admitted, "Prepared dispatch cannot change owned paths")
                    require(self._prepared.pop(request.id, None) is prepared, "Prepared dispatch capability is absent or consumed")
                    record = existing
                else:
                    return self.observe(request.id)
            if not self.capabilities().independent_contexts:
                return RuntimeObservation(request.id, self.host, RuntimeStatus.UNSUPPORTED_RUNTIME, None, None,
                                          "runtime:unsupported", 0)
            if dispatch_clock is not None:attempt_remaining(dispatch_clock)
            require(len(list(self.directory.glob("*.json"))) < 256, "Runtime receipt capacity exhausted")
            schema_path = self.directory / "worker-schema.json"
            if not schema_path.exists():
                atomic(schema_path, encode(output_schema(WorkerResult)))
            record = record or {"host": self.host, "request_digest": digest(request), "status": "PREPARED", "pid": None,
                "start_time": None, "context": None, "result": None, "elapsed": 0}
            if dispatch_clock is not None and "launch_nonce" not in record:
                record["dispatch_clock"] = dict(dispatch_clock)
                record["launch_nonce"] = secrets.token_hex(32)
                record["owned_paths"] = admitted
                record["output_limits"] = {"samples": request.samples, "payload_bytes": request.payload_bytes}
            record["status"] = "STARTING"
            self._save(request.id, record)  # Durable before spawning anything.
            command = [self.executable, "exec", "--ignore-user-config", "--ephemeral", "--json",
                "--sandbox", "workspace-write" if request.role == Role.DEVELOPER else "read-only",
                "-c", 'approval_policy="never"', "-c", "sandbox_workspace_write.network_access=false",
                "-c", 'shell_environment_policy.inherit="core"',
                "-c", 'shell_environment_policy.exclude=["*_TOKEN","*_SECRET","*_PASSWORD","*_KEY","ADP_*","GIT_*","GH_*","GITHUB_*","AWS_*","AZURE_*","GOOGLE_*","SSH_*","HTTP_PROXY","HTTPS_PROXY","ALL_PROXY"]',
                "-c", "sandbox_workspace_write.exclude_tmpdir_env_var=true", "-c", "sandbox_workspace_write.exclude_slash_tmp=true",
                "--output-schema", str(schema_path), "-C", str(workspace), "-"]
            wrapper = [sys.executable, str(self.supervisor), "--receipt", str(self.directory / (request.id + ".stop.json")),
                "--request-digest", digest(request), "--seconds", str(request.seconds)]
            if dispatch_clock is not None:
                wrapper += ["--monotonic-deadline", str((dispatch_clock["started_ms"] + dispatch_clock["limit_ms"]) / 1000)]
                wrapper += ["--output", str(self.directory / (request.id + ".output")), "--output-bytes", str(request.payload_bytes),
                    "--output-samples", str(request.samples), "--launch-nonce", record["launch_nonce"], "--workspace", str(workspace),
                    "--admitted", json.dumps(record.get("owned_paths", []))]
            elif request.deadline is not None:
                wrapper += ["--deadline", str(request.deadline)]
            process = None
            launch_entered = False
            try:
                # A regular bounded input file cannot block on an unread pipe.
                with tempfile.TemporaryFile(dir=self.directory) as source:
                    source.write(request.prompt.encode())
                    source.seek(0)
                    if dispatch_clock is not None:attempt_remaining(dispatch_clock)
                    started = time.monotonic() if dispatch_clock is not None else self.clock()
                    from .execution_supervisor import launch_mask
                    with launch_mask():
                        if _launch_fence is not None:
                            _launch_fence()
                        launch_entered = True
                        process = subprocess.Popen([*wrapper, "--", *command], stdin=source, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, start_new_session=True, env=frontend_environment())
            except BaseException:
                if process is not None:
                    record.update(status=RuntimeStatus.RUNNING, pid=process.pid, start_time=_start_time(process.pid))
                    with self._mutex:self._live[request.id] = (process, request, started)
                    try:
                        self._save(request.id, record)
                    finally:
                        self._reap_launched(request.id, process)
                    raise
                if dispatch_clock is not None and not launch_entered:
                    record.update(status=RuntimeStatus.NOT_STARTED, stopped=True, nonlaunch="PRELAUNCH_REFUSAL")
                    self._save(request.id, record)
                    raise
                if not isinstance(sys.exc_info()[1], OSError):raise
                if dispatch_clock is not None:
                    # Native Popen reports failure to exec and waits for that
                    # child. This is narrower than an arbitrary launch callback.
                    record.update(status=RuntimeStatus.NOT_STARTED, stopped=True, nonlaunch="NATIVE_EXEC_FAILED")
                    self._save(request.id, record)
                    return self._observation(request.id, record)
                record["status"] = RuntimeStatus.UNSUPPORTED_RUNTIME
                self._save(request.id, record)
                return self._observation(request.id, record)
            record.update(status=RuntimeStatus.RUNNING, pid=process.pid, start_time=_start_time(process.pid))
            with self._mutex:
                self._live[request.id] = (process, request, started)
            try:
                self._save(request.id, record)
            except BaseException:
                # A failed receipt write cannot leave an unobserved live child.
                self._reap_launched(request.id, process)
                raise
            return self._observation(request.id, record)

    def wait(self, request_id):
        with self._mutex:
            live = self._live.get(request_id)
        if live is None:
            return self.observe(request_id)
        process, request, started = live
        record = self._read(request_id)
        dispatch_clock = record.get("dispatch_clock")
        output, runtime_error = bytearray(), False
        timed_out = False
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                remaining = request.seconds - ((time.monotonic() if dispatch_clock is not None else self.clock()) - started)
                if dispatch_clock is not None:
                    remaining = min(remaining, (dispatch_clock["started_ms"] + dispatch_clock["limit_ms"]) / 1000 - time.monotonic())
                elif request.deadline is not None:
                    remaining = min(remaining, request.deadline - time.time())
                if remaining <= 0 or not selector.select(min(max(remaining, 0), 1)):
                    if remaining <= 0:
                        timed_out = True
                        self.cancel(request_id)
                        break
                    continue
                block = os.read(process.stdout.fileno(), 65536)
                if not block:
                    break
                output.extend(block)
                if len(output) > request.payload_bytes or output.count(b"\n") > request.samples:
                    runtime_error = True
                    self.cancel(request_id)
                    break
        context, parsed_result, complete, event_error = self._events(bytes(output))
        if context is not None:record["context"] = context
        runtime_error |= event_error
        stopped = process.poll() is not None
        if not stopped:
            try:
                process.wait(timeout=5)
                stopped = True
            except subprocess.TimeoutExpired:
                self.cancel(request_id)
        stop = self._stop_receipt(request_id, record)
        if stop is None or not stop["stopped"]:
            self.cancel(request_id)
            stop = self._stop_receipt(request_id, record)
        stopped = process.poll() is not None and stop is not None and stop["stopped"]
        if dispatch_clock is not None and stopped and "capture" in stop:
            record = self._captured(request_id, record, stop)
            process.stdout.close()
            self._save(request_id, record)
            with self._mutex:self._live.pop(request_id, None)
            return self._observation(request_id, record)
        result = None
        status = RuntimeStatus.TIMEOUT if timed_out and stopped else RuntimeStatus.UNKNOWN
        if stopped and process.returncode == 0 and complete and not runtime_error and record["context"]:
            result = parsed_result
            if result is not None:status = RuntimeStatus.COMPLETED
        if stopped and stop["status"] == "TIMEOUT":
            status = RuntimeStatus.TIMEOUT
        elif stopped and stop["status"] == "UNSUPPORTED_RUNTIME":
            status = RuntimeStatus.UNSUPPORTED_RUNTIME
        elif stopped and not timed_out and (runtime_error and not complete or process.returncode != 0 and record["context"] is None):
            status = RuntimeStatus.UNSUPPORTED_RUNTIME
        elapsed = max(0, (time.monotonic() if dispatch_clock is not None else self.clock()) - started)
        record.update(status=status, result=data(result) if result else None,
                      elapsed=min(301, int(elapsed)), samples=output.count(b"\n"), payload_bytes=len(output), stopped=stopped)
        if dispatch_clock is not None:
            from .runtime_limits import clock_domain
            record["elapsed_ms"] = int(elapsed * 1000)
            record["stop_clock"] = {"domain": clock_domain(), "observed_ms": int(time.monotonic() * 1000)} if stopped else None
        process.stdout.close()
        self._save(request_id, record)
        with self._mutex:
            self._live.pop(request_id, None)
        return self._observation(request_id, record)

    def cancel(self, request_id):
        record = self._read(request_id)
        if record is None:
            return self.observe(request_id)
        with self._mutex:
            live = self._live.get(request_id)
        stop = self._stop_receipt(request_id, record) if record["pid"] is not None else None
        if stop and stop["stopped"] and "capture" in stop:
            if live:
                try:live[0].wait(timeout=2)
                except subprocess.TimeoutExpired:return self._observation(request_id, {**record, "status": RuntimeStatus.UNKNOWN})
                live[0].stdout.close()
                with self._mutex:self._live.pop(request_id, None)
            return self.observe(request_id)
        if stop and stop["stopped"] and record["status"] != RuntimeStatus.RUNNING:
            return self.observe(request_id)  # Existing authentic terminal facts are immutable.
        if record["status"] != RuntimeStatus.RUNNING and not (stop and stop["stopped"]):
            return self.observe(request_id)
        if stop is None or not stop["stopped"]:
            if _start_time(record["pid"]) != record["start_time"]:
                return self._observation(request_id, {**record, "status": RuntimeStatus.UNKNOWN})
            try:
                # The supervisor handles this signal by killing/reaping its
                # entire adopted descendant forest. Never SIGKILL the reaper
                # and then mistake a missing process group for proof of stop.
                os.kill(record["pid"], signal.SIGTERM)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                stop = self._stop_receipt(request_id, record)
                if stop and stop["stopped"]:
                    break
                time.sleep(0.02)
        if stop and stop["stopped"]:
            if live:
                try:
                    live[0].wait(timeout=2)
                except subprocess.TimeoutExpired:
                    return self._observation(request_id, {**record, "status": RuntimeStatus.UNKNOWN})
                live[0].stdout.close()
            record.update(status=RuntimeStatus.CANCELLED, stopped=True)
            self._save(request_id, record)
            with self._mutex:
                self._live.pop(request_id, None)
        else:
            record = {**record, "status": RuntimeStatus.UNKNOWN}
        return self._observation(request_id, record)
