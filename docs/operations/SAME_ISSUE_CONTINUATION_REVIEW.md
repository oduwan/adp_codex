# Issue #18 — same-Issue continuation review

Disposition: REVIEW_READY, subject to the limitations below. No installation,
actual grant application, live Worker dispatch or pilot continuation was performed.
The final documentation-only HEAD/tree and final independent reviews are recorded
in the Issue #18 / Draft PR #62 handback; they do not relabel execution sources.

## Source and implementation

Baseline: `c73b839e1da236f0ed1dd40cb9c39784cb451f5c`.
Reviewed implementation HEAD: `4b5ea667cd42f80ea259b2554804da795d10dc3b`.
Implementation tree: `a8dd15b7f7872aee23bffca8ed5a1f3d963f5c96`.
Product: `562ce357d9c7e893444de0bac896212b9f4b44ee`.

Original enrollment remains immutable admission. The existing execution record
has one optional current `personal_grant`; absent means the original enrolled
authority, including the actual retained PR4 enrollment format. Previous values
remain in canonical Git parents. The approved value binds original setup/task,
previous grant, base checkpoint, generation, owner/current subject, finite window,
prospective CI selection, actual approved operands and exact `pc1` token.

| Source paths | Actual change |
|---|---|
| `personal_continuation.py`, `execution_schema.py` | Closed current-grant value; read-only proposal; existing invocation lock, transaction, pending journal and expected-old checkpoint CAS. Exact retained application never computes a replacement deadline. |
| `personal_storage.py`, `personal_enrollment.py` | Separate immutable admission from effective current execution plan. Existing enrolled setup recognition compares admission and preserves the grant. |
| `personal_runner.py`, `personal_workers.py`, `personal_authority.py` | Current owner/task/generation/grant fences. Historical Worker context resolves its actual grant checkpoint or original admission. Current effects still require current authority. |
| `personal_track_preparation.py` | Authenticate the original prepared packet and stopped independent scope judgment; reuse the existing context authority for current read-only readiness, with an actual fresh materially equal snapshot. No new operation approval is fabricated. |
| `personal_ci.py`, `personal_product.py`, `personal_product_review.py` | Prospective CI selection and stable time-only review binding. Retained failed/UNKNOWN gates remain visible; CI-off does not relabel them or automatically require CORRECT. |
| `personal_track.py`, `personal_history_track.py` | Original graph/acceptance authentication uses actual historical operands. NEXT inherits selected prospective CI while retaining separate successor admission and ownership decisions. |
| `personal_cli.py`, managed Skill | Existing status/resume preview and explicit approval; ordinary natural-language continuation and the existing Conductor advance interface. |

Historical independent progress is reusable only as the exact canonical accepted
fact of the unchanged Guard context, with the original authenticated stopped
Worker. It is not a historical ALLOW for a new effect. Current reservations,
permits, deadline, source, policy and containment still pass existing late fences.
This avoids reapplying a current-reservation predicate to an immutable old fact.

Net product change against baseline: **14 paths, +451/-51 lines, net +400**.
One new 214-line module contains the grant operations. Necessary contract
extensions are the optional canonical current-grant value and optional Worker
grant-checkpoint / proof-grant bindings. Original canonical versions, quotas,
M2 semantics and network/Worker limits are unchanged. There is no second store,
ledger, execution engine, controller, cache or recovery subsystem.

## Supported operator procedure

The operator may say “Continue the current Issue” or “Continue the current Issue
for another 3600 seconds. GitHub CI is not required.” The managed Skill resolves
the original enrollment selectors internally. No operator knowledge of tokens,
schemas or checkpoint hashes is required.

1. Reconnect read-only to the original owner/Issue. If current authority is live
   and policy is unchanged, reuse the existing advance preview/approval. Do not
   issue a grant merely to reconnect.
2. If a new finite window or prospective policy is required, use the existing
   `codex status --personal --for-operation resume --seconds 3600` with original
   selectors; add `--no-github-ci` only for an explicitly selected amendment.
   Omission inherits current policy, including the pilot's original mandatory CI.
3. Present the exact CONTINUATION_PROPOSED window, policy and cumulative remaining
   resources. After explicit approval, use matching `codex resume --personal`
   selectors, duration and CI choices, its exact `--reviewed` token and
   `--authorize-execution`. The result is NOT_STARTED, not product execution.
4. Reconnect and use existing advance preview/approval with exact delegated
   operations. Retained post-PR work routes to Product Review without repeating
   RUN/PUSH/PR. Native readiness, independent review, merge, acceptance, REPORT
   and NEXT retain their own actual boundaries.

The [contract](SAME_ISSUE_CONTINUATION.md) shows the engine commands. This is a
procedure for a later separately authorized installation/continuation, not an
instruction to apply a grant during this development task.

