# Network/effect recovery — scoped #120 candidate

Entry is operator-accepted B/C/D at `82f4af0bd2f9f10a97823d02d1ee3fed37aebc1c`
(tree `cb447589085435282b6e653230d172322296539a`). This is E's adapter
contract. F's lifecycle/default composition and G's first-PR/acceptance/NEXT
proof remain separately assigned. Internal review does not grant operator
acceptance, installation, target execution, merge or release authority.

## Existing owners and persistent facts

The existing ExecutionJournal action (or ticket unit) retains one optional
`effect` record: original Guard action/context/sequence seed, logical identity,
predecessor permit, original admitted permit, REQUEST dispatch clock and canonical
facts checkpoint. Guard alone admits and charges attempts. The fixed policy is
three TOTAL admitted physical attempts, including proven nonlaunch; reconciliation
spends no attempt and creates no execution authority. No Issue HTTP meter exists.
Safely settled unsuccessful predecessors remain immutable and visible.

An original one-use claim precedes SUBMITTED. Its private native owner binds that
claim digest, repository and original dispatch clock to immutable acknowledgements,
transfer/effect phase, and the current/final exact request. Request nonce, route,
method and payload digest bind the native supervisor intent. The existing supervisor
seals PID/subject, whole-tree stop and bounded output digest with its launch nonce
and clock domain. HTTP output is a protected, bounded original response capture;
credential stdout is never captured. Public diagnostics contain only existing
closed causal labels and bounded scalar counts, never private response/error text.
These are original dispatch/receipt facts inside existing effect/transport owners,
not another coordination or accounting ledger.

Ordinary CAS-service GETs retain only their existing current private stop fence and
native request identity. Cold recovery authenticates its original stop before
clearing it. There is no canonical GET admission, proof transaction or history
scan. Ordinary synchronous discovery, account, CI and legacy forge requests reuse
the existing supervised HTTP exchange and their existing closed route grammars.
Installed/personal readers bind a single current native slot to their existing
protected owner; general CI uses its existing observation owner. Every cold get
authenticates the original stop before replacing the slot. Old inflight state
with no original native evidence stays UNKNOWN, including a new policy/request
alias. A stopped read can permit a newly charged observation; it cannot refund
a count or promote a cached result. Native read uncertainty also participates
in existing quiescence/task-clock and personal lost-check-delivery gates. There
is no per-GET canonical transaction or new history ledger.

A required Issue page that leaves coverage incomplete retains its own cause.
The cause stays visible if a later required read or its admission refuses,
alongside any later stop uncertainty. A governing Issue read preserves its
own attributed refusal when it is the first failure. Settled publication
effect facts remain visible when the page has no typed cause. Optional
discovery continues to record partial coverage. When a live credential child
reaches its request or operation deadline and its stop is confirmed before
HTTP supervision, the diagnostic records the expired bound and
`http_client: NOT_STARTED`. A
credential receipt alone after restart still leaves HTTP launch uncertain.
The diagnostic field grants no authority to clear a stop fence or retry.

Their absolute complete-response deadline includes startup/body collection;
termination/reaping uses the existing finite cleanup boundary. Typed unknown stop
propagates through discovery hydration and CI observation without a follow-up read
or an invented unavailable/PASS result. The original receipt path remains required
for any later stop reconciliation; elapsed time is never stop proof.

Cold effect recovery verifies the original claim against its canonical owner;
per-request reads reuse the already-bound immutable owner without rereading Git
checkpoints. Each operation retains its original Budget/request ceiling across
nested reads, credential work, transfer and final mutation. Re-entering an existing
physical effect cannot renew its original REQUEST clock. Active network time is
inside the one cumulative task interval and counts once. Real consent/credential
expiry, revocation, source/administration/owner and final authority fences remain.

## Settlement and successor admission

