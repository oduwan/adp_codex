# Current single-store M1 integration — Issue76 D3

D3 implements the accepted [D1 specification](https://github.com/oduwan/adp_codex/issues/76#issuecomment-7280648094)
on the accepted D2 kernel. D4 final qualification is NOT_RELEASED.

## Current selectors and initialization

One actual `Memory(directory, repository_id, ref=..., author=(name,email))`
uses one bare `coordination.git/`, one direct canonical ref, `control/` and
immutable `inbox/`. Personal `private/` evidence remains inside its owned
namespace; signed private authority/evidence stays outside the canonical
namespace and product roots. Protected canonical roots are the actual
store/control/inbox, not an obsolete checkout.

Personal immutable plan version2 contains directory/store/control/inbox/private/
marker/ref and nullable `backup_repository`. Signed profiles keep their signed
envelope and require this exact memory block:

```json
{"directory":"/owned/m1","ref":"refs/heads/adp/current",
 "author":["Approved identity","approved@example.org"],
 "private_state":"/owned/evidence","owner":"original-session",
 "backup_repository":null}
```

Guided protocol and intent version2 consume that block. The public Codex
projection remains version1, with explicit current enrollment version checking.
Unsupported old plans/intents/profiles fail before setup writes. No automatic
adoption, conversion, mirror backend, old grant reactivation or migration exists.
All current Guard/execution schemas initialize in the first checkpoint.

## Current semantic boundaries

| Consumer | Canonical observation and required facts | Writes / invalidation |
|---|---|---|
| Personal/signed setup | Actual exact namespace/ref/author and current signed or finite personal consent | Actual D2 initialize/claim; original identity on repeat |
| Local RUN / independent roles | Existing owning M1 view, exact requirement lookup, protocol2, source/admin/current consent/Guard and runtime evidence | Existing distinct assignments/accounting/checkpoints; no migration |
| H0→H1→H2 archive | Existing canonical reader, exact semantic bundles and direct parents; original stopped Worker and purpose-bound consent | Guard-first disposition then original M1 result, two distinct checkpoints |
| H2→H3 continuation | Same store and current reader, exact descriptor/consent/parent, unchanged parent terminal facts and counters | One original-purpose H3; explicit finite child authority only |
| Recovery | D2 pending base/candidate/purpose and exact owner/source/evidence; current archive/reconciliation consent | Complete/confirm exact original candidate; no replacement Worker/effect |
| Publication/product/REPORT | Current actual checkpoint/control selectors; original #85 receipt/predecessor/accounting and #86 object proof | Existing one-use dispatch, current authorization, expected-old product CAS, observation/accounting |
| Completion/NEXT | Current independent review/CI, exact completion receipt and native dependencies; new owner/window requires new observation | Existing accepted completion and explicit next enrollment; no stale view across release |
| Status / history | Coherent committed read or honest unavailable; one current-format reader, original local ancestry and protected receipts | No reconciliation, reservation, dispatch, authority renewal or backup |

`personal_history_git` and its two-store/context interface are deleted.
Historical engine/plan/Worker-protocol interpretation is removed. The canonical
reader authenticates current H0/H1/H2/H3 bytes/parents; genuine product-history
worktree/ref/administration checks remain separate. Existing archival and
continuation semantics are functional transitions, not format upgrades.

## Optional export

Off by default. `--use-redundant-copy` selects the product repository;
`--backup-repository owner/repo` requires explicit opt-in and is part of the
approved personal plan or independently signed profile. NEXT retains the
selected option only inside its new approved plan. Personal gh access observes
only the explicitly selected repository metadata, authenticates its actual ID,
node ID and full name, requires current push permission, and pins that identity
before using the existing transport for export. It does not scan repositories
or fabricate an identity. Signed installation access remains confined to its
original immutable repository scope; an alternate destination without a matching
approved credential is `UNAVAILABLE`, with no scope widening.

Exports use existing supervised GitHub transports, the original configured
10/150/128 limits (and original finite personal/signed expiry), `adp/backup` and
`.adp/backup/<repository-digest>/<identity-digest>/snapshot.json`. The Contents
API writes one bounded file with expected existing blob SHA; an absent service
branch uses the existing exact expected-absent, non-force native ref CAS seeded
from an observed default commit. There is no extra local repository, reservation,
checkpoint, persistent inventory, retry, restore or backup approval protocol.
A backup invoked inside a mandatory network operation is skipped without
spending or tightening that operation's Budget. Otherwise metadata, branch
creation and export share one independent ordinary bounded backup operation.
It creates no M2 requirement or reservation.

The actual default branch is observed initially and immediately before each
backup mutation; `adp/backup` as default refuses. Personal export also refuses
if either the admitted original checkout or feature worktree currently uses
that branch in the destination repository. Signed export checks all selected
task workspaces. The branch name in another repository is a distinct ref.

The bounded non-restorable snapshot contains the actual checkpoint, exact full
committed bundle digest, repository/ticket identity, revision/generation/sequence,
task epochs, assignments and accepted outcomes; execution stages, stopped-job
outcomes and bounded portable references; Guard counters/disposition; effect
operation/revision/ref/status and observed references; recorded publications;
Product flow/pull/gate/merge facts; lifecycle phase; track slot completion and
disposition; and ticket-effect identity/status/reference. These are projections
of the actual committed state, not a second journal or authority record.
Opaque evidence IDs, literal refs and public GitHub references are retained;
private reference paths become null (result evidence also reports its excluded
count). It excludes owner credentials/hash, active permits, raw Worker/context/
prompt/log/receipt content, summaries, feedback, private paths and action payloads.
Existing credential-shape checks and the 64KiB JSON limit apply. Oversize is
unavailable; no truncation or limit increase. This is observational committed
state, not a portable restore image or execution authority.

| Actual milestone path | Export hook | Repeat prevention |
|---|---|---|
| Personal PR | New PR_PRESENT with RECORDED accounting after intent returns | Existing pull / stopped accounting / reconcile-only skip |
| Personal completion | After actual accepted completion returns | Existing exact completion receipt skips |
| Signed ProductFlow PR | After new observed PR, original accounting and durable finish; accepted-review early return is also covered | Existing pull skips |
| Generic Conductor PR | After original publication/report accounting and COMPLETE checkpoint | Existing exact generation/task/source OBSERVED action skips |
| Signed track completion | After actual first COMPLETE slot commit | Existing COMPLETE slot skips; product flow defers to track |
| Standalone ProductFlow/Conductor completion | After actual COMPLETE checkpoint | Completed task does not re-enter publication |

Status, preview, reconnect, original-effect reconciliation and ordinary M1
checkpoints do not export. Failures return BACKUP_FAILED/UNAVAILABLE warnings;
no product success is revoked. Optional services never bind the product M1
control directory. An unconfirmed backup remains UNKNOWN in its own service,
the bounded warning and existing supervisor evidence; it does not create a
product `network-stop` receipt or participate in mandatory quiescence, handoff
or NEXT. There is no new backup hazard store, recovery workflow or automatic
retry. Genuine product stop receipts remain untouched and still block mandatory
progression. No confirmed stop is represented as confirmed remote delivery.
No real GitHub backup or pilot effect is part of D3 verification.

## Evidence and stage limits

The existing active current-format inventory and qualifier are extended only
for affected D3 controls. Historical tests, fixture seals, exceptions and outcomes
remain source-attributed; old mirror/old-engine fixture representations are
retired, not resealed. The 22 unaffected D2 core methods can retain exact original
3.11/3.12 evidence with dependency review; shared CLI registration is checked
fresh. Synthetic external/Worker fixtures are explicitly labeled.

D3 focused tests do not qualify actual Codex, live GitHub, optional backup access,
power-loss durability, all signed project-provider combinations or a complete
three-Issue lifecycle. D4 matching RUN/fresh/publication macro measurements,
final current-format qualification, full #58, pilots, installation and merge
remain NOTRUN / not released. No live or previous pilot state is touched.
