# Personal controller results

The supported input is the JSON and exit status from one foreground `adp personal`
or equivalent `adp codex … --personal` invocation. Use the same enrollment
selectors for each command and retain the original shell or tool session until
it returns. Use the existing foreground session's wait facility. A silent
invocation supplies no stop evidence. An unavailable observation leaves
foreground liveness unknown. Do not start a parallel ADP invocation, polling
loop, cancellation or retry to resolve either case.

## Reading the result

When available, `runtime_diagnostics.permit_checks` gives the last sample at each
reached allocation, dispatch, launch or write boundary. The signed
`remaining_seconds` reaches zero at exact expiry. `age_seconds` measures from
technical permit issuance. Both values use UTC. Read the corresponding
attempt, stop and task charge to determine whether a refusal consumed an
ordinal or produced an effect.

Read `controller` for the compact invocation outcome and consult the factual
fields below for the original subject. The summary contains the exit code,
status, whether an approval is offered, the last actual stage or retained phase,
an action when identified, and any blocker or next step. The operation that
observed the outcome supplies the next decision. A null value means the command
did not establish a next decision. Treat a result as read-only evidence unless
the operator approved the exact effect through the documented command.

| Question | Public evidence |
| --- | --- |
| What was selected? | Read the preview's `result.selection`, operation or proposal operands. The selected `stop_after` is a requested boundary. Use `stages` for the boundaries actually reached by advance and `result.phase` for the retained execution phase. A preview grants no execution. |
| Is anything active? | `controller.foreground=WORKER_ACTIVE` is backed by the bound runtime observation and the current pending assignment. Wait on the same invocation. `ACTIVE_RESERVATION` alone describes a Guard reservation. `controller.invocation.status=RETURNED` means the command produced a result. Wait for the process return and use explicit attempt stop evidence for its participants. |
| What did the physical attempt do? | Read the action identity, `facts` or `effect_evidence` for dispatch, stop and delivery. A confirmed stop can coexist with UNKNOWN delivery. Read `accounting`, `factual_settlement` or the explicit publication recording separately. A stopped nonexecution reports NOT_DISPATCHED / NOT_STARTED / NONE / NOTRUN. Preserve the existing exit code, including exit 4 on a stopped nonexecution. |
| What was judged? | Ordinary status shows Worker verdict, evidence status, applicability and accounting separately. Product REVIEW has its own verdict and source binding. Read the Product result from `product-status` or the stages actually reached by advance. Retained verdicts may be historical after new requirements, policy or source. |
| What about checks? | Read the admitted CI policy and specific observed result separately. NOT_REQUIRED is a policy or a recorded disposition, depending on the field. NOTRUN is a recorded non-run. A missing field is absent. UNKNOWN means the result cannot be established. PASS is an evidenced result. A runtime qualification of NOTRUN remains separate from all of these. |
| Was work accepted? | An exact verified merge establishes merge. `ACCEPTED_COMPLETION` or `product_acceptance=OPERATOR_CONFIRMED_CURRENT_PROJECT_ACCEPTANCE` records explicit operator acceptance. A physical settlement's `accepted=false` can coexist with explicit project acceptance and a verified REPORT. |
| Was a comment verified? | `report-status` uses the native verifier. With a matching comment it exposes the original action and comment reference, a verification time and the native comment update time. The verifier matches the approved visible body followed by exactly two newlines and `GitHubForgeBackend.marker(action)`, plus the original action, comment, actor and target. The controller consumes this verification directly. Ignore suffix lengths as evidence and never repost to resolve a mismatch. |
| Is the native Issue closed? | `track-status` displays each Issue's native state, source and observation time alongside acceptance and track completion. An inventory witness is an opening inventory observation for a subject that may have been intentionally left unhydrated. A detail witness has the existing stability check. Use UNKNOWN when no witness is available. If an accepted Issue is open, `MANUAL_ISSUE_CLOSURE` identifies the operator step. Track COMPLETE does not close an Issue. |

Manual closure is an operator decision. A track summary does not verify REPORT
or establish that its other applicable prerequisites are settled.

After `apply` returns `ENROLLED`, the echoed setup approval is the consumed
approval. `controller.proposal` is false. `REVIEW_RUN_PREVIEW` directs the
controller to obtain the separate ordinary run preview. The same step applies
to the new subject after `NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED`. When `resume`
returns a reviewed draft with settled publication and PR, follow its current
observation decision. A reviewed source with no original publication can
proceed to publication preview. A qualified current `check-ci` PASS or an
applicable `NOT_REQUIRED` disposition can supply `REVIEW_PRODUCT_PREVIEW`.
That step opens a separate Product REVIEW decision within its current checks.

After a time-only continuation, apply the separate ordinary execution approval
to observe the retained phase. For a settled Product nonlaunch,
`PRODUCT_NONLAUNCH_SETTLED` exposes the original attempt and exits 4. Use the
existing Product recovery preview to consider an eligible successor. After
Product PASS, assess the exact merge with the existing Product command. Only an
observed and qualified merge offers `REVIEW_PROJECT_ACCEPTANCE`. After COMPLETE,
ordinary resume can return the exact separate `REPORT_PROPOSED` decision. Pass
that approval only to the REPORT owner. An existing effect must still be
observed or reconciled through its original owner.

