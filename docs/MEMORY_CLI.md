# Current local Memory CLI and API

Issue #76 D2 replaces the historical mirror implementation. Python 3.11+, native
Git 2.34.1 and POSIX lock/atomic-file/fsync support are required. This is a core
engineering handback; personal/signed enrollment and history integration remain
D3, and complete product qualification remains D4/NOTRUN. No managed installation
or pilot is authorized by these examples.

Product `.adp.json` contains only `schema_version: 1`, optional `remote`, and
optional `repository_id`. Actual fetch/push endpoints must still match. M1 uses
explicit `--storage` (namespace, relative to the invocation directory) and
`--memory-ref` (full direct local heads ref). No default memory remote or old
`memory_branch`/`storage` config keys are adopted. Keep the namespace outside all
product worktrees and Git administration. Use an explicit approved public Git
author; local M1 grants no product or network authority.

```bash
adp init --repo ./project --storage ../project-memory \
  --memory-ref refs/heads/adp/state --dry-run
adp init --repo ./project --storage ../project-memory \
  --memory-ref refs/heads/adp/state --apply --authorize-memory-write
adp claim --repo ./project --storage ../project-memory \
  --memory-ref refs/heads/adp/state --owner public-label
```

Repeat initialization returns the same usable checkpoint. An interrupted durable
intent requires explicit `recover`; it is never replaced by initialization.
`status` and `doctor` return 0 for SYNCED, 4 for unavailable/uninitialized/recovery
states, and do not write, recover, register or contact a memory remote. Doctor
also checks current product worktree cleanliness and configured author.

```python
from pathlib import Path
from adp.memory import Memory

memory = Memory(Path("/owned/project-memory"), "forge:project/opaque",
                ref="refs/heads/adp/state", author=("Public Name", "name@example.com"))
memory.initialize(authorized=True)
memory.claim("public-label")
memory.add_task("opaque-original", "a" * 40)  # exact real source OID in actual use
assignment = memory.assign("opaque-original", "independent-worker")
# Worker delivers a bounded immutable envelope; owner accepts that exact result.
observed = memory.inspect()  # one checkpoint, current state/tasks and local inbox facts
```

Task/result APIs retain exact generation/source/Worker identity, terminal result
immutability, finite bounds and explicit ownership. `handoff`/`release` is local
owner release, not distributed synchronization. Confirmed takeover still requires
the actual prior stopped-owner identity. No old runtime data is migrated.
`guard-upgrade` and `execution-upgrade` no longer exist: current schema is initialized
directly. See the [state contract](STATE_CONTRACT.md) and
[D2 implementation map](operations/SINGLE_CANONICAL_M1_D2.md).

Exit codes remain 0 success, 2 usage/configuration, 3 schema/path/corruption,
4 ownership/ref/subject conflict, 5 native Git failure and 6 missing explicit
initialization authority. A process failure is not proof of power-loss durability
or completion of an external effect.
