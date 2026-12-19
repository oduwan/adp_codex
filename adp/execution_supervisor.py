"""Bounded Linux child-subreaper for one documented Codex CLI invocation.

This is an OS lifecycle wrapper, not a Codex protocol. It never exits normally
until every descendant has been killed/reaped, including double-fork/setsid
children adopted by PR_SET_CHILD_SUBREAPER. Missing stop receipt proves nothing.
"""
from __future__ import annotations

import argparse
from collections import deque
from contextlib import contextmanager
import ctypes
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import selectors
import subprocess
import sys
import tempfile
import time

# This file also runs directly, outside package mode.
if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adp.execution_privacy import credential_shaped


@contextmanager
def launch_mask():
    """Let the new supervisor install handlers before pending cancellation."""
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM, signal.SIGINT})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


def diagnostic(error, operation, process):
    """Bounded private stderr evidence; never a Worker event or stop authority.

    Do not format a traceback's source/locals, argv, environment or exception
    chain. In particular Popen's full exception can embed the entire command.
    An OSError filename is retained separately from its strerror.
    """
    def text(value, maximum=256):
        if value is None:
            return None
        value = str(value)
        if credential_shaped(value):
            return '[credential-shaped text withheld]'
        return ''.join(c if 32 <= ord(c) < 127 else '?' for c in value)[:maximum]
    frames, count, frame = deque(maxlen=6), 0, error.__traceback__
    while frame is not None:
        count += 1
        code = frame.tb_frame.f_code
        frames.append({'file': text(code.co_filename, 192),
            'function': text(code.co_name, 64), 'line': frame.tb_lineno})
        frame = frame.tb_next
    return {'type': 'supervisor_diagnostic', 'operation': operation,
        'child_started': process is not None, 'child_pid': process.pid if process is not None else None,
        'exception_type': text(type(error).__name__, 64),
        'message': text(error.strerror if error.strerror is not None else str(error)),
        'errno': error.errno if type(error.errno) is int else None,
        'filename': text(error.filename), 'filename2': text(error.filename2),
        'syscall': None, 'frames': list(frames), 'frames_dropped': max(0, count - 6)}


def emit(payload):
    """Best-effort fallback after containment, including a saturated pipe."""
    blocking = None
    try:
        blocking = os.get_blocking(2)
        os.set_blocking(2, False)
        raw = (json.dumps(payload, sort_keys=True, ensure_ascii=True) + '\n').encode()
        while raw:
            written = os.write(2, raw)
            if written <= 0:
                return False
            raw = raw[written:]
        return True
    except OSError:
        return False
    finally:
        if blocking is not None:
            try:
                os.set_blocking(2, blocking)
            except OSError:
                pass


def enable_subreaper():
    try:
        library = ctypes.CDLL(None, use_errno=True)
        return library.prctl(36, 1, 0, 0, 0) == 0  # PR_SET_CHILD_SUBREAPER
    except (OSError, AttributeError):
        return False


def descendants():
    parents = {}
    # glob's terminal existence check can itself raise ESRCH for a process
    # exiting during enumeration, before the per-entry handler is entered.
    # Enumerate names only; every process-file observation belongs in the try.
    for directory in Path('/proc').iterdir():
        if not directory.name.isascii() or not directory.name.isdecimal():
            continue
        path = directory / 'stat'
        try:
            parts = path.read_text().rsplit(')', 1)[1].split()
            parents[int(path.parent.name)] = int(parts[1])
        except (OSError, ValueError, IndexError):
            continue
    found, previous = {os.getpid()}, set()
    while found != previous:
        previous = set(found)
        found.update(pid for pid, parent in parents.items() if parent in found)
    return found - {os.getpid()}


REAP_SECONDS = 5
WORKSPACE_SECONDS = 3


def terminate_and_reap():
    end = time.monotonic() + REAP_SECONDS
    while time.monotonic() < end:
        # Freeze the current forest before killing. The subreaper preserves
        # ancestry when a parent exits, so detached children remain observable.
        children = descendants()
        for sig in (signal.SIGSTOP, signal.SIGKILL):
            for pid in children:
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return not descendants()  # ECHILD plus empty observed forest.
            except InterruptedError:
                continue
            if pid == 0:
                break
        time.sleep(0.02)
    return False


