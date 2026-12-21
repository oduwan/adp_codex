# Causal observations and compact CLI results — Issue80

These are bounded observations on the existing runtime Budget, not execution
rights, a journal, or a liveness controller. Original consent, 10/150/128 defaults,
M1/M2 decisions, independent reviews, CI, CAS and uncertainty recovery are unchanged.
The operator may select a fresh request ceiling through 60 seconds; retained
consent still tightens that setting. `network.stop_boundary` now measures the
existing local hazard-file durability work inside the original request deadline.
The exact original causes of A2's earlier status refusal, A3 and Pilot B remain
UNKNOWN; a prospective control cannot reconstruct them. The overwritten original
full pilot PUSH diagnostic is unavailable. These prospective controls do not
reconstruct or replace authentic historical evidence.

## Private retention and settled nonexecution (#154)

An authenticated enrollment keeps the latest projection at
`private/runtime-diagnostics.json`. A RETAINED receipt's `sha256` also addresses
the exact bytes at `private/runtime-diagnostics/<sha256>.json`. This private
diagnostic owner retains at most **16 distinct records**, each within the existing
131072-byte limit. Sixteen matches the small request/refusal tail; it is a fixed
diagnostic bound, not a configurable execution policy or permanent archive.
Before replacing latest, retention preserves its original bytes and the new
record. Older records are evicted by file modification time (name breaks ties),
excluding those two records. Later invocations can eventually evict either;
retain an independently authorized private copy if longer history is needed.
Interrupted or failed retention may leave partial private copies and returns
UNAVAILABLE; it never replaces execution truth, masks an operation's exception,
changes its exit code, grants authority or causes a retry. The ordinary owning
foreground-invocation discipline still applies. No diagnostic is a recovery
prerequisite, nonlaunch proof, or input to execution/settlement.

Finalization is serialized by the protected `private/runtime-diagnostics.lock`
using nonblocking OS flock, separate from execution and canonical leases. A busy
sink immediately returns UNAVAILABLE without waiting or retrying; execution and
factual reconciliation retain their original result and authority. The lock is
never deleted to recover ownership; the OS releases it on process exit.

Inside the owned private diagnostic archive, `.adp-tmp-<64 hex>` is the reserved
scratch namespace of `storage.atomic`. Under the existing cooperative private
storage contract, bounded, owned, protected regular single-link scratch is discarded
under the diagnostic lock, never interpreted as retained evidence, even if its
bytes are complete. A delivered two-link record is recovered only with its exact
deterministic slot, matching inode and valid byte digest, then regains the usual
single-link protection. The fixed latest-file slot is also checked before cleanup.
Foreign names, unsafe files and contradictory links are refused without deleting
them. Inventory traversal is bounded by the existing sixteen-record limit plus
at most sixteen reserved scratch entries; scratch is not part of the retained
record tail. No missing historical diagnostic is reconstructed.

Status receipts remain `OBSERVED_NOT_PERSISTED`: their digest describes the
returned observation, not an archived record. Status creates no diagnostic
archive, replaces no latest file, and evicts nothing. Failure and reconciliation
records independently identify their command and actual scope outcome. RETURNED
describes the scope outcome. The public `last_operation` carries the safe
summary of the invocation's final root even if the private size limit removes
every detailed root. If recording that final summary fails, the receipt omits
`last_operation` and the private projection reports the recording error.

An original settled effect result explicitly reports
`factual_settlement: RECORDED` after canonical factual accounting returns.
`operation_succeeded: false` with NOT_DISPATCHED / NOT_STARTED / NONE / NOTRUN
means publication did not occur. The compatible exit code remains **4** for
`NETWORK_ATTEMPT_STOPPED`; this does not request another reconciliation.
Inspect the authentic facts and current Guard/authority before proposing an
eligible successor. A result without recorded settlement, an unresolved effect,
or pending accounting has no such completion claim. For unknown/conflicting
effects, `operation_succeeded` is null; recorded uncertainty is not success,
quiescence or retry authority. Publication presence still is not acceptance.

