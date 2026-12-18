# Lifecycle consumers (#121)

Engineering entry is operator-accepted #120 at
`2241934f1ecaf5b9703a68b8ac23418fdc69ec8e`, tree
`01f1016b4702b835afae54961f86a73e0f581b64`. This integrates existing
B/C/D/E owners. It does not claim release, pilot acceptance or #122 qualification.

## Consumer inventory

| Consumer | Accepted entry | Scoped integration / focused control |
| --- | --- | --- |
| Personal dispatch, correction, reassessment | Dispatch already excluded authenticated prospective nonlaunch; preflights counted retained rows | One `PersonalWorkers.role_usage` reader across dispatch, Scope/Code/Product reassessment and direct/finite correction. Literal legacy records remain charged. `CorrectionConsumers` exercises a native Developer nonlaunch, one launched Developer, actual Product rejection and the second genuine Developer through both correction entries. |
| Candidate after correction | Native settlement existed; repeated REQUIREMENT_VERIFIED replayed the already fulfilled Candidate fact | Retain authentic independently stopped/M1-delivered new Candidate evidence without claiming the same progress fact twice. Role allowance still applies. No new semantic round or physical successor identity. |
| Personal cancellation/handoff and clocks | Native local/Worker/effect settlement existed; consumers demanded successful status for every row | `quiescent`, local settlement and canonical original-stop readers distinguish history from contributing success. Unknown native reads, inbox conflict, unmapped assignments and active Guard work still refuse. `LocalHistoryConsumers`, `SetupConsumers` and affected D/B controls cover factual cancellation and safe predecessor handoff. |
| Completion/history/prerequisites | Full receipt hashes existed; physical roster was capped by role sum and every row needed a successful result | Preserve full immutable inventory within existing M1 assignment capacity, authenticate failed/nonexecuted rows and select actual successful contributors separately. Historical local facts bind their original checkpoint. `TrackHistoryConsumers` exercises 15 native Worker records, including nine nonlaunches and one stopped failure, STAGE/COMMIT and PR/MERGE/REPORT predecessors, acceptance and interrupted NEXT. |
| REPORT after acceptance | Exact E accounting existed; its later legitimate task-clock charge invalidated accepted history | Recognize only the exact completed REPORT bound to the accepted receipt, original permit/claim/response, confirmed STOPPED/PRESENT facts and publication. Run/product/source/Worker hashes remain exact. A live REPORT exception is separate from completed history and never grants dispatch. |
| Personal CI | #21 native evidence and post-PR before/after charge existed; unavailable observations erased review, local charges could repeat, UTC coupled factual settlement | Keep review for unavailable/PENDING/UNKNOWN evidence; only actual adverse native judgments clear selection. Original consumed CI can settle factually after expiry without a new GET or fresh qualification. Local admission persists its before witness before SUBMITTED. An old missing witness is recovered only from the actual original #21 receipt and its permit-bound retained policy plan; absent proof remains an actionable unknown charge. `CIConsumers` covers outage, finite exhaustion, late result, ordinary delayed CLI approval and local restart. |
| General CI/ProductFlow | #21 poll receipts existed; current gate replacement invalidated retained review schema and UNKNOWN observation spent semantic stalls | Retain the completed independent Reviewer and its material phase binding during unavailable CI. Use #21 original observation count across policy timestamp/nonce refresh. Nonexecuting coordination settles through the existing C owner. Current qualifications require a completed receipt, current source/check/result policy, fresh observation and applicable review binding. `GeneralConsumers` covers accepted review across repeated pending observations and interrupted observation admission. |
| General final effects | E exact effects and successful REPORT selection existed; ProductFlow could reauthorize from settled parent or require all old reports to succeed | Reconcile existing PUSH/PR/MERGE/REPORT using their owning E permits; return to existing coordination only where needed. Select current successful contributors, not first historical row. Final publication binds the exact successful REPORT and original stopped nonexecuting parent. `GeneralConsumers` covers negative effect predecessors, exactly one PR/merge/comment, final projection loss, status and handoff. |
| Setup | Exact marker/intent, pristine M1 initialization and initial claim already existed | Complete those admitted boundaries idempotently after time passes; recover only the exact pristine pending checkpoint and original protected owner credential. First admission expiry, changed material/source/admin/owner and attachment fences remain. `SetupConsumers` injects eight persisted gaps. No task/Worker/effect is admitted by enrollment replay. |
| NEXT | Existing next-intent and child attachment protocol existed | Finish original parent release, child PREPARED/ENROLLED and partial links with the original child identity/window/owner. Fresh explicit NEXT inherits the accepted execution contract with its separately approved task allowance; recovery never refills it. `TrackHistoryConsumers` replays each gap after expiry and reads history from the child. |
| Personal/general/operator status | Existing committed observation readers existed; all non-OBSERVED rows implied unresolved effect | Read original facts without pointer repair. Report cumulative task, physical lineage, semantic roles and check allowance where authenticated; report unknown timing or role evidence honestly. Retained cancellation is visible after expiry; status itself grants no authority. |

