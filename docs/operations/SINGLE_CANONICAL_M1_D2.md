# Issue #76 D2 — single canonical M1 implementation

Binding [D1](https://github.com/oduwan/adp_codex/issues/76#issuecomment-7280648094)
and [D2 release](https://github.com/oduwan/adp_codex/issues/76#issuecomment-7280885035).
Baseline `2627d571a635d88bc86bcd25b98fe86295224c7f`, tree
`56a507fbf467b7508434137cfd664fcaaa5cf4f2`, product
`b57b7f06a8229410e485e5881f4b87ffa6ec276a`. No new design or storage backend.

## Mechanical inventory and deletions

At baseline, the exact D1.4 source search matched 489 lines in 104 files (including
historical tests/docs and unrelated product Git operations). The local tracked
source inventory had 352 entries. Private exact inventories and review receipts
are retained; historical reports are not edited into current evidence.

| Removed path | Current path |
| --- | --- |
| `_remote_git`, `verify_pinned_remote`, `_remote_head`, remote pin and two-copy health | One explicit bare `store` and direct `checkpoint` |
| `_registered`, `_accounting_registered`, `_layout`, accounting-only batch replay | One current bounded tree/blob reader, inbox validation, actual store identity |
| `_write_files`, materialized state/tasks, M1 worktree/index | Native hash-object/mktree/commit-tree, reuse established unchanged task blob OIDs |
| `_push`, mirror endpoint/worktree checks, remote divergence recovery | One expected-old native update-ref and exact local pending classifier |
| Full state/tasks copied into pending | Existing pending file holds only base/candidate/purpose |
| `local_head`, `remote_head`, `remote_checkpoint`, fake Config-as-M1 fields | One checkpoint; explicit namespace/store/control/inbox/ref/repository/author |
| `upgrade_guard`, `ExecutionJournal.upgrade`, `upgrade_product_flow`, `upgrade_track`, migration CLI/setup calls | Complete outer/execution v3 first checkpoint; claim still separate |
| Personal/signed two-repository constructors and local-effects factories | Explicit D3-unreleased refusal; no functioning old backend |
| Historical mirror storage_context/object_inventory/verify/combine byte replay | D3-unreleased boundary; current core decoding exists only in Memory |

Product worktrees, product `Config` remote validation, native publication object
pruning/upload, GitHub expected-old CAS, runtime receipts, Guard, independent
reviews, execution/effect journals, original one-use claims and #80 diagnostics
are retained. Mechanical consumer changes use repository_id, checkpoint, store,
namespace or inbox; they do not qualify the D3 lifecycle.

## Transaction and lifetime

The [state contract](../STATE_CONTRACT.md) specifies actual direct object/CAS order
and recovery. There is one pending journal, one existing canonical lock, one
invocation lock, one Memory type and one committed checkpoint identity. Pending
objects are not a second mutable store. No external effect is replayed by recovery.

| Subject/lifetime | Reuse | Required invalidation or fresh boundary |
| --- | --- | --- |
| Cold committed read | Actual bounded commit/tree/blob decode, exact bytes/OIDs and bundle | New/reopened owning invocation |
| Owning immutable operands | Decoded bundle and unchanged blob OIDs within actual lease/thread/lock | Ref, owner/generation, store identity, conflict, interruption, recovery or release |
| Current observation | Actual canonical ref, pending, owner credential and inbox | Before transaction or external mutable boundary; EX-local pure consumers share its subject |
| Proposed candidate | Actual validated immutable Git objects | Exact base/candidate/purpose required through CAS/cleanup; never replacement candidate |
| Immutable Worker inbox | Original no-replace envelope | Exact pending assignment/source/generation; acceptance checkpoint before exact cleanup |
| External-effect authority | Existing actual current policy/consent/Guard/dispatch contracts | Never inferred from Memory presence, recovery or a previous ALLOW |

## Current test disposition

The one active current inventory is
[CURRENT_CORE_TEST_INVENTORY.json](CURRENT_CORE_TEST_INVENTORY.json), executed by
the existing `scripts/qualify_m7.py` HonestResult/fixture-accounting runner. Its
source preflight requires a clean exact tracked commit and exact current method
collection. It is **D2 core only**, not complete M7 or final qualification.
The old M6 entry refuses current execution. The old runner source, inventories,
193/211/899 historical denominators, seals and accepted exceptions remain
source-attributed and are not resealed or deleted.

| Historical assertion class | D2 disposition/current requirement |
| --- | --- |
| Two-clone mirror push/fetch, remote divergence, linked M1 worktree/index | RETIRED; actual local CAS conflict and before/after-CAS process interruption replace them |
| v1→v2→v3 initialization/format upgrade | RETIRED; direct complete current initialization and unsupported-old-format refusal |
| Crafted remote tree / accounting fast-vs-native mirror parity | SUPERSEDED; actual malformed/corrupt/missing objects and one nonmutating reader |
| Owner, generation, immutable/stale/duplicate result, no duplicate terminal acceptance | Current real core controls; no migration/remote fallback |
| Owning reuse, confirmed transitions, stale/released view, writer exclusion/status | Current real core controls; actual ref/pending boundary replaces materialized-file dirtiness |
| Purpose-bound pending, original authority fence, no replacement candidate | Current core controls preserve exact policy/stage/subject; H3 semantic application NOTRUN/D3 |
| Guard reservation/deadline/STOP_UNSAFE and current execution wrapper | Current actual Guard/core control; complete role/product paths NOTRUN/D3/D4 |
| Native #85 effect receipts/accounting/predecessors and #86 object transfer | Existing semantic implementation retained with mechanical selectors; current lifecycle requalification NOTRUN/D3/D4 |
| Archive/H3, historical-engine, hidden-index/workspace-bound fixture limitations | Historical outcomes retained; no repair, adoption or passing claim in D2 |

No full M6/M7 suite, macro RUN/publication campaign, genuine Worker/pilot or live
GitHub product mutation is included. Synthetic Worker envelopes and independent
fixture attestations are explicitly synthetic.

### Refreshing the current inventory in an issue PR

After the test changes are in place, run this discovery-only command from the
repository root on both Python 3.11 and 3.12. Capture each lane's output in a
separate temporary file outside the checkout.

```bash
PYTHONPATH=scripts python -c 'import json; from qualify_m7 import discover_current; print(json.dumps(discover_current()[0], indent=2))'
```

Discovery refuses load errors, an empty suite and repeated IDs. Compare the lane
outputs byte for byte and investigate any difference at the loader or test
source. Compare the agreed sorted IDs with the tracked inventory and review every
addition and removal alongside the test diff. Replace the manifest with the
reviewed output in the same issue PR. The list limit is 1,065 entries. The archive change adds separate checks
for native links and aliases, invalid witnesses, historical diagnostics and
late recovery matches.
Each ID still has its own 512-character limit.

From the clean committed candidate, run the workflow's full qualifier in each
lane with fresh private evidence directories. CI reads the committed list and
requires exact discovery before executing any method. Review the manifest diff
and actual execution outcomes on the same revision.

## Independent development findings preserved

The first dirty development selection recorded 16 PASS / 2 ERROR; the errors were
new-fixture defects (a heads ref cannot hold a blob; Permit does not carry the
reservation deadline). A subsequent three-method fixture run recorded 2 PASS /
1 ERROR from a new CLI fixture assuming an absent `status` field in dry-run output.
Those original logs remain retained. Their correction did not change a product
expectation or any historical test seal.

An interim clean D2 candidate `dcc2d83` passed its 19-method core selection on
both supported interpreters, but independent source review found two actual
boundary gaps. Passing that selection was not treated as implementation approval:

- An original-purpose pre-CAS callback could remove the owner credential after its
  last check. An actual disposable reproduction returned success with local owner
  false and advanced the ref. The final path checks the original base-or-candidate
  owner after the last callback immediately before CAS, and again after the closing
  callback. New controls retain pending and reject at the actual commit/closing
  owner predicate; no Worker, Guard reservation or external effect is introduced.
- A refs-empty store with a `commondir` redirect was classified pristine before
  cold qualification. Reproduction using extracted exact `dcc2d83` source changed
  an owned disposable foreign bare configuration before failing. Physical common-
  directory/alternate redirection now refuses before initialization or controls
  creation. The final negative controls compare all original file bytes.

Cold store configuration also rejects positively identified partial-clone/promisor
settings before any object read, including pristine initialization. An actual
clean `0d3a7f5` reproduction showed three object reads despite an inherited promisor
key; it did not demonstrate a network fetch. The final boundary reads effective
Git configuration, including inherited/includes settings, after native initialization
and before objects. Explicit-file checking is limited to incomplete pristine setup. No transport
or live lazy-fetch experiment is needed or performed. Runtime budgets and external
product Git semantics remain unchanged. Existing post-callback product observation
position is preserved mechanically when its obsolete migration call is removed.

## Durability and remaining integration

Actual supported Git2.34.1/POSIX capability is exercised by real object construction,
expected-old ref update, file/directory fsync and process-interruption controls.
Object durability precedes pending; pending precedes CAS; ref sync precedes pending
cleanup. Auto-GC/maintenance are disabled. No newer Git fsync option or version
increase is assumed. These controls do not simulate power failure or prove physical
disk/controller persistence.

D3 requires a separate release for:

- `personal_enrollment`, `personal_storage` and CLI/skill enrollment plans: encode
  one namespace/store/control/inbox/private/ref and initialize the new core.
- `enrollment`, `operator_profile`, `operator_setup`, operator/Codex CLI: current
  signed profile layout and authenticated selectors. Old memory field encodings
  are not adopted; current factories fail closed pending integration.
- `personal_recovery`, `personal_episode`, `personal_history*`, `personal_archive`,
  `personal_read_frame`, adoption and track readers: current single-store H0→H1→H2→H3
  evidence, purpose-bound consent, ancestry and recovery projections. Mechanical
  checkpoint/path changes do not establish complete current-format qualification.
- Personal RUN, publication/product/REPORT/completion/NEXT and signed orchestration:
  consume the new enrollment/profile/history subject and requalify actual existing
  authority/accounting semantics. Product Git operations themselves remain present.
- Optional best-effort GitHub backup, off by default, solely at separately approved
  milestones; no remote backup code is implemented in D2.

D4 is final focused current-format integration/cost qualification after D3. Historical
F3 counts are reference evidence, not a D2 measured speedup or unchanged operation
count claim. Original 10/150/128 and narrower budgets are unchanged.
