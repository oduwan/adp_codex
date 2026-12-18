# Original external-effect evidence and accounting — Issue85

This design implements only the operator's #85 separation under #72. It does
not authorize a pilot, old-state recovery, a new execution window, acceptance,
or subsequent queued engineering. Defaults remain10/150/128. The dedicated
single-writer trust model is unchanged.

## G0 and unchanged public contracts

The post-CAS PUSH settlement called live mutation consent and writable policy
before OBSERVED. PR identity/policy follow-up, MERGE accounting and REPORT's
comment/delta/accounting have equivalent interruption windows. A lower window
exists in GitHubCAS.request: transport can return stopped, then the resource
check can throw before the structured response reaches the effect adapter.
The public Pilot B evidence demonstrates acknowledged CAS and later presence,
not its exact original observe result, low-level exception or timely stop margin.

Use one bounded immutable response/stop receipt beside the existing original
claim in Memory.control. It is not a mutable ledger, index, ALLOW cache or source
of execution rights. At most one file per existing canonical action (maximum32).
The existing journal remains the only execution state; its closed action fields
and versions, M1/M2 schemas and migrations are unchanged. Missing legacy receipt
means UNKNOWN; old records, grants, pending observations and latches are preserved.
Do not overload ExternalObservation with ACK or infer ACK from a later GET.

The receipt binds immutable action operands/plan, exact repository/target/source,
claim, original owner/generation, iteration/Guard task epoch and actual direct
response/stop evidence. It is retained before post-response resource refusal;
no expired-budget GET or second effect may follow. Request/operation timeliness
is separate from observation/accounting time; later server timestamps or a
missing hazard file do not prove original timely stop. Receipt persistence must
not checkpoint mid-upload or change pinned intent/subject while writes remain.

| Boundary | Durable fact | Rights and recovery |
| --- | --- | --- |
| PREPARED, no qualified dispatch | Original action/claim state only | No reconstructed capability; absent/unknown stays unresolved |
| SUBMITTED, request uncertain | Original intent and hazard; ACK/stop UNKNOWN | No retry; unknown process stop remains a hard fence |
| Direct stopped response | Immutable bounded ACK=KNOWN/UNKNOWN and original stop/timing | ACK is not independent PRESENT; resource refusal still propagates |
| Exact independent observer PRESENT | Existing action OBSERVED under actual M1 lock/CAS | No current write-policy or expired mutation-consent gate; current local owner/context mandatory |
| Local accounting pending | Existing original pending observation/reservation | Existing Guard.observe only, exact permit and canonical subject |
| Guard accounted | Actual canonical last observation/counters/latch | Exact idempotent replay, including closed unsafe normalization; never observe twice |
| Future effect/acceptance | Existing independent policy/review/CI/consent gates | No new grant, progress reset or acceptance from historical ACK/PRESENT |

A bounded separately approved observation-only invocation may reconcile the same
original intent. It must branch before admission, registration, upgrade,
reservation or dispatch. It may not issue changing HTTP requests. Read-only
status never writes. Current source/incarnation/owner and exact original evidence
must match; a new owner or task is not authorized by an old receipt.

## Existing M2 late semantics

Proven timely execution recorded after the original Guard deadline still stops
under the accepted clock semantics. It is distinct evidence, not permission to
restore ALLOW. Late accounting submits UNKNOWN/containment, preserves unresolved
criteria and original counters, and never claims Worker execution timed out.
Already unsafe/operator state is not reset. A crash after Guard commit recognizes
only the same permit sequence, action, context and evidence and the exact closed
unsafe normalization; actual canonical output is returned, never overwritten by
the earlier proposed PASS. Any broader late-policy/acceptance change requires an
operator decision before implementation.

Independent G0 architecture review found this conservative design feasible
without public M2/schema/authority changes. Focused implementation and exact-HEAD
source/security/evidence reviews are separate gates. Private historical pilot
state is outside the engineering workspace and is neither read nor modified.

## Original-effect reconciliation

The existing personal/Codex `publish`, `pr-create`, `merge` and `report` commands
accept `--reconcile-only --authorize-memory-write --reviewed <original-token>`.
Use the same repository, enrollment directory, remote and original approval.
Codex commands also require their existing `--personal` selection. This is a
separate local accounting approval, not renewed publication or merge permission.
It cannot create an intent, claim, reservation, worker or new execution window.
The original resource caps still bound these reads. Old grants/deadlines are
unchanged. Unconfirmed network stop remains a hard refusal, even if a ref exists.

Read-only status commands do not perform reconciliation. Reconciliation checks
the original physical administration, source HEAD/ref/tree, clean worktree and
hidden index flags, original one-use claim/path, M1 owner/generation/iteration/
epoch and native repository/effect evidence. It does not require the old write
permission still to exist. Missing legacy ACK evidence remains UNKNOWN; missing
or foreign original claims refuse. Unsupported PREPARED/legacy incarnation states
remain observation-only. A legacy Product row can reconcile only an already
submitted exact current original subject; it is never upgraded into new rights.

The receipt's monotonic `started_ns` is the **operation** start, not a transport
process launch time. The captured stop/decoding handoff time is an upper bound
after confirmed transport stop, with original request/operation deadlines and
original Guard interval retained. Positive bounds prove the stop was no later
than that handoff; false or absent bounds mean timely stop is UNKNOWN, not proven
late execution. Its host-domain fingerprint authenticates the existing local
execution context; later monotonic clock readings are never compared across a
restart. Only digests and bounded scalar evidence are retained, not response
bodies, credentials, stderr, prompts or host names.

