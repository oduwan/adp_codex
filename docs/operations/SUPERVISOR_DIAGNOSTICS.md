# Supervisor cause retention — #88

The existing Linux subreaper emits bounded JSON `supervisor_diagnostic` lines
to its existing private stderr capture before cleanup. The qualifier retains
stderr in its original log. A consumer which discards stderr has no retained
cause evidence; the stop receipt alone still does not establish a cause.
Diagnostics are observations, never Worker output or execution authority.

Fields retain the actual exception type, bounded strerror, errno, separately
bounded filenames, Python operation, whether a child started, child PID, and the
last six traceback file/function/line frames with a dropped-frame count. No
locals, source text, argv, environment or exception chains are serialized.
The existing credential-shape filter withholds matching text before truncation.
This is defense in depth on private evidence, not a universal secret classifier.
No syscall is inferred: `syscall=null` unless future actual evidence supplies it.

Primary OSError capture precedes terminate/reap. Cleanup and receipt-write errors
emit separate diagnostics and cannot replace that primary cause. A temporarily
failed diagnostic sink gets one bounded post-cleanup emission of the retained
primary with `diagnostic_write_failed=true`; permanently unavailable sinks cannot
retain text. Stop/reap still runs and a normal successful exit is not claimed.

The five-field stop receipt schema and its original subject/PID bindings are
unchanged. Confirmed normal EXITED includes the actual child exit (even 125);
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
