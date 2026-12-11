# Issue #18 — retained post-PR reconnect and doctor

At installed `001092cacfa9f6b21436e3bfa06b3281049e0ad3`, a live approved
continuation reached `PersonalCoordinator.fresh()` but refused the original
Issue digest. Actual read-only capture established `ADPError` at
`personal_runner.py:417`: the owner matched, one original Issue was selected,
and only its native relation to the retained own PR had changed. The original
Issue revision and every other field were unchanged. This is a product routing
defect, not failed continuation consent or a missing Reviewer approval.

The base coordinator intentionally compares the complete original Issue digest.
The existing ProductCoordinator already reconciles only exact native own-PR
relations after authenticating the observed PUSH, current ref, exact PR identity,
source/base, original PR text and uniqueness. Its actual read-only authentication
accepted the same retained observation. No relation, timestamp, digest or original
approval is rewritten.

Ordinary personal reconnect/doctor now compose that same ProductCoordinator and
PersonalProduct when a retained product record exists. Pre-product operations,
signed mode, accounting episodes, original RUN admission, continuation grants and
advance routing retain their existing mechanisms. No duplicate validator is added.

Failure to authenticate the original Issue/own-PR relation now uses the existing
bounded PersonalBlocked response with `ORIGINAL_ISSUE_UNVERIFIED` and fixed public
wording. Typed budget, transport and other attributed refusals propagate unchanged;
arbitrary private exception text does not enter the public response.

The actual pilot's applied grant remains at canonical
`fe280f7d0bc9af46d4adcce5572123c54fcc6878`, expiring
2026-12-05T19:31:45Z with prospective CI off. No grant was renewed or applied by
this investigation. No live reconnect/doctor CLI, Worker or product effect was
executed. The underlying read-only validation was called directly to capture its
exception without replacing the CLI's retained diagnostics.

Preservation has one explicit metadata caveat: authenticating the own PR through
the existing transport created/removed its normal durable network-stop marker.
The captured inventory differs only in `state/issue-1/control.mtime_ns`; access
and inode-change times were not inventoried. All 526 paths, retained file bytes,
modes, owners and file mtimes remained unchanged, as did canonical state and the
applied grant. The initial identical manifests and the later honest
`pilot_unchanged=false` receipt are retained separately. No metadata was restored
or disguised.

Qualification uses disposable real Git/M1/M2 state and explicitly synthetic
Worker/HTTP responses. The added actual CLI control covers four accounted
Workers, published source/PR, historical CI UNKNOWN, expired original window,
approved CI-off continuation, reconnect, doctor and advance-preview without
completed-work replay. Unrelated Issue changes and unverified PR identity must
refuse without new authority/effects. Exact results, sources, hashes and independent
review dispositions are published with the final Issue #18 / Draft PR #62 handback.
No installation or actual pilot continuation is authorized by this source change.

## Focused qualification

Execution HEAD: `641e0bb1a275a1e91bc5ac4e6bb07b9c6ca17ea8`.
Tree: `775456cc4ace047a5739147bb69a94ff67809fff`.
Product: `330fd360ae9e9fdde65bc781c420d4fcb1b728ed`.
The final documentation-only HEAD is recorded in the Issue #18 / Draft PR #62
handback; these results remain attributed to their actual execution source.

| Python | Existing pre-product CLI control | New post-PR CLI control |
|---|---|---|
| 3.11.10 | PASS, 11.913 s unittest / 13.418 s supervised | PASS, 326.753 s unittest / 328.408 s supervised |
| 3.12.16 | PASS, 16.922 s unittest / 19.116 s supervised | PASS, 318.273 s unittest / 320.725 s supervised |

Each selected method used the existing qualifier and existing native supervisor
with its own 1200-second ceiling. All four have matching invocation digests,
terminal exit 0, EXITED status and stopped=true receipts. These are test timings,
not matched performance measurements or live-model speedup claims.

Both source/inventory preflights passed, executing zero methods. Inventory 142
preserves the original 141 IDs in order and appends exactly one method. The
focused union is **2 PASS per lane**, leaving **140 outside-selection NOTRUN**.
Each original one-method suite still reports full-inventory FAIL because its
141 unselected methods are NOTRUN; that is not relabelled as full qualification.
Exact method IDs, suite/log/stdout/stop hashes and source bindings are in the
derived [evidence index](CONTINUATION_RECONNECT_EVIDENCE.json). Original private
ledger SHA256: `66fe976a86ced674bc9802072f6c514c8fcdaf2fd24524952e10e1d54480c2a3`.

The new method exercises actual parser/frontend routes after four accounted
Workers and publication, including native own-PR cross-reference response data.
It applies the approved continuation through status/resume, then reconnects,
doctors and previews REVIEW. Unrelated Issue body changes and a substituted PR
node identity refuse all three read/proposal routes. Assertions preserve original
records, Worker runtime evidence, canonical grant/checkpoint, cumulative counters,
CI UNKNOWN and external effects; no new CI identity observation or Worker dispatch
occurs after continuation.

The previous CLI control had no completed Worker, product record or PR relation.
The earlier post-PR lifecycle used ProductCoordinator directly and omitted the
actual CLI reconnect/doctor route. Those successes never proved this route; their
original source attribution and outcomes remain unchanged. The operator's separate
WSL diagnostic subsequently confirmed the same installed reconnect stack and exact
relation-only difference, with unchanged canonical checkpoint and tracked files.
No additional live retries followed that confirmation.

Net product change against `001092c`: **two existing paths, +16/-2 lines, net +14**.
There are no new product functions/classes, authority/safety predicates, stores or recovery layers.
The new bounded public diagnostic code is the only reporting-contract extension;
canonical schemas and all runtime/resource limits are unchanged.

Independent causal source/evidence review and pre-execution exact-source review
approved the finding and focused selection. Final exact-HEAD source/security/schema
and evidence dispositions/hashes are published with the handback. Previous
historical FAIL, ERROR, UNKNOWN, TIMEOUT and NOTRUN remain preserved, including the
strict observational inventory assertion described above; it is not counted as a
selected qualification method or disguised as whole-state equality.

Full inventory/#58/D3 campaigns, signed/accounting/H3 runtime campaigns, genuine
Workers/pilot, installation and actual continuation are NOTRUN. Existing late
post-MERGE/post-acceptance renewal limitations remain unqualified. The applied
pilot grant and its original deadline were not renewed. Stop: REVIEW_READY.
