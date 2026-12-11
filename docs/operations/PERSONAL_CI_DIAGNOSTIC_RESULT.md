# Issue #83 — one diagnostic invocation, HOLD at REPORT fixture context

The single [operator-authorized diagnostic](https://github.com/oduwan/adp_codex/issues/83#issuecomment-7326042440)
completed. **HOLD: one selected method ERROR, not PASS.** Initial post-PR CI and
mandatory fresh premerge CI both qualified PASS. Historical CI UNKNOWN did not
reproduce; its cause remains UNKNOWN. The new terminal error is a source-supported
REPORT fixture context-lifetime mismatch. No repair or further runtime followed.

## Exact source and scope

Starting source:3bce653973eb1aa9b9f4f2876fa93688dfa940c5 / tree
87add9c5d72e5dc66d74f9fa439890590a2be3ee. Actual executed diagnostic source:

- HEAD `75888865e84d8a0bcf31930df18d49d9d08c8dea`.
- Tree `850757908f6d8c7021bf8a0cd0a35e8e27990fce`.
- Product `e510df074dc8093e1ff122268d5452620e59c53c`, byte-identical to starting source.

The final documentation-only descendant is reported in the Issue handback.
Only `tests_core/personal_ci_diagnostic.py`, the narrow fixture wrapper/decorator
and procedure/results documentation change. All56 original assertion ASTs and
all92 inventory IDs are unchanged. No product, limits, schema, authority,
M1/M2/M3, role, sandbox, storage or effect-accounting code changes.

Independent source/security/schema and evidence/procedure reviews approved exact
758 before execution. Earlier50aa static observer-masking findings were corrected
before any invocation: snapshot/serialization errors cannot replace the original
result. They were not runtime nonpasses or evidence of product defects.
The [diagnostic procedure](PERSONAL_CI_DIAGNOSTIC.md) documents exact boundaries,
redaction, limited trace overhead and original limits.

## Actual one-method outcome

Python3.11.10 is recorded in the actual suite. Git2.34.1 is inherited tool-context
evidence, not a fresh per-run version capture. Existing qualifier; fresh disposable Git/M1/M2;
existing explicitly synthetic Worker and remote responses. No seeded acceptance,
restarted prerequisite, extra observation or fake CI PASS.

`test_personal_advance_next.NextTests.test_actual_settled_predecessor_next_proposal_exact_approvals_and_owner_transition`

Selected:1 ERROR,0 PASS/FAIL/TIMEOUT. Registered inventory accounting:1 ERROR,
91 NOTRUN. Method232.642 seconds; supervisor233.626519488 seconds, return1,
no interruption or1200-second timeout. Original child was waited/reaped; no
adopted descendants remained. This is not genuine Worker or live GitHub CI proof.

## CI evidence and clocks

Both typed gates are PASS/qualified=True/complete=True, reason
PROJECT_CHECKS_QUALIFIED, missing empty. Both actual returned native observations
have COMPLETE coverage. The source object's internal `_coverage=UNKNOWN` is a
fallback field and is not the returned observation's disposition.

| Actual boundary | Initial post-PR | Fresh premerge |
|---|---:|---:|
| Source-query elapsed ms |2291.809822 |2053.082765 |
| Source-query remaining ms |2708.190178 |2946.917235 |
| Outer validation elapsed ms at return |3043.091101 |2889.699069 |
| Outer validation remaining ms at return |1956.908899 |2110.300931 |
| Final current-request validation seconds |0.510950 |0.614437 |
| Full observe_ci seconds |14.338201 |12.649549 |
| Selected trace-callback seconds |0.002981490 |0.003316103 |
| Captured events / exceptions / drops / errors |92 /0 /0 /0 |92 /0 /0 /0 |

Each original query allowance remains5000ms. Full CI duration includes reservation,
native identity inventory, M3 policy preparation and accounting; it is not the
five-second query. Outer `_observe_request` call durations3.212950/3.058357 seconds
also include journal preparation before its actual deadline starts. The actual
source and outer deadline operands are captured separately. Global trace-dispatch
overhead is unmeasured; no instrumentation time is subtracted. These observations
do not prove the old UNKNOWN was a timeout, transient environment or fixture issue.

Each CI capture contains20 successful synthetic GET returns:10 native identity
reads and10 query reads. Identity routes: repository/ref/statuses/check-suites/
check-runs, two each. Query routes: repository/ref/PR/check-suites/check-runs,
two each. All status200. Neither `_unknown()` nor an exception conversion fired
inside either captured CI operation. Typed native origin is github-app:9,
check unit, native run72, reviewed source
`c5214025840832fd25091f4881e4999baf883426`, ref refs/heads/work/issue-1,
repository17, PR10 / PR-native-10. Complete actual source/policy/query identities
are retained privately; underlying project policy digest is unchanged across CI.
Consequently, swallowed-exception capture is source-reviewed but its negative
branches were not dynamically exercised by this run; no new failing control ran.

Both finished protected #21 receipts retain observations1, maximum4,
inflight=False, exact original request and matching observation digest. Distinct
request digests are5573c32767f9adc9e2c6fb18bf069286c8cd7ccd761ac7945a1bcc8eb966fa47
and39841e9b14530a7899de207c1b48184843bf17462964ec87898704252acb073e.
Both original reservations are retained. Captured observation_before values1/2
bind the consumed ordinary CI charges2/3: actual successful qualify_stage checks
`c.record()["observations"] == before + 1`. This is source-verified binding,
not an additional independent private-counter read. All five captured Guard
counters remain0 before/after each CI; mode normal and active=None afterward.
No renewal/reset or independent product acceptance follows from CI PASS alone.

## Actual network-budget denominator

Existing collectors retain27 disjoint operation roots,451 Budget-service request
attempts and451 transport entries, zero collector drops/errors. Direct synthetic
raw GET ports are not a physical HTTP census; zero counted attempts for such
roots does not mean zero logical discovery. No single operation used451 calls.
Maximum root count73; minimum remaining operation time117.945197 seconds.
Existing bounded request histories retain260 request-detail records and drop191
older records by their original per-root bound. Aggregate counts remain complete;
this is not a full request-by-request history. All451 aggregate synthetic
transport-stop/response-validation boundaries completed; none recorded an
unconfirmed stop. This does not claim genuine remote delivery or process evidence.

| Actual root | Attempts/transports | Remaining requests | Remaining seconds |
|---|---:|---:|---:|
| Initial product.execute_ci |46/46 |82 |131.677984 |
| Complete MERGE intent including fresh premerge CI |73/73 |55 |117.945197 |
| Failed REPORT preparation |21/21 |107 |143.510273 |

At premerge CI gate return its enclosing MERGE root had49/49 cumulative calls;
73 is the later complete MERGE operation, not CI alone. Network limits remain
10/150/128, all narrower grants and the original prospective4/4 window unchanged.
The REPORT TypeError is not a request/deadline exhaustion or uncertain delivery.
No matched performance or model-token/turn/live-speedup claim is made.

## Terminal source-causal finding and reached assertions

Actual traceback: `PersonalReport.report()` → provider/source proof →
`ProductAuthority._validate()` → current `c.product.rules()` →
`self.active["view"]`, raising TypeError because active is None. It fails before
the test's intended update_effect interruption and before REPORT forge dispatch.

Exact source supplies a sufficient fixture-lifetime chain: predecessor retains
report A, then its two expected-negative NEXT previews construct fresh reports;
PersonalProduct initialization selects each new object as c.product with
active=None. Later the fixture calls old A.report, which sets A.active, while
authority resolves flow through the newer c.product. Runtime object IDs were not
captured; this distinction is a source-supported explanation, not fabricated
object telemetry. Category: TEST_FIXTURE_CONTEXT_LIFETIME_MISMATCH. A new product
defect or environment/budget cause is not established by this execution.

The run reached actual RUN, publication, PR, initial qualified CI, independent
Product Review, fresh premerge CI, controlled local forge MERGE and explicit
accepted completion. It then passed the missing-acceptance and missing-settled-
REPORT expected-refusal assertions in the new NEXT-only admission route, and
created a REPORT preview. These are reached prefixes of an ERROR method.
No whole-method or complete F3 PASS is claimed.

The original REPORT private row and M2 reservation are written before the failing
provider call. Do not claim no canonical/accounting mutation: their exact terminal
contents/counters were not separately captured. Source order proves REPORT
PREPARED/SUBMITTED/POST/observation/settlement were not reached. Intended REPORT
interruption/reconciliation, synchronized positive NEXT, wrong/stale/dirty source,
wrong token, closing expiry, old-owner release and successor enrollment assertions
remain unexecuted. No successor Worker or positive NEXT transition occurred.

## Disposition and limitations

Supported recommendation only: in a separately authorized fixture correction,
select a fresh existing PersonalReport at actual REPORT/reconciliation boundaries
after intervening previews, retaining original consent/receipt and assertions.
Do not patch authority pointers, fabricate acceptance/CI, or waive any gate.
No such repair is implemented. No timeout change is supported by this run.
A broader product lifetime-contract change requires its own operator decision.

The historical3b initial CI FAIL remains FAIL with UNKNOWN deeper cause. The
original ed3 correction ERRORs,767 ordinary NEXT ERROR, documented3.12 PASS/False
limitation, and all prior nonpasses remain unchanged. No other F3/D3 method,
Python3.12 execution, correction, measurement, full inventory/58, genuine
Worker/pilot, old-state access, installation, newPR, integration merge or84 ran.
Current status is HOLD for operator review. Independent exact-source and focused
evidence review receipts and integrity references are published in Issue83.
