"""One local canonical bare Git ref, exact native CAS and existing M1 semantics."""
from __future__ import annotations

import copy
import hashlib
import os
import secrets
import stat
import threading
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from .config import load_json, safe_path
from .errors import ADPError, AuthorityError, CanonicalPermissionError, Conflict, GitError
from .git import SHA, git, validate_author
from .schema import (KEY, MAX_ASSIGNMENTS, MAX_JSON, MAX_OWNER_ID, MAX_RESULT, MAX_TASKS, bundle, decode,
                     encode, fields, key, require, result_schema, string)
from .storage import (atomic, clear_slot, interrupted_slot, locked, lock_held,
                      lock_identity, mkdir_private, observing, require_creation_access, setup_lock_info,
                      sync_directory)
from .runtime_limits import measured

_UNREVIEWED_CHECKPOINT = object()


def require_coordination_paths(directory: Path, store: Path, control: Path, inbox: Path, *,
                               setup_ref: str | None = None,
                               setup_memory: Callable[[], Memory] | None = None) -> dict | None:
    """Check paths cheaply. For a retained setup also qualify any existing M1 state."""
    read_only = False
    for path in (directory, store, control, inbox):
        safe_path(path)
        if path.exists():
            info = path.stat()
            if not (stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                    and not info.st_mode & (0o077 if path == control else 0o022)):
                raise CanonicalPermissionError("Use owned protected canonical directories")
            if setup_ref is None:
                continue
            if info.st_mode & 0o500 != 0o500:
                raise PermissionError("Setup needs to read and search its coordination directories")
            if path == control:
                # Initialization and pending recovery always need control writes.
                writing = (not store.exists() or not safe_path(control / "owner.json").is_file()
                           or safe_path(control / "pending.json").exists())
                lock = setup_lock_info(control, writing=writing)
                if writing:
                    require_creation_access(info)
                elif lock and not lock.st_mode & 0o400:
                    raise PermissionError("Observation needs a readable coordination lock")
                elif not info.st_mode & 0o200 or (lock and not lock.st_mode & 0o200):
                    read_only = True
            if path == store and not info.st_mode & 0o200:
                # Native init writes at the store root. An existing ref or pending
                # transaction goes through the original M1 reader instead.
                if not any(safe_path(p).is_file() for p in (store / setup_ref, store / "packed-refs",
                                                          control / "pending.json")):
                    require_creation_access(info)
    # Also applies to an interrupted, refs-empty initialization. Never let
    # native init/config/object writes follow an existing foreign store.
    for name in ("commondir", "objects/info/alternates", "objects/info/http-alternates"):
        path = safe_path(store / name)
        require(not path.exists() and not path.is_symlink(), "Canonical objects must belong to this single store")
    if read_only:
        require(setup_memory is not None, "Verify the original child claim")
    if setup_memory is not None and any(path.exists() for path in (store, control, inbox)):
        observed = setup_memory().inspect(initial_only=True)
        require(observed["health"] in ("UNINITIALIZED", "RECOVERY_REQUIRED", "SYNCED"),
                "Original child claim is unavailable")
        # claim() persists owner.json before committing the first owner.
        if read_only and not (observed["health"] == "SYNCED" and observed["local_owner"]):
            raise PermissionError("Read-only setup requires the committed first local claim")
        return observed


