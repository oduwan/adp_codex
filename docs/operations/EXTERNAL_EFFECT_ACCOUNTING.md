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
