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
