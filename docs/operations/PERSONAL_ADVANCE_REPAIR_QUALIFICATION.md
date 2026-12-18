# Issue #83 F1/F2 repair — D3 HOLD at NEXT admission

F1/F2 are implemented. The remaining D3 qualification stopped at a demonstrated
unchanged foreground NEXT admission conflict. This is **HOLD, not REVIEW_READY**.
No checkout invariant, grant, counter, CI gate or budget was waived to continue.

Binding [diagnosis/design](https://github.com/oduwan/adp_codex/issues/83#issuecomment-7318530567)
and [repair release](https://github.com/oduwan/adp_codex/issues/83#issuecomment-7318595873)
extend the [accepted architecture](https://github.com/oduwan/adp_codex/issues/83#issuecomment-7310114388)
and [original release](https://github.com/oduwan/adp_codex/issues/83#issuecomment-7314631640).
The [original HOLD](https://github.com/oduwan/adp_codex/issues/83#issuecomment-7317970575)
and its two D3 ERRORs remain historical. Their final premerge CI outcomes were
not retained and are not reconstructed from these new executions.

## Exact source attribution

| Source | HEAD | Tree | Product |
|---|---|---|---|
| Accepted starting HOLD | `ed3effcf7ab41534490ef01642396e84d3978bc3` | `1960bbb8cce5d88df98825c588aa7350d664b4f4` | `a08e1fea93a7ebf8d241711a7b62598826866f6e` |
| First repair/control revision | `2793a0ea4ab57c4ed6315beaee65d888188d4179` | `b51f69ddbe54f6c36052856b4460178eac0cf840` | `c929839be1c46589c27f8b32630659975004e1f7` |
| Reviewed finished-receipt repair | `5b002e5f1dd5582a9cced6da0a71691eb0e6e7ac` | `3db50e96a9958b44be8b8cd731005e3c5627a09f` | `667ad669066d2a53eff3ee3d2fd5f4288833ea82` |
| Additional current-format controls | `401b4c2161c1b5f5db8aeac4974e9b47c22cd521` | `127866680f7c770bb6c45015904713a663dff077` | same as5b |
| Actual D3 capture/test source | `7671e7bbc8673f3c8bfc8678885b2ff18180c337` | `4971063bfee39eb8c88358e83ff714fea069dc43` | same as5b |

The subsequent final documentation-only HEAD is reported in the Issue handback.
It does not turn earlier results into fresh executions. Product, tests and
inventory are unchanged from the attributed source after the runtime stop.

## F1 — authenticated technical CI accounting

`PersonalProduct.conclude_ci()` selects existing `ProgressGuard.observe_stage()`
only for ordinary personal native PASS with `qualified is True`. The existing
`ProductAuthority.qualify_stage()` override authenticates that selection; it is
not a blanket PASS exception. Developer/COMMIT and all other qualification paths
delegate to their existing implementation. Accounting episodes retain ordinary
CI accounting. Generic Guard, Limits and ProgressKind are unchanged.

The callback matches actual canonical repository/task/owner/generation/epoch/
iteration/source, the exact retained SUBMITTED CI execution and original token,
credential binding, original active CHECK permit/context/hypothesis, unchanged
unresolved criteria and measured receipt, and the original consumed CI charge.
It authenticates the original independent scope approval, current reviewed
HEAD/ref/tree and transport-stop state. It checks the complete typed AFTER_PR
EvidenceGate, actual current PR, original policy/required-check inventory,
freshness, and finished protected #21 request/observation receipt. The factored
`qualified_ci_receipt()` also checks positive completed-observation count, exact
original maximum and inner observation freshness. Native completion may precede
the outer result timestamp; equality is not assumed.

There is no network observation or recursive CI ALLOW call inside the canonical
transaction. Existing Guard expiry, hazard, containment, lifetime accounting and
closing ownership checks remain. Qualified technical completion records the
observation and settles the same reservation without incrementing stalls,
resetting failures, deleting acceptance criteria or approving the product.
FAIL/ERROR/TIMEOUT/CANCELLED, UNKNOWN/PENDING, missing/unqualified evidence and
NOT_REQUIRED retain their ordinary paths. A claimed positive that cannot be
authenticated refuses; it is not silently treated as a neutral success.

The exact #21 policy digest is not independently rebuilt by another M3 plan.
New observation, original SUBMITTED recovery and mandatory premerge refresh
retain the gate returned by that actual operation. Current protected entry,
token, permit, charge, source/PR/policy and receipt provide the accepted operation
provenance. This is not a cryptographic proof against malicious rewriting of
protected local results by the owning user. No supported substitution path was
found; no parallel verifier, persistent cache, ledger or authority was added.

## F2 — manual MERGE waits

`ProductCoordinator._advance_selected()` returns actual WAITING_HUMAN_APPROVAL
regardless of token presence. Only MERGE_PROPOSED plus the explicitly selected
delegation and envelope reaches the original intent method. Draft readiness,
native approvals and lower-level merge authorization remain mandatory.

The actual ready, non-draft manual continuation on3.11 returned waiting with a
non-null token. Its canonical checkpoint was unchanged:
`e737f122310bba3d504a3473506ce4c07e207431`. The reached assertions establish no
intent/reservation, PUT, additional Worker, counter or private product-history
change. Five Workers and CI charge2 remained. This is a demonstrated prefix
inside the later ERROR method, not a whole-method PASS. This new3.12 manual
continuation is NOTRUN after the subsequent required stop.

## Actual remaining D3 outcome

The ordinary new4/4 control used actual production coordinators, real disposable
Git/M1/M2, explicitly synthetic Worker/native transport responses, and distinct
independent request contexts. It reached:

1. RUN, accounted publication, one original Draft PR, qualified post-PR CI and
   independent Product Review, with five stopped/accounted Worker contexts.
2. Actual ready manual waiting without intent creation, then a separate explicit
   delegated merge selection and actual current project-readiness observation.
3. Mandatory fresh premerge native CI: PASS, qualified, complete AFTER_PR gate,
   retained actual #21 request/observation receipt, same reviewed source/PR.
   All five CI counter fields were zero before and after each qualified PASS.
4. Actual controlled MERGE, separate exact operator confirmation of actual
   accepted completion, REPORT, and repeated settled observation without another
   PR, MERGE or REPORT. The original shared CI charge was3/4.
5. The expected missing-native-base refusal before source/owner transition, then
   explicit synchronization by the controlled project owner to the actual
   native merge commit. The engine did not fetch or mark the PR ready.

The last step fails before foreground NEXT proposal:

```text
advance_preview -> _advance_proposal -> invocation
  -> local -> _check_checkout -> _checkout_identity
ADPError: Original checkout or committed governance changed
```

`_advance_proposal()` unconditionally calls original RUN admission. Its unchanged
checkout identity still requires the originally enrolled default HEAD when the
feature was prepared. Legitimate synchronization for NEXT changes that HEAD.
The known failing condition is the original HEAD equality; the broad message
does not establish an independent governance change.

| Actual captured operand | Value |
|---|---|
| Originally enrolled default HEAD | `d1cb64792c086d27feabd03e2347dc7befc0a496` |
| Current local default and actual native merge/base | `8cd98ecffb8f12d6658f3af0fd64d03cb2abe564` |
| Unchanged reviewed feature/source | `d2ba5f147b146bb1bfd06f8669062c2efa105ca4` |
| Checkpoint before and after refusal | `71ed326673a66672b6745a1d44a81a64e369540c` |
| Canonical state comparison | unchanged |
| Worker count |5→5 |

This is a demonstrated foreground admission/routing conflict, not a fixture,
budget, timeout, M2-stall or permission failure. No NEXT owner release, successor
enrollment or replacement Worker occurred. Canonical equality is dynamic
evidence; failure before NEXT proposal/intent is additionally established by
source ordering. No broader private-file seal is claimed for this NEXT prefix.

**Required disposition:** authorize a separate focused NEXT admission correction
or retain HOLD. The minimal subject to consider is the existing accepted
completion/current native base/exact successor scope boundary, while preserving
ordinary RUN checkout admission. No such correction, old-plan rewrite, source
reset, manual-NEXT workaround or authority relaxation is implemented here.
All further runtime qualification stopped as required.

The ordinary whole method remains ERROR:449.711 method seconds,450.584627
supervisor seconds, rc1, no1200-second supervisor timeout, confirmed wait/reap.
The captured ProductTransport sequence is PR POST, MERGE PUT, REPORT POST; it
excludes separate Git-object/ref publication effects and is not total HTTP.
Both fresh CI receipts retain exact request/source/PR/policy, observation digest,
original maximum4, completed count1 and before/after counters0. This newly
observed premerge PASS does not assign an outcome to either historical ERROR.

## Focused results and applicability

The sole active current-format inventory has90 IDs: original85 preserved as a
prefix plus four CI-stage properties and one foreground-window/status property.
No original ID, fixture seal, historical inventory or outcome was regenerated.
The qualifier reports each unselected method NOTRUN; global inventory FAIL
projections from unexecuted methods are retained separately from selected PASS.

| Selected current property |3.11 |3.12 | Actual source |
|---|---|---|---|
| Qualified stage after real FAIL,12 evidence refusals, original recovery, fourth charge/fifth refusal |PASS |PASS |5b /401 |
| Independent pending/unavailable/unqualified/NOT_REQUIRED matrix |PASS |PASS |401 /401 |
| Actual expired CI reservation retains unsafe accounting |PASS |PASS |401 /5b |
| Actual transport-stop hazard refuses and remains durable |PASS |PASS |401 /5b |
| Actual late-window RUN and concurrent UNKNOWN status |PASS |PASS |767 /767 |
| Ordinary ready-manual/delegated/acceptance/REPORT/NEXT |ERROR at NEXT |NOTRUN |767 |
| CI-failure full automatic correction, through completion/terminal |NOTRUN |NOTRUN |stopped |
| Product-rejection full automatic correction, through completion |NOTRUN |NOTRUN |stopped |

There are five completed PASS properties/lane across source-attributed focused
jobs, plus the ordinary3.11 ERROR. This is not one complete90-method execution.
The unchanged product/F1 module/fixture bytes permit precise retention from5b
and401 to767 and the final documentation-only revision.

The first2793 positive-control attempt remains ERROR at an invalidated owning
M1 view. The test incorrectly continued in the same lease after a real stage
refusal; it was corrected to reopen the exact original operation for each case.
No invalid flag was cleared and no canonical counter was reset. Its independent
source review also required actual finished/fresh inner #21 receipt checks.

Actual negative predicates include original charge mismatch, changed reservation
context, policy/check mismatch, unfinished/stale inner receipts, inflight/digest
mismatch and missing receipt. Altered source/binding token operands refuse
earlier as `Malformed retained execution`; they are not described as physical
late-Git or credential-rotation controls. Positive accounting retains previous
CI failures1/stalls1; acceptance criteria remain unresolved. Original-token
recovery does not reobserve, recharge or change the canonical checkpoint.
The positive summary's printed charge3 precedes the later executed fourth-PASS/
fifth-refusal assertions; no separate printed fourth receipt is claimed.

**Typed-case limitation:** the3.11 unqualified subcase actually produced PASS
with `qualified=False`, recording one ordinary stall. The corresponding3.12
subcase instead produced UNKNOWN/False with missing `unit` and #21 reason
`UNVERIFIED_OR_UNAVAILABLE_PROJECT_EVIDENCE`; its deeper cause is UNKNOWN.
The method's asserted counter outcome passed, but fresh3.12 PASS/False is not
established. Independent review permits only explicit retention of the3.11
predicate through the identical strict selector/ordinary Guard code. No blind
rerun or invented infrastructure cause substitutes for that distinction.
ERROR/TIMEOUT/CANCELLED retain their unchanged ordinary mapping; no new dynamic
conclude-ci counter result is claimed for those labels.

Both late-window controls executed RUN at actual injected product clock2801
inside the original1000–4600 enrollment, beyond its old1800-second boundary.
They completed four actual synthetic dispatches with accounted results and no
grant renewal. A separate actual personal status CLI process under the real M1
writer lock returned nested OBSERVATION_UNAVAILABLE/foreground UNKNOWN. Original
diagnostic bytes and the complete private mode/mtime/content snapshot remained
unchanged. The parent runtime cancel spy was not called; it does not instrument
child calls. Source's early read-only return and private-state invariance support
that separate observation. This is not a1801-second wall-duration experiment.

Existing pure consent/parser, original2/3 grant/capacity, Worker-stop and optional
backup evidence is retained only for unchanged dependencies and its original
scope. Signed/H3 policy and current generic M1/M2 boundaries are source-preserved,
not relabeled fresh lifecycle qualification. Inherited H3, hidden-index and
workspace limitations remain. All earlier FAIL/ERROR/TIMEOUT/NOTRUN and the
original two D3 ERRORs remain attributed to their original source.

## Measurements, complexity and NOTRUN

The additional matched ordinary4/4 procedure was frozen before execution. Its
source SHA256 is `93a7027849b0372e53813178c71722c4ad6dd24458ff74ea166ce3a57a1eb7bb`;
its plan SHA256 is `a37b36ff3b4fec633ce8b72123659619e609c2d578e2315dde044f2fcaf436ce`.
It planned comparable accepted-ed3 versus repaired advance, plus current manual
versus advance. It retained complete stdout and distinguished raw synthetic
get-port entries from Budget-service attempts. It was independently reviewed
as a procedure; **all new matched executions remain NOTRUN after the blocker**.

Actual component method/supervisor wall seconds are retained, not comparable
product-operation speed measurements:

| Completed selection |3.11 method/supervisor |3.12 method/supervisor |
|---|---:|---:|
| Positive receipt/recovery |387.555 /388.614870 |362.886 /363.953221 |
| Four-case ordinary-accounting matrix |840.278 /841.397453 |854.788 /855.849764 |
| Expiry and hazard pair |433.489 /434.418330 |448.469 /449.770450 |
| Late-window/status |120.934 /122.022883 |124.590 /125.867106 |

Current parent CLI counts, total Git/HTTP/transport counts, per-operation remaining
budgets, output-byte comparison, Python/waited-child CPU and real model usage
were not measured by the ordinary qualification method. Configured10/150/128,
original finite deadlines and all narrower limits remain unchanged. The actual
HOLD is an original-checkout equality refusal, not resource exhaustion. The
separate historical D2a2/3 matched measurements remain historical: in-process
CLI10→2, supplied token handoffs5→1, stdout21256→5959, Git4216→3496,
instrumented service subset220→248, wall142.641755→156.487541. Those figures are
not current4/4 totals, genuine parent model turns, live timing or token savings.

Independent literal product metrics versus ed3: physical29904→29979 (+75),
code26181→26253 (+72), functions1384→1386 (+2), classes251 unchanged,
syntactic controls3228→3229 (+1), modules100 unchanged. Cumulative versus f977:
+547 physical/+519 code/+16 functions/+1 class/+69 controls. Product paths changed
only in `adp/personal_product.py` and `adp/personal_product_review.py`. Tests add
the CI-stage and foreground-boundary modules, narrowly extend existing advance/
correction controls, and add inventory IDs. No new store, controller, framework,
Guard, authority layer, public schema or runtime service was introduced.

Remaining correction contracts, ordinary3.12, actual NEXT owner transition/
successor enrollment, terminal combinations, additional affected refusal/recovery
combinations and matched profiles are NOTRUN at this repaired source. They must
not be credited from successful corrected code, retained older manual paths or
the reached prefixes inside this ERROR.

Independent exact-source/security/schema and focused evidence dispositions,
final source identities and integrity manifests are published in Issue83.
The disposition can approve this accurate stopped handback without approving
D3 readiness. No full58, genuine Worker/pilot, old-state access, installation,
new PR, integration merge,84 or later work was performed. Draft PR62 remains
open and unmerged. STOP pending operator disposition of NEXT admission.
