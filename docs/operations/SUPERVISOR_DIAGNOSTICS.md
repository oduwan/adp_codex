# Supervisor cause retention — #88

## Network cancellation during interpreter startup

Network parents now block SIGTERM/SIGINT only in the launching thread across
Popen and immediately restore that thread's exact prior signal mask. The new
supervisor inherits the blocked signals, installs its handlers, then unblocks
them before launching its requested child. A cancellation already pending at
that boundary produces CANCELLED with no child launch, followed by the ordinary
terminate/reap and subject/PID-bound stop receipt. Normal children inherit the
unblocked mask. Request deadlines and the existing eight/one-second parent stop
bounds are unchanged; missing/failed receipts remain unconfirmed.

This repairs a demonstrated short-remainder race: an ordinary SIGTERM could
otherwise terminate the Python supervisor before its handlers existed, leaving
no stop receipt. Deterministic local controls delay bootstrap and expire the
parent's 50ms allowance before those handlers, without a network or credential.
The parent still reports REQUEST_DEADLINE_EXHAUSTED, never request success.

After Popen, the parent rechecks the same absolute deadline before payload I/O.
Launch time cannot become extra communicate time. If that original deadline is
already exhausted, the exact supervisor must still supply its subject/PID-bound
stop before the original typed refusal may carry transport_stopped=true. A failed
stop wins as UnconfirmedValidation; a deadline exception itself is no stop proof.
The detached-child regression uses an actual readiness marker and injected parent
clock to distinguish a .25s remainder from a fully exhausted .5s request. Real
detach/reap, the native one-second ceiling and four-second wall bound remain.

The repair does not recreate a missing historical receipt or clear an existing
network-stop marker. A retained marker without its original bound stop evidence
still blocks another request, including with a fresh 60-second configuration.
Process absence alone supplies no stop proof. Unsupported historical
reconciliation stays blocked; no operator assent, upgrade or marker deletion is
a substitute. Preserve that state for a separately reviewed disposition.

## Existing cause retention

The existing Linux subreaper captures the primary OSError before cleanup and
retains bounded `supervisor_diagnostic` objects in its existing stop receipt.
Failed-supervisor receipts have an optional `diagnostics` list (primary, then
cleanup failure if any). Existing runtime readers accept at most two objects
only for UNKNOWN/UNSUPPORTED_RUNTIME and retain the original binding checks.
The private receipt read bound is 8192 bytes; operation/resource bounds do not
change. Successful receipts preserve their original five fields and bytes.
Diagnostics are observations, never Worker output or execution authority.

Fields retain the actual exception type, bounded strerror, errno, separately
bounded filenames, Python operation, whether a child started, child PID, and the
last six traceback file/function/line frames with a dropped-frame count. No
locals, source text, argv, environment or exception chains are serialized.
The existing credential-shape filter withholds matching text before truncation.
This is defense in depth on private evidence, not a universal secret classifier.
No syscall is inferred: `syscall=null` unless future actual evidence supplies it.

Primary OSError capture precedes terminate/reap. Cleanup and receipt-write errors
remain separate and cannot replace that primary cause. After containment, the
same objects are emitted as bounded JSON stderr lines with nonblocking writes.
A saturated/broken log sink cannot delay cleanup or erase a durable receipt.
If the receipt write fails, stderr is a best-effort fallback; simultaneous failure
of both evidence sinks cannot retain text and never establishes normal success.
The existing validation temporary directory is preserved for a diagnostic
receipt, including HTTP callers that discard stderr. Codex runtime retains its
original stop file; qualifiers retain their original receipt and captured log.

The original stop receipt subject/PID bindings remain. Confirmed normal EXITED
includes the actual child exit (even 125);
TIMEOUT maps to 124, CANCELLED to 125, and pre-start unsupported execution to 78.
A post-start OSError remains UNKNOWN/125, separately from confirmed child stop.
Failed/unconfirmed cleanup or receipt writing returns 125. An unconfirmed cleanup
does not manufacture a killed child return code or a successful stop receipt.

Focused controls use real isolated subreapers and sleeping/exit-only Python
children with injected observation, cleanup and logging faults. These prove
diagnostic/containment mechanics, not model behavior, GitHub effects or complete
required-CI integration. The historical 172.185822-second UNKNOWN remains UNKNOWN;
its missing errno/syscall/source are not reconstructed. #87 owns current complete
required-CI qualification. Default resource and stop/reap limits are unchanged.

During the affected #90 reassessment control at `d0220f3`, the new diagnostics
retained a current failure: UNKNOWN/125, stopped=true, cli_exit=null at 78.955s;
ProcessLookupError/errno3 on `/proc/<pid>/stat`, with frames through
`pathlib.glob` → `exists` → `stat` before the old per-entry handler. The method
did not complete and its Python3.12 lane was not launched. This is separate from
the historical 172.185822s UNKNOWN, whose cause remains unrecovered.

The causal correction enumerates numeric `/proc` names without glob's preliminary
stat, then reads each process stat only inside the existing OSError handler.
Disappearing process entries are tolerated; a failed top-level `/proc` enumeration
still reaches the primary diagnostic/UNKNOWN path. ECHILD plus an empty observed
forest, deadlines, descendant ceiling and terminate/reap obligations remain.

That correction's initial 46-control Python3.11 run completed 45 PASS/1 FAIL:
the existing one-second runtime timeout control returned UNSUPPORTED_RUNTIME.
Its temporary inner receipts were not retained, so its deeper cause stays
unclassified; Python3.12 was not launched. A separate bounded silent-CLI control
at `3b01350` retained a demonstrated consumer defect: the parent timed out,
the native supervisor confirmed CANCELLED/stopped, and the adapter overwrote
TIMEOUT with UNSUPPORTED merely because no thread context had yet arrived.
This separate reproduction does not recover the earlier control's missing cause.

The runtime fallback now preserves a confirmed parent TIMEOUT. Explicit native
UNSUPPORTED_RUNTIME retains priority, and ordinary child exit/error classification
is unchanged. The deterministic control observes actual silent CLI start, then
advances the existing injected parent clock past its selected five-second limit
while the native timer is still live; it verifies CANCELLED/stop/reap and public
TIMEOUT. The original one-second control and all product defaults remain intact.
