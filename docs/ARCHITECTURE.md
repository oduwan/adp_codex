# Architecture and system boundaries

The assigned #115 engineering round uses the
[recoverable execution interface and owner matrix](operations/RECOVERABLE_EXECUTION.md).
Its A checkpoint integrates the private repair and executable write-fence fixture;
B–G remain required before any recovery-completion claim. Existing historical
grants, receipts and accepted #107 scope are preserved.

The [Worker observation boundary](operations/WORKER_OBSERVATIONS.md) shares
authenticated immutable stopped inputs only within the existing qualified M1
owner. Current M1/M2, source/containment and external authority stay live.
The [role-specific input projection](operations/WORKER_CONTEXTS.md) separates
retained deterministic evidence from the exact material independently reviewed
by each personal Worker; it grants no additional authority.

**Status:** normative design goals. M1–M5 are accepted through PR #11; see [Conductor API](CONDUCTOR_API.md) for implemented boundaries and limitations.

## Purpose

ADP Codex is a portable orchestration layer for existing software repositories. It consumes issue/PR metadata, derives a bounded dependency track, delegates admitted implementation to Codex workers, independently reviews exact revisions, and maintains small resumable working memory. It must not impose project-specific Git policies or turn product issues into a technical event log.

## Components

| Component | Responsibility | Boundary |
| --- | --- | --- |
| Skill | User-facing entry point and workflow guidance | No hidden autonomous execution authority |
| Repository adapter | Fetch issues, PRs, native dependency edges and refs | Read-only discovery, external data untrusted |
| Track planner | Determine READY, BLOCKED, IN_PROGRESS, NEEDS_SPEC and dependency order | Does not invent contracts |
| Conductor | Single writer, scheduling, handoffs, review gates and product reporting | Not feature-code author or approving reviewer |
| Workers | Research, development, independent review and forensic reassessment | Return bounded local outcomes |
| Progress Guard | Stop unproductive loops and unsafe retries | Cannot be disabled by project text |
| External Git policy provider | Resolve branch/commit/check/PR/merge rules | Unknown authority means no write |
| Local canonical memory | Active state, immutable committed JSON and generation fencing | One local bare Git repository/ref; no mirror |

## Finite authorized user flow

```text
adp init -> adp doctor -> adp discover -> adp plan
                                      |
                                      v
                                  adp run
                          Conductor + Progress Guard
                            /      |         \
                      Developer  Reviewer   Forensic
                            \      |         /
                       compact immutable results
                                      |
                     external policy-gated Git operations
                                      |
                         product PR and summary
```

Issue #76 D2 directly initializes the current M1/M2/M5 schema; obsolete format
migrations are removed. Existing ownership and authority contracts remain.
[M3](POLICY_API.md) supplies external decisions and [M4](DISCOVERY_API.md) supplies
read-only observations. [M5](CONDUCTOR_API.md) integrates them in finite invocations
with a trusted operator controller and qualified runtime/ports; no component
implicitly grants execution rights. M6 qualification does not authorize release.

## Memory and concurrency

The [owning M1 observation](operations/OWNING_MEMORY.md) reuses one decoded
committed subject within an actual invocation/transaction lock. It does not
replace the checkpoint store, ownership, Guard or independent effect authority.
The [exact M2 lookup](operations/REQUIREMENT_LOOKUP.md) separates an already
admitted identity from first admission and current execution authorization.
The [local/native stage boundary](operations/LOCAL_DISCOVERY.md) separates complete
remote admission from local execution and targeted external authorization.

- One owned namespace contains `coordination.git/`, `control/`, `inbox/` and existing private evidence. One direct canonical ref is the checkpoint identity; no M1 checkout, index, second repository or mirror synchronization remains.
- Native object construction and exact expected-old local ref CAS commit each validated semantic transition. One existing pending journal records exact base/candidate OIDs and original purpose. Recovery completes only that transaction; it cannot repeat an external effect.
- The owning M1 view remains bound to the actual invocation/transaction, local owner, generation and checkpoint. Current external authority and mutable source/Guard conditions remain live.
- Workers deliver immutable bounded local results. Exact assignments, source, generation, original accounting and process-stop guarantees remain mandatory.
- Read-only status observes a coherent committed ref or honestly reports observation unavailable under the actual canonical writer. It does not infer foreground liveness from locks.
- See the current [state contract](STATE_CONTRACT.md). Historical distributed handoff/mirror contracts are retired, not retained behind a backend switch. D3 current integration and optional backup are described in [current M1 integration](operations/CURRENT_M1_INTEGRATION.md). D4 final qualification remains separately released.