Personal PUSH bookkeeping before physical admission is not a stopped attempt.
An exact saved original intent may precede declaration; a canonical declaration
may remain PREPARED or carry the exact UNKNOWN/network:unadmitted observation
after a proven refusal. The existing Guard recognizes quiescence only from the
same original seed/context/sequence, no permit/clock/facts/active reservation and
no contradictory native claim/owner. The narrow existing exhausted-fourth refusal
witness remains terminal. No predecessor, physical charge or settlement is added.
The exact protected publication owner authenticates private-only initial roots
against their task and original history. Current preview/continuation can reuse
these unadmitted facts, while actual admission remains with the same C owner.
Other effect types and legacy admission ordering keep their existing contracts.

PREPARED plus a consumed claim is nonexecution only when the canonical original
phase and exact native ownership positively prove it. SUBMITTED with missing native
telemetry remains UNKNOWN. A completed fixed synchronous predicate can prove only
the current request's nonlaunch. Arbitrary exceptions, credential-only stop with no
HTTP launch disposition, nested uncertainty and an anonymous old stop marker cannot.

A stopped partial transfer preserves acknowledgements. Only a distinct eligible
C successor may continue the same reviewed publication; it inherits exactly those
acknowledged immutable OIDs and uploads the remaining closure. The old claim,
permit, counters, receipts and action are retained. The final ref/CAS and every
object still require the existing current checks. Clearing the last request never
settles earlier uploads or the enclosing consumed action by itself.

Original facts are settled before current applicability/adoption checks, including
a crash after Guard admission or settlement but before journal projection. A late
response/stop/readback can refine original uncertainty and complete exact-once
accounting after expiry. This grants no old dispatch permission or judgment
acceptance. Current source/consent checks may still refuse forward progress. MERGE consumers
retain the original response/stop UTC witness for CI-at-merge; later accounting
time cannot replace missing original timing.
Unadmitted declarations remain distinguishable from attempted effects; exhausted
three-attempt lineages preserve completed work and require an operator decision.
No automatic escalation, allowance extension, reset or re-enrollment occurs.

General Conductor returns from each settled external effect to its existing
nonexecuting coordination purpose. Original M1 assignments are retired only after
authentic stopped/nonexecution settlement; no Worker result or independent review
is manufactured. Personal owners retain their completed Developer/review receipts.
Legacy bare-Git and historical records retain original readback/expected-old
semantics and acquire no native HTTP recovery authority. A legacy SUBMITTED effect
cannot be redispatched merely because readback is absent.

## Provider guarantees and owner coverage

| Owner/effect | Actual guarantee and recovery | Focused controls |
| --- | --- | --- |
| Personal/general GitHub PUSH | Identical immutable Git Data objects may be transferred again. Acknowledged OIDs continue to a distinct physical successor. Atomic `updateRefs` compares exact before/new OIDs; applied lost response adopts exact readback. Changed ref or missing readback stays fenced. | `test_network_recovery`, `test_network_git`, `test_publication_write_fence` |
| PR | Non-idempotent POST. Exact unique native repository/source/base/body/title/draft, original claim and author must match. Empty listing grants no replay. Personal actor is pinned by original account; App actor after cold loss needs the original successful native creation response. | `test_network_recovery`, `test_github_product_flow`, `test_personal_network_effects` |
| MERGE | Native PUT compares reviewed HEAD; base is freshly observed, **not provider CAS**. Reconcile exact merged tree/ancestry/actor; unresolved response cannot be blindly replayed. | `test_personal_network_effects`, `test_github_product_flow` |
| REPORT | Non-idempotent comment POST. Exact own unique native comment/target/body/marker, preserved original claim and accounting; no empty-list replay. | `test_personal_network_effects`, `test_personal_report`, `test_personal_report_recovery`, `test_github_product_flow` |
| Ticket title/body PATCH | Existing per-unit claim, exact original/current/native after-state and archive witness. Observed-version assent is retained; provider has **no version CAS**. Concurrent change remains conflict. | `test_autonomous_lifecycle.TicketPublicationTests` |
| Native dependency add/remove | Existing per-unit POST/DELETE and exact native edge witness. Changed/ambiguous state is conflict/UNKNOWN, no blind mutation replay. | `test_autonomous_lifecycle.TicketPublicationTests` |
| Native request/stop | Original protected supervisor receipt/output can recover a lost parent handoff. Missing or substituted receipt cannot. Native documented rejection differs from generic errors. | `test_native_request_recovery`, `test_network_http`, `test_request_nonlaunch` |
| Synchronous read/mutation transport | Existing native child, fixed TLS origin/no redirects, original input/response/header bounds and finite whole response/cleanup. | `test_bounded_http_ports`, affected discovery/CI/runtime tests |

