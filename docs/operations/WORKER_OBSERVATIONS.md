# Worker evidence and workspace observations — Issue #79

Immutable stopped evidence is an input, not current execution authority. The
existing M1 owning view, M2 exact requirement lookup and local/remote admission
boundaries remain authoritative. No new persistent store, schema, grant,
runtime service, role or independent judgment is introduced.

## Replaced work

Previously `worker(id)` called `records()`, parsed every private Worker file and
reconstructed every original prompt to find one known request. `actual()` read
runtime receipts again and called `records()` again for independent-context
uniqueness; `fence()` separately observed every stopped request. Repeated source
and policy consumers therefore replayed the same immutable evidence.

`PersonalWorkers` now shares one derived input projection only within the actual
`Memory._owning_view()` lifetime. It authenticates the complete bounded inventory
and prompts on entry and after its own journal writes. Known-ID retrieval reads
the qualified dictionary, not every JSON body. Every hit still checks current
directory membership identity and every known file's protected metadata. A new,
missing, changed or replaced entry refuses; it is not silently adopted.
Returned records and runtime observations are copies.

Only a validated, exclusive Conductor invocation lease may populate this slot.
Nested canonical transactions retain that parent view. Standalone transaction
readers stay cold, including before the first writer publishes any projection;
they cannot compete to install a second owning lifetime.

Runtime reuse is narrower. Only the actual class observer can supply the private
capture of real raw/stop file operands. `actual()` must first validate the exact
request/prompt/context/result/host, current canonical assignment and independent
context uniqueness, plus its requested approval/accounting conditions. A
COMPLETED capture requires the supported producer's EXITED, exact integer exit
code zero and positive PID/request binding. Running, starting, cancelled,
unconfirmed and unknown results are not reusable completed witnesses. Patched
ports with no real capture and readers outside a qualified owner keep the
original full-read path. Default signed runtime observation remains unchanged.

The witness binds every Worker field except `phase`. A supported own
STOPPED-to-ACCOUNTED phase write does not change the stopped runtime result;
canonical accepted delivery and current Guard disposition are still checked.
Phase alone never establishes acceptance. Other witness changes refuse.

## Lifetime and mutable boundaries

| Boundary | Reusable inputs and required current checks |
|---|---|
| Cold invocation, restart or reopened owner | Authenticate actual inventory, prompts, runtime and stop files again. No previous heap projection is authority. |
| Pure same-subject consumption | Share validated immutable bytes; check actual protected file identities/membership. `actual()` still observes current M1 ownership, generation, assignment and requested Guard/accounting/approval conditions. |
| Positively confirmed canonical checkpoint | The existing M1 view advances. Immutable inputs may remain only while task, owner/generation, epoch, iteration, source, original consent/window and runtime identity remain exact; no old canonical decision is reused. |
| Own Worker journal save | Check the original qualified on-disk inventory before replacement; invalidate the row projection and qualify the complete new bounded inventory. A phase-only change may retain the unchanged runtime witness. |
| New request/role allocation | Preserve complete bounded membership, original role ceilings, context independence and all actual assignment/request coverage checks. |
| Source/epoch/iteration, owner or runtime change | Drop the old subject projection; authenticate afresh. Current predicates still reject stale permits, assignments or source authority. Historical scope evidence is not code approval of a changed SHA. |
| Pending canonical transition | Suspend Worker reuse, as with the existing M1 view. No provisional state is presented as committed authority. |
| Error, conflict, interruption or uncertain observation | Poison reuse for that owning lifetime. Preserve the original exception; reopen and qualify actual evidence for later work. |
| Concurrent cold reader or different live transaction view | Authenticate cold without clearing, replacing or poisoning the writer's projection. Only the exact current raw M1 view may invalidate its own inputs. A new view may replace a closed/invalid old Memory view; a foreign reader cannot erase a still-live writer's failure. |
| Foreground cleanup after failure | The same parser can perform an explicit cold observation of the original records for fresh runtime observation/cancellation. It cannot clear the poisoned projection or grant replacement work. |
| Status | Preserve observational status, fresh runtime liveness and closing M1 checks. No reservation, cancellation, reconciliation or diagnostic overwrite is added. |
| Worker or Git effect | Preserve distinct current pre-/post-Worker and pre-effect source/index/ref/configuration, physical administration, containment, consent/M1/M2 and policy checks. No workspace seal crosses execution or a Git mutation. |

The projection is bound to the actual view/lease, process/thread, controller,
repository/task, original approval/window, runtime object/path/host/observer and
task generation/epoch/source/iteration. The existing view validates the real
lock and checkpoint. Current revocation, deadlines and authorization are never
represented by a remembered ALLOW.

