# Fresh pilot preparation — Issue #95

This handoff implements the current [#89 decision](https://github.com/oduwan/adp_codex/issues/89)
after the [independently reviewed #94 candidate](https://github.com/oduwan/adp_codex/issues/94#issuecomment-7468919483).
It prepares #18's fresh genuine pilot; #70 still owns final acceptance. The
preparation performs archival, read-only verification and supplier-file staging.
The actions below are proposed for the operator session. No cleanup, PR closure,
installation/activation, fresh clone, enrollment, execution grant, Worker or
lifecycle effect has run. PR #62 stays Draft/unmerged and #58 stays paused.

## Exact candidate and host

| Identity | Verified value |
|---|---|
| Candidate HEAD | 2ea6aad2496ab78124e95ee4d8b82c3df54d5aac |
| Candidate tree / product | 66b7ade8bd38c8cbb7133b934215d8c36b5524d3 / e527902ddcc6e5e09b0a46d2f26e8afa38d0c8b2 |
| Skill subtree / SHA256 | eb68c3bcab4a789c07e9476572b4c49c0ef9c214 / 931c864ce4ca85f2ef16403b5e131b678a3efe503fd6b10ef18e5a24b68f93bd |
| Paired archive SHA256 | aad5dbededbca8d8b23435a49a7354122b32942539f8a0d202c845836693ecbc |
| Unmodified installer SHA256 | 36e50d217a86786b3a3f316c79b64ed6ca10f260cdac659b1f10db49e88af29d |
| Candidate release receipt SHA256 | 535a66deeced93ce488fc352755da72cbb4bd443787837d63dbd6be0754d90f0 |
| Distribution | adp-codex 0.1.0; Python >=3.11; 101 engine / 146 plugin files; no runtime dependencies |
| Ordinary account | adp-m8, real/effective UID/GID 1000, HOME and login cwd /home/adp-m8, login umask 0002 |
| Selected Python | /home/adp-m8/.local/bin/python3.12, CPython 3.12.16; venv/ensurepip present (pip 26.3) |
| Native tools | Git 2.34.1; /usr/bin/codex 0.172.0, logged in using ChatGPT; gh 2.105.0 |

Observed 2026-12-07 around 01:30–01:36 UTC. Existing managed generation is
adp-managed-f4261ab21e0c40b282d07d6b79ac4503 at fb2438f38a7bf34d6b3344a57eb4c8f6f7f98395.
All 101 engine/139 plugin hashes match its receipt; installed Skill SHA256 is
0f108092a93a05ce6bd3075a1603d7111867d14ea754f7898fe9026a66037868.
Normal-user supported `verify` exited 0, authenticated marketplace/installed
plugin/engine help and **actual exact enabled Skill discovery**, with zero model
turns. This establishes existing installation provenance, not installation of
the final candidate. The same installer is unchanged since that generation.

The live process inspection found no Pilot A cwd/argv/Worker-ID process and no
scan errors. PIDs 2836407/3293176 are the existing 0.174 app-server daemon loop
and managed app-server in /home/adp-m8/work/adp-m8-pilot; neither is a Worker.
PIDs 3721794/3721920 are the ordinary home interactive CLI pinned to the old
managed Skill and its code-mode host. No process had an observed pilot-work
file descriptor. These are point-in-time observations, not proof of future
quiescence. Leave the daemons and unrelated historical root alone. The operator
must exit the old interactive session normally before upgrade, then open a fresh
session. No signal/termination or old-process receipt repair was performed.

## Verified target and archive

The dedicated disposable target is **oduwan/adp-m8-pilot**, database ID
**1466479518**, node **R_kgDOV2izng**, private, owner oduwan/account15836800,
with authenticated admin/push permission and default branch main. It is never
oduwan/adp_codex. Fresh connector reads and normal-account gh GETs agree.

| Resource | Current observation | Proposed baseline disposition |
|---|---|---|
| refs/heads/main | 030825fcafbe64d830fd8e273f0de7b2416b2558 | Preserve; no reset necessary |
| feature/pilot-b-1-word-splitting | 2827d41100914e71c1af12019642a2b0bde3d982 | Preserve ref/objects |
| feature/pilot-corrected-20261203-1 | d013aa2ac0fa7b7104796a630922f4f8ad3739fb | Preserve ref/objects |
| PR #4 | Open Draft, unmerged; head d013aa2, base main | Close unmerged after adopting this plan; preserve branch/evidence |
| Issues #1/#2/#3 | Open; IDs 6528283099/6528283261/6528283550; zero comments | Keep bodies, IDs and open baseline; no reset/edit/delete |
| Native dependencies | #1 none; #2 blocked by #1; #3 blocked by #2 | Preserve 1 → 2 → 3 |
| Workflow 425916658 | Active Project checks, .github/workflows/ci.yml, job tests | Preserve; no new CI infrastructure or workflow changes |

Native rules/protection/ruleset GETs as actual owner return typed HTTP403
“Upgrade to GitHub Pro or make this repository public…”. This is PLAN_UNAVAILABLE,
not verified absence. The integration connector's separate permission403 is
not used as that evidence. The actual engine must requalify its supported
private-plan Disabled profile and obtain the exact proposed assent; generic403
or unknown required restrictions do not grant permission. GitHub CI is selected
NOT_REQUIRED for this pilot. Existing workflow presence alone does not make a
check required; actual native obligations remain binding.

Historical Pilot A remains at
/home/adp-m8/work/adp-pilot-private-3dde81f-m0msp0hp, canonical checkpoint
bb9477e71972e0c32a0623fde0f872dbfe034a35 (revision57/generation1). Project main
is 030825f; its workspace/source is d013aa2. Six Workers are ACCOUNTED with
COMPLETED/stopped runtime and stopped CLI receipts: original, Developer,
Candidate and Code PASS; both Product verdicts UNKNOWN. The last Product
pointer still selects its predecessor, with the selected reassessment
PREPARED/result=null. All reservations are settled; the Product requirement is
forensic/stalls3. Only original PUSH and PR effects are OBSERVED; no MERGE,
accepted completion or REPORT is invented. This old result is not repaired,
renewed, migrated or made a prerequisite to the isolated fresh run.

Private evidence directory: /root/work/adp_codex/private-issue95. The verified
archive contains all **607** path entries; before/after manifests agree on
bytes/symlink targets, modes, UID/GID, size and mtimes. Atime/ctime preservation
is not claimed. A complete Git bundle preserves all three branch refs and PR4
head/test-merge refs. The synthetic refs/pull/4/merge object is not a genuine
product merge. Full Issue bodies, comments, native graph, PR/reviews/files,
policy responses and observed installed provenance are privately retained.

| Private artifact | SHA256 |
|---|---|
| pilot-a-preserved.tar | be3ee7e406cade53babcc5f68f7c60fcb51a1e9e15ab9fed3d961cd0a161c521 |
| historical-before.json / historical-after.json | 031242d15e6a4e657d0ebe2508adb2b0c1cc4eb26a7eb620f48d52c661687bea |
| remote-source.bundle | 8519d4c2405be02c3771b9e004627c2fff4c02a92e9370e78debfd09171959b2 |
| REMOTE_EVIDENCE_MANIFEST.json | bca377ee8e80bb1c2a36952e0942e5e63cc7eee5a024adcd974b70029c60675e |
| ACTION_MANIFEST.json | 5f0da8fa132a4c6ae1ac64aff6b598699df78b7fe2fe28d87fafd7fd670fad01 |
| Existing installation verify log | 521acfb5499091cb3359530e37d2462ebec5b15dddc2aa66b7aea2cb703281d4 |
| Supplier-stage receipt | 6ee30dc638dbd2430276c32ea027229ffb960a85bd4da382849a3ae8078b90dc |

Only safe disposition and hashes are public. Raw state, owner/approval/permit
material and runtime records remain private. All historical outcomes remain.

## Allowlisted fresh resources

Supplier files only are already staged under the new directory
/home/adp-m8/adp-fresh-preparation-2ea6aad-20261207 (0700, UID1000). Its six
0600 files are adp.tar, install_adp.py, CANDIDATE_RELEASE.json,
ACTION_MANIFEST.json, PILOT_REQUEST.txt and launch-fresh.bash. They match the
reviewed private artifacts. No managed root, environment, plugin, registry or
active launcher was changed by staging.

Fresh root /home/adp-m8/work/adp-pilot-fresh-2ea6aad-20261207 is verified absent.
Proposed project is its independent project clone; workspaces are
workspaces/issue-1, issue-2 and issue-3, with respective new branches
feature/pilot-fresh-2ea6aad-1, -2 and -3 (all absent remotely).

Issue1's setup destination is fresh-root/state/issue-1. The source-derived
successor destinations are beneath that directory's private/track/windows:

- Issue2: 41f59faa19b779d91cd6473025763755d45b68ac12b672b4e18da461aef0b654
- Issue3: e08fb409784f88e44871082c387cf5d80b82183897ddb95164d12540d87c5bc1

These hashes use freshly verified native Original identities. Actual supported
NEXT proposals must authenticate them and current Original versions; the
operator must not force them or create independent state/issue-2 or issue-3.
ADP creates its marker, store/control/inbox, evidence/runtime/Worker/track and
feature destinations through supported setup. Do not initialize a bare store,
precreate protected destinations, copy an old owner/lease or adopt an old worktree.

The supported upgrade may replace only receipt-owned managed generation,
current launcher symlink, catalog, corresponding managed marketplace/plugin/cache
and state.json under /home/adp-m8/.local/share/adp-codex-install and
/home/adp-m8/.codex. The resulting generation name comes from the actual receipt,
not a fabricated path. Preserve independent plugins, historical user Skill,
credentials, shell/global Git configuration, ordinary umask, old project roots,
archives and all engineering resources. Disable competing ADP Skill selections
only for the new launch. No repository deletion/recreation, force-push, branch
removal, main reset, Issue rewriting or counter reset is proposed.

## Operator sequence — proposed, not executed

Exit the old interactive Codex session normally. Enter the ordinary login from
the operator terminal, then verify identity, current target/ref/Issue/graph/PR
state, relevant process/effect quiescence and the staged file hashes again.
If target identity, baseline, source pairing or relevant effects changed, stop
and refresh this exact handoff. Do not repeat an unresolved product UNKNOWN.

```bash
sudo -iu adp-m8
id
pwd
umask
export ADP_PREP=/home/adp-m8/adp-fresh-preparation-2ea6aad-20261207
sha256sum "$ADP_PREP/adp.tar" "$ADP_PREP/install_adp.py" "$ADP_PREP/CANDIDATE_RELEASE.json"
/home/adp-m8/.local/bin/gh api repos/oduwan/adp-m8-pilot --jq '{id,node_id,full_name,default_branch}'
/home/adp-m8/.local/bin/gh api 'repos/oduwan/adp-m8-pilot/branches?per_page=100' --jq '.[] | {name,sha:.commit.sha}'
/home/adp-m8/.local/bin/gh api repos/oduwan/adp-m8-pilot/pulls/4 --jq '{number,state,draft,merged,head:.head.sha,base:.base.ref}'
for ADP_ISSUE in 1 2 3; do
  /home/adp-m8/.local/bin/gh api "repos/oduwan/adp-m8-pilot/issues/$ADP_ISSUE" --jq '{id,node_id,number,state,title,body}'
  /home/adp-m8/.local/bin/gh api "repos/oduwan/adp-m8-pilot/issues/$ADP_ISSUE/dependencies/blocked_by" --jq '.[] | {id,node_id,number}'
done
/home/adp-m8/.local/bin/python3.12 -I "$ADP_PREP/install_adp.py" verify
```

After adopting this exact resource plan, close **only PR4** unmerged, retaining
its branch. Reauthenticate the number/head/base/open-Draft facts immediately
before the action; do not send a new pilot report or remove old evidence.

```bash
/home/adp-m8/.local/bin/gh pr close 4 --repo oduwan/adp-m8-pilot
```

Use the supported paired installer as normal UID1000. Dry-run first; review the
printed exact source and receipt-owned effects, then use its ordinary interactive
confirmation for the upgrade. No `--yes`, global environment change or manual
plugin cleanup is needed. A failed preflight/stage is a stop with its retained
cause; do not switch to a different source to make installation succeed.

```bash
/home/adp-m8/.local/bin/python3.12 -I "$ADP_PREP/install_adp.py" upgrade --source "$ADP_PREP/adp.tar" --revision 2ea6aad2496ab78124e95ee4d8b82c3df54d5aac --sha256 aad5dbededbca8d8b23435a49a7354122b32942539f8a0d202c845836693ecbc --dry-run
/home/adp-m8/.local/bin/python3.12 -I "$ADP_PREP/install_adp.py" upgrade --source "$ADP_PREP/adp.tar" --revision 2ea6aad2496ab78124e95ee4d8b82c3df54d5aac --sha256 aad5dbededbca8d8b23435a49a7354122b32942539f8a0d202c845836693ecbc
/home/adp-m8/.local/bin/python3.12 -I "$ADP_PREP/install_adp.py" verify
"$HOME/.local/share/adp-codex-install/current/bin/adp" --help
```

Require verify's exact enabled Skill discovery and all engine/plugin/launcher
hashes on the selected candidate before opening the new interactive session.
This fresh post-upgrade discovery is a first-operator-command obligation; it has
not happened during preparation. The current supported installer leaves normal
login settings and credentials in place.

Create only the new root and independent default-branch clone after that
handoff is adopted. The subshell's private clone mask leaves login umask0002
unchanged; core.sharedRepository0600 is local to this new clone. These external
clone prerequisites supplement the reviewed ADP directory/native Git fixes.
Refuse an existing destination; do not chmod/adopt old files or reset a checkout.

```bash
export ADP_FRESH=/home/adp-m8/work/adp-pilot-fresh-2ea6aad-20261207
test ! -e "$ADP_FRESH"
mkdir -m 700 "$ADP_FRESH"
(umask 077; git -c core.sharedRepository=0600 clone --branch main --single-branch https://github.com/oduwan/adp-m8-pilot.git "$ADP_FRESH/project")
test "$(git -C "$ADP_FRESH/project" rev-parse HEAD)" = 030825fcafbe64d830fd8e273f0de7b2416b2558
test -z "$(git -C "$ADP_FRESH/project" status --porcelain --untracked-files=all)"
git -C "$ADP_FRESH/project" config core.sharedRepository 0600
git -C "$ADP_FRESH/project" config user.name oduwan
git -C "$ADP_FRESH/project" config user.email 15836800+oduwan@users.noreply.github.com
```

Use the [exact launch script](FRESH_PILOT_LAUNCH.bash), already staged as
launch-fresh.bash. Its syntax is checked; it has not been executed. It checks
ordinary UID/home, authenticates the actual installed generation's reviewed
revision and Skill bytes, then starts one ordinary interactive Codex using
/usr/bin/codex with --no-daemon and the exact managed Skill selected. It retains
the observed outer permission mode; independent Workers retain their separate
engine containment contracts. It does not enroll or launch a Worker itself.

```bash
bash /home/adp-m8/adp-fresh-preparation-2ea6aad-20261207/launch-fresh.bash
```

Paste the [self-contained pilot request](FRESH_PILOT_REQUEST.md), also staged
verbatim as PILOT_REQUEST.txt (SHA2569fbf175696ed66248cbd5966d00644d7e8906f4f2afd4fb5da333d21287ce08c).
The launch script SHA256 is e3dd9ea3c6c48f5487a488d3d21bd513948c38bcf19b8362fe1ac9c42b4a28f2.
The request includes every original body, not just the task table. The engine
must reauthenticate source, native readiness, complete contracts and current
proposals; this preparation creates no future authority token.

Each original selects its own approved 3600-second window and unchanged limits:
Scope1/Developer2/Candidate2/shared Code-Product4/forensic2, check observations4,
Worker300s, one task/round/parallel; network10/150/128 and innerCI5000ms. Redundant
backup stays OFF. Mandatory local validation is `python -m unittest discover -s
tests -v`, with each Issue's specified cases. Only the two original source/test
paths per Issue are admitted; prior accepted source remains outside the next
Issue's edit scope unless specifically justified and authorized.

The first finite plan permits RUN/CORRECT/PUSH/PR/REVIEW through REVIEW, with
no CI operation selected for NOT_REQUIRED. PR text uses Refs #N, without closing
directives or automatic Issue closure. NEXT uses authenticated accepted-completion
evidence for the native dependencies. Expected independently reviewed
RUN/CORRECT source changes stay within that exact plan. Native readiness and
manual-or-specific-delegated MERGE remain actual gates. Actual post-merge
completion requires its observed exact acceptance token; future acceptance is
not delegated. Settled REPORT, separately owned actual-base synchronization,
separate NEXT scope/setup approvals and new successor execution authority are
still required. The request makes those remaining decisions explicit while
using the existing foreground Conductor for approved technical steps.

## Preparation acceptance boundary

The reviewed #95 handback seals the final documentation/actions/archives.
Reauthenticate time-sensitive conditions at the first operator command. The
fresh distribution is an engineering candidate, not genuine model/GitHub pilot
acceptance or permission to merge PR62. #18 consumes this preparation and actual
engine proposals; #70 follows actual successful pilot evidence. Stop here at
FRESH_PILOT_PREPARATION_READY once the exact preparation review is approved.