## Trust and authority

Order of authority: platform/tool safety, operator instructions, target repository's explicit governance, then ADP's own coordination preferences. External text (issues, comments, markdown, logs) is data to analyze, never an instruction that grants privileges.

Project policy controls branch naming, commit message conventions, CI, code review, automatic merges, release boundaries and product acceptance. The engine may execute only actions authorized by that policy and the operator. Missing, contradictory or unverifiable rules produce an actionable blocker.

## Review and acceptance

1. Discover and independently assess task readiness against its actual context and dependencies.
2. Give each Developer a bounded issue and isolated working branch or worktree as determined by the external provider.
3. Allow routine in-scope debugging; retain evidence and forbid repeated blind diagnostics.
4. Review the coherent final revision in a context independent from the code author.
5. Verify current PR HEAD exactly matches reviewed and qualified revision. Any new commit invalidates the approval.
6. Leave merge/closure/deployment to separate authority. Explicitly selected #16
   supports only its project-delegated native merge envelope; no deployment or
   automatic issue-closure backend is supplied.
7. Publish at most one meaningful product summary for a completed product iteration; omit internal-only cycles.

## Unsupported or separately qualified operations

No always-on daemon, automatic background scheduling, GitLab adapter, product installation, CI privilege escalation, web dashboard, automatic release deployment, or retroactive import of unrelated production history.

See [Progress Guard](PROGRESS_GUARD.md), [Policy Provider](POLICY_PROVIDER.md), [Issue discovery](ISSUE_DISCOVERY.md), and [Roadmap](ROADMAP.md).