File identities include the actual safe paths, parent identity, device/inode,
owner/mode/link count, size and nanosecond modification/change timestamps.
Directory identity detects membership changes without repeatedly globbing an
unchanged inventory. This relies on the already accepted cooperative single
writer and trusted protected local storage. It is not a claim to detect hostile
same-UID changes that preserve all signatures; that excluded threat is not a
passing security control. Restart always authenticates bytes afresh.

## Workspace and administration consolidation

Read-only roles have no admitted write exclusions, so their full and outside
seal operands are identical at each boundary. One fresh seal supplies both at
SEED and post-stop; readonly NOTRUN finish similarly shares only its own fresh
full/outside observation. Developer full and outside seals remain distinct.
The adjacent post-stop admin digest supplies `result_admin` without another
identical Git query. No reuse crosses SEED, dispatch, stop or finish boundaries.

Normal personal administration now uses the existing stateless batched
`context_paths()` query followed by the same physical identity validator. It
still observes actual paths each time, including the existing ambiguous framing
fallback. A lease is not proof that topology is unchanged. If the exact
original and feature root are the same, one actual dictionary is compared to
both original expectations; separate worktrees are never conflated.

`source_seal()` and `admin_seal()` themselves are unchanged. The whole-workspace
32 MiB/4096-entry bounds, ignored/untracked and symlink handling, special-file
refusal, Git config/filter/index/ref checks and underlying sandbox contracts
remain. A clean Git status is not containment. Larger owned fixtures demonstrate
only their actual bounded profile, not arbitrary large-project support.

## Focused evidence

The [focused inventory](WORKER_OBSERVATIONS_TEST_INVENTORY.json) uses real local
Git/M1/M2 and explicitly synthetic Worker/HTTP results. Receipt-backed controls
parse actual protected files containing synthetic stop/result data; they do not
establish genuine Codex execution. Default runtime/signed, historical/accounting,
admission, receipt/accounting and causal/status compatibility is separately
source-attributed and tested where affected. Archive/H3 and inherited fixture
limitations remain unqualified; this issue does not repair them.

Frozen test-side counters distinguish logical inventory queries, actual JSON/FD
reads and bytes, prompt reconstruction, synthetic observe calls, real receipt
reads, source/admin scans, current Git/Memory work, checkpoints, roles/effects,
requests and wall/CPU. Full means an empty admitted tuple, including a readonly
outside field. Enumerated names, visited metadata sizes and hashed regular or
symlink-target bytes are different measurements. Inclusive timing overlaps and
is not summed. A separately frozen small control measures lazy glob requests,
iterations and yielded paths. Matching RUNs keep their synthetic-observer
limitation; no receipt I/O is invented for them. No token or pilot speedup claim
follows from these measurements.

No #78/#86/#76/#81/#82/#83, full qualification, pilot, installation, merge or
release is included. Limits remain 10/150/128 and all narrower original bounds.

## Developer/Code result ownership (#102)

`PersonalWorkers.finish` owns original stop verification and M1/M2 accounting.
`PersonalCoordinator.worker_accounted` alone projects a protocol-v2 Developer or
Code result into the existing run journal. `_run` consumes its phase; it does
not repeat pointer, feedback or save operations. Scope, Candidate, commit/check
and Product transitions retain their separate owning contracts.

| Accounted role/result | Existing run projection |
| --- | --- |
| Developer PASS | Exact Developer pointer, STAGE |
| Developer FAIL/UNKNOWN/NOTRUN | Exact pointer, DEVELOP, actual feedback once |
| Code PASS with exact code criteria | Exact Code pointer, CHECKS |
| Code rejection/noncompletion | DEVELOP, actual feedback once |

The hook authenticates the original request/record, assignment, contract witness,
source/admin seals, accepted result, stop and original Guard context. It records
an already-accounted fact under the current synchronized M1 owner, using the
existing protected atomic journal write and closing M1 boundary. Like Product
finalization, grant expiry does not erase this result or prevent that local
projection. The projection neither changes canonical accounting nor grants the
next action. Current execution still needs live authority, source, policy and
Guard checks at its actual boundary. A duplicate original result makes zero
projection saves and never rewinds a later phase.

Resume settles an original stopped result and projects a pending accounted
Developer/Code result before contract reassessment. A changed GitHub contract
can then block further judgment within the remaining original allowance, while
the actual old verdict, witness and cumulative costs remain intact. Raw NOTRUN
and its receipt remain distinct from M1's UNKNOWN delivery bridge; original
stop/deadline rules and absence of approval/progress remain unchanged.

Read-only status includes verdict, accounting, projection disposition and
`permission_to_continue=NOT_GRANTED_BY_RESULT`. It never repairs or dispatches.