## Semantics and mechanisms

Every admitted physical attempt, including positive nonlaunch, retains its
original lineage and spends one of three total attempts. Only authentic native
launches consume semantic role allowance. Unresolved launch is conservatively
charged and blocks replacement. A genuine correction is a new semantic purpose,
not an infrastructure successor or a refunded role. Successful applicable
Developer and independent judgments survive publication/CI interruptions.

A safe historical failure is not acceptance. It keeps its original outcome,
charges, assignment status and absent result. Completion requires the selected
successful judgments at the exact accepted source and material contract. Native
stop/effect uncertainty, user edits, changed owner/admin/source/policy and real
expiry/revocation remain effective. No missing historical fact is invented.

Ordinary personal CI/Product previews after prospective continuation use the
existing pc2 durable decision and machine-admission mechanism, including finite
advance. Preview parks only at authenticated quiescence. An unchanged delayed
answer revalidates current material and admits a current finite machine window;
it does not renew the cumulative task allowance or ask the same human question
again. An explicit CI-only selection admits one bounded new observation even
when an older result remains fresh. Broader finite advance may retain a fresh
applicable observation. Original SUBMITTED reconciliation makes no new query.

Observation freshness and native-result age are separate. Personal default
policy no longer invents a five-minute maximum age for an unchanged successful
SHA run after a fresh GitHub observation. Native source/run/origin/state and
observation freshness remain required. Explicit project result-age policies in
general validation remain effective. CI-disabled, verified absence and native
PASS remain distinct; neither availability nor cached success accepts a product.

Existing fields extended only for missing consumer facts:

- Local CI coordination retains `observation_before`, matching the existing
  post-PR before/before+1 admission accounting.
- Private local action settlement may retain its original canonical checkpoint,
  so history can authenticate context after the enclosing coordination clears.
- General selected review may retain a per-phase material validation digest.
  It excludes observation timestamps/nonces, includes source/check/native result
  and explicit result-age policy, and is applicability evidence, not a new ledger.
- The existing task-clock waiting choice admits the finite `advance` consumer.

Removed redundant preflight row counting, the incidental eight-entry Product
execution-history ceiling, duplicate correction/CI qualification work and
success-only history/observation requirements. No HTTP meter, per-GET canonical
transaction, scheduler, lease service, retry subsystem, new quota or configuration
was introduced. Existing bounded task, operation/request, role, observation,
assignment and native containment limits continue to apply.

## Evidence and boundaries

Focused controls are in `tests_core/test_lifecycle_consumers.py`; adjacent B–E
regressions retain native stop/claim/source/independence and fixed-attempt fences.
The final source/interpreter manifest and independent review references accompany
the exact engineering checkpoint. Development runs are not exact-source final
qualification; interrupted and failed runs remain private evidence.

Two preexisting expectations are retained and attributed to the accepted #119
baseline `82f4af0bd2f9f10a97823d02d1ee3fed37aebc1c`: a CI-required fixture without
verified absence expects NOT_REQUIRED rather than UNKNOWN; an old report control
expects refusal for an incidental original-issue timestamp/comment change.
Those expectations do not justify weakening CI or restoring a superseded byte
fence. They are not represented as focused PASS results.