Explicit publication proof predicates, execution-consent admission, Guard
refusal and resource predicates carry fixed safe cause/phase/clock labels.
`terminal_cause` in the private operation and public last-operation summary is
the sanitized cause associated with the propagated exception. PROOF, ADMISSION
and BUDGET are source-owned phases; Guard observation/abandonment refusals use
ACCOUNTING. These are separate from a measured work span or last
request event. Reporting labels preserve the original exception class and
transport flags; in particular a labelled ordinary ADPError does not become an
AuthorizationPredicate or typed nonlaunch proof. Unknown helper exceptions are
not classified by their text, a missing event or an earlier caught failure.

## Causal boundaries

The existing `runtime-diagnostics.json` records both successful and unsuccessful
external operations. Its fixed-label request tail binds an operation-local
ordinal, method and safe route category to monotonic elapsed time, the original
request deadline and remaining request/operation allowances. Raw paths, URL/query
text, payloads, tokens, headers, verifier messages and host identities are excluded.
The last 16 requests and last 16 events per request are bounded; dropped counts
and operation truncation are explicit. Original stop/response receipts remain the
source of effect evidence; diagnostics never authenticate or renew them.

| Observed fact | What it establishes |
| --- | --- |
| request admitted / adapter entered | Budget attempt / entry into the selected transport; neither proves child launch nor on-wire delivery |
| supervisor probe requested/returned | Capability probe boundary, separate from credential or HTTP execution |
| credential/http supervision requested | Execution requested; process launch still unproven |
| credential/http supervisor launched | Actual successful supervisor Popen; child launch and delivery remain UNKNOWN |
| child exit observed | Valid existing stop receipt includes an actual child exit; no invented child start timestamp or on-wire event |
| confirmed / unconfirmed stop | Containment fact only; a stopped request may still have uncertain delivery |
| effect dispatch requested / acknowledged / response retained | Existing effect adapter and original receipt boundaries; ACK is not independent PRESENT |
| effect observed / accounted / settled | Existing independent observation, canonical accounting and settlement boundaries; presence is not acceptance |

Typed request deadline, operation time/count, expired consent, credential,
recipient, response, HTTP status and unconfirmed-stop causes survive the native
and public adapters. A local prelaunch timeout may prove that its own command did
not launch. An outer prelaunch state cannot prove that a nested callback stopped.
Foreign uncertainty preserves the hazard and its original request identity.
Unknown inner stage stays UNKNOWN rather than borrowing an outer stage. Native
HTTP refusal includes the actual bounded status code, without error body text.

`final_refusal` identifies a propagated known terminal cause. `observed_refusals`
may include an inner refusal caught during legitimate observation/recovery; this
does not make it the terminal cause of a returned UNKNOWN or successful result.
`failure_stage` is explicitly the first observed exception span, including caught
exceptions. The terminal request/stage fields separately correlate a propagated
cause. A last reached stage is not proof of a missing subsequent stage or exact
unknown failing predicate. Nested/inclusive work times overlap and must not be
summed as wall time. `transport_calls` counts adapter entries, not wire requests.
Legacy urllib readers keep their existing socket/late-return semantics; no child
launch is attributed to them.

For external commands the public result includes the bounded diagnostic receipt
and last-operation summary. Status commands return `OBSERVED_NOT_PERSISTED`
diagnostics and never replace the private diagnostic file or perform effect
reconciliation. No output is used to authorize another operation.

The bounded public timing view exposes root and child intervals, D2 request
counts, observed task charge and the unassigned part of the measured prefix.
See the [Personal controller result and timing guide](PERSONAL_CONTROLLER_RESULTS.md)
for the field types, coverage rules and cross-command decision and wait examples.

## Status and foreground work

