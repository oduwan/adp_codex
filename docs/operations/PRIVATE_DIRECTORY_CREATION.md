# ADP-owned directory creation — Issue18

This is the bounded follow-up to accepted `e1930f0`. It changes creation, not
permission guards, consent, canonical storage, recovery, ownership or budgets.

## Established mechanism

Git2.34.1's nonzero `core.sharedRepository=0600` makes native directories SGID,
including `2700`. The preceding fresh-checkout preparation selected that local
setting using `git -c core.sharedRepository=0600 clone`; no global configuration
or login umask change was needed. A POSIX `mkdir(mode=0700)` beneath this parent
inherits SGID and produces2700. Both ordinary0022 and0002 reproduce the result.

Personal `apply_personal` calls `create_private(pointer.parent)` before its
marker/intent writes. Its unchanged `private_directory` requires exact full0700,
so the newly created `.git/adp-personal`2700 refuses. The retained second pilot
has exactly that prefix: empty marker directory, no marker file or Issue1 state.
The operator report and disposable exact-e193 production enrollment reproduction
are separate evidence, not a reconstruction of an unretained traceback.

Earlier preparation/test expressions `st_mode & 0777` discarded SGID. Their
reported0700 did not establish exact full0700; historical receipts/results are
preserved. New private-directory checks use `stat.S_IMODE`. Native Git directories
may remain2700 where their existing mask-based guard permits it.

## Complete bounded creation inventory

The audit covers all direct directory creation in `adp/`, the installer, and
delegated native/runtime creation. Line references below describe e193 source.

| Runtime creator | Created paths | Existing validation | Correction |
| --- | --- | --- | --- |
| `personal_storage.create_private:102` | Enrollment marker, namespace, private/evidence/Workers/track/recovery paths | Exact0700 on selected private directory; owned/nonwritable existing ancestor | Common helper for every missing component |
| `storage.locked:128` | Lock parents, including Codex runtime/receipt destinations | Caller-specific existing guards | Common helper with explicit700 intermediate components |
| `Memory._directory:281` | Namespace, control, inbox, canonical store before native init | Owned/no022; control/no077; existing durability sync | Common helper; retain parent sync |
| `enrollment.apply_plan:569` | Guided enrollment directory | Exact0700 `protected_path` | Common helper, no ancestor adoption |
| `operator_setup.apply:204` | Signed private state | Exact0700 `initial_layout` | Common helper for missing components |
| `OperatorEvidence.prepare:32` | Signed authority receipts | Owned/no077 | Common helper for missing components |
| `ProjectValidation.__init__:186` | Private request/observation evidence | Owned/no077, bound identity and protected-root separation | Common helper for missing components |
| `TicketArchive.__init__:118` | Original ticket/preparation evidence | Exact0700, protected-root separation | Common helper for missing components |

Two defects are covered by the same mechanism: ordinary mkdir does not suppress
inherited special bits, and `Path.mkdir(parents=True, mode=0700)` does not apply
that explicit mode to missing intermediate components. Under ordinary0002 those
components can become0775/2775. No broader trust or permission requirement is added.

`mkdir_private` lives in existing `storage.py`; it uses native mkdir, existing
`safe_path`, a no-follow directory descriptor, ownership/identity checks and
`fchmod(0700)`. Only the successful mkdir branch may change mode. EEXIST and
pre-existing ancestors/targets are never normalized. Existing callers retain
their exact or mask-based guards. No new store, ledger, authority or recovery
mechanism is introduced.

The normal installer has ten direct mkdir sites (`109,114,404,413,416,491,652,
658,666,682`) plus `mkdtemp:208`. Its existing private installer-process umask077
and no077/no022 validation permit SGID; the contrary exact-mode invariant is not
present. No installer change or installation is part of this correction.
Qualification scripts create engineering evidence/extraction/probe directories;
they do not supply runtime enrollment state and are unchanged.

`execution_ports` delegates one temporary validation workspace to Python
`TemporaryDirectory`. Supervisors otherwise create files, not private authority
directories. Native Git stores/objects/worktrees, venv/pip directories and Codex
plugin/cache creation remain owned by their existing native facilities. They are
not recursively normalized. Codex runtime receipt creation delegates through
`storage.locked` and therefore uses the common helper.

## Focused controls and limits

Actual personal CLI plan/apply uses real local Git/M1/M2 files and existing
synthetic native GET responses:0022/0002 × ordinary/SGID parents; native Git shared
configuration creates the host-shaped Git parent, with SGID also applied to the
disposable namespace parent. Check complete ENROLLED, exact original plan/token,
marker, schema, owner/generation, distinct initialization and claim checkpoints,
zero task/Worker dispatch and unchanged repeat. No isolated-helper PASS substitutes
for this full chain.

Actual signed setup uses existing real signed fixture authority under both umasks
and SGID parents. Evidence/lock constructors check every new component. Real
pre-existing2700 and0775 marker directories refuse and remain unchanged; helper
EEXIST cannot chmod them. A simulated interruption before new-directory fchmod
leaves the existing unqualified2700 directory refused on restart, not silently
repaired. This narrow creation gap needs operator disposition, not a new recovery
protocol. Existing pending checkpoint and interruption controls remain applicable.

Fresh focused results and exact source/inventory/review identities belong in the
Issue18 handback. Previous pilot/source outcomes remain historical. No live repair,
enrollment retry, Worker, pilot continuation, installation or full qualification is
authorized by these controls.
