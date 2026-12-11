# Owning M1 observations — Issue #75

M1's Git branch, worktree, pending journal, owner credential, schemas and distinct
durable checkpoint facts are unchanged. This is an explicit internal read path,
not memoization of `Memory.inspect`, a second store or an authorization cache.
The dedicated local storage retains the accepted cooperative single-writer
trust model; remote refs, owner changes, expiry and uncertainty remain live.

## One committed subject

`Memory.owning` accepts only an actual current Conductor invocation lease, or
the existing canonical exclusive transaction lock. It binds the Memory instance,
repository/configuration, physical selected paths, PID/thread, lock lifetime and
the entire exact committed subject: checkpoint, owner/generation, tasks,
source/iterations, Guard epochs/records and execution journal. Returned values
are copies. Supplied observations are compared with the actual qualified subject;
caller-provided dictionaries never establish a new current view.

`Memory.observation` is for internal canonical consumers. Outside an owning
scope it remains a full inspection. Inside, it observes current local/remote
checkpoint, registration/layout, pending/dirty state, owner credential and inbox
without repeatedly decoding unchanged Git tree/blob bytes. Pure reads inside
the *same already qualified exclusive transaction lock* reuse that subject
directly. Releasing and reacquiring a lock gives a different lexical identity.
This reuse says nothing about current external permission or an ALLOW verdict.

`Memory.transaction` uses the existing canonical lock and lazily seeds the same
view from strict `_start`. It retains physical canonical state/task/ignore-file
comparison, author, original owner, expected local and remote head and recovery
checks. Guard changes and ExecutionJournal callbacks use this transaction rather
than opening another independent read path. No distinct checkpoint is combined
or omitted, and registration, discovery, Worker inventory and M3 reconstruction
are not redesigned by this change.

Checkpoint validation reuses the qualified previous committed state for the
append-only accounting checks. While the exact owned pending transition is in
progress, view serving is suspended: accounting/recovery fences still inspect
actual pending files and Git state. The original `_finish` write/commit/push and
remote verification run. Only its positively confirmed head and actual closing
canonical file/ref checks can advance the view to the proposed state/tasks.
Provisional state is never available as committed authority.

## Lifetime and invalidation

| Boundary | Behavior |
| --- | --- |
| Cold invocation / restart | Full strict qualification under the actual existing invocation lease; no previous positive result survives. |
| Standalone canonical transaction | Strict `_start` seeds one view under the actual EX lock; copies go to internal consumers. |
| Pure same-transaction consumption | Reuse the exact committed subject qualified under this lock; no new tree/blob decoding. |
| Invocation read outside that transaction | Lightweight actual canonical boundary; changed refs, pending/dirty files, credential or registration refuse. |
| Canonical mutation start | Physical canonical-file comparison and current owner/ref checks remain mandatory. |
| Owned pending/write/commit/push | Suspend reuse; exact-purpose fences retain independent full recovery observations. |
| Positively confirmed checkpoint | Advance only to that exact committed head after actual closing verification; preserve task epoch/source/Guard changes. |
| Conflict, failed/interrupted checkpoint or lost reply | Invalidate the scope; caught failure cannot authorize another write. Reopen and qualify actual committed/recovery state. |
| Owner/generation change, release, recovery | Invalidate; no handoff, takeover, new enrollment or source transition receives old authority. |
| Worker / network mutation | Existing source, role/review, M1/M2, consent/deadline/revocation, credential/policy, exact claim/CAS and uncertainty gates still execute against current canonical observations. |
| External effect / UNKNOWN return | Scope ends; newly authorized work must qualify afresh. Observation/accounting follows the exact original #85 intent and permit, never a renewed grant. |

ExecutionJournal's response/claim/observation/accounting and predecessor checks
consume this same canonical subject. Durable ACK, observed presence, actual
accounting disposition and eligibility remain distinct. The #85 terminal and
pending predecessor gates are unchanged. #80 retains causal correlation and
closed public diagnostics; status never overwrites the retained diagnostic file.

## Concurrent read-only observation

`Memory.inspect` remains a fresh full reader. It takes a nonblocking shared lock
on the **existing** canonical lock file (read-only open); it neither creates that
file nor waits behind the mutation mutex. Only a positively observed lock
conflict returns `OBSERVATION_UNAVAILABLE`, no state and UNKNOWN foreground
liveness. No RUNNING, owner health, execution, cancellation or recovery permission
can be inferred from contention. An actual same-thread exclusive holder may
inspect its own pending prefixes without deadlocking. PID/thread validation
prevents an inherited lexical lock record from becoming a child-process lease.

Uncontended pending journals, scratch slots, corruption, foreign refs and missing
owner credentials keep their actual strict health/refusal semantics; they are
not relabeled BUSY. Signed parallel internal consumers retain their existing
mutation queue through `QueuedMemory.observation`; public `inspect` bypasses the
old blocking wrapper. Personal status checks its closing canonical subject and
identifies the exact committed checkpoint with scope
`COHERENT_COMMITTED_M1_NOT_REMOTE_READINESS`. If a writer intervenes, observation
is unavailable rather than a mixed positive projection.

This guarantees a bounded M1 observation, not an atomic snapshot of GitHub,
private Worker files and process liveness together. Actual bound runtime evidence
is still required for RUNNING. No status operation reconciles, admits, reserves,
issues evidence or dispatches/cancels a Worker.

## Qualification and deferred work

The additive [focused inventory](OWNING_MEMORY_TEST_INVENTORY.json) covers actual
canonical locks, refs, transactions, source/Guard subject changes, foreign owner,
stale supplied views, physical hidden drift, lost reply, interrupted recovery,
and personal/Codex status during an actual atomic checkpoint. Existing affected
role/Guard, signed, historical and #85 controls are qualified separately with
explicit source attribution. Narrow test-side counters distinguish full inspect
calls, actual tree reconstructions, lightweight observations, Git helpers and
checkpoint/role/effect facts. Their timing is disposable fixture cost, not a
genuine runtime or pilot speedup claim; no token usage is inferred.

The scoped lineage test explicitly seeds canonical registry-v2 data and does not
qualify archival/H3 authority. The existing full archive fixture fails during
prospective prompt preparation (`context` reads a missing run record), on both
the frozen baseline and this implementation, before the M1 disposition being
tested. That ERROR is retained and not repaired or waived by this issue. Actual
M1 exact-purpose fences, pending-prefix observations, recovery, lineage and
accounting readers are qualified separately. No new archival capability follows.

No #74 requirement-registration, #77 discovery, #79 Worker scan, #78 M3 planning,
#76 storage redesign or #83 orchestration implementation is included. Limits stay
10/150/128 and all narrower original authorities; no full #58, pilot, managed
installation, migration, integration merge or release is authorized here.