The unchanged Guard can return FORENSIC_REQUIRED for an active normal reservation
because replacement attempts must be fenced. The personal status projection also
shows the observed disposition: ACTIVE_RESERVATION, EXPIRED_RESERVATION,
ACTIVE_CAMPAIGN, FORENSIC_REQUIRED, STOP_UNSAFE or operator decision, plus actual
exhausted counter names. An active reservation alone is neither a running process
nor a terminal failure. RUNNING requires an actual bound runtime observation and
its current pending M1 assignment, generation and source. Owner identity, a
SUBMITTED row or an invocation lock alone is insufficient.

Unavailable canonical observation exposes UNKNOWN foreground liveness. Do not
cancel foreground work, reset a reservation or dispatch a replacement solely from
that status. A coherent concurrent owning view is deferred to #75/#83. Status
performs no registration, evidence issuance, accounting, cancellation or owner
transition. Track status reports the actual unresolved network/effect/Guard
predicate and still refuses forward admission. A qualified historical accounting
parent is not mislabeled as the current episode's active disposition.

Known path ownership/permission and stale source/review predicates select fixed
actionable reasons; ADP never repairs permissions automatically. Arbitrary errors
remain sanitized UNKNOWN. Prospective evidence does not establish a historical
refusal's exact cause.

## Complete proposals and compact results

CLI output defaults to compact JSON. `adp --pretty ...` restores the former
indented representation with exactly the same JSON fields and values. It is an
output option, not new consent. Plan/preview still show all material repository,
original Issue, SHA/ref, paths, checks, authority, operations and finite limits.
Read that full safe proposal before approving its exact original token; a digest
alone is not informed consent. Reinspect with the same plan arguments and original
`--approve` token within its unchanged validity if needed; do not renew it.

Only a successful personal apply omits the already approved full plan from its
routine response (`plan: null`, permitted by v1). The exact approval and enrolled
repository/Issue/source/directory remain; the original full plan is unchanged in
the existing protected enrollment. Declined apply and proposals retain the full
plan. Signed-mode projection schema and rights are unchanged. Actual emitted
UTF-8 byte comparisons are reported separately; token usage is not measured.

## Residual correction: status inventory and associated response causes

The one personal status classification is `status`, `track-status`,
`publication-status`, `product-status`, `report-status`. The real parser inventory
is checked against that classification for both personal and Codex dispatch.
`pr-status` is not a supported alias. All five preserve the original retained
diagnostic file and state, including refused/unavailable observations. Ordinary
non-status external operations still retain their own latest diagnostics.

An optional immutable `causal` tuple on the existing internal transport Response
carries only closed, sanitized scalars: reason, original ordinal/stage/HTTP status,
original correlated stop disposition and same-clock request bounds. Default None
preserves legacy construction, equality and repr; Snapshot, Plan, canonical
ExternalObservation, M1/M2 and effect receipt schemas are unchanged. This is
non-authoritative, invocation-local data, not another evidence ledger, authority
cache or global last error. It is never inferred from the last observed refusal.

PersonalDiscoveryRead, M4 header validation and the forge response adapter preserve
that exact response's metadata. Failed mandatory original reads, current feature
policy, project policy and required forge identity/inventory/detail predicates can
promote their selected response's cause using the existing ADPError. A domain
FEATURE_POLICY_UNVERIFIED or OWNERSHIP_UNAVAILABLE can retain the lower cause
without publishing raw errors. The existing Budget final summary uses this explicit
association, not earlier caught events. Required original failure promotion crosses
the ordinary M4 error conversion using a transient exception marker set only by
the rejecting consumer. It grants no rights and is excluded from output metadata.
Ordinary non-promoted M4 partial inventories keep their previous behavior.

Exactly recognized private-plan-disabled 403 results remain handled data; their
successful fallback carries no terminal refusal. POST response uncertainty may
also be handled by the existing independent PRESENT observation. It does not
inherit an old failure into later unrelated refusal. Unavailable required reads
remain distinct from absence. A genuinely unknown cause stays UNKNOWN. Existing
PUSH/MERGE observers retain UNKNOWN for pre-existing hazard/untyped uncertainty,
but preserve known failure from their actual current required ref/commit query.
Post-response BudgetRefusal and EffectReceiptError still follow #85's unchanged
durable-response and observation-only reconciliation paths.