class Memory:
    """The namespace owns one store/ref; credentials and deliveries stay local.

    No product checkout, mirror, remote authority or old-format adoption is used.
    Canonical writes require the existing EX lock and exact expected-old Git CAS.
    """

    def __init__(self, directory: Path, repository_id: str, *, ref: str, author: tuple[str, str]):
        self.directory = safe_path(directory)
        string(repository_id)
        self.repository_id = repository_id
        string(ref)
        require(ref.startswith("refs/heads/"), "Select an explicit local canonical heads ref")
        ancestor = next(p for p in (self.directory, *self.directory.parents) if p.is_dir())
        git(ancestor, "check-ref-format", ref)
        self.ref = ref
        require(type(author) is tuple and len(author) == 2, "Explicit approved Git author required")
        self.author = validate_author(*author)
        self.store = safe_path(self.directory / "coordination.git")
        self.control = safe_path(self.directory / "control")
        self.inbox = safe_path(self.directory / "inbox")
        self._owned_directories()
        self._view = ContextVar("adp_m1_owning_view", default=None)

    def _view_identity(self):
        return (os.getpid(), threading.get_ident(), self.directory, self.store, self.control, self.inbox,
                self.ref, self.repository_id, self.author,
                tuple((p.stat().st_dev, p.stat().st_ino) if p.exists() else None for p in (self.store, self.control)))

    def _write_git(self, *args, input=None, limit=8 * 1024 * 1024):
        return git(safe_path(self.store), "--git-dir=" + str(self.store), "--no-replace-objects", "-c", "user.name=" + self.author[0],
                   "-c", "user.email=" + self.author[1], *args, input=input, limit=limit)

    def _owned_directories(self):
        require_coordination_paths(self.directory, self.store, self.control, self.inbox)

    def _qualify_store(self):
        self._owned_directories()
        self._configuration()
        require(self._write_git("rev-parse", "--is-bare-repository", "--show-object-format",
                    "--path-format=absolute", "--git-common-dir").splitlines() ==
                [b"true", b"sha1", os.fsencode(self.store)], "One explicit local bare SHA1 object store is required")

    def _configuration(self, *, incomplete=False):
        # An incomplete init may not yet be a usable repository. Once usable,
        # inspect effective settings, including inherited/includes configuration.
        path = safe_path(self.store / "config")
        if not incomplete or path.exists():
            raw = self._write_git("config", *(("--file", str(path)) if incomplete else ()),
                                  "--includes", "--null", "--list", limit=MAX_JSON)
            require(not any(b"partialclone" in row.lower().partition(b"\n")[0]
                            or row.lower().partition(b"\n")[0].endswith(b".promisor") for row in raw.split(b"\0")),
                    "Local canonical objects cannot use promised or partial-clone fetches")

    def _pristine(self):
        # No committed/issued owner or delivery may be reset as initialization.
        # These are refusal checks, never an old-format reader or conversion.
        if any((self.directory / name).exists() for name in (".git", "state.json", "coordination", "memory")):
            return False
        if self.control.exists():
            from .storage import temporary_slot
            allowed = {"lock", "conductor-invocation.lock", temporary_slot(self.control / "pending.json").name}
            if any(p.name not in allowed for p in self.control.iterdir()):
                return False
        return not self.inbox.exists() or not any(self.inbox.iterdir())

    def _no_refs(self):
        if (self.store / "packed-refs").exists():
            return False
        refs = self.store / "refs"
        return not refs.exists() or not any(p.is_symlink() or not p.is_dir() for p in refs.rglob("*"))

    def _head(self):
        # A broken symbolic ref may be absent from for-each-ref. Reject its
        # actual loose representation as well as ordinary resolved symrefs.
        path = safe_path(self.store / self.ref)
        if path.exists():
            require(path.is_file() and path.stat().st_size <= MAX_JSON, "Invalid canonical ref file")
            require(not path.read_bytes().startswith(b"ref:"), "Canonical ref must be direct, never symbolic")
        raw = self._write_git("for-each-ref", "--format=%(refname)%00%(objectname)%00%(symref)", limit=MAX_JSON)
        if not raw:
            return None
        lines = raw.decode("utf-8", "strict").splitlines()
        require(len(lines) == 1, "Ambiguous canonical ref")
        name, oid, symbolic = lines[0].split("\0")
        require(name == self.ref and SHA.fullmatch(oid) and not symbolic, "Invalid or symbolic canonical ref")
        return oid

    def _objects(self, expected, *, _seen=None):
        """One bounded reader for actual commit/tree/blob bytes in this store."""
        require(1 <= len(expected) <= MAX_TASKS + 1, "Invalid canonical object read bound")
        require(all(SHA.fullmatch(oid) and kind in ("commit", "tree", "blob") for oid, kind in expected.items()),
                "Invalid canonical object identity/type")
        raw = self._write_git("cat-file", "--batch", input=("\n".join(expected) + "\n").encode("ascii"),
                              limit=len(expected) * (MAX_JSON + 256))
        cursor, result = 0, {}
        for oid, kind in expected.items():
            end = raw.find(b"\n", cursor)
            require(end >= cursor, "Truncated canonical object header")
            header = raw[cursor:end].decode("ascii", "strict").split()
            require(len(header) == 3 and header[:2] == [oid, kind] and header[2].isdigit()
                    and 0 <= int(header[2]) <= MAX_JSON, "Missing, malformed or oversized canonical object")
            size = int(header[2]); cursor = end + 1
            body = raw[cursor:cursor + size]
            require(len(body) == size and raw[cursor + size:cursor + size + 1] == b"\n", "Truncated canonical object")
            hashed = (hashlib.sha1 if len(oid) == 40 else hashlib.sha256)(
                kind.encode() + b" " + str(size).encode() + b"\0" + body).hexdigest()
            require(hashed == oid, "Canonical object bytes differ from immutable identity")
            result[oid] = body; cursor += size + 1
        require(cursor == len(raw), "Unexpected canonical object output")
        if _seen is not None:
            _seen.update(expected)
        return result

    def _commit(self, checkpoint, *, _seen=None):
        raw = self._objects({checkpoint: "commit"}, _seen=_seen)[checkpoint]
        lines = raw.partition(b"\n\n")[0].splitlines()
        require(lines and lines[0].startswith(b"tree "), "Malformed canonical commit")
        tree = lines[0][5:].decode("ascii", "strict")
        parents = [line[7:].decode("ascii", "strict") for line in lines[1:] if line.startswith(b"parent ")]
        require(SHA.fullmatch(tree) and len(parents) <= 1 and all(SHA.fullmatch(p) for p in parents),
                "Canonical checkpoints require one exact parent")
        return tree, parents

    def _tree(self, oid, *, _seen=None):
        raw = self._objects({oid: "tree"}, _seen=_seen)[oid]
        position, entries = 0, {}
        while position < len(raw):
            end = raw.find(b"\0", position)
            require(end >= position and end + 21 <= len(raw), "Malformed canonical tree")
            metadata = raw[position:end].split(b" ")
            require(len(metadata) == 2 and metadata[0] in (b"100644", b"40000"), "Canonical tree contains a special entry")
            mode, encoded = metadata
            name = encoded.decode("ascii", "strict")
            require(name not in entries, "Duplicate canonical tree entry")
            identifier = raw[end + 1:end + 21].hex()
            require(identifier != "0" * 40, "Invalid canonical tree edge")
            entries[name] = (mode, identifier)
            position = end + 21
        ordered = sorted(entries, key=lambda name: name.encode() + (b"/" if entries[name][0] == b"40000" else b""))
        require(raw == b"".join(entries[name][0] + b" " + name.encode() + b"\0" + bytes.fromhex(entries[name][1]) for name in ordered),
                "Noncanonical tree ordering")
        return entries

    def _read_ref(self, checkpoint, *, _metadata=None):
        seen = {}
        tree, parents = self._commit(checkpoint, _seen=seen)
        root = self._tree(tree, _seen=seen)
        require(set(root) in ({"state.json"}, {"state.json", "tasks"}) and root["state.json"][0] == b"100644",
                "Unsupported canonical tree layout; old storage formats are not adopted")
        blobs = {"state.json": root["state.json"][1]}
        if "tasks" in root:
            require(root["tasks"][0] == b"40000", "Invalid canonical tasks tree")
            entries = self._tree(root["tasks"][1], _seen=seen)
            require(1 <= len(entries) <= MAX_TASKS, "Invalid canonical task count")
            for name, (mode, identifier) in entries.items():
                require(name.endswith(".json") and KEY.fullmatch(name[:-5]) and mode == b"100644",
                        "Invalid canonical task path/type")
                blobs["tasks/" + name] = identifier
        values = self._objects({oid: "blob" for oid in blobs.values()}, _seen=seen)
        state = decode(values[blobs["state.json"]])
        tasks = {name[6:-5]: decode(values[oid]) for name, oid in blobs.items() if name != "state.json"}
        bundle(state, tasks, self.repository_id)
        if _metadata is not None:
            _metadata.update(blobs=blobs, objects=seen, parents=parents)
        return state, tasks

    def _local(self, head=None):
        head = self._head() if head is None else head
        require(head is not None, "Canonical memory is uninitialized")
        metadata = {}
        state, tasks = self._read_ref(head, _metadata=metadata)
        view = self._view.get()
        if view is not None and not view["invalid"] and not view["transition"]:
            view["blobs"] = metadata["blobs"]
        return head, state, tasks

    def _view_boundary(self, snapshot):
        with observing(self.control) as available:
            require(available, "Canonical writer active; owning observation unavailable")
            require(not (self.control / "pending.json").exists(), "An interrupted checkpoint requires explicit recover")
            require(self._head() == snapshot["checkpoint"], "Owning canonical checkpoint changed")
            result = copy.deepcopy(snapshot)
            result.update(local_owner=self._owns(snapshot["state"]["owner"]), inbox_count=len(self._inbox()))
            require(result["local_owner"] == snapshot["local_owner"], "Owning credential changed")
            return result

    @measured("memory.inspect")
    def inspect(self, *, initial_only=False):
        """Observe without recovery. initial_only also verifies any unfinished setup transaction."""
        try:
            with observing(self.control) as available:
                if not available:
                    result = {"health": "OBSERVATION_UNAVAILABLE", "checkpoint": None, "owner": None,
                              "observation_scope": "CANONICAL_WRITER_ACTIVE", "foreground": "UNKNOWN"}
                else:
                    result = self._inspect(initial_only=initial_only)
            view = self._view.get()
            if view is not None and not view["transition"] and view["snapshot"] is not None:
                old = view["snapshot"]
                if result.get("checkpoint") != old["checkpoint"] or result["health"] != "SYNCED" or result.get("local_owner") != old["local_owner"]:
                    view["invalid"] = True
            return result
        except BaseException:
            if self._view.get() is not None and not self._view.get()["transition"]:
                self._view.get()["invalid"] = True
            raise

    def _inspect(self, *, initial_only=False):
        self._owned_directories()
        if not self.store.exists():
            require(not (self.control / "pending.json").exists(), "Canonical store missing for pending checkpoint")
            require(self._pristine(), "Unsupported existing namespace; use fresh current storage")
            return {"health": "UNINITIALIZED", "checkpoint": None, "owner": None}
        if self._pristine() and self._no_refs():
            self._configuration(incomplete=True)
            return {"health": "UNINITIALIZED", "checkpoint": None, "owner": None}
        self._qualify_store()
        head = self._head()
        pending = self._recovery_document()
        if pending is not None and initial_only:
            # A pristine committed head can still have a pending handoff.
            # Qualify both sides once, under the same observation as the ref.
            self._journal_fence(pending, None, None)
            require(head in (pending["base"], pending["candidate"]), "Canonical ref conflicts with pending checkpoint")
            previous, candidate, tasks, _ = self._pending_states(pending)
            self.require_initial_setup(candidate, previous)
            candidate_owned = self._owns(candidate["owner"])
            require(previous is None or candidate_owned, "Recovery requires the original local owner credential")
            state = candidate if head == pending["candidate"] else previous
            local_owner = head == pending["candidate"] and candidate_owned
        elif head is None:
            require(pending is not None and pending["base"] is None, "Canonical ref is missing; initialize a fresh namespace explicitly")
            self._read_ref(pending["candidate"])
        else:
            head, state, tasks = self._local(head)
            if pending is not None:
                self._pending_states(pending)
                require(head in (pending["base"], pending["candidate"]), "Canonical ref conflicts with pending checkpoint")
            local_owner = self._owns(state["owner"])
            if initial_only:
                self.require_initial_setup(state)
                require(state["owner"] is None or local_owner, "Original child claim is not local")
        slots = self._recovery_slots(tasks) if head is not None else []
        inbox_count = len(self._inbox(slots=slots)) if head is not None or initial_only else 0
        if initial_only:
            require(not inbox_count and not slots, "Initial setup cannot have inbox work")
            if not local_owner and (pending is None or pending["base"] is None):
                self._initial_credential()
        if head is None:
            return {"health": "RECOVERY_REQUIRED", "checkpoint": None, "owner": None,
                    "recovery_journal": hashlib.sha256(encode(pending)).hexdigest(), "recovery_slots": []}
        return {"health": "RECOVERY_REQUIRED" if pending is not None or slots else "SYNCED", "checkpoint": head,
                "state": state, "tasks": tasks, "local_owner": local_owner,
                "inbox_count": inbox_count, "recovery_slots": [str(p.relative_to(self.directory)) for p in slots],
                "recovery_journal": hashlib.sha256(encode(pending)).hexdigest() if pending is not None else None}

    @staticmethod
    def _directory(path):
        """Durably create only missing directories, with ordinary existing primitives."""
        safe_path(path)
        if path.exists():
            require(path.is_dir(), "Canonical directory is not a directory")
            return
        Memory._directory(path.parent)
        mkdir_private(path)
        sync_directory(path.parent)

    @staticmethod
    def _sync_file(path):
        descriptor = os.open(safe_path(path), os.O_RDONLY | os.O_NOFOLLOW)
        try:
            require(stat.S_ISREG(os.fstat(descriptor).st_mode), "Canonical durability requires a regular file")
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def _sync_objects(self, identifiers):
        directories, packed = {self.store / "objects"}, False
        for oid in identifiers:
            path = safe_path(self.store / "objects" / oid[:2] / oid[2:])
            if path.exists():
                self._sync_file(path)
                directories.add(path.parent)
            else:
                packed = True
        if packed:
            directory = safe_path(self.store / "objects/pack")
            files = list(directory.glob("*.pack")) + list(directory.glob("*.idx"))
            require(files, "Candidate object durability is unavailable")
            for path in files:
                self._sync_file(path)
            directories.add(directory)
        for path in directories:
            sync_directory(path)
        sync_directory(self.store)

    def _sync_ref(self):
        path = self.store / self.ref
        self._sync_file(path)
        for parent in path.parents:
            sync_directory(parent)
            if parent == self.directory:
                break

    def initialize(self, *, authorized=False, initial_only=False):
        from .personal_read_frame import forbid_writes
        forbid_writes()
        if not authorized:
            raise AuthorityError("Initialization requires explicit memory-write authorization")
        # Classify existing data without creating controls in an old namespace.
        existing = self.inspect()
        require(existing["health"] != "RECOVERY_REQUIRED", "Recover the original pending checkpoint")
        if existing["health"] == "SYNCED":
            require(not initial_only, "Initial-only setup requires a new namespace")
            return existing
        require(existing["health"] == "UNINITIALIZED" and self._pristine(), "Fresh canonical namespace required")
        self._directory(self.directory)
        self._directory(self.control)
        with locked(self.control):
            require(not (self.control / "pending.json").exists(), "Recover the exact pending initialization; do not replace it")
            if not self._no_refs():
                require(not initial_only, "Initial-only setup requires a new namespace")
                return self.inspect()
            require(self._pristine(), "Initialization subject changed")
            self._directory(self.inbox)
            self._directory(self.store)
            # Native explicit modes override ordinary umasks and inherited sharing.
            # Canonical storage does not consume product/user repository templates.
            git(self.directory, "init", "--bare", "--object-format=sha1", "--shared=0600", "--template=",
                "--initial-branch=" + self.ref.removeprefix("refs/heads/"), str(self.store))
            for name, setting in (("core.fsyncObjectFiles", "true"), ("gc.auto", "0"), ("maintenance.auto", "false")):
                self._write_git("config", name, setting)
            for name in ("config", "HEAD"):
                self._sync_file(self.store / name)
            sync_directory(self.store); sync_directory(self.directory)
            self._qualify_store()  # Effective config and actual store before any object operation.
            state = self._initial_state()
            candidate, state, _, _ = self._candidate(None, state, {}, {}, {})
            pending = {"base": None, "candidate": candidate, "purpose": None}
            atomic(self.control / "pending.json", encode(pending))
            self._finish(pending, None, state)
            return self.inspect()

    def _initial_state(self):
        return {"schema_version": 3, "repository_id": self.repository_id, "revision": 1, "generation": 0,
                     "owner": None, "task_keys": [], "assignment_sequence": 0,
                     "progress_guard": {"schema_version": 1, "requirements": {}, "task_epochs": {}},
                     "execution": {"schema_version": 3, "repository_id": self.repository_id, "tasks": {}, "actions": {},
                                   "publications": {}, "product_flows": {}, "track": None, "lifecycles": {}, "ticket_effects": {}}}

    def require_initial_setup(self, current, previous=None):
        """Only initialization and the first claim belong to interrupted setup."""
        initial = self._initial_state()
        require((previous is None or previous == initial) and
                (current == initial or current["owner"] is not None and
                 current == {**initial, "revision": 2, "generation": 1, "owner": current["owner"]}),
                "Only original pristine setup can recover here")

    def _start(self, *, owned=True):
        from .personal_read_frame import forbid_writes
        forbid_writes()
        require(lock_held(self.control), "Canonical transaction lock is required")
        require(not (self.control / "pending.json").exists(), "An interrupted checkpoint requires explicit recover")
        view = self._owning_view()
        if view is not None and view["snapshot"] is not None:
            require(not view["transition"], "Canonical transition is not a readable owning subject")
            actual = self._view_boundary(view["snapshot"])
            head, state, tasks = actual["checkpoint"], actual["state"], actual["tasks"]
        else:
            observed = self.inspect()
            require(observed["health"] == "SYNCED", "Canonical memory requires initialization or exact recovery")
            head, state, tasks = observed["checkpoint"], observed["state"], observed["tasks"]
            if view is not None:
                view["snapshot"] = self._snapshot(head, state, tasks)
        if owned:
            self._owner(state)
        if view is not None:
            view["lock"] = lock_identity(self.control)
        return head, copy.deepcopy(state), copy.deepcopy(tasks)

    def _snapshot(self, head, state, tasks):
        return {"health": "SYNCED", "checkpoint": head, "state": copy.deepcopy(state), "tasks": copy.deepcopy(tasks),
                "local_owner": self._owns(state["owner"]), "inbox_count": len(self._inbox()), "recovery_slots": [], "recovery_journal": None}

    def _candidate(self, base, state, tasks, old_tasks, old_blobs):
        bundle(state, tasks, self.repository_id)
        blobs = {}
        for name, data in (("state.json", state), *(("tasks/" + k + ".json", v) for k, v in tasks.items())):
            if name != "state.json" and old_tasks.get(name[6:-5]) == data and name in old_blobs:
                blobs[name] = old_blobs[name]
            else:
                blobs[name] = self._write_git("hash-object", "-w", "--stdin", input=encode(data)).decode().strip()
        entries = [f"100644 blob {blobs['state.json']}\tstate.json\n"]
        if tasks:
            body = "".join(f"100644 blob {blobs['tasks/' + k + '.json']}\t{k}.json\n" for k in sorted(tasks))
            tree = self._write_git("mktree", input=body.encode()).decode().strip()
            entries.append(f"040000 tree {tree}\ttasks\n")
        tree = self._write_git("mktree", input="".join(entries).encode()).decode().strip()
        candidate = self._write_git("commit-tree", tree, *(("-p", base) if base else ()),
            "-m", "Checkpoint coordination revision " + str(state["revision"])).decode().strip()
        metadata = {}
        actual_state, actual_tasks = self._read_ref(candidate, _metadata=metadata)
        require((actual_state, actual_tasks) == (state, tasks), "Candidate bundle differs")
        require(metadata["parents"] == ([base] if base else []), "Candidate parent differs from exact base")
        self._sync_objects(metadata["objects"])
        return candidate, actual_state, actual_tasks, metadata["blobs"]

    def _checkpoint(self, head, state, tasks, *, _fence=None, _purpose=None, _admission_check=None):
        from .personal_read_frame import forbid_writes
        forbid_writes()
        view = self._view.get()
        try:
            require(lock_held(self.control) and self._head() == head, "Checkpoint expected-old ref changed")
            require(not (self.control / "pending.json").exists(), "Existing checkpoint must be recovered first")
            if _fence is not None:
                _fence()
                require(self._head() == head, "Checkpoint changed during original authority fence")
            qualified = self._owning_view()
            if qualified is not None and qualified["snapshot"] is not None:
                require(not qualified["transition"] and qualified["snapshot"]["checkpoint"] == head, "Checkpoint owning subject changed")
                previous, old_tasks = qualified["snapshot"]["state"], qualified["snapshot"]["tasks"]
                old_blobs = qualified["blobs"]
            else:
                metadata = {}
                previous, old_tasks = self._read_ref(head, _metadata=metadata)
                old_blobs = metadata["blobs"]
            self._lineage(previous, state)
            require(state["revision"] == previous["revision"], "Checkpoint revision changed before commit")
            state["revision"] += 1
            state["task_keys"] = sorted(tasks)
            epochs = state["progress_guard"]["task_epochs"]
            state["progress_guard"]["task_epochs"] = {k: epochs.get(k, state["revision"]) for k in tasks}
            if _purpose is not None:
                self._journal_purpose(_purpose)
                require(callable(_fence), "Exact-purpose checkpoint requires live authority")
            candidate, actual_state, actual_tasks, blobs = self._candidate(head, state, tasks, old_tasks, old_blobs)
            pending = {"base": head, "candidate": candidate, "purpose": copy.deepcopy(_purpose)}
            if _fence is not None:
                _fence()
            # Candidate Git objects alone admit nothing. Once the protected
            # pending transaction is recorded, recovery may finish the exact
            # admission. Its native launch still needs current authority.
            if _admission_check is not None and not _admission_check():
                return None
            if qualified is not None:
                qualified["transition"] = True
            try:
                atomic(self.control / "pending.json", encode(pending))
                self._finish(pending, previous, actual_state, _fence=_fence, _purpose=_purpose)
                actual = self._view_boundary(self._snapshot(candidate, actual_state, actual_tasks))
                if qualified is not None:
                    qualified["snapshot"], qualified["blobs"] = copy.deepcopy(actual), blobs
                    qualified["invalid"] = (state["owner"], state["generation"]) != (previous["owner"], previous["generation"])
                return actual
            finally:
                if qualified is not None:
                    qualified["transition"] = False
        except BaseException:
            if view is not None:
                view["invalid"] = True
            raise

    def _recovery_document(self):
        path = self.control / "pending.json"
        if not path.exists():
            return None
        pending = load_json(path, MAX_JSON, protected=True)
        fields(pending, "base candidate purpose")
        require(pending["base"] is None or type(pending["base"]) is str and SHA.fullmatch(pending["base"]), "Invalid recovery base")
        require(type(pending["candidate"]) is str and SHA.fullmatch(pending["candidate"]), "Invalid recovery candidate")
        if pending["purpose"] is not None:
            self._journal_purpose(pending["purpose"])
        return pending

    @staticmethod
    def _journal_fence(pending, purpose, fence, before_effects=None, *, recovering=False):
        require(pending["purpose"] == purpose, "Original recovery purpose changed")
        if purpose is not None:
            Memory._journal_purpose(purpose)
            require(callable(fence) and (not recovering or callable(before_effects)),
                    "Use separately approved exact-purpose recovery; ordinary recovery is refused")

    def _pending_states(self, pending):
        metadata = {}
        candidate_state, tasks = self._read_ref(pending["candidate"], _metadata=metadata)
        require(metadata["parents"] == ([pending["base"]] if pending["base"] else []), "Pending candidate parent mismatch")
        if pending["base"] is None:
            require(candidate_state == self._initial_state() and not tasks, "Invalid pending initialization")
            return None, candidate_state, tasks, metadata
        previous, _ = self._read_ref(pending["base"])
        require(candidate_state["revision"] == previous["revision"] + 1, "Invalid pending revision")
        self._lineage(previous, candidate_state)
        return previous, candidate_state, tasks, metadata

    def _finish(self, pending, previous, state, *, _fence=None, _purpose=None):
        require(lock_held(self.control), "Canonical transaction lock is required")
        self._journal_fence(pending, _purpose, _fence)
        require(self._recovery_document() == pending, "Pending checkpoint identity changed")
        current = self._head()
        if current not in (pending["base"], pending["candidate"]):
            raise Conflict("Canonical ref conflicts with exact pending checkpoint")
        if _fence is not None:
            _fence()
        require(self._head() == current and self._recovery_document() == pending, "Checkpoint changed at original commit fence")
        if previous is not None:
            require(self._owns(previous["owner"]) or self._owns(state["owner"]), "Original owner credential changed at commit fence")
        if current == pending["base"]:
            try:
                self._write_git("update-ref", "--no-deref", self.ref, pending["candidate"], pending["base"] or "0" * 40)
            except GitError as exc:
                raise Conflict("Canonical expected-old CAS failed; preserve and inspect the exact pending candidate") from exc
        require(self._head() == pending["candidate"], "Canonical CAS outcome is not confirmed")
        self._sync_ref()
        if _fence is not None:
            _fence()
        require(self._head() == pending["candidate"] and self._recovery_document() == pending, "Canonical checkpoint changed before cleanup")
        if previous is not None:
            require(self._owns(previous["owner"]) or self._owns(state["owner"]), "Original owner credential changed at closing fence")
        (self.control / "pending.json").unlink()
        sync_directory(self.control)
        return pending["candidate"]

    def recover(self, *, before_effects=None, expected_checkpoint=_UNREVIEWED_CHECKPOINT, validate_states=None, _fence=None, _purpose=None):
        """Complete only the exact local pending candidate; never replay an effect."""
        from .personal_read_frame import forbid_writes
        forbid_writes()
        if self._view.get() is not None:
            self._view.get()["invalid"] = True
        with locked(self.control):
            self._qualify_store()
            pending = self._recovery_document()
            current = self._head()
            require(expected_checkpoint is _UNREVIEWED_CHECKPOINT or current == expected_checkpoint, "Reviewed canonical checkpoint changed")
            if pending is not None:
                self._journal_fence(pending, _purpose, _fence, before_effects, recovering=True)
                require(current in (pending["base"], pending["candidate"]), "Canonical ref conflicts with pending checkpoint")
            else:
                require(_purpose is None, "No original-purpose transaction is pending")
            if before_effects is not None:
                before_effects()
            require(self._head() == current and self._recovery_document() == pending, "Recovery subject changed")
            if pending is not None:
                previous, state, tasks, metadata = self._pending_states(pending)
                if previous is not None:
                    require(self._owns(previous["owner"]) or self._owns(state["owner"]), "Recovery requires the original local owner credential")
                if validate_states is not None:
                    validate_states(previous, state)
                self._sync_objects(metadata["objects"])
                self._finish(pending, previous, state, _fence=_fence, _purpose=_purpose)
            else:
                _, state, tasks = self._local()
                if validate_states is not None:
                    validate_states(state)
            slots = self._recovery_slots(tasks)
            if slots:
                self._owner(state)
                for task in tasks.values():
                    for assignment in task["assignments"]:
                        clear_slot(self.inbox / (key(assignment) + ".json"), MAX_RESULT)
            return self.inspect()

    def _recovery_slots(self, tasks):
        return [slot for task in tasks.values() for assignment in task["assignments"]
                if (slot := interrupted_slot(self.inbox / (key(assignment) + ".json"), MAX_RESULT)) is not None]

    def _inbox(self, *, slots=()):
        safe_path(self.inbox)
        if not self.inbox.exists():
            return []
        require(self.inbox.is_dir() and not self.inbox.is_symlink(), "Invalid local inbox")
        found = []
        for path in sorted(self.inbox.iterdir()):
            require(not path.is_symlink() and path.is_file() and path.stat().st_size <= MAX_RESULT, "Unsafe local inbox entry")
            if path in slots:
                continue
            require(path.suffix == ".json" and KEY.fullmatch(path.stem), "Invalid local inbox path")
            found.append(path)
            require(len(found) <= MAX_ASSIGNMENTS, "Local inbox capacity exceeded")
        return found

    def _owning_view(self):
        view = self._view.get()
        if view is not None:
            try:
                require(view["identity"] == self._view_identity() and not view["invalid"],
                        "Owning M1 observation invalidated; reopen and qualify the original state")
                lease = view["lease"]
                if lease is None:
                    require(lock_held(self.control), "Owning transaction lock was released")
                else:
                    from .execution_memory import _InvocationLease
                    require(type(lease) is _InvocationLease and lease.holds(self.control), "Owning invocation changed")
            except BaseException:
                view["invalid"] = True
                raise
        return view

    @contextmanager
    def owning(self, lease):
        """One decoded committed subject, only under a real existing lock."""
        parent = self._owning_view()
        if parent is not None:
            require(lease is parent["lease"] or lease is None and lock_held(self.control),
                    "Nested owning observation differs from its actual lock")
            try:
                yield
            except BaseException:
                parent["invalid"] = True
                raise
            return
        view = {"identity": self._view_identity(), "lease": lease, "snapshot": None,
                "invalid": False, "transition": False, "lock": None, "blobs": {}}
        token = self._view.set(view)
        try:
            self._owning_view()  # Reject fabricated/inactive/forked leases.
            if lease is not None:
                current = self.inspect()
                require(current["health"] == "SYNCED", "Owning invocation needs synchronized canonical memory")
                view["snapshot"] = copy.deepcopy(current)
            yield
        finally:
            view["invalid"] = True  # Also revoke references retained by copy_context().
            self._view.reset(token)

    @contextmanager
    def transaction(self):
        from .personal_read_frame import forbid_writes
        forbid_writes()
        self._owning_view()  # Reject inherited/closed views before waiting on EX.
        with locked(self.control), self.owning(None):
            yield

    def observation(self, *, _observed=None):
        """Internal same-checkpoint read, never an authorization decision."""
        view = self._owning_view()
        try:
            if view is None or view["transition"]:
                result = self.inspect()
            elif view["snapshot"] is None:
                result = self.inspect()
                require(result["health"] == "SYNCED", "Owning observation needs synchronized canonical memory")
                view["snapshot"] = copy.deepcopy(result)
            elif lock_identity(self.control) is not None and view["lock"] is lock_identity(self.control):
                # _start qualified this exact EX lock and committed subject.
                # No provisional transition is served, and releasing/reopening
                # the lock changes its identity. External boundaries stay live.
                result = copy.deepcopy(view["snapshot"])
                result["inbox_count"] = len(self._inbox())
            else:
                result = self._view_boundary(view["snapshot"])
            require(_observed is None or _observed == result, "Supplied canonical observation is stale or foreign")
            return result
        except BaseException:
            if view is not None:
                view["invalid"] = True
            raise

    def _owns(self, owner: dict | None) -> bool:
        token = self.control / "owner.json"
        if owner is None or not token.exists():
            return False
        local = load_json(token, 1024)
        fields(local, "id secret")
        string(local["secret"], 128)
        return local["id"] == owner["id"] and hashlib.sha256(local["secret"].encode()).hexdigest() == owner["token_hash"]

    def _owner(self, state: dict) -> None:
        if not self._owns(state["owner"]):
            raise Conflict("Local owner credential missing or mismatched; no ownership inferred")

    @staticmethod
    def _journal_purpose(purpose):
        fields(purpose, "policy stage subject")
        require(purpose["policy"] == "ACCOUNTING_EXPIRY_CONTINUATION" and purpose["stage"] in ("guard", "result", "episode")
                and type(purpose["subject"]) is str and KEY.fullmatch(purpose["subject"]), "Invalid exact-purpose recovery binding")

    def _initial_credential(self):
        """Derive the exact owner fields that a retained first claim would commit."""
        credential = self.control / "owner.json"
        if credential.exists():
            local = load_json(credential, 1024)
            fields(local, "id secret")
            string(local["id"], MAX_OWNER_ID)
            string(local["secret"], 128)
            try:
                token_hash = hashlib.sha256(local["secret"].encode()).hexdigest()
            except UnicodeEncodeError:
                raise ADPError("Invalid local owner credential") from None
            return {"id": local["id"], "token_hash": token_hash}

    def claim(self, label: str, *, takeover: bool = False,
              confirmed_stopped_owner: str | None = None, initial_only: bool = False) -> dict:
        string(label, 128)
        with self.transaction():
            head, state, tasks = self._start(owned=False)
            if self._owns(state["owner"]):
                return self.observation()
            require(state.get("progress_guard", {}).get("schema_version") != 2,
                    "An accounting episode cannot change its original owner generation")
            if initial_only:
                require(state["owner"] is None and state["generation"] == 0 and state["revision"] == 1
                        and state["schema_version"] == 3 and not tasks and not takeover,
                        "Guided enrollment cannot reclaim previously released ownership")
            if state["owner"] is not None:
                if not takeover or confirmed_stopped_owner != state["owner"]["id"]:
                    raise Conflict("Takeover requires --takeover and --confirm-stopped-owner matching the current owner ID")
            elif takeover:
                raise Conflict("There is no owner to take over")
            credential = self.control / 'owner.json'
            local = self._initial_credential() if initial_only else None
            if local is not None:
                owner = {**local, "label": label}
            else:
                secret = secrets.token_hex(32)
                owner = {"id": uuid.uuid4().hex, "label": label,
                         "token_hash": hashlib.sha256(secret.encode()).hexdigest()}
                atomic(credential, encode({"id": owner["id"], "secret": secret}, 1024))
            state["generation"] += 1
            state["owner"] = owner
            self._invalidate(tasks)
            return self._checkpoint(head, state, tasks)

    @staticmethod
    def _invalidate(tasks: dict[str, dict]) -> None:
        for task in tasks.values():
            for assignment in task["assignments"].values():
                if assignment["status"] == "pending":
                    assignment["status"] = "incomplete"

    def add_task(self, identifier: str, source_revision: str | None = None) -> dict:
        task_key = key(identifier)
        with self.transaction():
            head, state, tasks = self._start()
            if task_key in tasks:
                raise Conflict("Task already exists")
            tasks[task_key] = {"schema_version": 1, "key": task_key, "id": identifier,
                "repository_id": self.repository_id, "iteration": 1, "phase": "active",
                "source_revision": source_revision, "assignments": {}, "blockers": [],
                "last_published_iteration": None}
            return self._checkpoint(head, state, tasks)

    def set_revision(self, identifier: str, revision: str) -> dict:
        with self.transaction():
            head, state, tasks = self._start()
            task = self._task(tasks, identifier)
            if revision == task["source_revision"]:
                return self.observation()
            self._invalidate({task["key"]: task})
            task["source_revision"] = revision
            task["iteration"] += 1
            return self._checkpoint(head, state, tasks)

    @staticmethod
    def _task(tasks: dict[str, dict], identifier: str) -> dict:
        try:
            return tasks[key(identifier)]
        except KeyError as exc:
            raise Conflict("Task is not active") from exc

    def assign(self, identifier: str, worker: str) -> dict:
        string(worker, 128)
        with self.transaction():
            head, state, tasks = self._start()
            result = self._assign(state, tasks, identifier, worker)
            self._checkpoint(head, state, tasks)
            return result

    def _assign(self, state, tasks, identifier, worker):
        """Existing transition for callers already holding the canonical lock."""
        task = self._task(tasks, identifier)
        if task["source_revision"] is None:
            raise Conflict("Assignment requires an exact source revision")
        state["assignment_sequence"] += 1
        job_id = f"{state['generation']}-{state['assignment_sequence']}"
        task["assignments"][job_id] = {"generation": state["generation"], "worker": worker,
            "source_revision": task["source_revision"], "status": "pending", "result": None}
        return {"assignment_id": job_id, "generation": state["generation"], "task_key": task["key"],
                "worker": worker, "source_revision": task["source_revision"]}

    @staticmethod
    def _envelope(envelope: dict, state: dict, tasks: dict[str, dict]) -> dict:
        fields(envelope, "schema_version task_key assignment_id generation worker source_revision result")
        require(type(envelope["schema_version"]) is int and envelope["schema_version"] == 1, "Invalid result schema")
        require(isinstance(envelope["task_key"], str) and envelope["task_key"] in tasks, "Unknown result task")
        task = tasks[envelope["task_key"]]
        require(isinstance(envelope["assignment_id"], str), "Invalid result assignment")
        job = task["assignments"].get(envelope["assignment_id"])
        if (job is None or job["status"] != "pending"
                or type(envelope["generation"]) is not int
                or envelope["generation"] != state["generation"]
                or envelope["generation"] != job["generation"]
                or envelope["source_revision"] != job["source_revision"]
                or envelope["source_revision"] != task["source_revision"]
                or envelope["worker"] != job["worker"]):
            raise Conflict("Result is terminal, stale, or mismatches its exact assignment")
        result_schema(envelope["result"])
        encode(envelope, MAX_RESULT)
        return job

    def deliver(self, envelope: dict) -> Path:
        """Worker-only immutable local delivery; never writes canonical state."""
        from .personal_read_frame import forbid_writes
        forbid_writes()
        with self.transaction():
            observed = self.observation()
            require(observed["health"] == "SYNCED", "Delivery requires a usable committed checkpoint")
            state, tasks = observed["state"], observed["tasks"]
            return self._deliver(envelope, state, tasks)

    def _deliver(self, envelope, state, tasks):
        from .personal_read_frame import forbid_writes
        forbid_writes()
        self._envelope(envelope, state, tasks)
        inbox = self.inbox
        self._directory(inbox)
        require(len(self._inbox()) < MAX_ASSIGNMENTS, "Local inbox capacity exceeded")
        path = inbox / (key(envelope["assignment_id"]) + ".json")
        try:
            atomic(path, encode(envelope, MAX_RESULT), replace=False)
        except FileExistsError as exc:
            raise Conflict("Duplicate immutable inbox delivery") from exc
        return path

    def accept(self, assignment_id: str) -> dict:
        with self.transaction():
            head, state, tasks = self._start()
            path = self.inbox / (key(assignment_id) + ".json")
            envelope = load_json(path, MAX_RESULT)
            require(envelope.get("assignment_id") == assignment_id, "Inbox identity mismatch")
            self._accept_result(envelope, state, tasks)
            self._checkpoint(head, state, tasks)
            path.unlink()
            sync_directory(path.parent)
            return self.observation()

    def _accept_result(self, envelope, state, tasks):
        job = self._envelope(envelope, state, tasks)
        job["status"] = "accepted"
        job["result"] = envelope["result"]

    def cleanup_inbox(self) -> dict:
        """Remove only deliveries already durably accepted with identical content."""
        from .personal_read_frame import forbid_writes
        forbid_writes()
        with self.transaction():
            _, state, tasks = self._start()
            for path in self._inbox():
                envelope = load_json(path, MAX_RESULT)
                fields(envelope, "schema_version task_key assignment_id generation worker source_revision result")
                require(isinstance(envelope["task_key"], str) and isinstance(envelope["assignment_id"], str), "Invalid inbox identity")
                require(path.stem == key(envelope["assignment_id"]), "Inbox filename/identity mismatch")
                result_schema(envelope["result"])
                task = tasks.get(envelope["task_key"])
                job = task["assignments"].get(envelope["assignment_id"]) if task else None
                if (job is None or job["status"] != "accepted" or job["result"] != envelope["result"]
                        or job["generation"] != envelope["generation"] or job["worker"] != envelope["worker"]
                        or job["source_revision"] != envelope["source_revision"]):
                    raise Conflict("Unprocessed/stale inbox material requires explicit disposition")
                path.unlink()
            sync_directory(self.inbox)
            return self.observation()

    def retire(self, identifier: str, *, evidence: str, confirmed: bool = False) -> dict:
        string(evidence, 512)
        if not confirmed:
            raise AuthorityError("Retirement requires confirmation of observed durable product disposition")
        with self.transaction():
            head, state, tasks = self._start()
            task = self._task(tasks, identifier)
            if self._inbox() or any(j["status"] == "pending" for j in task["assignments"].values()):
                raise Conflict("Process inbox and finish or invalidate assignments before retirement")
            del tasks[task["key"]]
            return self._checkpoint(head, state, tasks)

    def discard_inbox(self, assignment_id: str, *, confirmed: bool = False) -> dict:
        """Explicitly acknowledge loss of local delivery, without accepting it."""
        from .personal_read_frame import forbid_writes
        forbid_writes()
        if not confirmed:
            raise AuthorityError("Discard requires --confirm-incomplete; no result will be accepted")
        with self.transaction():
            self._local()
            path = self.inbox / (key(assignment_id) + ".json")
            # A crafted/malformed delivery can also be removed by exact opaque ID.
            require(path.is_file() and not path.is_symlink(), "Delivery does not exist")
            path.unlink()
            sync_directory(path.parent)
            return self.observation()

    @staticmethod
    def _lineage(previous, state):
        if previous.get("progress_guard", {}).get("schema_version") == 2:
            from .accounting_policy import entry
            old, new = entry(previous), entry(state)
            require(new is not None and {k: v for k, v in old.items() if k != "usage"} ==
                    {k: v for k, v in new.items() if k != "usage"}, "An accounting lineage cannot be replaced or renewed")
            before, after = old["usage"], new["usage"]
            require(all(after[n] >= before[n] for n in ("observations", "checks", "seconds", "samples", "payload_bytes"))
                    and all(after["requests"].get(k) == v for k, v in before["requests"].items())
                    and after["check_ids"][:len(before["check_ids"])] == before["check_ids"]
                    and previous["progress_guard"]["requirements"].keys() <= state["progress_guard"]["requirements"].keys(),
                    "Accounting consumption and admitted history are append-only")
            require(state["progress_guard"]["task_epochs"].get(old["parent_task"]) == previous["progress_guard"]["task_epochs"][old["parent_task"]]
                    and {k for k, v in state["progress_guard"]["requirements"].items() if old["parent_task"] in v["tasks"]} ==
                        {k for k, v in previous["progress_guard"]["requirements"].items() if old["parent_task"] in v["tasks"]}
                    and all(state["progress_guard"]["requirements"].get(k) == v for k, v in
                            previous["progress_guard"]["requirements"].items() if old["parent_task"] in v["tasks"]),
                    "All historical parent guard records and its epoch remain immutable")

    def handoff(self):
        with self.transaction():
            head, state, tasks = self._start()
            execution = state["execution"]
            from .guard import ProgressGuard
            guard = ProgressGuard(self)
            from .network_http import native_read_contexts
            require(not native_read_contexts(self.control) and not any(self.control.glob('network-stop-*.json')),
                    'Original native HTTP stop must be reconciled before handoff')
            for task in tasks.values():
                if 'execution_clock' in task:guard._clock_quiescent(state, task)
            require(all(guard.settled_action(effect) for effect in execution["ticket_effects"].values()),
                    "Reconcile all ticket effects before owner release")
            require(all((j["status"] in ("COMPLETE", "CANCELLED") or aid in guard.stopped_jobs(state, tasks[tid]))
                        and j["validation_stop"] not in ("RUNNING", "UNKNOWN")
                        for tid, t in execution["tasks"].items() for aid, j in t["jobs"].items())
                    and all(guard.settled_action(a) for a in execution["actions"].values()),
                    "Observe/cancel execution and reconcile external effects before owner release")
            require(not self._inbox(), "Process local inbox results before voluntary release")
            self._invalidate(tasks)
            state["owner"] = None
            return self._checkpoint(head, state, tasks)