Literal historical grants, receipts, counters and outcomes are unchanged.
A missing old native stop, original policy/charge receipt or response remains
missing. Factual reconciliation and safe release do not authorize a new effect,
accept late results automatically, or waive source/project acceptance. General
handoff of incomplete execution needs its restored original Admission and retains
existing portable-source requirements. No reconstruction of semantic authority
from a status observation is supported.

#121 remains open for operator review. #122 alone owns the final composed
first-PR/package/private operator handoff. Installation, live pilot/model Worker
and publication, reset/re-enrollment, actual target acceptance, merge and release
are NOT_RUN. Full #58 is DEFERRED.

Exact internal review of checkpoint `9ae214d` requested owning-transition
corrections before delivery. Safe personal cancellation/handoff now settle the
original open task clock before stopping/releasing ownership. General handoff
adopts only an already applied exact seed token after a lost admission reply;
a genuinely unadmitted seed closes without creating a permit. Completed adverse
CI disposition is persisted before enforcing forward Guard ALLOW, so authentic
terminal failure can still cancel without new reads, execution or allowance.
Legacy local charge recovery compares the complete original request and
Plan/permit context. Finite correction uses the ordinary preflight path; the
unnecessary CORRECT-only shortcut was removed. Focused controls retain these
negative/admission/stop cases and the completed REPORT exception's stop and
non-clock-change fences.

## Exact engineering evidence and operator gate

The production checkpoint is `006ee6ce39f2cd58dd97035ed98fc2d883a08db9`,
tree `a049de4dbe776e47de133192e887749c2ce90bb7`. Its final local-CI
factual resume return also closes the original quiescent task interval before
asking for a current continuation decision; later human idle/status cannot spend
more allowance. This reuses the same reviewed clock close, stop and authority
mechanisms and grants no execution.

[The portable evidence manifest](LIFECYCLE_RECOVERY_EVIDENCE.json) records
**51 distinct focused checks per interpreter** (Python 3.11.18 and 3.12.16),
each with its actual committed source. Evidence is selected from frozen
checkpoints and targeted corrected-case reruns; it is not a claim that every raw
lane was green. The earlier raw runs retain the missing charge-authority
failures, a corrected exhaustion-fixture expectation, and the general effect control
that reached its original physical watchdog in both earlier lanes. The same general control passes in
both later exact-source runs without a watchdog increase; timing variance is
not attributed. Every selected final assertion passes, with no SKIP. Editing-
checkout development runs are excluded. Both scaffold lanes pass.

Three independent actual-source/assertion reviews approve the production
checkpoint against all four acceptance criteria. The manifest retains their
receipt digests and explicitly distinguishes static review from dynamic checks
and operator acceptance. A documentation-only descendant may carry this summary;
its production sources are identical to the named checkpoint. Raw private logs,
runtime evidence and host paths are not public artifacts.

That checkpoint was handed back **REVIEW_READY for #121 only**. The operator
subsequently required the four consumer corrections below. Keep the issue open and stop
for independent operator architectural/source review. Operator acceptance and a
separate explicit assignment are prerequisites for any #122 work. No main-branch,
release, live pilot or target acceptance follows from this engineering evidence.

## R1–R4 consumer corrections

| Finding | Existing owner and correction | Focused owner control |
| --- | --- | --- |
| R1 | General advance resumes the original unfinished MERGE before Draft/check stages. A bound PR uses the exact current reader, retaining original creation, author, title/body and head/base identity while allowing Draft to become Ready. A source correction still needs its own successful PUSH. | Cold Conductor resume after safe MERGE interruption or applied MERGE with lost observation; unchanged PR/SHA/review, immutable sequential predecessor and one merge/report. |
| R2 | M3 authorization rebuilds its plan once after a qualification callback commits CI evidence, then regenerates qualifications at that checkpoint within the same admitted attempt. Final policy evaluation still rejects further drift. An authenticated retained merge remains REPORT's substantive disposition across a pending-CI phase. | Actual gated MERGE and REPORT with stale unchanged CI, including ordinal three; changed/failed/unavailable/aged/exhausted evidence still refuses; REPORT outage followed by cold continuation preserves the merge. |
| R3 | Completed personal REPORT history requires original canonical STOPPED/PRESENT accounting and protected claim. An absent acknowledgement is allowed; any retained response still receives its original exact validation. | Actual native applied REPORT interrupted before response retention, cold reconciliation, history and NEXT; no repeated POST/Worker, invented acknowledgement or refunded/double charge. Existing response-corruption and non-clock-change controls remain. |
| R4 | Pending CI retires the exact current assignment returned by the existing nonexecution settlement owner. | Ordinary first PR followed by post-PR PENDING/UNKNOWN, immutable retired predecessors, finite cold polls and no unfinished coordination or semantic stall. |