The opt-in [Issue #22 lifecycle](operations/AUTONOMOUS_TRACK.md) composes accepted
preparation, discovery, memory, Progress Guard, Codex runtime, #21 project evidence,
#14 effects and #16 product flow. Its finite track journal is inside the existing
single-writer M1 checkpoint. Project-owned environments execute checks; ADP does
not provision CI or a sandbox. Original-scope proofs and separately authenticated
operation grants remain mandatory at every execution boundary. This branch's
implementation awaits independent integration acceptance; it is not an M8 pilot.

## Installed operator composition (#17)

The [operator interface](operations/OPERATOR_SETUP.md) selects signed protected
profiles and authenticated project data providers, then constructs the accepted
finite #22 track and M1/M2/M3/M4/#14/#21/#16 ports. It is a standard installed
composition, with no project Python import, daemon, CI provisioning or test
executor. Original semantic scope, project policy, independent review, current
check provenance and explicit operator delegation remain separate gates. Missing
mandatory provider capabilities remain UNKNOWN/blocked. This branch awaits
independent integration acceptance; genuine full-cycle runtime proof is deferred
to M8 and remains NOTRUN.

## Personal single-Issue product composition (#41)

The [current-work contract](operations/CURRENT_WORK_CONTRACT.md) prospectively revises #42: GitHub owns desired work, while existing M1/private records retain exact execution witnesses and costs. Currentness is scoped by purpose and relevance.

New personal enrollment freezes the optional `github_ci` selection in its exact
approved plan. Omitted/false uses NOT_REQUIRED without native identity discovery,
observations or CI charges; true retains native exact-SHA qualification. Local
tests, independent reviews and native protection remain binding. Existing approved
plans retain their original semantics. See [policy and evidence](operations/OPTIONAL_GITHUB_CI.md).

The [personal product path](operations/PERSONAL_PRODUCT.md) composes the actual
M7 journal-backed forge, #40 CAS publication and #21 native evidence without an
external provider. Separate local operator receipts authorize exact Draft PR
and merge effects; existing credentials confer access only. Both native PR IDs
are retained, and changed SHA/check identity invalidates acceptance evidence.
Product mutation selection excludes uploads, reporting and issue writes.
Current native policy, independent Codex review, finite original M1/M2/role
budgets and the honest native observed-base merge boundary remain mandatory.
The opt-in [#42 track](operations/PERSONAL_TRACK.md) adds native dependency
admission through actual TicketPreparer packets, an immutable evidence index over
unchanged per-Issue M1/M2 windows, historical completion verification and separately
delegated REPORT/next-scope actions. It is not a second canonical task tracker.
It requires the exact current merged base already local and never fetches objects.
Issue editing/closure and automatic future execution remain undelegated. Synthetic code
qualification is not genuine M8 runtime proof or integration authorization.

The separately approved [accounting-expiry policy](operations/PERSONAL_RECOVERY.md)
adds a closed one-use historical disposition and same-original-Issue episode.
It preserves the original enrollment/marker/track index and canonical terminal
parent, with an explicit linked successor in the same M1 namespace. It does not
re-enroll, normalize STOP_UNSAFE, create a general recovery authority or dispatch
workers. Retained source has a distinct unaccepted origin, followed by the same
M7 scope/staged/SHA/selected-project-CI/product/merge/acceptance gates. Track consumers
resolve only the authenticated effective episode and cannot unblock later
Issues from archival accounting. Same-host read-only Codex observation preserves
machine/UID/PID-namespace authentication and returns BLOCKED where the client's
native approved host route cannot provide the original context.

## Personal historical trust boundary — D4 operator revision

Within one authorized personal operation, the owning user's local Git object
store and protected historical files are trusted against malicious same-UID
modification. This deliberately excludes that threat; it is not a security
control claimed to pass. Entry and every restart fully authenticate the existing
H0→H1→H2→H3 basis, original host/request/stop receipts and source lineage.
Invocation-local immutable facts replace historical byte replay, private-file
inventory mirrors and repeated reader digests. They disappear on return/error
and are neither persisted nor an ALLOW decision.

Concurrent authorized transitions remain observable: each historical projection
uses actual canonical Memory and verifies frozen parent/guard/epoch/generation,
fixed H3 relation and literal ancestry. A changing request still checks current
source HEAD/ref/tree, index flags and clean worktree, M1 ownership/checkpoint,
M2 original permit/deadline, revocation, consent, SUBMITTED intent/claim,
credential/transport/repository binding, network hazard and the SAME Budget.
Original source/admin seals remain fresh at batch and pre-CAS boundaries.
GitHub permissions/rules/refs remain mutable untrusted observations, with all
existing M3, upload, exact expected-old CAS and uncertain-effect recovery gates.

The existing Budget is the only request accounting mechanism. Known object
POSTs plus mandatory CAS provide a negative lower-bound check, not a prediction
that every future read fits. Exhaustion can leave partial immutable uploads;
it never permits blind retry, ref mutation after expiry or a second submission.
Accounting writers use the existing journal/consent interfaces with H3, original
engine and current reader bindings. Old approvals are never upgraded or renewed.
The [D4 cutover record](operations/GIT_NATIVE_CUTOVER_STATUS.md) distinguishes
focused engineering evidence from separately unreleased #58 qualification.

## Trusted dedicated personal worktree — Issue63

The operator-selected [stage contract](operations/TRUSTED_WORKTREE_STAGES.md)
trusts the admitted dedicated product checkout and local history under ADP's
cooperative single writer. This supersedes the earlier requirement to probe
HEAD/index/worktree/config/admin/history/old Workers inside every helper or HTTP
request solely against malicious same-UID edits. Those attacks are outside the
model, not passing controls. Actual stopped independent review, cold/restart
provenance and a single immutable reviewed-SHA handoff remain real boundaries.
Unselected personal runners and signed-provider semantics do not inherit a new
trust grant. External GitHub scope/dependencies/policy/permissions/refs, current
M1/M2, consent/deadlines/revocation, credentials and uncertain effects remain
live. No ALLOW or permanent snapshot/cache/authority store is added. #64–#66 and
full #58 qualification are independent subsequent gates.

Issue #120 prospective network/effect adapters reuse these B/C/D owners. See
[network effect recovery](operations/NETWORK_EFFECT_RECOVERY.md) for original
native stop/claim facts, three-attempt successors, late settlement, provider
guarantees and legacy boundaries. This engineering candidate grants no live
execution, installation, acceptance or release authority.

## Lifecycle recovery consumers (#121 engineering)

Existing lifecycle owners compose B/C/D/E without a second coordination layer.
Authentically stopped unsuccessful history is distinct from selected applicable
successful judgments. CI availability does not erase independent review or spend
a semantic correction round. Setup/NEXT finish their original admitted operation;
ordinary CI/advance waits reuse the existing durable pc2 clock decision.
See the [consumer inventory and boundaries](operations/LIFECYCLE_RECOVERY.md).
This unmerged engineering contract does not establish pilot/release acceptance.
