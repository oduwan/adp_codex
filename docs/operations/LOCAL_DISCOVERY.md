# Local development and native admission — Issue #77

A complete remote inventory is admission evidence, not a local editing permit.
The owning M1 subject and exact M2 requirement lookup retain their #75/#74
contracts. No remote snapshot, positive permission or ALLOW decision is cached.

## Removed call chains

Previously `invocation()` called `fresh()` both before and inside the invocation
lease; `_run()` repeated it. Worker authorization, each local Git effect, feature
worktree creation and final draft verification called it again. Every `fresh()`
called `selection -> owned_repository -> inspect_project -> complete M4 discovery`
plus current policy reads. These complete inventories did not supply a new
complete-graph fact for the intervening local operation.

`local()` now shares `_check_checkout` with `fresh()`: actual local checkout,
remote name/URL, branch, source revision or exact observed commit-recovery
prefix, committed governance and early-phase clean state are checked. Its entry
and closing `live()` retain consent, expiry/revocation, actual M1 owner/generation,
track attachment, administration and historical episode fences. This returns no
COMPLETE snapshot, READY assessment or current GitHub authority. Worker source,
index, containment, stopped receipts, original independent approval, M2 permit/
epoch/iteration and M3 local operation checks still run at their own boundaries.
No Worker-history, M3 reconstruction or storage optimization is included.

The local checkout/early clean predicate runs before remote prerequisite callbacks
in `fresh()`; formerly the early clean predicate ran after them. Entry and closing
ownership checks remain, and actual Worker/Git boundaries retain independent
current source/index checks. This changes refusal ordering, not execution rights.

## Observation boundaries

| Boundary | Current observations and decision |
|---|---|
| Enrollment proposal/apply | Existing complete native inventory, stable pagination, identity/owner/policy and exact approval comparison; unchanged. |
| Track registration/NEXT | Existing full inventory, real accepted predecessors, native source and independent READY/scope rules; unchanged. |
| Local invocation preview | Actual local subject and original finite consent only. No remote freshness or READY/ALLOW claim; the token never replaces admission. |
| Every run/resume | Full `fresh()` under the actual invocation lease, before initialization/admission or any Worker. Current semantic requirements, lifecycle, owner, rules, required coverage and local subject are checked under [#101](CURRENT_WORK_CONTRACT.md); incidental comment/timestamp changes retain applicable work. |
| Completion of SCOPE | A fresh complete post-judgment observation before feature or Developer admission. This also applies when a stopped/accounted original Worker is recovered after interrupted pointer persistence. |
| Track semantic admission | `fresh()` supplies that complete current subject; exact source/policy and selected semantic context must match the independently judged witness before the original TicketPreparer packet. Retained packet requalification retains its original full admission boundary. |
| Local Worker, feature/worktree, STAGE, COMMIT, candidate/code review, final draft | `local()` plus the existing purpose-specific current source, paths, index, administration, M1/M2, M3, independent review and stop checks; no full remote inventory. |
| Actual pre-PR native validation | Fresh exact repository/owner, selected original/comments/native edges and admitted prerequisite closure, current accepted prerequisite receipts, and exact current branch-policy observations. Shared bounded native reader; no unrelated Issue/PR inventory. Only after this may the original check charge/plan/query occur. |
| Retained active Product REVIEW | Existing current facts/ref/CI checks plus targeted `product.original()` and local verification before consuming the original stopped result. A pending Worker is never redispatched. |
| PUSH/PR/MERGE/REPORT/completion | Existing #69 targeted original/closure, current policy/permission/ref, exact review/CI, consent, upload/CAS and #85 receipt/accounting/predecessor boundaries remain. |
| Handoff/status | Original expiry-safe release and read-only status contracts remain; neither obtains replacement authority. |
| Doctor/reconnect/adoption/new episode | Existing explicit full observation/reassessment boundaries remain. |

## Detection timing

An admitted local edit/test/stage/commit or local independent review does not
poll GitHub. Remote-only changes arising after admission are detected at the
next real run/resume admission or applicable native validation/publication/
PR/merge/report/NEXT boundary. They may therefore leave an unaccepted local
candidate. They cannot make that candidate publishable, accepted or mergeable.
There is no atomic GitHub snapshot claim: each required external boundary still
observes its actual mutable facts, and unknown/partial data remains unavailable.

`read_originals` uses the existing M4 stable per-route reader extracted
from `PersonalPublication.current_original`; the latter delegates to it with the
same operands/bounds. It parses every selected original and accepted native
predecessor, including comments/edges and independent pagination coverage. It
never manufactures a full snapshot. A changed relevant edge requires scope reassessment;
it does not silently add work. Native validation uses the existing owning read
transport and accepted-prerequisite observation mechanisms, not a second port.
Its existing Budget is additionally bounded by the original active permit and
Issue deadline before any native read, and all original check-count/provenance
and project-owned validation requirements remain.

The no-check, unresolved-check and unavailable-transport exits preserve their
actual UNKNOWN/verified-absence dispositions without inventing a query. Exact
Free-private plan-disabled handling and causal Response/exception metadata are
unchanged. No exception is inferred from an earlier handled observation.

## Evidence scope

The additive [inventory](LOCAL_DISCOVERY_TEST_INVENTORY.json) uses actual local Git,
canonical admission/authority and bounded synthetic external/runtime controls.
It does not qualify genuine Codex or a live pilot. Frozen measurement procedures
compare the existing-feature #74 workload and a separate fresh-feature workload;
root counts, requests, checkpoints, roles, Git/Memory, M2/M3 and CPU/wall time
are separate. Historical B's 13 roots/390 requests/207.465s is a different
workload, not this task's measured baseline or a promised saving. No full suite,
#58, installation, pilot recovery or later backlog task is released here.

The existing bounded diagnostic name allowlist includes the source-owned root
scopes `personal.validation_admission` and `product.review_admission`. Nested
scopes retain the parent's single Budget and record; unknown labels still project
as `UNAVAILABLE`. Diagnostic retention is observational, never authority.