def receipt(path, payload):
    descriptor, temporary = tempfile.mkstemp(prefix='.supervisor-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w') as output:
            json.dump(payload, output, sort_keys=True)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def workspace_snapshot(root, admitted):
    """Existing owned output, observed after stop under bounded cleanup."""
    process = subprocess.Popen([sys.executable, str(Path(__file__).with_name('execution_containment.py')), str(root), admitted],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        raw, _ = process.communicate(timeout=WORKSPACE_SECONDS)
        if process.returncode == 0 and len(raw) <= 4096:
            value = json.loads(raw)
            if type(value) is dict and set(value) == {'source', 'administration', 'revision', 'outside', 'admitted'}:
                return value
    except (subprocess.TimeoutExpired, ValueError):
        pass
    finally:
        if not terminate_and_reap():
            raise OSError('Workspace cleanup stop unconfirmed')
        process.stdout.close()
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--probe', action='store_true')
    parser.add_argument('--receipt', type=Path)
    parser.add_argument('--request-digest')
    parser.add_argument('--seconds', type=int)
    parser.add_argument('--deadline', type=float)
    parser.add_argument('--monotonic-deadline', type=float)
    parser.add_argument('--http-deadline-evidence', action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--output-bytes', type=int)
    parser.add_argument('--output-samples', type=int)
    parser.add_argument('--launch-nonce')
    parser.add_argument('--workspace', type=Path)
    parser.add_argument('--admitted', default='[]')
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.output is not None and not (type(args.output_bytes) is int and 0 < args.output_bytes <= 2 * 1048576
            and type(args.output_samples) is int and 0 < args.output_samples <= 1000):
        parser.error('A bounded output capture is required')
    supported = enable_subreaper()
    if args.probe:
        print('SUBREAPER_OK' if supported else 'UNSUPPORTED')
        return 0 if supported else 78
    stopping = []
    def cancelled(number, frame):
        stopping.append(number)
    signal.signal(signal.SIGTERM, cancelled)
    signal.signal(signal.SIGINT, cancelled)
    # Network parents mask cancellation across Popen so an early deadline
    # cannot kill Python before these handlers exist. Deliver any pending
    # cancellation now, before launching the requested child.
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM, signal.SIGINT})
    end = time.monotonic() + args.seconds
    if args.deadline is not None:
        end = min(end, time.monotonic() + args.deadline - time.time())
    if args.monotonic_deadline is not None:
        if not math.isfinite(args.monotonic_deadline):
            parser.error('A finite monotonic deadline is required')
        end = min(end, args.monotonic_deadline)
    process, code, status = None, None, 'UNSUPPORTED_RUNTIME'
    output, selector = bytearray(), None
    http_observation = args.http_deadline_evidence and os.environ.get("ADP_HTTP_OBSERVATION") == "1"
    http_client_entered, http_response_received, http_prelude = False, False, http_observation
    started_ms = int(time.monotonic() * 1000)
    deadline_observed = None
    def expired():
        nonlocal deadline_observed
        now = time.monotonic()
        if now < end:
            return False
        if args.http_deadline_evidence and end == args.monotonic_deadline:
            deadline_observed = now
        return True

    def collect():
        nonlocal http_client_entered, http_response_received, http_prelude
        if selector is None:
            return True
        for event, _ in selector.select(0):
            block = os.read(event.fileobj.fileno(), min(65536, args.output_bytes + 1 - len(output)))
            if not block:
                selector.unregister(event.fileobj)
                continue
            if http_prelude:
                # The child emits at most two fixed single bytes before JSON.
                # Preserve the original output and its exact response budget.
                if not http_client_entered and block.startswith(b"\x01"):
                    http_client_entered = True
                    block = block[1:]
                if http_client_entered and not http_response_received and block.startswith(b"\x02"):
                    http_response_received = True
                    block = block[1:]
                if block:
                    http_prelude = False
            output.extend(block)
            if len(output) > args.output_bytes or output.count(b'\n') > args.output_samples:
                return False
        return True
    diagnostics, receipt_failed, operation = [], False, 'child_start'
    try:
        if stopping:
            status = 'CANCELLED'
        elif supported:
            if expired():
                status = 'TIMEOUT'
            else:
                command = args.command[1:] if args.command[:1] == ['--'] else args.command
                process = subprocess.Popen(command, **({"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT}
                    if args.output is not None else {}))
                if args.output is not None:
                    selector = selectors.DefaultSelector()
                    selector.register(process.stdout, selectors.EVENT_READ)
                status = 'UNKNOWN'
                while True:
                    operation = 'child_poll'
                    if not collect():
                        status = 'OUTPUT_LIMIT'
                        break
                    code = process.poll()
                    if code is not None:
                        status = 'EXITED'
                        break
                    if stopping:
                        status = 'TIMEOUT' if expired() else 'CANCELLED'
                        break
                    operation = 'descendant_observation'
                    if expired() or len(descendants()) > 128:
                        status = 'TIMEOUT'
                        break
                    operation = 'monitor_wait'
                    time.sleep(0.02)
    except OSError as error:
        diagnostics.append(diagnostic(error, operation, process))  # Before cleanup.
        status = 'UNSUPPORTED_RUNTIME' if process is None else 'UNKNOWN'
    finally:
        stopped = False
        try:
            stopped = terminate_and_reap()
        except OSError as error:
            status = 'UNKNOWN'
            diagnostics.append(diagnostic(error, 'terminate_and_reap', process))
        if stopped and process is not None and process.returncode is None:
            # waitpid in terminate_and_reap already consumed its status.
            process.returncode = -signal.SIGKILL
        try:
            payload = {'request_digest':args.request_digest, 'pid':os.getpid(),
                'status':status if stopped else 'UNKNOWN', 'stopped':stopped, 'cli_exit':code}
            if stopped and deadline_observed is not None:
                payload['monotonic_deadline_observed'] = deadline_observed
            if args.output is not None:
                # The adopted forest is stopped before draining the finite pipe.
                # No reader or child can keep this bounded collection alive.
                if stopped and status != 'OUTPUT_LIMIT':
                    for _ in range(args.output_bytes // 65536 + 3):
                        if selector is None or not selector.get_map():break
                        if not collect():
                            payload['status'] = 'OUTPUT_LIMIT'
                            break
                    if selector is not None and selector.get_map():payload['status'] = 'UNKNOWN'
                if selector is not None:
                    selector.close()
                    process.stdout.close()
                from adp.runtime_limits import clock_domain
                from adp.storage import atomic
                atomic(args.output, bytes(output))
                payload['capture'] = {'sha256': hashlib.sha256(output).hexdigest(),
                    'bytes': len(output), 'samples': output.count(b'\n'), 'cli_started': process is not None, 'launch_nonce': args.launch_nonce,
                    'domain': clock_domain(), 'started_ms': started_ms, 'stopped_ms': int(time.monotonic() * 1000)}
                if http_client_entered:
                    payload['capture']['http_client_entered'] = True
                if http_response_received:
                    payload['capture']['http_response_received'] = True
                if stopped and args.workspace is not None:
                    payload['capture']['workspace'] = workspace_snapshot(args.workspace, args.admitted)
            if diagnostics:
                payload['diagnostics'] = diagnostics
            receipt(args.receipt, payload)
        except OSError as error:
            diagnostics.append(diagnostic(error, 'receipt_write', process))
            receipt_failed = True
        for cause in diagnostics:
            emit(cause)  # No logging sink can delay the stop/reap duty.
    if not stopped or receipt_failed:
        return 125
    return (code if status == 'EXITED' and code is not None else 124 if status == 'TIMEOUT' else 78 if status == 'UNSUPPORTED_RUNTIME' else 125)


if __name__ == '__main__':
    raise SystemExit(main())