Stop facts remain scoped to the original correlated request. A confirmed inner
request stop does not establish an enclosing callback's stop: its durable hazard
may still be unresolved. Response promotion never sets the live
`transport_stopped` control flag, clears a hazard or renews an original deadline.
No new cause is reconstructed for A2, A3 or Pilot B. Unknown ordinal, stage or
bounds are not filled from a different request, current clock or recent event.

## Request accounting across bounded detail (#186)

The private `request_accounting` projection counts completed root Budgets once,
including when a summary cannot be recorded or the 64-root ring evicts it.
`completed.transport_calls` counts entries at the original Budget transport
boundary. `transport.invoked` records invocation after that boundary and any
original pre-invocation gate. `request_attempts`, admission, registration,
transport invocation, child launch, native client entry, response receipt,
decoding, validation, stop, acknowledgements, ref effect and settlement are
separate observations. Stage totals can overlap. A request can reach several
stages. Per-target stage counts count each request once at a given stage.

`summary_omitted` counts what the summary ring lost. `detail.outside` counts
completed root evidence outside the detailed roots that fit the encoded limit.
`detail.omitted_inside` counts transport calls, request records and event
records omitted within those roots. `detail.retained.transport_calls`
requires a retained request record that reached the Budget transport
boundary. The original 16-request and 16-event tails apply before the encoded
131072-byte limit. A retained request can have lost some event rows and still
show the reached stages. Discovery adapter entries that never reach a decorated
or CAS request boundary have their own bounded evidence. These entries do not
establish native HTTP, Budget admission or on-wire delivery. Pre-existing reports
without accounting or optional fields supply unknowns. A captured zero is an
observation for the stated boundary.

Target and page identifiers compare operands within one invocation. A random
in-memory key and repository namespace scope the opaque values. Tokens change
on a new invocation and do not grant reuse. REST filters and GraphQL operands
distinguish reads on the same route. Response versions and check roles describe
what happened to a target during a particular observation. A valid JSON
envelope can carry an object that fails binding to the requested target.
Ref versions require the expected repository and exact ref in the response.

The Product source/base read and the independent policy recheck retain their
own purposes even when they use the same GraphQL query. For a bound default
branch, `observed_base_version` compares the base revision separately from
the requested feature's `REF_OID`. For original Issue reads,
`ISSUE_OPENING_READ` and `ISSUE_STABILITY_CHECK` mark the two reads on either
side of the existing context reads. A bound response carries an opaque
`ISSUE_REVISION` derived from the semantic revision used by the stability
comparison. Missing, invalid or unrelated responses leave that version
unknown. `authorization_fence` retains the enclosing final authorization
when the request has a more specific purpose.

Client entry follows
positive native evidence at the HTTP call boundary. An authenticated child
launch or a stopped child alone leaves client entry unknown. A response
observed by the native child can still fail validation. No timestamp or
wire delivery is inferred from these milestones. The bound supervisor strips
the fixed markers from its existing captured output before hashing the
original response. Unbound native calls sample the same markers from the
existing pipe. If the original boundary supplies no markers or positive
nonlaunch evidence, client entry remains unknown. The first refusal retains
its original request, stage and deadline.

At most 32 target/page combinations contribute individual stage counts per
invocation. Further combinations contribute to `target_overflow`. Unsupported
operands contribute to `unknown_target`. These counts survive eviction of their
detailed row and carry no raw target mapping. Request, span and root offsets are
relative to their recorded parent on the invocation's monotonic clock. CPU
samples cover the current process. The optional task-charge projection covers
observed commits of existing task settlements, with measured monotonic usage
and interruption bounds separately labeled. Inclusive wall spans can overlap
and cannot be summed as task charge, exclusive wall time or service latency.
