# Issue #79 — Worker input and containment qualification

## Tested scope and source

Baseline: `f4d029c44018bc5ed838d247917c01df945b7e3b`, tree
`da4a7999897e9671852862c07c4656ed2eb1e598`, product
`c1663920a7a303688e1d87b1fa199e1357168b19`.
Qualified implementation: `4dd4abe746bf9695d51ed33cdfa5337b5b5c41f6`, tree
`ad0d578eaf803fa625afc68b90fee516c2f16fbf`, product
`eda7ea3cc41cedccf1e5a71200324626eb4651af`.
Any later report-only revision must preserve these product and test bytes and
receive its own exact-HEAD review. Delivery identities and final independent
review receipts are published in [Issue #79](https://github.com/oduwan/adp_codex/issues/79).

Only #79 is implemented. No #78/#86/#76/#81/#82/#83, full #58, pilot,
historical pilot recovery, installation or merge is included. Limits remain
10 seconds/request, 150 seconds/operation, 128 requests and all original narrower
authorities. Genuine Codex/pilot qualification remains NOTRUN.

## Replaced call paths and retained boundaries

- `worker(id) → records() → every JSON/prompt` becomes direct known-ID access
  through the one bounded inventory parser/projection.
- Repeated `actual() → runtime.observe + records()` and `fence() → observe`
  reuse authenticated immutable stopped operands only under the existing
  exclusive Conductor invocation lease. Current canonical checks remain fresh.
- `original_approval`, `source_origin`, Worker authorization, local effects,
  draft verification and phase saves consume the same input projection; they
  retain their independent purpose, source, M1/M2 and policy judgments.
- Own journal writes invalidate the row projection and requalify the complete
  new bounded inventory. Source/epoch/iteration/runtime/owner changes requalify.
  Standalone transactions and historical readers retain the original full cold
  kernel. Nested canonical transactions retain the invocation's parent lease.
- Read-only full/outside seals share identical operands only within SEED,
  post-stop or NOTRUN-finish boundaries. Developer full/outside stay separate;
  no workspace seal crosses Worker execution or a Git mutation. Adjacent
  post-stop admin seals are consolidated.
- Normal personal administration uses the existing stateless batched native
  path query and physical validator. An identical original/feature root is
  observed once and compared to both expectations. Separate worktrees and
  independent actual boundaries remain separate.

The [lifetime/invalidation matrix](WORKER_OBSERVATIONS.md) specifies cold entry,
checkpoint advancement, current metadata, own writes, source changes, pending
transitions, failure, cleanup and concurrent readers. No new canonical schema,
store, journal, authority record, runtime service or ContextVar is introduced.
Only the actual current raw Memory view may poison its Worker inputs; cold or
foreign transaction readers cannot clear, replace or poison the owner's slot.
After restart/reopen, actual bytes are authenticated again.

## Focused verification

| Interpreter | Fresh final-source methods | Retained applicable methods | Distinct scoped denominator | Cost procedures | Scaffold |
| --- | --- | --- | --- | --- | --- |
| Python 3.11.10 | 9 PASS | 33 PASS | 42 | 6 PASS | PASS |
| Python 3.12.16 | 9 PASS | 33 PASS | 42 | 6 PASS | PASS |

Each lane runs five unique cost methods; the sixth procedure repeats the small
body with the separately frozen enumeration counter. These executions are not
added to the 42 functional method identities.

Final fresh selection has zero FAIL/ERROR/SKIP/TIMEOUT/NOTRUN. The 33 retained
results ran at `6f1e37776696b16d147f696ea534914ea43bcba3`; independent per-method
source/helper/branch review establishes their limited applicability. This is
not a fresh 42-method runner or approval of that rejected revision. The
[18-method additive inventory](WORKER_OBSERVATIONS_TEST_INVENTORY.json) and 24
existing regressions form the 42-method union. No original sealed test was edited.
The accepted Guard fixture blob remains `7410e590ba3abdb6ea9553457f7686f5803ab210`.

Focused controls cover genuine local Git/M1/M2 boundaries, ordinary correction
and last-permitted independent review, unsuccessful exhaustion, stale ownership/
generation/epoch/assignment/source, overdue and terminal accounting, record and
receipt substitution, independent-context reuse, uncertain stop, no redispatch,
interruption/reopen, predecessor accounting, causal diagnostics and read-only
status. The final added concurrency control includes empty and closed slots,
actual foreign transactions, successful/refused cold reads, preserved owner
poison and fresh reopening. Old-context permit revocation is exercised; this
is not a new full revoked-episode/H3 campaign.

Worker/HTTP model results are controlled synthetic inputs. Receipt-backed
components parse actual protected files with synthetic result/stop claims;
they do not prove genuine Codex execution or OS containment qualification.
Existing synthetic-CLI process/supervision compatibility controls are separately
attributed. The normal component's mocked observation-port calls are not real
runtime receipt I/O. Source equivalence preserves unchanged signed-provider,
accounting, #69/#75/#74/#77/#85/#80 contracts; inherited archive/H3 limitations
remain unqualified.

## Comparable operation counts

These are actual instrumented calls on frozen fixtures, not Pilot B estimates.
Both candidate interpreters have the same operation counts.

| Scenario | Git helpers | Worker JSON/FD reads | Prompt reconstructions | Checkpoints | HTTP attempts / transport entries |
| --- | --- | --- | --- | --- | --- |
| run | 5883 → 5249 | 385 → 67 | 389 → 71 | 25 → 25 | 58/58 → 58/58 |
| fresh | 7066 → 6496 | 414 → 67 | 418 → 71 | 28 → 28 | 54/54 → 54/54 |
| publication | 1267 → 1263 | not exercised | not exercised | 7 → 7 | 50/50 → 50/50 |

The following required facts remain unchanged from the accepted matching fixtures:

| Scenario | Full inspect / reconstruct / lightweight | M2 admissions | M1 starts / transactions | M3 plan / decide | Worker contexts | Discovery roots |
| --- | --- | --- | --- | --- | --- | --- |
| run | 5/9/361 | 3 | 25/29 | 12/7 | 4 | 2 |
| fresh | 5/9/447 | 4 | 28/32 | 17/10 | 4 | 2 |
| publication | 1/1/86 | 1 | 9/9 | 4/2 | 0 | 0 |

The RUNs terminate at `LOCAL_DRAFT_CODE_REVIEWED`; publication terminates at
`PUBLISHED_UNACCEPTED`. Neither is product acceptance.
The RUNs retain four distinct contexts/roles (Reviewer, Developer, Reviewer,
Reviewer) and zero external forge effects. Publication retains one each
blob/tree/commit/ref mutation, seven checkpoints and RECORDED accounting.
Its current 3.11/3.12 runtime observations retain 78 requests and approximately
123 seconds from the original 128/150 allowances; no grant was renewed.
No full discovery root was added to publication.

In the existing-feature RUN, `actual()`/`fence()` remain 61/9 calls. Logical
records() calls fall 147→85; actual JSON reads fall 385→67 and FD bytes
3,259,794→549,664. Physical administration dictionaries fall 249→129 while
check_administration remains 127 calls. Disjoint innermost Git-call buckets
show administration 747→129 and admin seals 76→60; other buckets are unchanged.
Nested timing spans are not added.

## Receipt and larger-workspace components

Each component executes one synthetic stopped scope Reviewer and five further
same-owning-view consumptions, with five checkpoints and final canonical
revision 10. The larger fixture adds 192 committed regular files × 32,768 bytes
(6 MiB of assets). These source scans include the unchanged original product
and directory metadata, not just asset bytes.

| Receipt component metric | Small baseline → candidate | 6 MiB assets baseline → candidate |
| --- | --- | --- |
| Logical records() calls | 15 → 13 | 15 → 13 |
| Worker JSON/FD reads | 11 → 6 | 11 → 6 |
| Worker FD bytes | 77594 → 37381 | 77594 → 37381 |
| Prompt reconstructions | 12 → 7 | 12 → 7 |
| Runtime raw FD reads | 9 → 2 | 9 → 2 |
| Runtime stop FD reads | 9 → 2 | 9 → 2 |
| Source seals | 5 → 3 | 5 → 3 |
| Admin seals | 4 → 3 | 4 → 3 |
| Physical administration dictionaries | 9 → 9 | 9 → 9 |
| Git helpers inside administration | 27 → 9 | 27 → 9 |
| Full seal enumerated names | 10 → 6 | 975 → 585 |
| Full seal visited entries | 5 → 3 | 970 → 582 |
| Full seal regular bytes read/hashed | 50 → 30 | 31457330 → 18874398 |

The separate frozen enumeration control records 11→6 glob requests, started
iterations, completed iterations and yielded paths, with no iteration error.
These are repeated visits to a one-record fixture, not 11 or six distinct
Workers. Its original baseline's filesystem provenance is unknown, so only
its count comparison is used. File metadata checks still inspect the bounded
known inventory; no total-filesystem-syscall or physical-disk-I/O claim is made.

The 32 MiB/4096-entry source bounds and source/admin seal kernels are unchanged.
32 MiB+1, 4097-entry and FIFO controls refuse. Tracked/untracked/ignored/symlink,
scratch, index-stage, ref, configuration/filter and physical worktree/common-dir
controls retain their actual boundaries. A clean Git status is not containment.
The unchanged index-stage seal does not authenticate every hidden/raw index
flag: the original assume-unchanged non-refusal is retained as an inherited
unqualified flag boundary, not represented as a passing all-index-byte control.
No arbitrary large-project support or hostile same-UID historical-byte/metadata
ABA defense is claimed under the existing trusted-storage model.

## Actual cost observations and environment limits

The original five V1 baseline observations and separate enumeration result are
preserved. Their requested tmpfs path was not a recorded effective filesystem;
its actual historical location remains UNKNOWN. No old tmpfs claim is used.
A separately frozen, independently reviewed header runs the unchanged inner
recipes and records effective `/tmp`, actual fixture roots, filesystem facts,
interpreter, kernel and private namespace/machine identities in the same child.
The new RUN/small/large baseline/candidate pairs have matching observed profiles.
That does not prove identical host load, cache state or causal speedup.

One observation per interpreter/scenario follows. CPU is parent and waited-child
CPU separately; nested inclusive spans overlap. No median/p95 or genuine-runtime
latency distribution is established by this sample.

| Scenario | Baseline 3.11 wall s | Candidate 3.11 wall s | Candidate 3.12 wall s | Baseline CPU parent/child s | 3.11 CPU parent/child s | 3.12 CPU parent/child s |
| --- | --- | --- | --- | --- | --- | --- |
| run | 75.669802 | 72.530576 | 73.696375 | 10.907420/29.029050 | 9.784861/26.740568 | 10.834162/27.375291 |
| small | 11.090543 | 10.493438 | 12.285606 | 1.145573/3.457407 | 1.162676/3.419942 | 1.232321/3.314140 |
| large | 10.252541 | 11.690888 | 10.645425 | 1.262425/3.184726 | 1.531650/3.682760 | 1.413220/3.310703 |

The 3.11 larger component is slower in this pair despite fewer reads/scans.
Operation counts demonstrate removal; timing does not establish a universal
speedup. The fresh-feature and publication historical wall profiles are not
paired filesystem observations. Their current candidate observations are:

| Current candidate only | 3.11 wall / parent CPU / child CPU s | 3.12 wall / parent CPU / child CPU s |
| --- | --- | --- |
| fresh | 87.304308 / 13.116566 / 34.221688 | 89.027930 / 13.210490 / 33.448221 |
| publication | 26.674731 / 2.532745 / 6.705220 | 26.745260 / 2.523267 / 6.579783 |

## Complexity and preserved nonpasses

Against accepted #77/f4, product physical lines are 28,799→28,981 (+182).
Nonblank, non-comment code lines excluding AST docstrings are 25,213→25,374
(+161); functions 1,328→1,336 (+8); classes 250→250 and modules 100→100.
The additions are local immutable-input qualification, current protected-file
identity checks and failure isolation; the parser is shared, not duplicated.
Persistent stores, canonical schemas and authority records add zero. This is
measured operation removal with disclosed code growth, not a claim of globally
smaller source or zero remaining verification work.

All original nonpasses remain private and unchanged. In-scope development
controls corrected message-versus-typed-reason assertions, a physical-versus-
configuration boundary assertion and an index-flag fixture assumption. The first
enumeration procedure failed before tests (ERROR; intended method NOTRUN);
its immutable original and corrected V2 results are separate. A real 6f
cross-view control failed: a cold reader cleared owner poison, allowing the
same historical approval to be observed again without reopening. It showed
zero new dispatch and unchanged canonical state, not an unauthorized effect.
A further first-publication race was source-supported at 5ec, not runtime-
reproduced. Both intermediate source approvals were withdrawn and preserved.
The final invocation-lease eligibility and expanded control close both findings.

## Independent review and evidence integrity

Exact implementation source/security/schema reviews APPROVE 4dd; qualification
is separately audited. Raw fixtures, host identities, logs and receipts stay
outside Git. Public integrity references below are SHA256, not authorization:

| Reference | Integrity hash |
| --- | --- |
| Functional evidence | `73197f3f2f2db12c033f0adfef5c563c8d9459adae1b2c0b7ee990b880eb871d` |
| Independent functional audit | `fbb7e25aa36e8d6aedf5c4bbbe089ea5f94ae82e351500d58cdbe11bb74ff1ef` |
| Independent cost/draft audit | `7767b712ca6878051d070416168f8e202f670ac0d1f17cb0888ae2261e7cd682` |
| Independent retained/launcher audit | `8aafbac6f21d4d52343bc29da65898fa29b1dbf94ed92c54ad8e7a09beef65f0` |
| Source/security/schema review A | `80618c0ee66ea3b8d89cb25ca4413b180e2a66d8b8cfcdfc0988e887fe24ff5d` |
| Source/security/schema review B | `e8582ba2daee9368878093c4a77f4bfd85f407dd73a77b18997466a1cd15775f` |
| Original baseline index | `9db030c987c394ccbcc42ac397cc58409985240d0ca2875fe7669cf1f9b5543f` |
| Frozen original recipe | `f57e6a472c92d75ac7e63819cff6a2c1be76c918845396fe67bfff77ba89118c` |
| Frozen context amendment | `c6f0e5b05cc7262f00db565989731f082ad8523463d31a2bd07d5776e3d2ed2e` |
| Frozen final source/launcher binding | `565737bfccb1d4e71000a6e939a96b220e00bafcaa2adac236297cd5b4e3d50e` |
| Complete context cost evidence | `07fad724a73ef3099dc7fd29362a9bdc89f7a3ea682c9c153b27c17003c8f273` |

The independent cost/draft audit approves the recorded 4dd evidence. Exact report-only delivery-HEAD source/evidence rebind receipts are recorded in Issue #79. Full #58 and genuine pilot/runtime execution remain NOTRUN; no integration acceptance, installation or merge is implied.
