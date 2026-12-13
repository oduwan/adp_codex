# Current local canonical Memory — Issue #76 D2

See the [#115 minimum recovery fields and compatibility rules](operations/RECOVERABLE_EXECUTION.md)
for the assigned prospective clock/attempt/settlement change. The A checkpoint
does not yet change the implemented canonical schema or old historical records.

The optional existing task `execution_clock` now admits prospective
`open.observed_ms` and `open.recovery_ms` fields: established same-domain usage
and the finite watchdog reservation at the latest logical boundary. A response
in preparation can retain its original `decision` on that interval (and its last
charge) for crash recovery. `last.basis=INTERRUPTED_BOUND` distinguishes bounded
cross-domain accounting from measured elapsed time. These are additions to the
same clock, not a second journal. Historical intervals without these fields
remain readable and acquire no inferred timing or stop evidence. See the
[clock and continuation contract](operations/EXECUTION_CLOCKS.md).
The optional pending decision's closed `choice={seconds,github_ci}` retains
human operands for token-only reconnect/response; it creates no new allowance.
Its optional `operation` is `run` or `resume` for the existing ordinary execution
approval. Continuation consent and its actual execution wait commit atomically
with the same clock transition rules. A fresh machine window at execution
admission preserves the approved consent body/identity; preceding grants remain
in ordinary M1 history. There is no second approval ledger.

The explicit personal operator task-time reset adds one optional closed clock
`reset={decision,checkpoint}` projection. It names the request and previous
settled clock in the same canonical history, not a separate ledger. Only that
authenticated operation restores original configured time. Clock sequence
advances and open/waiting/last clear; other Task/Guard/execution records and
authority remain unchanged. Old clock records stay readable without migration.
See the [named reset boundary](operations/EXECUTION_CLOCKS.md#explicit-local-operator-reset-151).

Prospective publication accepts a `publish3` material approval in its existing
private record/proof fields, without a new canonical row, grant ledger or schema.
The original view/approval remains immutable when an older settled publication
obtains current authority. Its original full-view digest remains the logical
effect identity; only the existing current physical selector/reservation advances
to an eligible C successor. Machine admission is lexical, uses current finite
M3/native/clock owners and is not retained as another reset/consent journal. See
[publication consent and recovery](operations/PERSONAL_PUBLICATION.md#existing-settled-push-after-expiry-152).

D2 implements the accepted [D1 specification](https://github.com/oduwan/adp_codex/issues/76#issuecomment-7280648094).
This branch is under review. The previously accepted distributed implementations
and qualification results remain historical at `2627d57`; they are not a second
supported backend. D3 integration and D4 product qualification are NOTRUN.

## Recoverable Worker seed (#119 engineering checkpoint)

New general Conductor jobs retain an optional closed `seed` containing the exact
expected Guard action, original source/owner context and Guard sequence. The
existing M1 assignment and this complete execution record are committed in one
Memory checkpoint before Guard reservation. A failed checkpoint leaves neither;
a lost reply retains both and cannot allocate another assignment.

Only the unchanged seed may bind its original reservation. A crash after Guard
commit but before job permit binding recovers the exact active token by context,
action and the immediately following Guard sequence. Another action or advanced
history refuses. The seed itself grants no dispatch; SUBMITTED and native stop
fences remain independent. Historical assignments without a seed remain missing
that evidence and cannot implicitly authorize another assignment.

The #118 prospective Forensic consumer adds the optional seed operands
`forensic_request` and `predecessor` plus one optional job `facts_checkpoint`
pointing to the original canonical Guard settlement. General jobs reuse the
existing global M1 assignment capacity instead of an overlapping eight-job cap.
D generalizes this same facts pointer to ordinary Workers. Their seeds add
`logical_step`, `predecessor` and original source digest; pure coordination jobs
retain their own existing request identity and carry no Worker facts pointer.
Closed unadmitted seeds remain immutable bookkeeping rows, not physical
predecessors. An OBSERVED payload with settled operational facts retains that
disposition through interrupted UNKNOWN delivery; its payload is not a judgment.
Existing action rows optionally bind local stage permit/clock/logical/predecessor,
source/administration and canonical facts pointer, plus the same append-only
readback references used by the personal owner. Validation uses those action
rows and the existing job check matrix; no separate attempt or result ledger.
Its declared PREPARED units may have clock=None until final current policy
validation and original dispatch-clock attachment. SUBMITTED at the action level
is a consumed claim, not launch evidence; each unit must bind its clock before
its own SUBMITTED/PID/native execution. Missing unit evidence remains UNKNOWN.
See [D owner coverage](operations/GENERAL_EXECUTION_RECOVERY.md).
External-effect adapters remain #120.

Prospective Guard `resources.schema_version=2` contains only the existing `root`
and `roots` consumed-step fence. `active.lineage.ordinal` and the identical
`last.settlement.lineage` track the fixed three admissions per step; no separate
counter is added. Old resource/global-ordinal formats stay readable without
migration or inferred new authority. The old optional task `execution_resources`
meter remains a literal historical record, with no prospective writer or new
GET admission API. Personal `execution_semantics.version=3` retains `task_ms`,
`runtime_limits` and the existing `reconciliations` bound; versions 1/2 remain
immutable. See [policy and compatibility](operations/RECOVERABLE_EXECUTION.md#shared-physical-attempt-policy-118).

## One namespace, one checkpoint

```text
namespace/
  coordination.git/       sole bare SHA1 Git repository
  control/                existing lock, invocation lock, owner, pending, effect receipts
  inbox/                  immutable local Worker deliveries
  private/                existing evidence destinations, where applicable
```

`Memory(directory, repository_id, ref=..., author=(name,email))` binds explicit
local selectors. The ref is a direct `refs/heads/...` ref, with no mirror endpoint.
The product `Config` continues to select the actual product repository and remote.
M1 has no checkout, linked worktree, index, materialized JSON files, fetch, push or
ls-remote. Git trees contain exactly `state.json` and, when nonempty,
`tasks/<sha256-task-key>.json`. Observations use one `checkpoint`, not two heads.

Fresh initialization requires explicit authorization and a pristine namespace.
It creates the complete current outer state v3 and execution v3 immediately,
revision 1, generation 0, owner null, empty tasks/actions/publications/product flows/
track/lifecycles/ticket effects, and the ordinary Guard registry v1. Claim remains
a separate semantic checkpoint. Old state/storage formats are refused, never
converted. Migration APIs and `guard-upgrade`/`execution-upgrade` are removed.

Canonical initialization explicitly creates the store at 0700 and uses native
`git init --shared=0600 --template=`. Git 2.34.1 applies the explicit modes to
its directories/files and subsequent canonical writes, independently of ordinary
0022/0002 umasks or an inherited shared-repository setting. User/product Git
templates do not populate this purpose-built store. The process umask and global
Git settings are unchanged. Existing unauthorized directories still refuse;
initialization never repairs their permissions. Personal CLI identifies this
specific ownership/mode failure as `LOCAL_PATH_PROTECTION_UNVERIFIED` with
`UNSAFE_PERMISSIONS`, without exposing arbitrary exception contents.

Native Git's shared setting can add SGID (`2700`) to its own directories;
the existing canonical mask guards permit this. ADP's exact-private directories
must instead have full `S_IMODE == 0700`. The existing storage module's
`mkdir_private` creates each missing component and uses a no-follow directory
descriptor to set and verify exact0700 only after successful creation. It clears
inherited SGID without changing a parent, process umask or existing directory.
See the bounded [creation inventory and controls](operations/PRIVATE_DIRECTORY_CREATION.md).

## Existing semantic contracts

The single owning Conductor and actual POSIX transaction/invocation locks remain.
Only the locally held owner secret authenticates ownership; its hash is canonical.
A new secret is durably written before publishing a new owner. Confirmed local
takeover still names the previous stopped owner, advances generation and marks
pending assignments incomplete. Local voluntary release requires empty inbox and
quiescent execution/effects. It does not transfer storage to another machine.

Closed canonical JSON remains bounded to 64 KiB per blob, 64 active tasks and
128 assignments across tasks; integers are nonboolean and below 10^18. Task IDs
are opaque; paths hash their UTF-8 IDs. Source revision, generation, task epoch,
iteration, assignment sequence, Worker and exact accepted result remain bound.
Duplicate, stale or terminal deliveries cannot advance the task. Retiring a task
removes only its current tree entry; history is retained. Unknown fields, malformed
JSON/objects, unsupported versions, special entries and symlink paths refuse.

The current `ACCOUNTING_EXPIRY_CONTINUATION` Guard registry v2 is a genuine
functional state, not a format migration. Its immutable original parent task,
epoch, generation, historical counters and terminal Guard records remain frozen;
consumption and permitted successor requirements remain append-only. The existing
schema and lineage predicates remain in the core. D3 must adapt current H0→H1→H2→H3
history and consent readers; no historical runtime is imported by D2.

## Direct checkpoint sequence

Under the existing EX lock, qualify actual expected-old ref, owner and subject.
Construct blobs/tree/one-parent commit with native `hash-object`, `mktree` and
`commit-tree`. Reuse an unchanged task blob only from the actually decoded owning
subject. Validate the candidate's actual types, bytes/OIDs, exact tree, bounded
bundle and parent. Make its objects/directories durable. Persist one pending
journal `{base,candidate,purpose}` before CAS; it contains no second state copy.
An original-purpose transaction retains the exact policy/stage/subject and live
fence. Recheck actual ref, journal and original fence at the commit boundary.
Perform `update-ref --no-deref <ref> <candidate> <expected-old>` once. Confirm the
candidate, fsync actual ref/directories, close the purpose fence, then delete and
sync pending. Advance the owning view only after confirmed completion. No external
effect occurs in this primitive, and no policy ALLOW is memoized.

## Recovery and observations

| Actual state | Permitted local disposition |
| --- | --- |
| No pending, valid ref | Only the committed ref is canonical; orphan objects are not accepted |
| Pending, ref equals base | Explicit recovery may CAS the exact validated candidate under original owner/purpose authority |
| Pending, ref equals candidate | Validate exact candidate/parent/bundle, finish durability and cleanup without a second CAS |
| Other ref, invalid candidate/journal/owner | Refuse; retain evidence; no replacement transaction or external replay |
| Pristine initialization interrupted before pending | Explicit authorized initialization may finish fresh setup; orphan objects confer no state |

Personal setup retains its original marker and PREPARED intent before M1
initialization. A protected, pristine pre-pending setup can resume through the
original exact apply while its original consent is still live. A pending initial
checkpoint requires the existing explicit M1 recovery of its exact candidate
before setup continues. Reconnect/status do not initialize or repair state.
Neither route renews an expired enrollment, adopts an unsafe store, replaces
the plan/token, or launches a Worker. A failed unsafe or expired real enrollment
requires separate operator disposition; a source correction alone is not consent
to change its permissions or repeat setup.

Separately, an already enrolled ordinary personal Issue may receive an explicitly
approved [current execution grant](operations/SAME_ISSUE_CONTINUATION.md). This
does not renew or rewrite admission, repeat setup or reset accounting. The sole
current grant is canonical; prior grants remain in ordinary checkpoint history.

The owning view is invocation/transaction local, bound to process/thread, store,
namespace, ref, repository, author, lock, owner, generation and exact checkpoint.
Pure consumers reuse decoded state only within that qualified lifetime. Fresh
ref/pending/credential/inbox boundaries remain. Owner/generation change, conflict,
interruption, recovery or closing a lease invalidates the view. No persistent
positive-authority cache or alternative reader exists.

Inbox delivery uses the existing atomic no-replace hard-link primitive and bounded
16 KiB envelope. Only exact accepted canonical results can be cleaned. A crash
after acceptance leaves the original delivery for exact-equality cleanup; it does
not rerun a Worker. Only known assignment inbox scratch slots can be recovered.

`inspect()` never creates locks, recovers, dispatches or writes evidence. It returns
SYNCED, UNINITIALIZED, RECOVERY_REQUIRED, or bounded OBSERVATION_UNAVAILABLE under
an actual concurrent writer, with foreground UNKNOWN. A lock does not prove RUNNING.

## Durability and qualification boundary

Git 2.34.1, ordinary owned POSIX directories, flock, hard links, atomic replace and
file/directory fsync are the supported foundation. `core.fsyncObjectFiles=true`
and explicit actual candidate-object/ref/directory syncs are used; no newer Git
reference-fsync option is assumed. Auto-GC/maintenance are disabled for this store.
Process-interruption controls establish recovery ordering, not power-loss survival
of a particular filesystem/controller. Full-product qualification is deferred.

See [D2 implementation and integration map](operations/SINGLE_CANONICAL_M1_D2.md),
[current core inventory](operations/CURRENT_CORE_TEST_INVENTORY.json), and
[qualifier maintenance](qualification/QUALIFIER_MAINTENANCE.md).

Issue #120 prospective network/effect adapters reuse these B/C/D owners. See
[network effect recovery](operations/NETWORK_EFFECT_RECOVERY.md) for original
native stop/claim facts, three-attempt successors, late settlement, provider
guarantees and legacy boundaries. This engineering candidate grants no live
execution, installation, acceptance or release authority.

## Lifecycle projections (#121)

Safely settled unsuccessful/nonexecuted assignments may remain incomplete with
no result. Their original physical/role charges and full immutable inventory are
retained; acceptance selects authenticated contributing judgments separately.
Local action settlement can retain its original checkpoint for historical reads.
Local CI coordination can retain `observation_before`, using the existing
before/before+1 charge convention. General review optionally retains per-phase
material validation digests; unavailable/pending fresh observations retain the
review while current acceptance/effect qualification remains closed.
The existing clock wait choice also supports finite advance. No extra ledger or
execution authority is conferred by these fields. See
[lifecycle recovery](operations/LIFECYCLE_RECOVERY.md).
