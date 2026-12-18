# Issue #83 — retained elapsed-time diagnosis and sequential operator handoff

Binding [operator release](https://github.com/oduwan/adp_codex/issues/83#issuecomment-7341023113),
[containment disposition](https://github.com/oduwan/adp_codex/issues/83#issuecomment-7340605599) and
[previous results](https://github.com/oduwan/adp_codex/issues/83#issuecomment-7339658613).
Starting HEAD8beb305052838e6e3833b2a007c9d69aa6e0f452, tree
0099cb2ee0cfebaa38b5b19b5a0be66c403da728, product
e510df074dc8093e1ff122268d5452620e59c53c verified clean. This handoff changes
only documentation/derived timing data and an operator Bash wrapper. Product,
qualification code, tests,92-ID inventory, fixture seals and limits are unchanged.
No new selected method or matched profile was executed in this release.

## What the retained time measures

Both positive NEXT cases ran at d81638ed8865834e7fe66360061a3725c8c952c2 with
unchanged product. These are multi-case synthetic qualification fixtures, not a
single production NEXT or genuine Worker/network workload. Each constructs and
completes a real disposable local lifecycle, interrupts/reconciles REPORT, then
exercises multiple NEXT refusals, exact approvals, owner transition and replay.
Actual Git/M1/M2/authority checks remain; only Worker/native responses are synthetic.

The unittest single-test elapsed includes setUp, tearDown and cleanup. The inner
CI collector has17 roots and the outer collector37; source operation_scope emits
only at a root and nested budgets share the parent. The two collectors replace
each other rather than duplicating rows. These54 synchronous roots are disjoint;
inner CI observations, component spans and request timings must not be added to
their enclosing wall intervals. No root drops/errors occurred.

| Actual recorded boundary | Python3.11.10 | Python3.12.16 |
|---|---:|---:|
| Single-test unittest elapsed, seconds (rounded) |579.573000 |506.094000 |
| Disjoint root wall, seconds |492.422449 |425.905979 |
| Root parent CPU, seconds |37.932904 |33.228321 |
| Outside captured roots, seconds (approx.) |87.150551 |80.188021 |
| Supervisor elapsed, seconds |580.602872 |507.351966 |
| Supervisor outside unittest interval, seconds (approx.) |1.029872 |1.257966 |

The87.151/80.188s remainder is uninstrumented: fixture preparation/cleanup,
local RUN/Worker/Git/M1 activity outside network roots, gaps and diagnostic
formatting can be included. Its individual shares and whole-process/waited-child
CPU were not retained. It is not measured Git cost, transport latency or runner
overhead. The separate1.030/1.258s supervisor-minus-unittest differences include
qualification import/preflight/evidence/cleanup overhead; no exclusive subshares
are known. Remainders inherit the unittest timer rounding.

## Disjoint source-phase grouping

Phases use collector placement and actual root names, not inferred inner call
counts. NEXT includes negative, proposal, exact-token and actual handoff/replay
controls. These root invocations are not parent CLI/model calls.

| Phase | Roots each | Wall311 /312 s | Parent CPU311 /312 s | Attempts/transports each |
|---|---:|---:|---:|---:|
| fixture_enrollment_registration |6 |3.559355 /3.598559 |0.573308 /0.527981 |0/0 |
| next_multicase |26 |280.670585 /235.521156 |16.147705 /14.110749 |1023/1023 |
| prerequisite_lifecycle |17 |143.665179 /151.176403 |16.803934 /15.220976 |349/349 |
| report_interruption_observation_reconciliation |5 |64.527330 /35.609861 |4.407957 /3.368615 |92/92 |

The26 NEXT-family roots account for280.671/235.521s and1023 attempts each.
Within that family,18 personal.advance_preview roots plus7 track.next_preview
roots cost257.604/209.127s and941 attempts; the one actual track.next adds
23.067/26.394s and82 attempts. Repeated qualification views dominate these
measured groups. They are intentionally exercised repeatedly by this test, so
none of those totals is an ordinary single-lifecycle performance claim.

## Every actual operation group

Calls and request/transport counts match across the two recorded fixtures. All
individual wall/parent-CPU/request values and collector-local ordinals appear in
[the108-row derived CSV](ISSUE83_RETAINED_NEXT_TIMINGS.csv); the21 groups below
reconcile exactly to54 roots and1464 attempts/transports per case.

| Operation | Calls each | Wall311 /312 s | Parent CPU311 /312 s | Attempts/transports each |
|---|---:|---:|---:|---:|
| `personal.advance_preview` |18 |215.429152 /166.915091 |10.993102 /9.831271 |751/751 |
| `product.intent` |2 |63.521296 /53.185338 |7.479676 /5.696000 |113/113 |
| `product.report` |2 |48.837479 /28.536194 |3.659839 /2.740361 |60/60 |
| `track.next_preview` |7 |42.174667 /42.212243 |3.330869 /2.900862 |190/190 |
| `track.next` |1 |23.066766 /26.393823 |1.823734 /1.378616 |82/82 |
| `publication.publish` |1 |21.385338 /25.533000 |1.464037 /1.349692 |50/50 |
| `product.execute_ci` |1 |19.491532 /24.443094 |2.430871 /2.591068 |46/46 |
| `product.execution_preview` |3 |11.488892 /11.698046 |1.632098 /1.628878 |48/48 |
| `product.report_preview` |1 |9.364883 /4.395671 |0.547388 /0.445399 |20/20 |
| `track.completion_preview` |1 |8.400599 /14.998866 |1.005903 /0.975714 |17/17 |
| `product.proposed` |2 |8.283041 /7.890429 |1.315504 /1.239966 |32/32 |
| `product.report_status` |2 |6.324967 /2.677997 |0.200730 /0.182855 |12/12 |
| `track.complete` |1 |5.612060 /6.526668 |0.726544 /0.951607 |22/22 |
| `publication.preview` |1 |3.514325 /4.602191 |0.508950 /0.556829 |13/13 |
| `track.register` |1 |2.699974 /2.800372 |0.248497 /0.230431 |0/0 |
| `network` |1 |1.363962 /1.719593 |0.029568 /0.026761 |8/8 |
| `enrollment.selection` |4 |0.626581 /0.634917 |0.236005 /0.252986 |0/0 |
| `track.registration` |1 |0.379386 /0.282294 |0.157924 /0.110160 |0/0 |
| `project.validation_observation` |1 |0.220480 /0.220176 |0.031150 /0.027104 |0/0 |
| `project.native_inventory` |2 |0.163170 /0.166986 |0.047535 /0.046643 |0/0 |
| `personal.validation_admission` |1 |0.073899 /0.072990 |0.062978 /0.065119 |0/0 |

## Most expensive individual roots

Each row identifies an actual collector-local root, not an exclusive inner
function attribution. In particular MERGE contains its fresh CI qualification.

| Lane | Collector /ordinal | Operation | Wall s | Parent CPU s | Attempts/transports |
|---|---|---|---:|---:|---:|
|311 |prerequisite /15 |`product.intent` |47.301548 |5.997427 |73/73 |
|311 |outer /10 |`product.report` |40.614199 |3.376438 |51/51 |
|311 |outer /35 |`track.next` |23.066766 |1.823734 |82/82 |
|311 |prerequisite /6 |`publication.publish` |21.385338 |1.464037 |50/50 |
|311 |prerequisite /10 |`product.execute_ci` |19.491532 |2.430871 |46/46 |
|312 |prerequisite /15 |`product.intent` |35.797092 |4.316041 |73/73 |
|312 |outer /35 |`track.next` |26.393823 |1.378616 |82/82 |
|312 |prerequisite /6 |`publication.publish` |25.533000 |1.349692 |50/50 |
|312 |prerequisite /10 |`product.execute_ci` |24.443094 |2.591068 |46/46 |
|312 |outer /10 |`product.report` |21.564419 |2.513550 |51/51 |

## Inclusive component observations; not an additive wall decomposition

| Existing metric | Calls each | Inclusive seconds311 /312 |
|---|---:|---:|
| `git.native` |7205 |40.862821 /38.561065 |
| `memory.inspect` |304 |12.555400 /11.317738 |
| `network.transport` |1464 |2.560680 /2.313635 |
| `publication.current_original` |20 |32.615187 /34.805657 |
| `product.facts` |39 |46.228014 /38.914910 |
| `product.live` |39 |0.795399 /0.788037 |
| `project.governance` |20 |0.116651 /0.091955 |

The7205 git.native calls are actual metered adp.git.git helper invocations
within captured roots, not all Git calls in the fixture, all child processes or
physical I/O. Each helper normally launches native Git; its metric can also
count a failed launch. memory.inspect and other work spans contain nested Git
and each other. Do not sum those categories or subtract them as exclusive costs.

All1464 recorded request-envelope intervals sum226.854913/186.958652s. Their
raw synthetic transport spans total only2.560680/2.313635s. The envelope begins
before request admission and durable IN_FLIGHT persistence; its finally timing
ends before confirmed-stop cleanup/response accounting. adp/network_git.py
_start_request and _confirmed_stop use file/directory synchronization, but those
functions have no separate retained timing. This is a source-backed candidate
cost boundary, not a measured fsync share or proof of a disk/environment cause.
Parent CPU versus wall does not identify I/O wait or waited-child CPU. No
per-function track.status/accepted count or exclusive timing is retained.

## Why current/historical qualification repeats

Actual source: personal_product_review._advance_next_proposal calls track.status
before report_status. status calls current (complete native original/dependency
observation), links, accepted for enrolled originals, current canonical state,
settled Guard/effect/stop checks and dependency planning. accepted authenticates
original completion/Worker/source evidence and current exact merged PR evidence;
its qualified-operand variant still checks current native PR and Memory.

advance_preview builds the proposal; advance builds it again under the actual
lease. The selected NEXT stage then calls next_preview for exact successor
choices. The actual track.next calls next_preview with the approved setup before
writing the original intent and releasing ownership. New or retained-unfinished
next_preview calls status again; completed retained results can return earlier.
These boundaries protect different approvals/current facts, and the fixture
repeats them for changed inputs and refusals. The logs measure the enclosing
root families; they do not prove an exclusive time share or redundant-call
count for status/accepted. No optimization or extra profiling was performed.
Any finer attribution requires a separately reviewed measurement change.

Historical timing environment/load/filesystem details were not fully captured.
The two interpreters and elapsed samples are separate observations, not causal
speedup evidence. Synthetic transport time is not live network/model latency;
no token/model-turn or genuine pilot claim follows. Historical CI UNKNOWN stays
UNKNOWN. See the operator handoff below for remaining execution.

## Original invocation and fresh disposable boundary

Bounded read-only inspection of the original interrupted3.11 evidence directory
found no late suite.json or stdout.stop.json. Original stdout remains419503 bytes,
SHA256ee639c0066e212a275fb483e5f7ee6f609b15a9f99fbba6830376415c7395ad7;
the199-byte method-start log also matches the frozen prefix. The exact original
tool session15077 again reports Unknown process id. No child identity or bound
receipt was recovered. Historical method/termination/stop/reap remain UNKNOWN;
later REPORT/NEXT/owner/recovery facts remain UNKNOWN, not NOTREACHED.

The original synthetic invocation is explicitly abandoned/quarantined from new
execution: evidence stays in place, no original state/grant/effect/temp namespace
is adopted, no permission change, process signaling or claimed disposal occurs.
This logical quarantine is not proof of historical process termination.

New resources were actually prepared under a distinct0700 private root:

- Candidate source is an ordinary independent local clone at exact8beb305 and
  producte510df0; frozen measurement baseline is a separate clone at exacted3effc.
- Each has its own actual .git/common directory, no commondir, alternates or remote
  endpoints, and3228 object files. Native clone --no-hardlinks plus inode checks
  establish zero object-inode sharing with the original or each other. Both are
  clean. Baseline code is the explicitly frozen historical source, not runtime
  state adoption or a candidate product change.
- The fresh jobs directory is empty. Each future invocation exclusively creates
  its own evidence/home/tmp/XDG directories; an existing job refuses a second
  launch. Source fixtures derive Git/M1/personal/track/forge/successor files from
  their actual tempfile root. Synthetic ports/runtime have no live credentials,
  fixed shared listening service or genuine Worker dispatch.
- Actual standard-library-only probes on3.11.10 and3.12.16 established private
  TMPDIR creation/cleanup and empty private HOME configuration. Clean env-i
  contains only the declared paths/locale/Python/Git settings. No product call,
  selected method or qualification result was produced by those probes.

This is independent mutable fixture/source/config/evidence isolation under the
accepted trusted-local-owner model. OS/UID, machine identity, CPU/memory and
read-only installed Python/Git/supervisor remain shared. It is not a security
sandbox against a malicious same-UID process, resource-performance isolation,
original process disposal or a bypass of product stop/authority gates.

## Why execution is handed to the operator terminal

The execution tool has no verified contract here covering a complete1200-second
child invocation plus the existing supervisor's final cleanup and receipt write.
The prior tool143/lost handle demonstrates an unresolved reliability gap; it
does not establish any particular hard lifetime limit. No extra long sleep,
profiling/qualification probe or fragile replacement tool session was launched.
The operator release explicitly supplies the stable-terminal fallback.

The [ready-to-run Bash wrapper](run_issue83_remaining.sh) uses the already verified
local source/interpreter/supervisor paths. It calls the existing focused.py and
qualify_m7.py unchanged. Its function is finite foreground command sequencing and
artifact checks; no new runner, daemon, scheduler, product controller, Worker
supervisor, authority mechanism or phase ledger is added.

Run on the actual prepared host in a stable operator-controlled foreground terminal:

```bash
/usr/bin/env -i PATH=/usr/local/bin:/usr/bin:/bin /usr/bin/bash /root/work/adp_codex/issue-57-historical-cutover/docs/operations/run_issue83_remaining.sh
```

The wrapper deliberately pins the test engine to the independently copied
8beb305 source. Final delivery contains only this documentation/wrapper/data;
product/tests/qualifier are identical. It checks clean source/product and the
unchanged supervisor/frozen-measurement hashes. Top-level Git checks also use a
private clean environment; Python metadata helpers use -I -B. Bash syntax and
the exact preflight prefix passed, including a hostile inherited Git override
probe, without running any queue case. Shared interpreter caches are not written.

Each individual invocation gets its OWN1200-second supervisor, fresh distinct
case directory and original stop semantics. There is no queue-wide1200 ceiling
and no outer timeout. The wrapper captures exact argv/command, UTC start/end,
source/lane, stdout, unittest.log/suite.json when produced, original supervisor
log/stop receipt, environment/filesystem metadata and GNU time real/user/sys.
GNU time is operator-level process-tree resource evidence, not separately measured
Python parent or child CPU. Matched profiles retain their existing exact wall,
Python CPU and waited-child CPU measurements and original regions.

No next case starts until the original argv/log-hash-bound receipt proves its
terminal result and stop/reap, and the original selected qualifier or frozen
profile reports PASS. Any failure/missing receipt stops the queue with artifacts
preserved. The wrapper never interprets the full92-ID aggregate's NOTRUN as a
selected failure, skips a required test, retries UNKNOWN, removes evidence or
repairs/reset counters. Use the actual foreground session's supported interrupt
procedure if necessary; no unbound kill/name matching. Rerunning the wrapper
against an existing first job refuses execution, rather than issuing another grant.

## Exact remaining queue and rationale

Already qualified positive NEXT methods on BOTH lanes are retained and excluded.
The reviewed applicability map preserves25 historical method/lane PASS observations
with original source/scope/limitations; no other still-missing original control
was identified beyond this queue. Old single-lane backup/interruption holes and
the3.12 direct intended PASS/False actually UNKNOWN/False limitation remain
explicit, not converted into fresh coverage.

| Order | Exact selected method ID | Lane |
|---|---|---|
|1 |`test_personal_advance_next.NextTests.test_actual_interrupted_next_returns_original_subject_without_automatic_retry` |3.11 |
|2 |`test_personal_advance_next.NextTests.test_actual_interrupted_next_returns_original_subject_without_automatic_retry` |3.12 |
|3 |`test_personal_advance_correction.CorrectionTests.test_actual_post_pr_ci_failure_correction_through_merge_acceptance_report_and_terminal_track` |3.11 |
|4 |`test_personal_advance_correction.CorrectionTests.test_actual_post_pr_ci_failure_correction_through_merge_acceptance_report_and_terminal_track` |3.12 |
|5 |`test_personal_advance_correction.CorrectionTests.test_actual_independent_product_rejection_correction_through_final_review_merge_and_acceptance` |3.11 |
|6 |`test_personal_advance_correction.CorrectionTests.test_actual_independent_product_rejection_correction_through_final_review_merge_and_acceptance` |3.12 |
|7 |`test_personal_advance.AdvanceTests.test_actual_single_lease_five_roles_and_separate_readiness_acceptance_report` |3.11 |
|8 |`test_personal_advance.AdvanceTests.test_actual_single_lease_five_roles_and_separate_readiness_acceptance_report` |3.12 |

Cases1/2 qualify explicit original-intent interrupted NEXT recovery, not another
positive-method repeat or retrospective change to the original UNKNOWN. Cases3–6
must reach corrected same-feature/PR publication, independent final Product Review,
qualified fresh premerge CI, MERGE and explicit accepted completion, including
REPORT/terminal behavior where prescribed. Cases7/8 supply current ordinary4/4,
ready-manual MERGE waiting/no intent/effect, acceptance/REPORT and NEXT integration.

Only after all eight pass with stop evidence, cases9–14 run the existing frozen
current4/4 matched procedure: ed3 advance,8beb305 advance,8beb305 manual on3.11,
then the same three on3.12. Each has a separate1200-second supervisor. Compare
within an interpreter only. The original PRODUCT_REVIEWED endpoint, five distinct
accounted roles, original draft PR/no REPORT, excluded enrollment and exact capture
regions remain. These profiles are not an inventory campaign or a live benchmark.

## Disposition and unchanged constraints

**HOLD / operator stable-terminal execution pending.** No new selected methods or
matched profiles ran here. The concrete wrapper and fresh disposable boundary
are prepared for the already authorized continuation; no new approval is required
merely to satisfy the documented containment prerequisite. D3 is NOT qualified
by syntax/environment preparation. Per-method outcomes/stop/resource files will
require actual execution and independent review before REVIEW_READY.

All original historical FAIL/ERROR/TIMEOUT/NOTRUN and UNKNOWN remain. Positive
NEXT passes are retained with original terminal receipts, never repeated here.
Additional test-only correction allowance remains0/2 used,2 remaining TOTAL;
preflight wrapper review fixes are not test-method repair/re-execution cycles.
No renewal or automatic retry/repair. Independently established test defects may
use the original finite authority after review; product/possible product defects,
unresolved cause, real budget/authority/recovery failure or exhaustion require HOLD.

Product bytes remain e510df074dc8093e1ff122268d5452620e59c53c; net product
complexity0. Keep5000ms CI,10/150/128, all narrower grants/M2 thresholds, original
4/4 and2/3 allowances and deadlines. No full inventory/full58, genuine pilot,
old-state access/recovery, installation, product repair/optimization, new PR,
integration merge, issue closure or84. Final exact identities, independent source/
evidence review and integrity references are in the Issue83 handback.
