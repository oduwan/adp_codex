# Native Git creation permissions — Issue #18

This follows accepted `bb18cc0`. No storage/authority/permission guard, operator
environment, Git configuration, deadline or recovery contract changes.

## Proven failure

The third pilot reached ENROLLED, an accounted original-scope Reviewer PASS,
observed feature BRANCH and native worktree creation. Its retained run stayed
FEATURE with worktree SUBMITTED: `administration()` refused the new 0664 `.git`
indirection or 2775 linked administration directory before recording OBSERVED.
Those objects are Git outputs, not the ADP mkdir outputs corrected previously.

Git 2.34.1's `builtin/worktree.c` creates the linked administration leaf with
plain mkdir 0777 and writes the worktree `.git` pointer through the plain 0666
file writer. These paths do not apply Git's shared-permission adjustment. Thus
`core.sharedRepository=0600`/SGID 2700 on the common repository does not suppress
group writes under process umask 0002. The exact-bb18 disposable production RUN
reproduces the same accounted Reviewer, FEATURE/SUBMITTED prefix,0664/2775 modes
and actual unchanged guard refusal. This controlled traceback is separate from
the retained live receipts.

## Complete internal Git operation audit

All ADP internal native Git operations use `adp.git.git` (directly, through
`value`, pinned port readers, Memory's `_write_git`, or historical read wrappers).
There is one literal native Git Popen in `adp/`. The source call inventory is
mechanical static coverage, not a claim that every branch was freshly executed.
The audit follows direct calls and forwarding consumers (`value`, `_git`,
`_write_git` and Git-backed `_value`) to this one spawn boundary. Call-site
counts depend on whether forwarding sites are included; they are not runtime
Git-call measurements.

| Family / owning caller | Created or replaced objects | Existing checks / disposition |
| --- | --- | --- |
| Memory.initialize | Bare store, native directories, HEAD/config; explicit shared 0600/template selection | Existing canonical owner/type/mask/config qualification |
| Memory._candidate/_finish | Blob/tree/commit objects; canonical ref/lock/reflog and native parent dirs | Exact content/type/schema/parent, pending candidate, expected-old CAS, owner and closing fences |
| GitExecutionPort STAGE | Object files, index.lock and index replacement | Exact allowed paths, source/tree/index/working-tree operands, current policy/author/admin and late authorization |
| GitExecutionPort COMMIT/BRANCH | write-tree/commit-tree, refs/ref-locks/reflogs and directories | Exact action/permit, old HEAD/target CAS, observed result and durable accounting |
| PersonalCoordinator.prepare_feature | Native worktree root and files, `.git` pointer, linked admin/HEAD/index/gitdir/commondir | Persisted SUBMITTED intent, pinned original Git administration, actual new administration check before OBSERVED/DEVELOP |
| Explicitly allowlisted local publication | fetch object/pack directories and files, exact ref CAS | Existing endpoint/authority, literal objects, expected-old and result observation |
| Policy/history/source/closure readers | config/ref/object/tree/index/status/merge-base/diff/rev-list/cat-file observations | Existing identity/content/permission checks; optional Git locks disabled; no positive authority from a read |
| GitHub publication/MERGE/REPORT | HTTP object/ref/PR/merge/comment effects, not local native Git writers | Existing independently fresh external authority, one-use intents, receipts and accounting unchanged |
| NEXT | Existing owner/base/ref observations and native Memory initialization/CAS | Accepted predecessor/settled REPORT, actual current clean native base, two exact successor approvals, ownership transition and no automatic Worker |

ADP does not checkout/reset/fetch the product's default branch for NEXT. The
operator's separate synchronization is not an internal Git writer. The existing
fixture performs it as an explicit separate project owner. Worker/project-defined
validation commands may themselves run Git under their original role/sandbox
contracts; they are delegated commands, not this internal native entry. Installer,
qualification fixture/remote-server and supplier archive commands are separate.
No claim is made that every shell Git process receives the new child setting.

## Central correction and limits

The sole native Git Popen now receives POSIX `umask=0o077`, supported by the existing
Python3.11+ runtime. It is applied in the child before Git executes. No process-wide
`os.umask`, preexec_fn, environment workaround, Git configuration override, recursive
chmod or post-effect permission repair is added. Conductor, Worker and normal login
masks remain unchanged. The earlier exact-new-directory helper remains in use.

The mask covers new native files/directories, including Git paths that do not
honor sharedRepository. Existing files are not normalized and existing unsafe
administration still refuses. Native Git may retain SGID where the unchanged guard
permits it. Explicit Git sharing configuration can override umask in its own
adjusted paths: intentionally group-writable repositories conflict with the current
no022 administration contract and remain refused. This correction does not change
that protection requirement or declare group sharing safe. Any policy relaxation
would require a separate operator decision, not a filesystem workaround here.

## Focused integration

Real default/shared 0600 Git repositories, native worktrees and index/object/ref CAS
are checked under 0022/0002, including unchanged parent masks/configuration and
genuinely unsafe pre-existing pointer/admin paths. The current initialization
controls for both earlier defects remain selected. The controlled full lifecycle
starts before enrollment on native SGID Git administration with process umask 0002,
then uses actual enrollment/track/RUN/FEATURE/Developer and independent review,
publication, qualified CI, MERGE, explicit completion, settled REPORT and exact NEXT
approval/owner transition. It observes actual permission validation at Developer
dispatch; it does not mock Git creation, guards, authority or accounting. Only the
existing external Worker/HTTP/CI executors are synthetic. New successor execution
does not launch automatically. Source-attributed results belong in the handback.

## Actual third-pilot disposition

The retained canonical checkpoint is revision 10 / generation 1; its original Reviewer
is accounted PASS, local branch is OBSERVED, worktree is SUBMITTED and the feature
CHECK reservation remains active. FORENSIC_REQUIRED is the derived decision for an
active reservation, not evidence that stored mode changed from normal to forensic.
Its 300-second reservation deadline is 07:27:45 UTC on 2026-12-04; expiry does not itself
write a transition. The old setup grant has its own unchanged finite window.

The correction cannot repair that existing 0664/2775 worktree or settle its permit.
Core Guard abandonment records the interrupted attempt as UNKNOWN and becomes
STOP_UNSAFE after expiry. There is no current personal CLI bridge for abandonment
of this FEATURE case. The existing accounting-expiry archival route specifically
requires DEVELOP, no active coordination, a stopped precommit Developer and an
OBSERVED worktree; it does not apply here. M1 checkpoint recovery is not settlement
of this local worktree effect. Preserve the owner, accepted Reviewer, branch,
SUBMITTED intent, reservation, counters and receipts pending a separate explicit
operator disposition. No reset, renewal, permission repair, archive substitution,
replacement Worker or effect retry is part of this source correction.

The complete lifecycle control uses production enrollment APIs through the existing
fixture, rather than a CLI parser round trip. Selected existing CLI initialization
controls separately cover that entry point. The child mask is not claimed to repair
pre-existing files or establish completion of the blocked live worktree effect.