Use the full blocker code and action text, including a supported cause and
phase if present. `WORK_CONTRACT_CHANGED` establishes a changed contract.
`REQUIRED_TASK_OBSERVATION_INCOMPLETE` and
`REQUIRED_ISSUE_OBSERVATION_UNVERIFIED` establish insufficient observations.
For REVIEW-only advance, preview can succeed without PR detail. Apply can then
return `REQUIRED_PR_OBSERVATION_UNVERIFIED`. Verify the original linked PR
before considering a new decision. These labels preserve the observation
boundary and do not widen approval.

For REPORT, genuine absence is `NOT_DELEGATED`, exit 0. A valid local intent
that has not been admitted is `REPORT_INTENT_UNADMITTED`. With a known original
action, `REPORT_RECEIPT_MISSING` or `REPORT_RECEIPT_UNVERIFIED` blocks with exit
4 and no approval. Preserve original acceptance, any known delivery and the
original accounting. Restore the exact original evidence from an authorized
copy if available, then observe the same action. When existing original-only
reconciliation is applicable, use the original exact approval with
`report --reconcile-only --authorize-memory-write`. Stop if the original
evidence cannot be verified. Neither preview nor NEXT is a substitute for
reconciliation. `REPORT_COMMENT_UNVERIFIED` leaves current comment verification
unknown and retains any authenticated historical evidence.

A present response that conflicts with authenticated REPORT settlement also
returns `REPORT_RECEIPT_UNVERIFIED` before a native read. The same refusal applies
when the exact original publication is recorded and its required local target
witness is missing. REPORT writes that witness before recording publication.
A missing acknowledgement can be compatible with independently authenticated
settlement. For a legacy action without canonical attempt facts, a bound retained
response can establish historical dispatch and stop when current comment
verification fails. Unsupported historical fields remain unknown.

An interrupted NEXT apply can retain approvals from before the receipt became
unavailable. The controller must stop on the original REPORT blocker even if
it still has those approvals. The retained transfer check is tracked in
[#192](https://github.com/oduwan/adp_codex/issues/192).

For any preview, retain the exact opaque `approval` value outside summaries and
timing. After explicit approval, pass the identical string to the specified
apply command as `--reviewed`. Treat `setup_approval` and nested continuation
execution approvals the same way. `current_consent` is optional. Its absence
does not determine whether an action is active, stopped or authorized.

## Time at the controller boundary

Record command start and return from the same foreground session. For returned
Personal JSON, `controller.invocation` provides UTC epoch milliseconds and
monotonic elapsed seconds for the CLI invocation through result assembly.
Process launch, argument parsing, output delivery and process exit can also
be measured by the calling controller at its own boundaries. CLI UTC and
controller UTC are for correlation. Subtract monotonic samples only in the
same clock domain.

`runtime_diagnostics.timing` covers the measured prefix before retention.
Each retained root has an invocation offset and elapsed time. Child spans
retain their root-relative and parent-relative offsets. Use the union of root
intervals when reconciling coverage, then use children to describe where work
occurred inside a parent. The union gives `covered_seconds`.
`unassigned_seconds` is the part of the measured prefix outside the usable
root intervals. Time after that prefix is also unassigned unless the controller
separately measures it. A root or child can be incomplete or omitted. Never
assign that missing time to work inferred from neighboring spans.

The public `operations` field counts retained detailed roots. It can be zero
when `last_operation` is present. Use `completed_request_counts` for D2
counts across completed roots and adapter-only discovery when recorded. These
are boundary counts, with transport entries distinct from request attempts.
Overlapping parent and child scopes and retained detail can describe the same
requests. Missing totals on earlier or interrupted records stay unknown.
`coverage=PARTIAL` or `roots_omitted` identifies limitations. Diagnostic
failure preserves the result. Read-only status leaves retained diagnostics
untouched.

Cold resume of a retained Product review uses `product.resume_reviewed`
where its operation is present in the retained diagnostics and public timing.
This identifies the Product observation before or after an external merge.
Unknown operation names remain redacted.

Use the committed `task_charge` from status and
`timing.observed_task_charge` for charge settlements observed by the current
invocation. Keep MONOTONIC and INTERRUPTED_BOUND separate. An open task interval
is unsettled. The latter basis is a conservative charge rather than an elapsed
interval or a stop proof. Use the reset command's `before`, `after` and
checkpoint to carry the old charge and start the new reset epoch. The new
epoch starts with zero committed charge and the original configured allowance.
Never subtract UTC from task charge or sum nested spans as task time.

An interactive controller can record a wait across commands in its existing
turn or session notes. At the point it actually presents a decision, record
the decision kind, UTC and its own monotonic timestamp. When it receives the
explicit answer, record the same fields and the observed transition. Keep the
opaque approval in the command input only. Use the matching monotonic samples
to measure the wait between those two events. If it explicitly waits on
the foreground invocation, record that interval as an inclusive controller
wait, which can overlap command execution. Unmatched endpoints, interruption
and controller restart can leave an interval open or unknown. Neither CLI
output nor a later controller can reconstruct the missing events.

For example, a continuation preview returns with a parked decision. The
controller actually asks at monotonic 100 s and receives an answer at 20,100 s
in the same domain. This establishes a 20,000 s decision wait. A later
2 s continuation invocation can separately show 2,000 ms of committed
MONOTONIC charge. With two measured root spans covering offsets 1–7 s and
5–9 s in an 11 s command, the covered union is 8 s and 3 s are unassigned.
A child of either root adds no elapsed time to the union. An interrupted or
evicted span supplies no additional coverage.

The historical 11,995,142 ms between commands remain unattributed. Silence,
progress messages and a difference between two clock totals do not establish
human time or model time. Report model time, tokens and cost only from an
authoritative provider. Keep those values unknown when such evidence is missing.
