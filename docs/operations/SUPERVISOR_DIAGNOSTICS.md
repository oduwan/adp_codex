# Supervisor cause retention — #88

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