The focused controls are in `tests_core/test_lifecycle_corrections.py` and
`tests_core/test_lifecycle_report_correction.py`. The correction adds no persistent
field, state machine, ledger, scheduler, counter, configuration or resource policy.
It replaces the stale transition ordering and consolidates current PR identity
validation. Original source, ownership, policy, review, unknown-stop/effect and
finite allowance fences remain. A missing acknowledgement does not relax legacy
or episode restrictions, authentic native stop, or MERGE timing requirements.

The earlier evidence manifest remains attributed to its original committed
sources. Correction results and exact review revision are recorded separately at
the correction handback; they do not imply blanket requalification or #122 work.
The new composed general fixture explicitly admits its original finite 3600s
task allowance before activity, through the actual clock authority. Existing
per-attempt, native transport and cleanup watchdogs are unchanged. The earlier
300s development task/attempt exhaustion results remain private ERROR evidence;
these controls make no timing or 300s lifecycle performance claim.

### Correction evidence and exact review gate

The production checkpoint is `1db6524383f688a307420e0fd930d10bc3c0abcc`,
with `adp` tree `890b44e0ad838ed3bf3ab649d737150e9f1be2e7`. The reviewed
test checkpoint is `91809d746baaec8b992f0feb98e0e3561be0877e`, full tree
`0b29ee4ec8919f3b3cb28af2029e08941a890fea`. The handback descendant changes
only this document and portable evidence metadata; its exact hash is recorded
in #121, Draft PR #62 and the private handoff.

The manifest's `operator_corrections_r1_r4` object records **18 selected PASS
methods per interpreter**, Python 3.11.18 and 3.12.16, plus both scaffold PASS
results. Every method retains its actual frozen source and raw-log digest.
Scaffold source/interpreter attribution uses the retained command/checkpoint
record; those two raw logs contain only PASS output, without source headers.
Selection combines applicable successful controls with targeted fixture-corrected
reruns; both original mixed runs remain FAIL/ERROR evidence. No whole-run green
claim or blanket requalification follows from the selected count. The original
51-method evidence and previously documented baseline failures remain unchanged.

The corrected applied-MERGE control interrupts the actual post-stop response
handoff, rather than a transport loss that the original invocation immediately
reconciles. CI-age controls retain original valid policy provenance while
advancing observation/result age, matching the signed-row contract in
`adp/operator_providers.py`. The adjacent source-correction fixture closes the
actual current nonexecuting coordination through its existing owners and proves
the revised SHA reached the remote; it does not weaken stale-delivery refusal.
All original failed controls and development errors remain retained separately.

Two independent exact-source/assertion reviewers approve all four criteria;
their receipt digests and qualification boundary are retained in the manifest.
Final handback requires separate exact documentation/evidence review. The
correction is **CORRECTION_REVIEW_READY for #121 only**, pending the operator
decision. Keep #121 open.
No #122 work, package qualification, installation, live pilot/Worker/publication,
reset, actual target acceptance, merge or release ran. Full #58 remains deferred.

## R1a current native review boundary

Every genuinely new MERGE, including an eligible physical successor, uses the
existing native review inventory and `github-product/reviews` authority at
`authorize_effect`, immediately before mutation. The initial-stage duplicate
check is removed. Unavailable/incomplete inventory and current-SHA
`CHANGES_REQUESTED` remain refusals under the existing policy. A later legitimate
native approval may permit a successor only within the original three attempts.

