# Exact M2 requirement access — Issue #74

Canonical Guard requirements remain durable admission facts in the existing M1
checkpoint. Their identity is neither an ALLOW decision nor a replacement permit.
No schema, storage, evidence authority or finite-budget contract changes here.

## Accepted #75 baseline

At `972a6ac84c570aacc22d956c510131359e1c4f90`, ordinary
`PersonalCoordinator.requirement()` always constructs an admission subject,
issues operator evidence and calls `ProgressGuard.register()`. Creation and
verification each reconstruct the subject, and public register reconstructs it
again. That is four subject constructions and two `c.live()` observations before
the transaction recognizes an existing exact binding. No checkpoint is needed
for that existing binding, but `_start()` and the authority round trip still run.

An actual one-task owning-view component measured **71 Git helpers, seven
lightweight observations, one proof issuance/verification, one register and one
transaction/start**, with zero checkpoints. The existing observation-only review
path measured nine Git helpers and one lightweight observation, no admission or
transaction. E0's pre-#75 114-helper trace is historical, not this current cost.

The accepted matching RUN fixture has three genuine admissions and nine register
calls; six calls merely retrieve existing requirements. It keeps 25 checkpoints,
four synthetic role contexts, five full inspections/nine reconstructions and
12/7 M3 plans/decisions. The original feature branch already exists in this
fixture. Historical Pilot B's four first registrations describe a different
workload and are not substituted for this denominator.

## One matching contract

`ProgressGuard._registered(state, task, spec)` is a pure projection of an already
qualified canonical subject. It applies the same specification type/limit checks
as admission and compares the original contract, gate, acceptance, dependencies
and limits exactly. It returns the bound identifier or absence; a mismatch
raises and cannot fall through to registration. It does not inspect files,
issue evidence, start a transaction, evaluate ALLOW or alter any Guard record.
The same matcher replaces public register's former duplicate field comparison.
Public/signed `register()` still requires its original independently verified
attestation and actual canonical transaction for admission or new task binding.

`PersonalCoordinator.requirement()` now reads one actual owning M1 observation,
checks repository/task, local ownership and original private generation, and
uses that matcher. Ordinary and accounting `review_requirement()` use the same
read path. The existing observation-only keyword skips only the prospective
development-protocol fence; it does not select a second lookup implementation.
Missing requirements refuse by default. The private `_admit`
request is used only at prospective first contexts below. It grants no authority:
an absent gate still needs the original operator evidence and public register.

Existing Worker, coordinator, adoption, source-material, effect and CI history
cannot be repaired into a fresh gate. Unknown canonical Worker assignments also
prevent a missing-gate first admission when their private receipts are absent.
A null private requirement pointer can legitimately precede admission or follow
registration before pointer persistence: an existing exact canonical gate is
reused in either case. No second admission marker or historical replay is added.

| Path | Genuine first admission | Existing or resumed operation |
|---|---|---|
| Original/candidate Worker | Actual prospective role; original proof and checkpoint | Same gate lookup; known Worker/assignment history cannot reset it. |
| Development | Admit before the first `_run` ALLOW evaluation; direct prospective Developer retains the same rule | Correction, committed/code and product review share the admitted product gate. Code/product roles do not first-admit it. |
| Feature/adoption coordinator | Original preparation/copy before the first reservation | Existing coordination/action/adopted material requires its original gate. |
| PUSH | Match inside the existing Journal task-admission transaction; if genuinely absent, original publication proof/register | Reuse the gate and original reservation, including the unsaved-pointer crash prefix. Existing pointer/reservation/PUSH action cannot authorize repair. |
| PR | Match the actual snapshot returned by existing product-flow upgrade; original proof/register only for a genuinely absent gate | Known PR intent/reservation/action requires its original gate; no replacement effect. |
| Post-PR CI | Actual current coordinator observation and original CI proof/register | Reuse exact gate/permit. Gates and reserved CI entries cannot reset admission; refresh after actual allocation/checkpoint. |
| MERGE/REPORT/correction | No new development baseline from verification | Same exact product gate and unchanged independent review, CI, predecessor and one-use intent conditions. |

Worker seed creation and coordinator reservation reuse their existing actual M1
observation for matching. Publication uses the existing Journal callback's
qualified state; PR uses the existing confirmed upgrade result. CI reuses the
current observation when consuming an already saved permit. These are local
operands, not cached grants; any actual canonical transition requires a new
observation. No view crosses ownership, recovery, restart or uncertainty.

## Current authorization remains separate

Forward Worker and coordinator operations still check current consent, owner,
deadline/revocation and source at their existing boundaries. Coordinator reserve
retains an explicit `live()` fence that admission replay used to supply
incidentally. CI uses its own window and the current coordinator, rather than a
previous PR/MERGE mutation intent. Public Guard begin/observe/approval and exact
permit-context checks still execute. Source/iteration/epoch changes may retain
the immutable registered identity while invalidating an old permit or approval.
Lookup must not reject all such legitimate transitions or make stale evidence
current. Active, expired, forensic, unsafe and operator-required records remain
unchanged by identity reads.

Legacy development protocol remains observation-only. Explicit forward fences
at coordinator reserve, ordinary review lookup, product-review resume and CI
reserve replace the protocol check that admission-proof replay incidentally
provided. Identity observation cannot allocate a permit or upgrade old consent.
The intermediate candidate's missing reserve fence was reproduced in disposable
state (one reservation, no Worker/effect), preserved, and corrected; it is not
evidence of a historical pilot failure.

M1 owner/generation/ref/lock validation, #75 owning-view lifetime/invalidation,
distinct durable checkpoints, #85 ACK/observation/accounting and predecessor
gates, native policy, exact SHA, independent role judgments and real project CI
are retained. Expired identity observation does not permit reserve/dispatch or
renew original authority. Read-only status after owner release remains honest
and cannot issue evidence or replacement execution.

## Focused evidence and limits

The [additive inventory](REQUIREMENT_LOOKUP_TEST_INVENTORY.json) exercises actual
Memory/Guard/personal admission, wrong authority/specifications, genuine task
binding, counter/permit preservation, source/generation/owner changes and actual
Worker/coordinator and PUSH/PR/CI interruption prefixes. External tests seed
independent stopped review prerequisites and synthetic HTTP; they do not mock
the admission authority or claim genuine Codex/GitHub qualification. Terminal
fixture seeds are disclosed separately from actual forensic execution.

Before/after operation counters use frozen test-side procedures and equivalent
accepted #75 fixtures. Raw inspect, reconstruction, lightweight observation,
Git helper, admission, transaction, checkpoint, role and effect counts are
separate. Single observed wall/parent/waited-child CPU samples are not a causal
pilot speedup or token measurement. Fresh and retained outcomes, nonpasses,
source and hashes are reported in Issue #74; unselected suites receive no PASS.

Archive/H3 and inherited historical fixture errors remain unqualified. The
unrelated track fixture's unsupported `_capture` callback is independently
reproduced on accepted #75 and is not repaired here. The two original #75 seal
ERRORs stay historical; its exact Guard/discovery exceptions remain unchanged.
No #77/#79/#78/#86/#76/#83, full #58, pilot, installation or merge is released.
