"""Argument-only Git calls with observational defaults and bounded outputs."""
from __future__ import annotations

import os
import re
import selectors
import signal
import subprocess
import time
from pathlib import Path

from .errors import ConfigurationError, GitError
from .runtime_limits import observation_stage, work_span

SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
def git(path: Path, *args: str, input: bytes | None = None,
        limit: int = 8 * 1024 * 1024, _stream=None) -> bytes:
    """Measure which Git operation entered its existing native subprocess path."""
    with work_span("git.native"):
        name = "git.remote" if args and args[0] in ("fetch", "ls-remote", "push", "pull", "clone") else "git.local"
        with work_span(name):
            return _git(path, *args, input=input, limit=limit, _stream=_stream, _measurement=name)


def _git(path: Path, *args: str, input: bytes | None = None,
        limit: int, _stream, _measurement) -> bytes:
    """Finite ordinary Git IO; an owned mutation still needs its stage stop proof.

    Streaming digest consumers retain bounded blocks rather than raw listings.
    A direct-child wait never authenticates the owning stage's whole-tree stop.
    """
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("GIT_"):
            del env[key]
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1")
    argv = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
        "-c", "protocol.ext.allow=never", "-c", "core.attributesFile=/dev/null",
        "-c", "commit.gpgsign=false", "-C", str(path), *args]
    process = None
    deadline = time.monotonic() + 60  # Includes stdin transfer, output and the original child wait.
    try:
        process = subprocess.Popen(argv, stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, umask=0o077,
            start_new_session=True, bufsize=0)
        observation_stage(_measurement + ".started")
        output, sent = bytearray(), 0
        with selectors.DefaultSelector() as selector:
            os.set_blocking(process.stdout.fileno(), False)
            selector.register(process.stdout, selectors.EVENT_READ)
            if input is not None:
                os.set_blocking(process.stdin.fileno(), False)
                if input:selector.register(process.stdin, selectors.EVENT_WRITE)
                else:process.stdin.close()
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise GitError(f"Git {args[0]} timed out")
                ready = selector.select(remaining)
                if not ready:raise GitError(f"Git {args[0]} timed out")
                for event, _ in ready:
                    if event.fileobj is process.stdin:
                        try:sent += os.write(process.stdin.fileno(), memoryview(input)[sent:sent + 65536])
                        except BrokenPipeError:
                            raise GitError(f"Git {args[0]} did not accept its complete input") from None
                        if sent == len(input):
                            selector.unregister(process.stdin);process.stdin.close()
                    else:
                        block = os.read(process.stdout.fileno(), 65536 if _stream is not None else min(65536, limit + 1 - len(output)))
                        if not block:
                            selector.unregister(process.stdout)
                        elif _stream is not None:
                            _stream(block)
                        else:
                            output.extend(block)
                            if len(output) > limit:
                                raise GitError(f"Git {args[0]} output exceeds the permitted size")
        remaining = deadline - time.monotonic()
        if remaining <= 0:raise GitError(f"Git {args[0]} timed out")
        returncode = process.wait(timeout=remaining)
        observation_stage(_measurement + ".exited")
        if returncode:
            raise GitError(f"Git {args[0]} failed; inspect transport/auth or repository health")
        return bytes(output)
    except BaseException as original:
        if process is not None:
            try:
                try:os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:pass
                process.wait(timeout=8)
            except (OSError, subprocess.TimeoutExpired):
                error = GitError("Git cleanup stop is unconfirmed; retain the original owning stage")
                error.stop_unknown = True
                raise error from original
        if isinstance(original, (OSError, subprocess.TimeoutExpired)):
            raise GitError(f"Git {args[0]} unavailable or timed out") from original
        raise
    finally:
        if process is not None:
            for stream in (process.stdin, process.stdout):
                if stream is not None:stream.close()  # Unbuffered pipes; no implicit process wait.


def value(path: Path, *args: str) -> str:
    return git(path, *args).decode("utf-8", "strict").strip()


def optional_config(path: Path, name: str) -> str | None:
    # --get-regexp exits 1 for absence; --list permits an observational lookup.
    entries = value(path, "config", "--null", "--list").split("\0")
    matches = [entry.split("\n", 1)[1] for entry in entries
               if entry.startswith(name.lower() + "\n")]
    return matches[-1] if matches else None


def author(path: Path) -> tuple[str, str]:
    name = optional_config(path, "user.name") or ""
    email = optional_config(path, "user.email") or ""
    return validate_author(name, email)


def validate_author(name: str, email: str) -> tuple[str, str]:
    """The same explicit public/project-safe author for product or canonical Git."""
    if (type(name) is not str or type(email) is not str or not name.strip() or len(name) > 100 or any(ord(c) < 32 for c in name)
            or "<" in name or ">" in name or "/" in name or "\\" in name
            or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", email)
            or email.endswith((".local", ".localhost", ".internal"))):
        raise ConfigurationError("Configure an explicit public/project-safe Git user.name and user.email")
    return name, email