Original applied MERGE observation/accounting returns before this dispatch
boundary. A later review change cannot erase authentic applied facts or demand
fresh MERGE dispatch authority merely for exact reconciliation. No policy,
review Worker, persistent field, counter or recovery mechanism is added.

R1a code/test checkpoint is `49a12c5e8ebb82df9fcaf594c92b636f3284f69f`,
tree `95871c01354dda4becf9a79e8f681e0eee08c5a7`; production `adp` tree
`3c61a3b88bba74c256f35b48cda8e1a49d12cc54` matches `e41f78a`.
The handback descendant adds only documentation/evidence. Earlier evidence
sections remain historical and keep their original source attribution.

| Focused control | Actual result on Python 3.11.18 and 3.12.16 |
| --- | --- |
| Cold successor after safe nonlaunch, then native veto / HTTP 503 / incomplete inventory | Each refusal retains the predecessor, issues no PUT/comment and repeats no Worker/review; newer legitimate approval completes on ordinal three with one merge/report at the same PR/SHA. |
| Native veto after final Ready-PR read | Existing final validation refuses before PUT. |
| Safe nonlaunch or applied/stopped MERGE with missing original response, then cold resume | Same PR/SHA and completed work retained. Later native veto cannot demand new MERGE authority for original applied readback; original facts settle STOPPED/PRESENT without a response or new attempt. |
| Existing initial native-review refusal | No MERGE PUT. |

The manifest's `operator_correction_r1a` records four selected PASS method
identities per interpreter, both scaffold validators and five scaffold tests
per interpreter. Three unchanged methods retain their frozen `e41f78a` source;
the corrected cold-successor method passes at `49a12c5`. Original paired runs
remain FAILED with one wrong HTTP-503 reason assertion each. The correction
preserves the native unavailable-observation cause separately from incomplete
inventory; production errors and all mutation/lineage assertions are unchanged.
Independent exact-source/assertion review approves all four criteria; raw-log
and receipt digests remain in the portable manifest. No blanket requalification
or operator acceptance is implied. Keep #121 OPEN and stop for operator review.


## H4 Personal lifecycle consumer integration

Prospective recoverable execution reuses the same task clock and physical-attempt owners. PR/MERGE/REPORT proposals use product3 material consent and COMPLETE uses personal-completion3. Unchanged answers survive waiting; their current preparation and admission remain finite, within the original task remainder and runtime request/operation limits. Proposal and quiescent return close the original interval under its invocation lease. Nested advance leaves that inclusive interval to its outer owner. No ordinary preview/retry/refresh replenishes task time, attempts or roles.

RUN and the existing pc2 CI/REVIEW/CORRECT route retain their current machinery. A fresh standalone CI/Product preview without an existing pc2 grant returns the existing continuation question first. Approve that question, consume the returned ordinary resume question, then request the actual operation preview. Execution permission is distinct from PR, delegated MERGE, REPORT, COMPLETE and NEXT authority. No completed applicable Worker is rerun to refresh machine authority.

For an expired enclosing execution grant, use status --for-operation resume --seconds SECONDS, approve any returned pc2 continuation through resume --reviewed TOKEN --authorize-execution, then consume its returned ordinary execution_preview token through resume. A pending RUN/resume answer cannot be bypassed by an effect preview. Only after these existing boundaries request the separate effect proposal. Task exhaustion requires the already supported explicit task-time-preview / reset-task-time --reviewed TOKEN --authorize-memory-write decision; reset grants no effect authority.

MERGE proposals authenticate the existing source/check/review decision; current native policy, permissions, native review, head/base and fresh required-CI evidence still gate dispatch. Required-CI refresh uses the existing finite observation allowance. Changed native results invalidate the review/material decision. No cache becomes ALLOW. NOT_REQUIRED remains distinct from PASS. Manual merge waits without PUT; after actual external merge, advance may refresh stale CI and observe acceptance without delegating MERGE or repeating Product review.

