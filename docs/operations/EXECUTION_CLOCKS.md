# Active time and durable operator waiting — #117

This engineering change completes B's clock interface and a representative
ordinary personal continuation consumer. Internal review is not operator
acceptance, installation or main-branch/release acceptance. The other #115
children retain their adapter, lifecycle and composed publication obligations.

## Time meanings

| Clock | Meaning and boundary |
| --- | --- |
| Task | One cumulative monotonic active interval in the existing M1 Task. Nested Workers and network spans count once, including preparation and cleanup. No retry or continuation refills the original allowance. |
| Preparation | Finite inclusive admission/preparation watchdog. Network reads during preparation cannot consume a Worker that has not dispatched. |
| Local | A dispatched local stage has its own bound. The existing LOCAL Watchdog excludes explicitly bounded request spans while retaining the absolute task fuse. |
| Worker | Starts at actual dispatch through the existing Guard/native supervisor. Original UTC request metadata remains historical; it does not narrow the new dispatch clock. |
| Network | An operation owns its finite Budget and each request its own watchdog. Current-request/uncertain-stop fences remain binding. Worker admission uses the operation/task clocks instead of its not-yet-started Worker deadline. |
| Cleanup | Existing separately bounded termination/reaping and readback remain available after execution expires. Actual elapsed active time remains chargeable; cleanup never revives dispatch permission. |

External provider/CI expiry, rate limits, credentials and policy validity keep
their real meanings. This change adds no Issue-wide request cap, per-GET
checkpoint, background scheduler, retry ledger or per-command protocol.

The [Personal controller result and timing guide](PERSONAL_CONTROLLER_RESULTS.md)
describes the separate UTC, invocation elapsed and committed task charge output,
including reset epochs, observed decision waits and unassigned time.

## Ordinary foreground decision

A new personal plan can explicitly select `--recoverable-execution`. The
default and historical plans stay unchanged. Once that plan has an existing
Task/clock, the ordinary `codex status --personal --for-operation resume`
(or equivalent personal command) persists a continuation decision before
returning it. Use the existing `--seconds` and optional CI choice arguments.
This selected prospective preview reports `MUTATING` because it saves canonical
clock coordination. The prospective ordinary execution preview also saves its
actual decision and reports `MUTATING`; legacy/read-only observations stay unchanged.

The existing invocation lock and one M1 checkpoint atomically charge the active
interval and save `waiting={decision,checkpoint}`. Repeated previews and cold
reconnects preserve that decision and its remaining task allowance. Quiescent
human delay does not run either the task or a future Worker clock.
The optional closed `choice={seconds,github_ci}` on that same decision retains
the actual human operands, so a cold response need not repeat those flags.
An accepted unchanged consent reaches the ordinary execution preview without
another continuation question, including after its old machine window expires.
Explicit changed choices require a new
decision. A historical decision without retained choices needs its original
explicit arguments; no values are invented for it.

The returned `pc2` approval identifies the material scope, source/ref/files/
administration, run and Worker evidence, original setup/profile, owner/generation,
previous grant, requested machine-window duration and CI policy. Machine UTC,
nonce, clock-only M1 checkpoints and CI-selection timestamps are excluded from
this human identity. A changed material decision produces a new question; an
old answer cannot approve it. A changed work contract/policy may require its
existing explicit disposition, rather than a widened continuation.

`codex resume --personal --reviewed <pc2 approval> --authorize-execution`
admits the answer into bounded ACTIVE preparation. Its exact decision remains
on the existing clock while current access/credential identity, source,
requirements, prerequisites and project governance are read again through the
ordinary production discovery/admission path. No execution grant is created
until those checks pass. Before returning `CONTINUATION_AUTHORIZED / NOT_STARTED`,
one M1 checkpoint saves the current `personal_grant`, charges the completed
preparation and parks the actual existing `personal-run` decision. The returned
`execution_preview` contains that proposal; ordinary `status --for-operation
resume` returns the same approval. Continuation consent does not approve the
distinct execution operation. Normal M2/M3, Worker, source and operation gates
still apply.

That operation uses the same approval prefix and finite invocation operands.
Its material projection retains source/ref/files/administration, journal, Worker
inventory, original setup, owner/generation, operation and standing consent;
clock-only checkpoints and short-lived machine expiry are excluded. The optional
`choice.operation` (`run` or `resume`) identifies this actual decision on the
existing clock. Human waiting leaves no active interval, including between
continuation consent and the immediately following execution approval.