Provider references: [GraphQL Git ref comparison](https://docs.github.com/en/graphql/reference/git),
[PR creation and HEAD merge parameter/statuses](https://docs.github.com/en/rest/pulls/pulls?apiVersion=latest),
[comment creation](https://docs.github.com/en/rest/issues/comments?apiVersion=2026-03-10),
[issue PATCH](https://docs.github.com/en/rest/issues/issues?apiVersion=latest),
[native dependency operations](https://docs.github.com/en/rest/issues/issue-dependencies?apiVersion=2022-11-28).
`clientMutationId` is correlation, not an idempotency key. Only the original native
403 denial or documented applicable 422 rejection (plus merge 405/409) can establish
REJECTED; HTTP-200 GraphQL errors, generic 5xx, missing responses and list absence
remain uncertain. A rejection is infrastructure ERROR with no product verdict;
C settlement, remaining allowance and current authority are still required.

## Removal and evidence boundaries

Removed redundant successful general-owner post-submit observation: the port's
existing independently qualified observation callback already commits the same
fact. The ordinary Draft PR fixture asserts one forge observation at successful submit;
the removed wrapper supplied a second inventory/detail observation (two redundant
GETs for that exact fixture boundary). This is a source/fixture comparison, not
a matched live performance measurement. Cold reconciliation still reobserves. Per-object checks and the fresh final
ref/source/policy/credential/claim boundary remain. Removed obsolete synchronous
urllib/openers and overlapping parent response identity projection; original native
capture supplies provenance. Removed the old arbitrary 32-action/ticket history
ceiling that a finite ordinary multi-task, three-attempt track can exceed. The
existing canonical document, bounded closure, per-operation and native IO bounds
remain. LocalGitExecution, B clocks, C retry/semantic role policy and D Worker
receipts are retained; no new resource configuration or generic retry loop exists.

Historical evidence is preserved, including initial fixture errors and superseded
qualification runs. Earlier E classification at `0c991b9` remains source-attributed;
old global-meter work is superseded, not restored. Focused new native controls use
disposable Git and controlled participants through real receipt/validation paths;
legacy component fixtures remain labelled synthetic. They do not prove live
provider behavior, performance improvements, actual model judgments, pilot
acceptance, full #58 or F/G composition. Missing historical authorization/launch/
stop facts remain missing. Installation and every live action remain NOT_RUN.

The ordinary accepted REPORT overlay permits only B clock-accounting changes
with unchanged allowance, nondecreasing cumulative charge/sequence and exact
source/assignment/product evidence. It does not revise acceptance policy or
historical grants. The prospective C MERGE reader authenticates original
canonical permit/facts plus original response/claim/stop; the optional legacy
observe-era response Guard field may remain absent after C clock binding.
Its original stop time remains the CI-at-merge witness; missing original timing
is not replaced with the later accounting time.

## R1–R4 correction boundaries

General native effects prospectively use their existing `plan_digest` as a tagged
`conductor-effect-material:v1` fingerprint of exact repository identity, source,
operation, target, old/new operands, payload, governing policy and retained review.
Fresh M3/effect grants still bind the full current Plan. Every already-qualified
ancestor remains binding even across a refused, unplanned successor. A pre-plan
empty-payload stub may obtain its first exact plan; it supplies no historical
operands. Older full-Plan digests remain literal historical evidence: applied
original effects can reconcile, but missing original material/policy proof cannot
be invented to authorize a successor. Changed policy observations (including their
validity) require requalification. A comparison refusal after admission is factual
nonexecution and retains its attempt charge.

At the shared presence boundary, current canonical original facts take precedence
over a stale/missing journal pointer. Settled NONE/ABSENT/REJECTED cannot become
that attempt's PRESENT merely because an independent actor later supplied matching
state. General success and its exact current REPORT publication link require the
original STOPPED/PRESENT settlement. Failed historical rows remain unchanged. Observation-only reuse of completed effects
does not yield/replace coordination or overwrite the unfinished effect's retry
frontier. An already settled nonexecuting coordination parent uses its authentic
original facts plus current approval, rather than the obsolete enclosing-publication
completion gate. On cold completed admission, a safely settled negative
predecessor is historical only when its admitted sequential successor exists;
the final contributing attempt still needs authentic STOPPED/PRESENT facts and
fresh exact readback. A failed or unknown leaf cannot pass that check.

Authenticated native `capture.cli_started=False` establishes HTTP nonlaunch even
when its supervisor started, including cold refinement of the older STOPPED
projection. A completed current pre-HTTP deadline refusal retains its BudgetRefusal
and uses the existing typed request-boundary proof. A stale proof, nested uncertainty,
missing HTTP evidence after parent loss, or arbitrary verifier error supplies no
nonlaunch authority. No parent-now stop timestamp is substituted for native timing.

PUSH refusal output distinguishes the request deadline from the enclosing
operation deadline and UTC consent. The request ordinal and safe route category
identify the failing request. The monotonic remaining time is sampled at the
deadline predicate, before cleanup. Registration, credential activity, HTTP
supervisor activity, confirmed client start, response validation and stop
certainty describe separate boundaries. A missing native fact stays unknown.
In particular, a current Issue GET may spend its deadline on credential or
startup work before a native client starts.

The attempt's `effect_evidence` reports its recorded acknowledgement count,
ref effect, stop and accounting separately. The count covers authenticated
immutable acknowledgements, including any inherited by the current attempt.
An absent ref cannot establish zero uploads. An unresolved stop or delivery
still binds even when the first refusal has a precise cause. An independent
stop hazard discovered during readback is exposed in `cause.additional_stop`
while the original request's stop disposition remains available. The supported next
decision comes from the existing reconciliation and admission gates.

Object admission and transfer share one tuple of authenticated remaining OIDs.
The seven-object control retains two acknowledgements and transfers the five missing
objects. Its separate negative-only decision control fits five POSTs plus CAS in
six remaining slots and refuses five slots; mandatory policy/ref/credential reads
are still charged by the real operation. That six-slot decision is not a claim that
the entire operation, including those reads, can finish with only six requests.
No quota, approval protocol, ledger or recovery framework is added.

## R1a/R4a original observation and handoff ordering

Presence cannot override authenticated native nonexecution, final HTTP nonlaunch
or documented rejection, even before Guard facts have been projected. The shared
observer checks the original bound service/claim and native facts before entering
its canonical transaction; a refusal leaves the owning view usable for factual
settlement. Canonical negatives are checked again at projection. Native negatives
precede presence in factual classification. Original personal submit finally paths
settle known facts even when observation refuses. A stopped uncertain final effect
can still adopt authentic exact applied-response-loss readback; unknown stop cannot.

Ordinary general publication reconciles an active external token through its exact
original row and authentic stop before using the retained coordination parent's
approval path or admitting new work. It never uses the settled parent's permit as
active external authority. Current approval and fresh policy remain necessary for
new execution. Observation-only completed effects do not disturb another frontier.

When final REPORT is already successfully settled but its return was lost, its
exact current frontier and the original nonexecuting coordination facts permit
completion of the existing delivery/projection only. Original NOT_STARTED/NONE and
result=None remain intact; no Worker judgment or extra physical attempt is invented.
The existing idempotent M1 delivery also authenticates an already accepted original
publication envelope after the old deliver-before-measure gap. Failed/unknown or
unrelated active frontiers, changed source and unavailable current approval remain
fenced. This uses the existing owners, with no new persistent field or resource
policy; F/G composition and live target acceptance are not implied.
