"""Bounded source/admin seals supplement the supported worker OS sandbox."""
from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

if __package__ in (None, ''):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = 'adp'

from .discovery_schema import digest
from .git import git, value
from .schema import require


def source_seal(root: Path, admitted=()):
    rows, total = [], 0
    for directory, names, files in os.walk(root, followlinks=False):
        names[:] = sorted(n for n in names if not (Path(directory) == root and n == '.git'))
        for name in sorted(files + names):
            path = Path(directory)/name
            relative = path.relative_to(root).as_posix()
            if relative == '.git' or any(relative == a or relative.startswith(a + '/') for a in admitted):
                continue
            info = path.lstat()
            require(stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode) or stat.S_ISDIR(info.st_mode), 'Unsupported worker filesystem entry')
            total += info.st_size
            require(total <= 32*1024*1024 and len(rows) < 4096, 'Worker workspace inventory exceeds containment bounds')
            content = (os.readlink(path).encode() if stat.S_ISLNK(info.st_mode)
                       else b'' if stat.S_ISDIR(info.st_mode) else path.read_bytes())
            rows.append((relative, info.st_mode, hashlib.sha256(content).hexdigest()))
    return digest(rows)


def admin_seal(root: Path, *, allow_detached=False):
    config = git(root, 'config', '--null', '--list')
    require(not any(row.lower().startswith(b'filter.') for row in config.split(b'\0')),
            'UNSUPPORTED_GIT_FILTER: executable clean/smudge filters require a contained Git port')
    head = (git(root, 'rev-parse', '--symbolic-full-name', 'HEAD') if allow_detached
            else git(root, 'symbolic-ref', 'HEAD'))
    if allow_detached and head == b'HEAD\n':
        head = b''  # An explicit detached observation; never a dispatch ref.
    return hashlib.sha256(config + git(root, 'ls-files', '--stage', '-z')
        + git(root, 'for-each-ref', '--format=%(refname) %(objectname)')
        + head).hexdigest()


if __name__ == '__main__':
    import json
    import sys
    root = Path(sys.argv[1])
    admitted = json.loads(sys.argv[2]) if len(sys.argv) > 2 else []
    from .policy_schema import product_path
    require(type(admitted) is list and len(admitted) <= 32 and all(type(path) is str for path in admitted)
            and len(set(admitted)) == len(admitted), 'Bounded snapshot paths required')
    for path in admitted:product_path(path)
    # Executed only by the existing subreaper, with its separate finite cleanup
    # watchdog. This prints digests/identity, never product bytes or credentials.
    print(json.dumps({"source": source_seal(root), "administration": admin_seal(root),
        "revision": value(root, 'rev-parse', 'HEAD'), "outside": source_seal(root, tuple(admitted)), "admitted": admitted}))