| Boundary | Retained behavior |
|---|---|
| Live unchanged authority | No grant or checkpoint solely for reconnect. |
| New approved window | Same Issue/owner/task; original grant is superseded, not concurrent. New time does not renew role/check capacity. |
| Changed checkpoint/source/ref/owner/token | Exact proposal refuses; no authority or effect is created. |
| Pending checkpoint | Existing explicit recovery validates and commits/cleans the exact candidate. No recomputed grant/deadline. |
| Active reservation, uncertain effects, incomplete accounting or unsafe Guard | Refuse grant activation; existing reconciliation and original identities remain mandatory. |
| Historical Worker | Original prompt/request/result/stop and canonical accounting retained; no replacement dispatch. |
| Explicit CI-off amendment | Prospective NOT_REQUIRED, never PASS. Old CI evidence and consumed charges remain unchanged; relevant failures remain Reviewer input. |
| Native restrictions / local tests | Still binding; a new grant supplies no branch-protection waiver or product acceptance. |
| NEXT | Existing accepted completion, settled REPORT, clean current native base and separately approved successor scope/owner transition; no automatic successor Worker. |

## Focused qualification and attribution

Existing `scripts/qualify_m7.py` exact selected IDs and source/inventory preflight
were used. Current inventory **141** preserves the original **126** IDs in order
and adds **15** continuation methods. No historical inventory or seal was resealed.
The audited composite contains **19 distinct qualified methods per lane**;
**122 outside-selection methods remain NOTRUN per lane**. Raw full-inventory
summaries remain FAIL because unselected methods are NOTRUN. Only selected method
results and independently established source/dependency applicability are credited.

| Lane | Fresh at implementation HEAD | Applicable retained | Qualified union |
|---|---:|---:|---:|
| Python 3.11.10 | 1 | 18 | 19 |
| Python 3.12.16 | 2 | 17 | 19 |

These are not single fresh final-HEAD 19-method runs. Exact method IDs, source,
product, selected/full denominators, original suite/log hashes and original ERRORs
are in the derived [evidence index](SAME_ISSUE_CONTINUATION_EVIDENCE.json).
The original private composite ledger SHA256 is
`02257ccf1eb6809e3c41ff0d7f579d2d005c63698500bf27ac3b45cdefbe3ce7`.
Fifteen original suite/log pairs were independently audited; originals remain
preserved outside Git. No raw runtime evidence or approval tokens are published.

| Evidence source | Python 3.11 credited methods | Python 3.12 credited methods |
|---|---:|---:|
| `bdf1ce46d6f2b59a9dcfb5282acd12f2846928ee` | 12 | 0 |
| `0c6b8fa524fa743599ebf3859a0dafc966a36b80` | 2 | 0 |
| `3d411771f5e28eefb91314e10c04fe00c731ebc4` | 4 | 17 |
| `4b5ea667cd42f80ea259b2554804da795d10dc3b` | 1 | 2 |

The final-source controls freshly cover repeated enrollment recognition after a
grant on both lanes, with unchanged admission, deadline and canonical checkpoint.
Python 3.12 also freshly covers retained failed CI after explicit amendment.
The main lifecycle/Worker/CI implementation and corresponding test bodies are
unchanged from `3d41177`; independent review established precise applicability.
Final mechanical admission/history-reader changes are source reviewed; they are
not a blanket claim of fresh history/accounting runtime qualification.

| Actual disposable profile | Python 3.11 | Python 3.12 |
|---|---|---|
| Original mandatory CI UNKNOWN; expiry; CI-off grant; Product Review; time-only grant; MERGE; acceptance; REPORT; NEXT | PASS, 549.388 s at `3d41177` | PASS, 661.043 s at `3d41177` |
| Retained CI FAIL remains visible; explicit off amendment; independent Product Review without automatic correction/reobservation | PASS, 272.414 s at `3d41177` | PASS, 282.144 s at `4b5ea66` |
| Final supersession/repeated setup binding | PASS, 15.141 s at `4b5ea66` | PASS, 13.785 s at `4b5ea66` |

These are unittest body wall times, not matched performance measurements or live
speedup estimates. Actual terminal exit 0 was collected for the credited passing
invocations. Local Git 2.34.1, bare canonical M1, M2 and authority predicates are
real. Worker/remote responses and clock progression are explicitly controlled
synthetic fixtures; no genuine independent-model or live pilot qualification is
claimed. The CI-off test prohibits additional native CI identity observation.

