# Issue #83 — final controlled D3 evidence consolidation

**REVIEW_READY for the released focused D3 scope, pending independent exact-HEAD
review and operator acceptance.** This is documentation and analysis of existing
original artifacts. No test, supervisor, wrapper, product operation or profile was
executed for this consolidation. No full-inventory or genuine Worker/pilot claim.

Binding [final operator release](https://github.com/oduwan/adp_codex/issues/83#issuecomment-7355082850),
[cycle1 handback](https://github.com/oduwan/adp_codex/issues/83#issuecomment-7345904793)
and [finite test-only authority](https://github.com/oduwan/adp_codex/issues/83#issuecomment-7338097281).
PR62 remains Draft/open/unmerged and #83 remains open for operator acceptance.

## Exact source and original-artifact boundaries

| Source | HEAD | Tree | Product subtree |
|---|---|---|---|
| Starting delivery |b2fc0818246ba32a17c49c51187d11d9c59b3e8e |f311c8bb1c03415ff359b7729d021d5a98d4421a |e510df074dc8093e1ff122268d5452620e59c53c |
| Continuation execution |4bc053c110c769eb0057084ccbaa4166b84df3eb |90561d8d8eb8ffae9992359a248ea09b3be46097 |e510df074dc8093e1ff122268d5452620e59c53c |
| Original jobs01–05 |8beb305052838e6e3833b2a007c9d69aa6e0f452 |0099cb2ee0cfebaa38b5b19b5a0be66c403da728 |e510df074dc8093e1ff122268d5452620e59c53c |
| Positive NEXT |d81638ed8865834e7fe66360061a3725c8c952c2 |See exact derived method table |e510df074dc8093e1ff122268d5452620e59c53c |
| Frozen comparison |ed3effcf7ab41534490ef01642396e84d3978bc3 |See exact derived matched table |a08e1fea93a7ebf8d241711a7b62598826866f6e |

The final delivery HEAD/tree are recorded in the Issue83 handback after the
documentation commit. All executable product, tests, fixtures, qualifier,
inventory/seals and wrapper bytes remain identical to starting b2fc081; tests
and product also match pinned execution4bc053c. The frozen historical baseline
is a disposable source checkout, not adoption or recovery of old runtime state.

Actual original jobs are in `private-issue83-sequential/jobs`. All174 regular
files across15 directories were hashed and checked without modification. The
new continuation contributes114 of those files; the original60 job01–05 files
and five prior lossless derived extracts still match their earlier65-entry seal.
Each job's original command/argv, interpreter/source, receipt, stdout hash,
return code, UTC times and GNU-time resource file was verified. The receipt
requires seconds1200, interrupted=null, wait_complete/adopted_children_reaped=true
and exact stdout/child argv binding. Selected suites additionally bind actual
unittest.log hashes; profiles bind actual matched.json, source/mode and frozen
procedure hash. Supervisor receipts report no adopted descendants; no additional
historical process state is inferred or probed.

Original174-file manifest SHA256:
`6b17bcc8a76b0b93e5e1fb0fdae5dcd60b914f041b2eb6c52eff2c3c149614b6`.
The [derived method table](ISSUE83_FINAL_METHODS.csv) and
[derived matched table](ISSUE83_FINAL_MATCHED.csv) carry exact suite/matched,
stdout, stop and source hashes. Original logs/runtime records stay private.

## Actual selected-method results and supported properties

| Required control | Python3.11.10 | Python3.12.16 | Actual endpoint |
|---|---|---|---|
| Positive NEXT |Retained d81638e PASS |Retained d81638e PASS |Exact proposal/approvals, old-owner release, successor enrolled; no automatic Worker |
| Interrupted NEXT |Job01 PASS at8beb305 |Job02 PASS at8beb305 |Retained original intent, explicit original recovery, successor scope review required |
| Post-PR CI-failure correction |Job03 PASS at8beb305 |Job04 PASS at8beb305 |Corrected same feature/PR, MERGE, separate acceptance, REPORT, terminal COMPLETE |
| Independent Product-rejection correction |Fresh operator05b PASS at4bc053c |Fresh operator06 PASS at4bc053c |Corrected same feature/PR, MERGE, separate ACCEPTED_COMPLETION |
| Ordinary current4/4 lifecycle |Fresh operator07 PASS at4bc053c |Fresh operator08 PASS at4bc053c |Five roles, manual waiting, MERGE/acceptance/REPORT/replay, actual NEXT owner transition |

These are ten whole selected-method PASS observations across five methods/two
lanes, plus six successful frozen profiles. The15 operator job directories contain
eight selected PASS, six successful profiles and the preserved original job05
FAIL. The two positive NEXT PASSes predate that queue and were not repeated.
Every selected suite retains denominator1 and current-inventory denominator92,
with91 NOTRUN and the existing conservative inventory-wide FAIL disposition.
No result is promoted into a full92-method PASS or relabeled as executed on the
new documentation HEAD. Each source and interpreter remains attributable.

Actual correction evidence includes the qualified native gates, exact #21
request/receipt, source, original reservation/permit, retained CI charge and
before/after Guard state. CI-failure cases retain FAIL then qualified corrected
PASS and fresh premerge PASS: failures/stalls0/0→1/1→1/1→1/1. Product-rejection
cases retain three qualified technical PASS observations:0/0 throughout. Both
use four outer CI charges under the original4 cap, with settled inactive Guard
reservations and no renewal/reset. Individual #21 receipts record one observation
under maximum4; that is distinct from the four outer charges, which include the
local validation charge. Technical CI PASS does not establish product acceptance.

The Product cases now retain actual chronological Product request IDs and
verdicts before cleanup. Both prove first FAIL/approved=false/empty criteria on
the original revision, distinct second PASS/approved=true/criteria=[product] on
the corrected revision, exact request/observation IDs and final review binding
to that second request. The fresh premerge CI view binds the same final review.
All45 original assertion ASTs and12 added identity checks remain at execution4bc.
The original job05 did not retain these historical IDs; new05b cannot supply them.

| Product correction lane | Original revision | Corrected revision | First /final Product IDs (abbreviated) |
|---|---|---|---|
|3.11 |5a7dcbb619c0799ccd6142a9d966e30dc8a22451 |5686352c710d0cf8e607b61ac53b2f7f04037f27 |a3498b53f851 /8ece4eb24635 |
|3.12 |ad20e96bee2d1d48d01d71c752b41b473cfc6305 |336a1711e72467eb7000cdbc0fcb2209816c3c95 |89e631d9478b /8863656b4bb2 |

Full64-character identities were compared in the original production-path tests
and the artifact audit. Product correction uses nine accounted independent
contexts (original1/develop2/candidate2/code2/product2), and stops at accepted
completion as prescribed; REPORT/NEXT are not credited on that branch. CI-failure
correction uses eight contexts and reaches REPORT/terminal as prescribed.

Ordinary cases prove a ready non-draft manual proposal can contain a token while
remaining WAITING_HUMAN_APPROVAL, with unchanged checkpoint/history/counters,
no MERGE intent/reservation/PUT and no new Worker. A separate controlled project
actor changes draft readiness; actual delegated MERGE follows qualified fresh
premerge CI. Separate operator acceptance precedes REPORT. Repeated settled REPORT
adds no comment or effect. After explicit project-owner base synchronization,
exact successor approvals release the old owner, enroll the new owner with the
native base and require separate scope/execution approval; no successor Worker
launches automatically. Both lanes retain three outer CI charges, five Workers,
one PR, one MERGE PUT and one REPORT comment.

Positive NEXT preserves the accepted/unsettled REPORT distinction, exact
interruption/reconciliation, original receipt/reservation, base/ref/repository/
scope/token refusals and original RUN source invariant. Interrupted NEXT's
intentional track.next root ERROR is handled by the test and remains distinct
from its whole-method PASS. Historical tool143 UNKNOWN is not that new result.

## Retained qualification and historical limitations

The [25-row retained property table](ISSUE83_FINAL_RETAINED.csv) preserves actual
historical source/product/Python/suite hash, named method outcome, parent-selection
outcome and the independently reviewed scope of each observation. It is not25
fresh current-method PASSes or a summed current inventory denominator. The old
ordinary3.11 source is explicitly historical2/3 only; jobs07/08 now supply the
actual current4/4 ordinary lifecycle. Older correction evidence retains unchanged
properties; the full current correction scenarios and F1 evidence cover changed
CI accounting. All actual suites were rechecked against their immutable hashes.

| Contract | Applicable evidence | Limits retained |
|---|---|---|
| Missing/changed delegation, expiry, original consent/window |Named retained methods both lanes |No implied approval, replacement Worker or renewed expiry |
| Prospective4/4 versus original2/3; bounded nine contexts |Capacity methods both lanes and actual9-Worker correction |No retroactive grant expansion, original M2 bounds |
| Qualified CI receipt/permit/charge, expired/hazard/nonpositive/reconciliation |F1 methods both lanes plus actual correction CI records |No neutral treatment for claimed/unqualified evidence; no replay/reset |
| Ready manual MERGE routing and actual draft/project boundaries |Ordinary07/08 and retained boundary controls |No MERGE merely because a token exists |
| Exact current native NEXT base, approvals, ownership and interruption |Positive and interrupted NEXT both lanes, ordinary07/08 |No generic RUN bypass, automatic fetch or successor execution |
| Late finite window and concurrent UNKNOWN status |Retained foreground-boundary methods both lanes |Controlled clock now2801 within original expiry4600; no cancellation or renewal |
| PREPARED/private CI/MERGE interruption no-replacement |Retained3.12 method, broader retained F1/recovery contracts |Specific old3.11 method NOTRUN; no new both-lane claim |
| Optional backup nonblocking/wiring |Retained lease-failure methods both lanes; original hook-wiring3.11 |Specific old hook-wiring3.12 NOTRUN; no genuine backup delivery claim |

The documented3.12 direct intended PASS/False case actually observed UNKNOWN/False;
direct positive-but-unqualified PASS/False remains unestablished. Late-window
evidence advances the injected production clock, not a measured1801-second wait.
Hazard markers and Worker/native responses are explicitly controlled synthetic
fixtures, not genuine unknown runtime/process failure or model-quality evidence.
These previously reviewed scoped limitations remain; no further required released
D3 control was identified as missing. This is not global product qualification.

Every historical FAIL/ERROR/UNKNOWN/TIMEOUT/NOTRUN remains at its original source:
the two original ed3 correction ERRORs, earlier ordinary NEXT ERROR, initial
unexplained CI UNKNOWN, later REPORT TypeError, negative predicate FAIL, job05
random-order selector FAIL and the abandoned tool143 interrupted invocation.
The tool143 method/stop/reap and later state remain UNKNOWN, not NOTREACHED or
fabricated PASS. Its independently isolated operator replacement does not prove
historical termination. The failed job05 prefix is specifically NOTREACHED after
its actual selector assertion; its new replacement05b PASS does not rewrite it.
Old ledgers, failed parents, original91-NOTRUN suite rows and raw artifacts remain
unchanged. Existing [cycle1](ISSUE83_PRODUCT_REVIEW_CYCLE1.md) and
[sequential handoff](ISSUE83_SEQUENTIAL_HANDOFF.md) remain historical records.

## Per-method resources and budgets

| Job/lane | unittest s | Supervisor s | GNU real/user/sys s | Captured roots /attempts | Minimum remaining operation s /requests |
|---|---:|---:|---|---|---|
|Positive NEXT311 |579.573 |580.602872 |NOT_RETAINED |54 /1464 |102.698438 /46 |
|Positive NEXT312 |506.094 |507.351966 |NOT_RETAINED |54 /1464 |114.202898 /46 |
|01 interrupted311 |328.090 |329.411609 |352.14/49.14/20.59 |36 /878 |120.389383 /55 |
|02 interrupted312 |322.326 |323.841157 |337.03/46.69/18.70 |36 /878 |118.755614 /55 |
|03 CI correction311 |336.965 |338.274854 |356.92/48.32/20.33 |39 /820 |120.478288 /55 |
|04 CI correction312 |339.554 |340.857255 |357.35/49.74/18.87 |39 /820 |120.470122 /55 |
|05 original FAIL311 |251.587 |252.781831 |267.32/37.06/14.14 |26 /501 |129.806869 /78 |
|05b Product correction311 |347.549 |349.271217 |349.37/52.83/24.60 |39 /747 |117.803587 /55 |
|06 Product correction312 |356.572 |358.205354 |358.30/55.05/23.88 |39 /747 |117.945106 /55 |
|07 ordinary311 |404.034 |405.388543 |405.49/49.89/25.05 |NOT_RETAINED |NOT_RETAINED |
|08 ordinary312 |414.989 |416.651804 |416.73/52.09/24.94 |NOT_RETAINED |NOT_RETAINED |

Every invocation retains its own1200-second supervisor, not a1200-second queue
budget. Cumulative attempts span independent roots, not a renewed128-request
grant. All captured roots preserve150s/128 and positive/nonnegative remainder;
request timeout10s and CI inner observation5000ms are unchanged. Ordinary07/08
retain actual CI/Guard/charge facts but no complete operation-root census; their
whole-method margins, Git/request totals and parent/waited-child CPU split were
not retained. GNU-time user/sys is whole supervisor/process-tree accounting,
not an independently measured parent/child split. The positive NEXT root-parent
CPU37.932904/33.228321s covers only captured roots, not complete methods. Timing
regions overlap and must not be added or used to invent missing measurements.

## Frozen matched comparison contract

Procedure SHA256 `93a7027849b0372e53813178c71722c4ad6dd24458ff74ea166ce3a57a1eb7bb`
is unchanged. Each profile is one fresh OS test-harness child with actual
in-process cli.main parser/emitter calls, real local Git/M1/M2, injected synthetic
Worker/native ports and no live credentials/effects. Counts2/10 below are actual
CLI entrypoint invocations, not2/10 OS parent CLI processes or model turns.
Handoffs count actual outer --reviewed token submissions1/5; internal finite
handoffs remain actual engine operations but are not separately counted here.
Required human interventions/model turns and live external project interactions
are NOT_MEASURED; the fixture supplies explicit delegation/confirmations.

All six profiles stop at PRODUCT_REVIEWED with the same five distinct ACCOUNTED
roles (scope, Developer, Candidate, exact-SHA Code, Product), one original draft
PR, no REPORT and an original3600s current4/4 grant. No MERGE/completion/NEXT
speedup follows from this endpoint. Enrollment and cleanup are outside the
stats region. Wall/Python CPU/waited-child CPU includes the post-CLI coordinator/
Worker endpoint check; Popen native-Git and Native GET patches cover the CLI
block only. Source-check/import/GNU-time/supervisor regions are broader still.

Popen Git counts are observed native Git constructor entries, split by nearest
semantic caller into engine and fixture (no unknown caller). Bounded-root
git.native work counters are an overlapping subset while a Budget is active,
not an additive category. Raw GET-port entries are separate synthetic fixture
calls, not the complete Budget request/transport denominator or live HTTP.
Budget records include actual service requests and mutations. One acknowledged
PR creation is in the recorded product transport effects; original publication
object/CAS behavior remains qualified by the successful frozen fixture. No
per-object or full publication-effect census is invented from the PR-only list.

### Python3.11.10 — independent matched samples

| Profile/job | CLI /handoffs | Output UTF-8 bytes | Workers | Git total/engine/fixture | Budget attempts/transports | Raw GET Personal/Native |
|---|---:|---:|---:|---|---|---|
|ed3 advance09 |2/1 |6028 |5 |3496/3389/107 |248/248 |203/2 |
|Current advance10 |2/1 |6032 |5 |3505/3398/107 |248/248 |203/2 |
|Current manual11 |10/5 |21331 |5 |4225/4126/99 |220/220 |187/2 |

| Profile | Stats wall s | Python CPU s | Waited-child CPU s | Supervisor s | GNU real/user/sys s |
|---|---:|---:|---:|---:|---|
|ed3 advance |152.973810 |17.404636 |12.286297 |161.214313 |161.28/22.84/10.42 |
|Current advance |160.513881 |17.804942 |12.490089 |168.536399 |168.61/23.37/10.54 |
|Current manual |156.084379 |20.455468 |14.614793 |164.783776 |164.85/26.67/12.05 |

### Python3.12.16 — independent matched samples

| Profile/job | CLI /handoffs | Output UTF-8 bytes | Workers | Git total/engine/fixture | Budget attempts/transports | Raw GET Personal/Native |
|---|---:|---:|---:|---|---|---|
|ed3 advance12 |2/1 |6030 |5 |3496/3389/107 |248/248 |203/2 |
|Current advance13 |2/1 |6034 |5 |3505/3398/107 |248/248 |203/2 |
|Current manual14 |10/5 |21333 |5 |4225/4126/99 |220/220 |187/2 |

| Profile | Stats wall s | Python CPU s | Waited-child CPU s | Supervisor s | GNU real/user/sys s |
|---|---:|---:|---:|---:|---|
|ed3 advance |151.522978 |18.293481 |12.410155 |160.159207 |160.23/23.95/10.39 |
|Current advance |158.368112 |18.198267 |12.272559 |166.972223 |167.05/24.33/9.91 |
|Current manual |163.601271 |20.096062 |14.475248 |171.959897 |172.04/26.64/11.68 |

Stats timing has one sample per profile/lane, ordered sequentially. Environment:
Git2.34.1; Linux6.18.33.2-microsoft-standard-WSL2 x86_64; actual source and TMP
filesystem ext2/ext3, same recorded fsid; GCC11.4.0 builds of3.11.10/3.12.16.
Host load, cache/filesystem state and OS scheduling were not controlled or
separately measured. Do not compare Python lanes as a causal version speedup.

### Measured improvements and regressions

Current advance versus current manual, within each lane:

- CLI entrypoints10→2 and outer token handoffs5→1, each80% fewer; all five roles
  remain. This is not an observed reduction in actual model turns or humans.
- Output bytes decrease15299:71.7219% on3.11 and71.7152% on3.12.
- Native Git4225→3505,720 fewer (17.0414%); engine4126→3398,728 fewer (17.6442%);
  fixture99→107,8 more. Bounded-root git.native1503→1084, an overlapping subset.
- Budget attempts/transports220→248,28 more (12.7273%); raw GET189→205,16 more
  (8.4656%). The extra28 Budget requests are exactly the two captured
  personal.advance_preview roots of14 requests each, not a guessed savings.
-3.11 stats wall156.084379→160.513881s regresses4.429502s (2.8379%); Python CPU
  decreases2.650527s (12.9575%) and waited-child CPU2.124704s (14.5380%).
-3.12 stats wall163.601271→158.368112s decreases5.233160s (3.1987%); Python CPU
  decreases1.897794s (9.4436%) and waited-child CPU2.202689s (15.2169%).

Current advance versus historical ed3 advance in the matching current4/4 fixture:
both remain2 CLI/1 handoff, five roles and248/248 Budget requests/transports;
Git increases9 (3496→3505,0.2574%) and output increases4 bytes. Stats wall
regresses7.540071s (4.9290%) on3.11 and6.845134s (4.5176%) on3.12. Python/child
CPU changes are +0.400306/+0.203792s on3.11 and -0.095213/-0.137596s on3.12.
These are observed regressions/mixed results, not a causal attribution to one
repair, proof of general speedup, genuine pilot prediction or token savings.

| Matched job | Roots | Root git.native calls | Minimum operation remainder s | Minimum requests remaining |
|---|---:|---:|---:|---:|
|09 |15 |1075 |129.553558 |78 |
|10 |15 |1084 |128.591232 |78 |
|11 |13 |1503 |130.196063 |78 |
|12 |15 |1075 |128.669595 |78 |
|13 |15 |1084 |126.422056 |78 |
|14 |13 |1503 |125.950182 |78 |

All captured matched roots RETURNED; capture-level dropped/errors=0. Detail
retention remains bounded:88 individual request records are dropped per profile,
leaving160 recorded requests for advance and132 for manual. Root counters are
complete for their capture and reconcile248/220; do not claim a complete
per-request-detail census. Each root retains10s request/150s operation/128-request
bounds; maximum root attempts50, minimum requests78. The cumulative248 exceeds128
only because the workload contains multiple independent operation budgets.
No budget is enlarged, renewed or inferred from the1200s test supervisor.

## Existing repeated NEXT qualification overhead; future work only

The previously source-attributed [retained timing report](ISSUE83_SEQUENTIAL_HANDOFF.md)
and [108-root CSV](ISSUE83_RETAINED_NEXT_TIMINGS.csv) remain unchanged. Two
positive multi-case NEXT fixtures capture54 disjoint roots per lane. Their
26 NEXT-family roots take280.670585/235.521156s and1023 attempts each. Eighteen
personal.advance_preview and seven track.next_preview roots account for
257.603819/209.127333s and941 attempts; the one actual track.next adds
23.066766/26.393823s and82 attempts. These are repeated qualification/negative/
proposal/approval/handoff controls, not one routine NEXT lifecycle.

Source paths repeatedly traverse track.status/current/accepted, report_status,
next_preview and exact successor admission. Reusing established immutable
operands within the actual qualified NEXT lifetime is a potential later
simplification target, while retaining actual current native base, approvals,
owner/consent/expiry and closing authority checks. No change or new design is
implemented here. Dynamic per-function status/accepted counts and exclusive
time shares were not retained, so this is not a quantified redundant-call
elimination claim. Inclusive Git/Memory/request spans are not added to wall time.

## Final integrity and disposition

Independently audited continuation inputs:
`INDEPENDENT_CONTINUATION_ARTIFACT_AUDIT_B2FC081.json` SHA256
`59e4fb540b9cfff775c0d958559c5567bf5bda6a4c1bedb95e12025b4cc8f85b`;
independent evidence review SHA256
`d7c5ed2d1216ae283d59c1036699a88505896d5110dd7ae3f01b1ee76e93a914`.
Final exact-HEAD source/security/schema and evidence dispositions/hashes are
recorded in the Issue83 handback after the documentation commit.

**Additional correction allowance remains1/2 used, one unused.** No new correction,
test execution, profiling, limit change, product optimization or authority change.
Net product/test/qualifier/measurement-code complexity delta is zero; only this
derived documentation and three CSVs are added. Git2.34.1, original10/150/128,
5000ms CI, all narrower grants/M2 thresholds, five independent roles and original
deadlines remain unchanged. No concrete remaining released D3 evidence gap was
identified. REVIEW_READY is a scoped review handback, not release, installation,
merge, issue closure, genuine model-quality qualification or permission for #84.