An unchanged late `personal-run` answer resumes bounded preparation, revalidates
current material authority and records a fresh machine window under the same
human consent. Its approved body and preceding-consent identity are preserved;
the prior machine grant remains immutable in M1 Git history. The existing
executor consumes its current short-lived invocation token immediately under the
same invocation lock. No additional human question or operation authority is
inferred from elapsed time. A parked ordinary answer must be resolved before a
different operation can admit work. A separate durable effect can use an
invocation-local permit under an already retained `pc2` when no answer is parked.

Crash before/after wait persistence uses ordinary M1 exact recovery. A response
admission crash retains the same active preparation interval; reentry cannot
restart its watchdog. A lost applied-grant response adopts that exact grant,
including its original expiry and parked execution decision, without another
checkpoint. Replaying continuation consent does not renew it. Only the distinct
approved operation's current bounded admission establishes its machine window.
`--seconds` cannot extend task time.

A transient revalidation refusal can park the same decision only after the
existing authority authenticates native/inbox/effect/network quiescence. It
charges that preparation; a later retry receives a new clock sequence, never a
renewed watchdog in place. Authentic unknown-stop evidence and retained hazards
prevent parking. A crash before dispatch reuses the already admitted current
grant and original preparation bound; it cannot renew either by reconnecting.
The original preparation bound is checked again on every executor-entry path,
including cached grant adoption. Known-quiescent refusals from the existing
executor's own revalidation also park the same decision. Ordinary continuation
reads are synchronous. An existing transport's retained stop fence remains owned
by that transport (for example GitHubCAS's repository-fingerprint marker), and
blocks continuation. An exception attribute does not create another stop record;
continuation neither clears retained hazards nor substitutes for native stop proof.
If the failed executor invalidates its M1 observation, a cold existing coordinator
qualifies factual settlement under the same held invocation lease. The revoked
cache is not revived; no unlocked gap can replace another foreground decision.

Ordinary continuation requires an admitted Task/clock. A recoverable NEXT
successor can preview its separate first RUN after the setup window has elapsed.
The preview binds the attached enrollment, owner, source and RUN operands.
Applying the exact answer starts bounded preparation on the original child
allowance and validates current access, selected Issue, base and governance
before recording a current machine grant. NEXT setup itself creates zero tasks
and dispatches zero Workers. Failed RUN preparation charges its actual active
time. A cold retry needs the same decision on the existing clock. A specified
duration or CI choice must match the initial proposal. Use ordinary continuation
to review changed terms. The duration is a bounded operating interval. A stated
deadline on historical timed authority still limits that authority.

Prospective Personal Workers admit the M1 assignment and Guard ordinal in one
checkpoint, with the current grant and cumulative task limit checked immediately
before recording the pending transaction. Worker launch still checks the current
grant. Product REVIEW also checks its exact operation permit and selector before
allocation and after native preparation, and its permit at native launch.
An expired unallocated Worker spends no assignment or ordinal. An allocated
Worker's positive nonlaunch retains its ordinal and incomplete assignment,
closes the reservation and costs no role. A later valid approval can select the
eligible linked successor. A first SCOPE successor reconstructs current material
against the original frozen observation time before reusing the original logical
step. An unresolved stop still fences successors. The prior accounted UNKNOWN
remains the exact subject of any explicit reassessment.

On the original NEXT SCOPE, RUN and continuation proposals can finish the
original prelaunch accounting under the invocation lock. A private seed with
verified nonadmission spends no ordinal. The joint M1 and Guard checkpoint can
supply a missing private projection when it already holds the pending assignment
and ordinal and issued no dispatch clock. Once a dispatch clock has been issued,
the exact native receipt must prove nonlaunch. The private SUBMITTED write can
precede native dispatch. Its original bound and a matching native PREPARED
record can prove nonlaunch, even if Guard settlement or assignment completion
already committed. The Worker owner checks the raw stop state, empty owned
paths and original request output limits at settlement and whenever it relies
on that proof again. An inconsistent receipt blocks a new execution approval
and preserves the original clock and settlement. Missing native evidence,
STARTING without a confirmed stop, contradictory output and unresolved
deliveries keep the reservation fenced.
Verified quiescence closes and charges the original interval, preserving its
decision. The unallocated seed stays available until that charge is durable.
An ordinary execution answer includes the current Worker history and retains
the original grant's reviewed terms.
A preview dispatches no Worker and any successor still requires current
execution authority.

A bound REVIEW seed has a private Worker file and a separate Product reservation
projection. The existing journal records the discard before unlinking the proved
unallocated seed. After a restart it can finish that exact discard before or
after the unlink, while any admitted or uncertain attempt remains fenced.

An unchanged durable PUSH, PR, delegated MERGE or accepted REPORT answer can
outlive the enclosing prospective machine window. The existing operation owner
qualifies its exact source or acceptance, current target, owner and credential
before admitting the answer. The current permit applies within that invocation
and leaves the broader grant and cumulative allowance intact. The changing
HTTP request checks the same UTC permit after credential preparation and before
starting the native supervisor. Renewal uses the retained prospective pc2
authority. An original timed setup or legacy continuation still needs its
existing current-authority admission. Historical timed operation approvals
retain their deadlines.

The original REPORT can have confirmed transport stop and UNKNOWN delivery.
At foreground return, the REPORT owner closes the active interval when the
original attempt proves the stop and the other stop and reservation checks
pass. Reconciliation can charge its own bounded read work. Waiting between
commands consumes no allowance. The original delivery fence still applies to
handoff, reset and any successor.

## Explicit local operator reset (#151)

The named personal `reset-task-time` operation is the deliberate operator
exception to ordinary no-refill rules. It restores the existing Issue's original
configured task allowance, read from its approved admission plan; there is no
operator amount or generic budget editor. It grants no execution or external
authority and leaves timing stopped until the next actual admission.

Use `adp codex task-time-preview --personal --repo "$REPO" --remote "$REMOTE"
--directory "$DIRECTORY"` to inspect the exact existing task/checkpoint/clock.
Apply that request with `adp codex reset-task-time --personal --repo "$REPO"
--remote "$REMOTE" --directory "$DIRECTORY" --reviewed "$RESET_APPROVAL"
--authorize-memory-write`. The direct `adp personal` verbs use the same owner.
Both operations are local and require no GitHub read credential. Preview changes
no canonical state. Apply requires the exact preview and explicit local memory
write assent; elapsed human delay does not renew execution/publication consent.

Under one invocation lease, factual ownership and genuine native/Guard/inbox/
effect quiescence are authenticated even after time exhaustion or consent expiry.
The existing clock owner first settles any old active interval, retaining actual
usage or its existing cross-domain bound in canonical history. The reset then
commits an unopened original allowance. It preserves task/source/owner/epoch,
Worker/review/effect records, physical lineage, role charges and all other limits.
It neither resolves unknown effects nor clears unsafe Guard modes.

The optional clock `reset={decision,checkpoint}` is one bounded projection of
the explicit request and previous settled clock checkpoint. Before/after clocks
and earlier reset projections remain in ordinary M1 Git parents. Sequence
advances; pending timing decisions and the last-interval projection clear, so
they cannot carry old responses into the reset. There is no second reset ledger.
Stale, wrong-task/owner and replayed requests refuse after the checkpoint changes,
including after work resumes. A fresh explicit request is a new operator action.

If old-interval settlement commits but reset does not, old usage is retained;
obtain the current preview rather than replaying a stale request. An interrupted
reset checkpoint uses only existing exact M1 recovery. Lost responses do not
authorize another reset. Ordinary admission, retry, continuation and reconnect
remain nonrefilling. This is administrative replenishment, not a measured refund
or historical idle-time reconstruction. Legacy/unadmitted clocks and accounting
episodes are not converted by this operation.

## Durable material publication and current admission (#152)

Prospective publication uses the existing material-decision principle: its
`publish3` token excludes only machine timestamps/nonce and clock-only checkpoint
from the original publication operands and credential binding. Human waiting
does not expire an unchanged answer. Preview's real finite preparation uses the
same H1 clock/lease/return boundary, reports MUTATING and leaves timing stopped.
Nested advance keeps its original lease and inclusive interval.

Current dispatch requires the complete revalidated material plus live enclosing
execution authority. The existing pc2 continuation/ordinary response supplies
that authority if necessary; publication cannot skip its parked response or
mint a broad grant. A bounded invocation-local publication window supplies the
current M3/proof/write deadlines, capped by that execution authority and the same
Budget/task/preparation remainder. It disappears on return; original physical
watchdogs never renew. Ordinary continuation remains nonrefilling, and only the
named H2 reset restores original cumulative time.

Original publication view/approval, effect identity, proofs and settlement stay
unchanged. A current decision may authorize only an eligible distinct C successor
at the same reviewed SHA with the same logical step and consumed history. Original
factual reconciliation remains available before any new admission, including
after expiry/exhaustion, with genuine unknown-stop/effect fences. See the
[supported recovery sequence](PERSONAL_PUBLICATION.md#existing-settled-push-after-expiry-152).

## Quiescence and clock domains

Standalone prospective `publish` owns one inclusive task interval through its
preparation, transfer and factual cleanup. Before returning, it closes that
interval under the same invocation lease only if the existing coordinator and
Guard authenticate quiescence. This also applies to positively settled failure
or nonexecution and `publish --reconcile-only --authorize-memory-write`; factual
settlement is not successful publication. An active reservation, unknown native
stop/effect, Worker, inbox or ownership fence leaves the interval open. An
exception alone is never permission to pause.
If factual clock closure itself fails, a normal return becomes a refusal rather
than silently claiming success with an open interval. An original operation
failure is preserved; its authentic effect and timing evidence remain retained.

The reusable coordinator return boundary leaves a nested consumer's interval to
its outer owner (for example `advance`, which parks its own decision). A failed
transaction's revoked observation may be replaced by a cold factual coordinator
under the original held lease, without opening an unlocked gap or reviving
execution authority. Closed timing persists across reconnect and operator delay;
later publication work starts the existing finite preparation interval against
the remaining allowance. Existing recorded charges, physical attempts and role
charges are retained. This does not reset or refund time, replace an unchanged
decision, relax a machine watchdog or integrate the remaining lifecycle owners.

Before publication preparation reads, the same operation/request Budget is
intersected with the current task remainder and existing preparation profile.
Its end can only tighten, including when nested in an earlier outer Budget;
opening the task interval alone is not a request-time bound. Authentic elapsed
overrun remains charged even when preparation refuses before mutation admission.

Original-only reconciliation reuses canonical observed presence or authentic
settled negative facts without HTTP. It verifies the original native stop,
claim, ownership and factual account, preserving current transport fences. This
is a replay of the original effect, not a fresh remote-ref qualification. It
needs no live execution consent or remaining task time and admits no successor.
An unresolved original effect still needs a fresh readback under the existing
finite network operation and its retained active task interval. This factual
cleanup remains available after consent/time expiry; it does not restart an
execution clock or extend the consumed attempt. Unknown stop/effect keeps that
interval fenced. A missing original active interval refuses new readback rather
than silently running it against a closed clock. PREPARED nonexecution remains
an idempotent original factual replay.

The authority authenticates native stopped/nonexecution evidence and original
canonical settlement/assignment ancestry, including incomplete unsuccessful
predecessors. Accepted/incomplete status is not process-stop evidence. The Guard
also refuses pending work, active reservations, unaccounted inbox deliveries,
unsettled effects/validation and retained unknown network stops. A genuine
judgment failure can remain unaccepted while factual time is paused. Unknown
stops/effects retain their fences even after a reboot or namespace change.

Within the same boot/time/PID-namespace domain, monotonic elapsed time is used
without wall-clock arithmetic. At existing preparation, dispatch and settlement
checkpoints, the clock records established usage and the next finite watchdog
reservation. Native dispatch exposure includes the supervisor's existing
separate reaping/snapshot bounds; authentic completion shrinks that exposure
back to preparation. No additional Git checkpoint is made per HTTP request.

When a different domain prevents subtraction, authentic quiescence is required
before charging established usage plus that recorded interrupted reservation.
`INTERRUPTED_BOUND` labels this conservative accounting; it asserts neither an
elapsed duration nor process termination. Known usage is never capped/refunded.
The remaining task allowance is preserved, rather than automatically charging
the entire original open interval. An old interval without a recorded recovery
bound refuses with that precise missing fact; missing historical timing stays
missing. A new domain never renews an old physical Worker/request watchdog.
An authenticated original-domain native stop can advance known cumulative usage
after a domain change, including an overrun. Its post-stop exposure then covers
the existing separate cleanup and preparation bounds. A later user HEAD/ref or
file change does not prevent factual pause once children/effects are settled;
strict source/policy applicability still gates current execution authority.
A detached HEAD is represented by a null ref in the factual decision only;
existing attached administration seals retain identical bytes, and detached
execution remains refused by the ordinary source/admission checks.

The historical 60/300/128 profile and approximately 220.674-second publication
entry remainder remain historical measurements. The deterministic narrowed-window
control distinguishes local preparation, Worker dispatch, task, operation and
request clocks. It does not identify the original live authorization invariant
or prove that the later publication failed from time exhaustion.

Focused proof lives in `tests_core/test_execution_clocks.py` and
`tests_core/test_personal_clock_wait.py`, with source-attributed native dispatch
and existing legacy-continuation regressions. All providers/participants are
controlled and Git repositories disposable; no live pilot action is required.