PR/MERGE/REPORT retain immutable original intent, approval, proofs and exact effect lineage. Reconcile-only is factual, including after expiry. A positively settled unsuccessful effect may receive a distinct eligible successor with the original logical identity and next ordinal; an authentically unadmitted intent consumes no physical slot. Unknown stop/effect, native ownership conflict, changed material, missing evidence and three-attempt exhaustion remain fences. Applied effects reconcile without another mutation.

COMPLETE requires actual merged/check/Product/native acceptance and explicit project acceptance; a draft, green checks or local completion alone is insufficient. Accepted history permits authentic subsequent clock-only transactions and explicit H2 reset ancestry while preserving all nonclock work evidence. REPORT is one separately approved factual comment on the original Issue. Ordinary prospective NEXT requires genuine acceptance and settled REPORT, current native prerequisites and exact merged base already synchronized locally by the project owner. Delayed NEXT keeps its original setup/window and destination. Repeated NEXT observes that child, grants no execution and refills nothing. Settled cancellation retains its separate nonacceptance contract.

This H4 source is review-ready candidate work, not an installed or live-pilot qualification. Diagnostic and final composed campaign/packaging work remain separate.


Fresh prospective Product policy facts retain the original full native digest
and a material fingerprint of every raw branch/rules/classic-policy operand
except the commit object. Actual source/base SHA remains a separate exact
proposal, CI and dispatch operand. CI applicability reads this fingerprint only
from its authenticated original execution view; moving commit URL/node/message
metadata does not invalidate the same check identities or completed Product
judgment. Raw strict-check or other policy changes still invalidate applicability.
No raw result, Worker context or old policy digest is rewritten.

Existing Product records without this witness keep their original full-digest
semantics. No historical fingerprint is inferred or migrated; an unprovable
legacy post-manual-merge policy relationship still refuses. Plan-disabled native
policy retains its existing warrant and strict behavior. NEXT-only preparation
is bounded enrollment/observation under separate NEXT/setup authority, outside
the completed Issue's execution interval; it admits no child Task or clock.

Settled REPORT is checked before a fresh NEXT intent is admitted. Finishing an
authentic retained transfer reuses that admission; it does not reread REPORT
after parent release or treat a later removed comment as new transfer authority.
Original child/plan/window, native scope/base/prerequisite, ownership and
attachment checks remain in force.


A complete REPORT reconciliation remains a local receipt replay, including after
consent/task expiry. An interrupted, already-accounted REPORT may still need a
fresh target-witness projection. If its task interval was closed, only that
actual readback branch opens and bounds existing task preparation; it grants no
new effect/Worker authority and charges no intervening human wait. An original
open cleanup interval remains with its original owner. Missing admissible task
time refuses fresh reads while retaining positive original effect settlement;
unknown cleanup stop retains the ordinary transport/clock fence.

Original MERGE/REPORT nonexecution coordination clears through the existing
factual owner after authentic unadmitted or stopped-attempt settlement, including
after enclosing execution consent expires. This is private bookkeeping, not a
new dispatch grant. PR/MERGE/REPORT reuse a positively settled negative result
locally even when the canonical action remains SUBMITTED. Necessary original
readback retains an open cleanup interval or admits existing bounded task
preparation when closed; unknown stop still prevents parking or another read.

Manual acceptance compares the authenticated retained CI/Product material policy
with fresh native policy, including classic checks and check origins. A fresh
historical PASS cannot cover changed requirements. The existing material witness
allows ordinary base commit metadata movement without another applicable Product
Worker; legacy missing-witness policy retains its strict original digest check.

The authenticated PLAN_UNAVAILABLE private-repository result uses this same
optional prospective material witness: exclude only the moving commit object,
retain rules=None and the complete availability/identity evidence. Its full raw
digest, exact plan errors, NOT_INDEPENDENTLY_OBSERVED limitation, current private
owner/admin and independent source/base/ref checks, and separate assent remain
binding. Entitlement, policy and permission changes still refuse or invalidate
applicability. Records lacking an authentic witness remain raw-strict; no
historical witness is inferred. PLAN_UNAVAILABLE does not prove protection or CI
requirements absent.