Canonical OBSERVED, private observation/pending state, Guard accounting and
private accounting cleanup are separate existing checkpoints. Interruption may
leave any prefix; replay verifies the same original claim, source and incarnation
and reuses the actual committed fact/result. M1's explicit pending-CAS recovery
is still required if canonical health is not SYNCED. No GitHub write is repeated.
REPORT authenticates the exact own comment before later scope-delta normalization;
a scope/policy refusal after this boundary cannot erase its observed/accounted
fact. Completion and NEXT retain independent current checks and original approval.

## Residual review: predecessor admission (F1)

Presence, canonical OBSERVED, original accounting and eligibility are separate.
The read-only `ExecutionJournal.effect_accounting()` projection binds the original
permit context, sequence, action, evidence reference and actual Guard result.
`PersonalProduct.predecessors()` consumes that projection at forward admission
and final effect boundaries. It neither observes nor reserves. A known incomplete
PUSH or PR blocks a new requirement, consent, worker or external effect. Missing
original private evidence cannot turn an existing canonical action or attempted
effect Guard into an unattempted legacy state.

The existing `personal-merge` coordinator reservation also blocks a distinct
forward operation until original accounting clears it. Only that exact original
MERGE id/permit may resume; its internal current-CI observation is not a new
operation. This closes the pre-canonical MERGE interruption prefix without a
global Guard or another lifecycle record. `qualified()` retains its independent
current CI Guard check before Reviewer/MERGE qualification; an observed native
result cannot substitute for its original accounting.

| Forward boundary | Required predecessor | Retained independent gate |
| --- | --- | --- |
| PUSH → PR | Exact retained PUSH, OBSERVED and timely PASS accounting, normal ALLOW | Current scope, code Reviewer, source, permissions and M3 |
| PR → CI / Product Reviewer / MERGE | Same exact settled PR and PUSH | Project CI provenance, exact-SHA independent review and current merge authority |
| Correction / corrected publication | Previous exact settled PUSH and PR; original contexts, not the corrected SHA | Existing correction feedback, fresh code review and exact CAS |
| MERGE → completion | Existing verified merge status plus current settled Guards and OBSERVED actions | Actual CI, reviews and explicit product acceptance |
| REPORT → NEXT / native prerequisite | Exact canonical report publication and current settled Guards | Actual accepted original, current native closure, new scope review and enrollment |

An exact current in-flight effect is not its own predecessor. Only its original
id, stored permit (or exact existing write-ahead adoption prefix), context, action,
sequence and live bounds may be excluded. A subsequent publication on the same
requirement can retain the immediately preceding accounted result while that
exact next reservation is active. No old ALLOW decision is reused. The transport
still checks the actual current canonical checkpoint before dispatch.

The historical accepted-completion checkpoint alone cannot qualify a prerequisite
after a newer terminal REPORT. `PersonalTrack.accepted()` also checks current
canonical Guards. Its only active exception is the already authenticated exact
REPORT overlay used by the existing pre-effect proof; other Guards, protected
historical episode identity and terminal latches remain mandatory. Owner release
and historical expiry do not renew authority.

Status and original-effect reconciliation are outside forward admission. The
separately approved original reconcile branch remains available after expiry or
STOP_UNSAFE under its own identity, source, stop and owner conditions. It cannot
allocate a replacement effect or restore progression rights.

## Residual review: factual status (F2)

Unmerged PR status reports remote draft/readiness separately from canonical
status, original accounting and Guard disposition. Pending accounting projects
`PRODUCT_EFFECT_UNCERTAIN`; terminal accounting projects
`PR_PRESENT_GUARD_STOPPED`. Neither grants subsequent operations.

`report-status` independently observes the original comment without writing. The
prefixes SUBMITTED, OBSERVED-before-accounting, accounted-before-private-delta,
and private-delta-before-canonical-publication cannot project REPORTED. REPORTED
requires the same native/private/canonical observation, exact canonical publication
tuple, cleared coordination, original recorded accounting and ALLOW. Otherwise
the result is `REPORT_OBSERVED_UNACCOUNTED` or `REPORT_PRESENT_GUARD_STOPPED`.
Reading status never settles or updates either canonical or private evidence.

## Deferred overlap (F3; no optimization in this correction)

`PersonalReport.report()` submits through `GitHubProductForge.submit()` and the
base forge's post-response `observe()`/comment inventory. `reconcile_report()`
may then call `observed_report()`, which performs another forge observation and
an explicit inventory to bind the exact comment. These are source-supported
overlapping inventory paths, not measured redundant request counts. Subsequent
`current_original()` and `own_report_delta()` make a distinct scope judgment.
Reassessment belongs to #75/#77/#79/#78. This correction does not remove those
calls or claim a performance improvement; #85's prior code growth and inspections
remain part of that future baseline.

## Prospective E adapters (#120)

The original response-envelope rules above remain historical/legacy semantics.
New C-bound effects use original native whole-tree stop and factual settlement,
including authentic late accounting. See [network effect recovery](NETWORK_EFFECT_RECOVERY.md).
Private bounded original HTTP captures now retain native provenance where needed;
credential output and public diagnostics remain excluded. No old receipt or grant
is rewritten into prospective authority.
