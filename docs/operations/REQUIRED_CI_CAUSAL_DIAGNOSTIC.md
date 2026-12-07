# Required-CI causal diagnostic — Issue #18

> Historical one-shot record. The original outcomes and unknown causes below
> remain unchanged. Current release is governed by #89; the new complete
> controlled #87 qualification is recorded in
> [Required-CI Product qualification](REQUIRED_CI_PRODUCT_QUALIFICATION.md).

Disposition: **HOLD / cause unresolved**. One authorized Python 3.11 candidate
invocation was used. The initial CI failure was not reproduced: CI qualified PASS,
but the whole method did not complete because its supervisor returned UNKNOWN.
There was no retry, baseline execution or product correction.

## Exact scope and source

- Frozen candidate: `fb2438f38a7bf34d6b3344a57eb4c8f6f7f98395`.
- Frozen product: `dcae72991aaeab1878531ae8fe33f108968be23c`.
- Baseline: `68addb8de53c4d61e8694bb78545b8bb593f386c`.
- Executed diagnostic source: `7a1c51b31fc81dac60dc98ee625140874ba28ed6`;
  tree `3f6548519b36d66404d5972de92c9acf3bac7b02`; identical product subtree.
- Method: `test_product_review_context.ProductContextEntryTests.test_actual_prior_selection_recovery_current_boundaries_and_accepted_completion`.
- Python 3.11.10, Git 2.34.1; existing qualifier and native 1200-second supervisor.
  The 5000 ms inner observation and 10/150/128 caps were unchanged.

The current operator instruction authorized this one-shot investigation. The
[previous HOLD handback](https://github.com/oduwan/adp_codex/issues/18#issuecomment-7454821599)
is retained context, not a new execution grant. No live pilot was accessed.
Disposable Git/M1/M2 and actual authority predicates were used, with the original
explicitly synthetic Worker/native HTTP responses; no genuine Worker was launched.

## Static comparison and instrumentation

Thirteen fixture/test/native-CI/diagnostic dependency blobs are identical between
baseline and candidate. The relevant native inventory, observation identity,
evaluation and accounting code is unchanged. Initial CI precedes Product v6 and
reassessment execution. New optional operands take their default-None no-op paths.

The semantic clock is `self.now=1000`, propagated to coordinator, service,
ProjectValidation and its GitHub source. Fixture check timestamps 990/995 are
within the existing 300-second freshness bound. RUN/enrollment use
NativePersonalReads; post-PR CI uses PersonalProduct.read through GitHubCAS and
TrackTransport against the actual disposable published feature/ref and PR.
This static comparison established no clock, identity or responder defect.

The diagnostic-only diff is 22 additions/3 removals in two existing test files.
It reuses initial_ci_diagnostic, capture_ci and stage1_operations, gates the
initial capture by the exact method name, and records authority exceptions before
their conversion to False. The selected test body/assertions, response fixtures,
clocks, limits and product bytes are unchanged. Independent pre-execution source
review approved the diff. No test IDs or qualification machinery were added.

Capture overhead is real and is not subtracted. Selected trace callbacks used
0.003549 seconds; global trace dispatch overhead is unmeasured. Existing accounting
capture performs additional M1/receipt reads after the query, inside the outer
accounting operation. It does not add GitHub observations or alter the result.

## Actual CI evidence

The complete captured result is PASS/qualified=true. Its gate is complete,
reason PROJECT_CHECKS_QUALIFIED, missing=[]; the current result is unit,
github-check/github-app:9, native record 72, completed:success. These are synthetic
fixture identities, not observations of the live pilot or GitHub CI.

- Source: `349df90510d41f8fb0804a3fb976fd6ba703cb7e`;
  ref `refs/heads/work/issue-1`; repository 17; PR 10/node PR-native-10.
- Generation 1, task epoch 3, iteration 2; observed_at1000, reported_at995.
- Request digest: `7167444e395d874ca58bd86b54682f6d5a9b8238fd9bb40259ddd95697f02804`.
- Observation digest: `47c4b24e6afa8718109d00aab493df4498ee683c6a390e501ec3cc06731f13e6`.
- Actual #21 receipt matches request/digest, inflight=false, observations 1/4.
- The original CI reservation settles active→null, sequence 1→2, with failure,
  stall, correction, exploration and review counters all remaining zero.

| Measured boundary | Actual time / margin |
| --- | --- |
| Native inventory | 2.119527 s |
| Source observation | 2.748110 s |
| Inner request at return | 3676.215 ms elapsed / 1323.785 ms remaining |
| PersonalProduct.observe_ci | 16.388641 s, including work outside the inner query |
| CI execution operation | 21.330578 s; 150 s allowance |
| CI proposal operation | 4.659370 s; separate root |

These are inclusive boundary timings, not independent elapsed-time sums.
The captured return from observe_ci has 128.908324 seconds of outer operation
allowance left. Execution used 46 request attempts/46 transports, with 82 of 128
requests remaining. Its bounded summary retains the last 16 request records and
reports 30 dropped records; aggregate counters remain complete. The separate
proposal used 16/16, with 112 remaining. These are not whole-method HTTP totals.
Tracing retained 92 events, zero dropped events/capture errors/exceptions. No CI
failure predicate was observed in this invocation, and 5000 ms was not exceeded.

## Whole-method outcome and containment

The original PASS assertion was reached successfully, followed by twelve recorded
negative refusal controls through changed PR text. This is prefix evidence only.
Subsequent Product dispatch/recovery/merge/acceptance assertions are not evidenced.
There is no suite.json or final unittest summary, so no whole-method PASS or FAIL
is manufactured from the prefix.

The native supervisor returned 125 after 172.185822 seconds with the authentic
receipt `status=UNKNOWN, stopped=true, cli_exit=null`. Under its unchanged ordinary
control flow, this matches its caught OSError path after child creation. Deadline
or descendant exhaustion would record TIMEOUT/124; cancellation would record
CANCELLED; normal child exit125 would record EXITED with cli_exit125. The exact
syscall, errno and underlying cause were not recorded. No particular /proc race,
resource limit, environment fault or product defect is inferred.

Stopped=true is the supervisor's successful terminate-and-reap result, not a normal
unittest exit. The supervisor blob itself is identical at baseline and candidate
(`f3bcc083485ef104c12df1b8e06624aed1f93e6d`). No process was left running by the
supervised attempt, and no retry or state repair was performed.

## Classification and smallest next action

| Proposed cause | Disposition |
| --- | --- |
| F1/F2 regression | Not established; relevant prefix is unchanged and qualified here |
| Pre-existing CI product defect | Not established |
| Test fixture defect | Not established |
| Environment/resource/timing problem | Not established; supervisor OSError lacks primary details |
| Original qualification CI UNKNOWNs | Unresolved; their original causes were not retained |
| Current selected method | UNKNOWN/incomplete due to the separately observed supervision boundary |

Candidate allowance is 1/1 used. Baseline is NOTRUN 0/1: initial CI passed, and a
baseline control would not recover the prior missing causes or isolate the new
unrecorded supervisor exception. The original two qualification FAILs and all
F1/F2 evidence remain unchanged and source-attributed. This result does not close
whole-method or Python 3.12 qualification.

No product correction is justified by the available evidence. The smallest next
diagnostic proposal is to capture the existing supervisor's caught OSError with
its errno and source frame before any separately authorized further invocation,
using test-only observation and unchanged outcomes/limits. Do not repair a guessed
race, increase a budget or relabel UNKNOWN as PASS. No further execution,
installation, live pilot/Worker/grant operation, merge or qualification campaign
is authorized by this report.