The lifecycle retains the original four stopped/accounted Workers, old UNKNOWN,
observation charges and cumulative Guard state. It dispatches exactly one new
independent Product Reviewer, without repeated RUN/PUSH/PR. A time-only grant
preserves that review identity before controlled MERGE. Explicit acceptance occurs
after the original enrollment window. One REPORT and separately approved NEXT
perform the real disposable owner transition; the successor has no run journal
and no Worker launches automatically. Required-CI PASS/FAIL/PENDING/UNKNOWN and
native merge restrictions remain covered by four directly applicable controls.

## Historical nonpasses

Five intermediate ERROR events remain ERROR, with original suite/log/source and
NOTRUN denominators intact. They are not replaced by later successful execution.

| Source / lane | Original selection | Actual predicate and correction |
|---|---|---|
| `bdf1ce4` / 3.11 | 13 PASS, 1 ERROR; 84.117 s | CLI used unsupported `codex preview --for-operation resume`; argparse SystemExit 2. Integration/documentation corrected to existing `status --for-operation resume`. |
| `1b334aa` / 3.11 | 1 PASS, 2 ERROR; 58.457 s | Original Reviewer admission used stale discovery time. Actual materially equal fresh readiness observation now supplies current time; original snapshot remains retained. |
| `0c6b8fa` / 3.11 | Lifecycle ERROR; 174.004 s | Static original dependency graph was parsed as a fresh authority observation. Graph-only parsing now uses its recorded time; no old READY verdict is reused. |
| `397436a` / 3.11 | Lifecycle ERROR; 190.859 s | Actual AuthorityError at Product Worker launch. Source analysis traced old independent progress authentication into a predicate requiring no current reservation, despite a legitimate new one. Exact historical accepted-fact authentication replaces that misuse; current execution permit checks remain. The narrower inner exception was not separately captured and is source-supported, not fabricated primary evidence. |

All pre-existing historical FAIL, ERROR, UNKNOWN, TIMEOUT and NOTRUN records remain
unchanged. In particular, the real pilot's original CI UNKNOWN cause remains
unresolved; these synthetic successes do not reconstruct it as PASS.

## Actual pilot preservation

Read-only closure under normal UID 1000 (`adp-m8`) matched the previously recorded
canonical `474d6a817f13dd9594b8e84cd6fda0961def5b63` and all four selected file
hashes. No `personal_grant` exists there. Its shared check-observation counter
remains 2/4, with no active reservation, the original finite window and every
original allowance. That aggregate counter does not imply two CI executions.

| Retained artifact | Unchanged SHA256 |
|---|---|
| Original enrollment | `4291dcb2d79d8003bc641a1e4f81d528bea19604de7a1c2e824a4e661bd793ef` |
| Run record | `498cd37492092f3959cd83b76df90dd57791215ddae795d33379d7a00332929b` |
| Product record | `01f0ffc4fcf72f8cdc81d665c9f8d041bf38c34804a92fef157d86563bf16152` |
| Runtime diagnostics | `e3bbe2437419b69e89819cd0618af8887f5249f214f379264d6638dcc454c3a0` |

Read-only PR metadata still reports PR4 open, draft and unmerged, at source
`d013aa2ac0fa7b7104796a630922f4f8ad3739fb`, repository ID 1466479518. No CI rerun,
new observation charge, ref mutation, review, approval or product effect was made.
Private closure receipt SHA256:
`75f072e62b0fc4ed517091ce932bc67061383cb9a68085397203734142a9804c`.
The evidence reviewer audited that artifact against retained hashes, not the live
pilot filesystem independently.

## Independent review and remaining limits

Implementation source/security/schema review: APPROVE_WITH_DISCLOSED_LIMITATIONS,
receipt SHA256
`7c5ab409c62a5761482df2557c1d863e282880579df7b16f8eed84de70d2d623`.
Independent focused evidence audit: APPROVE_WITH_DISCLOSED_LIMITATIONS, receipt
SHA256 `2c55732bdcce8a892b7ef2db0c4e550e8d1ebc53e7e228553b34afbb8d346fd3`.
Final documentation-only exact-HEAD confirmations are published with the handback.

Qualified renewal positions are before Product Review and before MERGE. Renewal
after MERGE/pre-acceptance or after acceptance/pre-REPORT remains **NOTRUN and
unqualified**. Existing mandatory-CI freshness (including its 300-second bound)
and open-PR observation requirements can still stop those positions. No old check
is redated and no acceptance/REPORT/native restriction is waived. This limitation
does not affect the required retained post-PR pilot case, which has no Product
Review yet; actual continuation still requires fresh consent and all real gates.

Full inventory/#58/D3 campaigns, specialized signed/accounting/H3 history runtime
campaigns, genuine Workers/pilot, installation and live grant application,
continuation, merge, acceptance, REPORT and NEXT are NOTRUN. Exhausted resources,
unsafe Guard states and uncertain original effects remain blockers; a new window
does not cure them. No issue closure or integration merge is authorized.
