# Issue #76 clean-cutover qualification disposition

The sole active current-contract runner is `scripts/qualify_m7.py` with the fixed
`docs/operations/CURRENT_CORE_TEST_INVENTORY.json` and actual `tests_core`
collection. It retains clean exact-HEAD/source, tracked inventory and exact method
identity checks plus the existing HonestResult and fixture accounting machinery.
Its D2 core-only result is not full M7, M6 or product qualification.

The closed `qualify_m6.py` entry refuses current execution explicitly. Its original
implementation is preserved at `2627d57`. The historical 193 baseline, 211 core,
899 M7 inventories, original fixture seals, explicitly approved #68 discovery and
#75 Guard exceptions, and every previous outcome remain unchanged/source-attributed.
No current seal is derived to rewrite historical acceptance. Historical tests are
not deleted to obtain a new denominator. Mirror, worktree and migration-specific
assertions are RETIRED/SUPERSEDED; genuine functional behavior remains mandatory
and is either covered by current D2 controls or explicitly NOTRUN pending D3/D4.
See the [disposition table](../operations/SINGLE_CANONICAL_M1_D2.md).

---

The following maintenance record describes the historical closed qualifiers.
It does not impose their retired storage topology on the current clean cutover.

# Issue #68 — scoped qualifier and fixture maintenance

The operator accepted #67's two product fixes at `eb24548a6ce1c606c3fdf74b045c0d27ca339ba9`
and explicitly admitted #68 without repeating the expensive REPORT prerequisites.
The product subtree remains `2a685de734ebf7678bedbaa854e290b885dc2e63`.
This maintenance changes tests and qualification metadata/scripts only.

## Original and current inventories

- The original M1–M5 denominator remains **193**, with the original inventory
  and immutable M6 plan unchanged.
- Accepted M1–M6 qualification historically reported **210** methods. Its report
  remains historical. The current core inventory is **211** after the already
  approved five-line additive discovery regression.
- The previously listed M7 inventory contains **566** unique IDs. The D4 source
  actually contained **606** methods; the 40 omitted D4 IDs are now explicit.
  Five #67 phase tests and four narrow qualifier tests bring the current M7
  inventory to **615**. The new [additive inventory](../operations/D4_REMEDIATION_TEST_INVENTORY.json)
  supplies exactly the 49 formerly unlisted IDs. All 566 prior IDs remain.

The #68 `tests/test_discovery_github.py` seal amendment remains: original blob
`a9f39bebac1f171835068b46f6a00f9041d6cf9c` becomes the already accepted blob
`8668c94be92edec6f2c1e5e4792a4dfabb5c3521`. The entire original file survives
byte-for-byte around the one added test. Both qualifiers use the same explicit
pin; an unrecognized original blob or any other current blob refuses. Outside
this pin and the exact #75 exception below, every original test/fixture keeps
its original seal. No seal is computed from arbitrary current source to accept it.

## Exact Guard fixture amendment (#75)

The operator explicitly approved the exception proposed in the
[#75 handback](https://github.com/oduwan/adp_codex/issues/75#issuecomment-7253012266).
Only `tests/test_guard.py` gains a second fixed amendment: original blob
`32df2f5805c7980e702be83bae97fc16dd6379a3` must match before accepting replacement
`7410e590ba3abdb6ea9553457f7686f5803ab210`. It adds the observation alias,
transaction interface using the existing canonical lock, and necessary imports.
All 18 original methods, assertions and remaining module AST are unchanged.

Both closed qualifiers use the same `verify_test_sources` function. An unknown
original Guard blob, any other current blob (including the old unadapted blob),
or a changed unamended fixture refuses. The discovery exception above and every
other original seal remain strict. Original inventories, IDs, denominators,
historical outcomes and the product subtree are not changed by this amendment.
The two earlier seal-refusal ERRORs stay historical ERRORs; this approval does
not retroactively turn them into PASS.

Focused controls check both accepted bases, invalid original pins, all original
paths and exact preflight inventories. Preflight enumerates tests without running
the closed suites. Unchanged reviewed #75 evidence is reused by exact dependency
attribution; only missing Guard-method evidence is executed narrowly. Existing
archive/H3 and historical fixture errors remain unqualified. No full #58, pilot,
installation, authority change, merge or later backlog is released.

## Scoped repaired tests

The six existing method identities are retained. Handoff tests assert actual
acceptance/refusal and no source/index/config writes, rather than comparing an
implicit `None` return. The surviving literal historical-consent decoder rejects
an altered original engine; current handoff rejects changed source and physical
administration. These unit boundaries do not claim a complete cold-H3 replay.
Continuous malicious same-UID local-history interference is outside the accepted
trusted-worktree model, not a passing security control.

The remaining repairs supply the actual `_observed` keyword interface, immutable
repository identity and well-formed native metadata. Malformed/partial/unstable
metadata still refuses. The legacy-cap fixture reaches its actual first read
and executes the unchanged original 5/45/128 assertions, even with wider selected
configuration. No real grant, deadline, budget or product code is changed.

## Pre-execution checks are not qualification PASS

`qualify_m6.preflight()` and `qualify_m7.preflight(paths)` expose their existing
source/inventory checks without running the discovered suites. Their ordinary
CLI entry points still execute full qualification and are **not authorized** by
#68. Focused harness tests call only preflight and install a runner refusal in
the positive check. Negative controls reject changed seals, dirty source,
missing/duplicate/foreign IDs, and denominator/scenario/plan-hash drift.

Discovery enumerates methods; it does not execute them. Neither the 211 core
methods nor the 615 M7 methods receive a new PASS from enumeration. Full CI and
#58 stay paused. All previous nonPASS results, including the pre-REPORT CI UNKNOWN
and publication-budget failures, remain preserved. REPORT recovery is deferred
to #70 by the operator; #69/#70 and pilot execution are not part of this change.

## Issue #78 additive inventory reconciliation

The residual #78 baseline listed 834 unique M7 method IDs in 47 inventories,
while actual collection contained 853. The omitted 19 local-policy observation
methods are registered in `LOCAL_POLICY_OBSERVATION_TEST_INVENTORY.json`.
The directly affected residual controls add eight source-stage methods and ten
document/configuration methods in their own additive inventories. The current
union is 871 unique M7 IDs in 50 inventories; the core remains 211, including
all original 193 IDs. Enumeration is not execution or qualification of that union.

All 834 previously registered IDs and inventory bytes remain unchanged. No
original fixture/test seal, accepted exception, plan, historical denominator or
outcome is resealed or replaced. Both closed source/inventory preflights run
without executing their full suites. The original missing-inventory refusal is
retained separately from the corrected preflight disposition.

## Issue #78 F4 runtime closure

Eleven focused methods in `SOURCE_RUNTIME_CLOSING_TEST_INVENTORY.json` exercise the
actual source stage with protected synthetic runtime/stop files. The existing
871 M7 IDs/50 inventory bytes remain unchanged; the additive union is882 M7 IDs
in51 inventories. Core remains211. Original seals and their fixed approved
exceptions are unchanged. Both closed preflights enumerate only; suites NOTRUN.
The pre-fix ALLOW-after-receipt-drift and pre-fix closing-cost assertion failures
remain original FAIL results, never reclassified as current PASS.

## Issue76 D3 current-format integration

D3 extends the existing exact `CURRENT_CORE_TEST_INVENTORY.json` with current
personal/signed enrollment, purpose-bound archive/episode recovery, local role
and original-effect integration, and optional backup controls. This does not
re-enroll the historical mirror-era inventories or change their outcomes/seals.
The existing active runner supports an exact `--test` selection; all unexecuted
current inventory methods remain NOTRUN in that fresh report. Separately retained
D2 evidence requires exact method/dependency attribution. There is no invented
PASS for unexecuted D3/D4 paths and no automatic re-sealing from current source.
Historical qualifier retirement and the approved exact fixture exceptions remain
unchanged. D4 and full #58 remain NOT_RELEASED.

## Issue #81 current-format extension

The existing active inventory retains all 60 accepted IDs and adds twelve
role-context controls, for 72 current methods. The existing runner's descriptive
scope label becomes `CURRENT_FORMAT_FOCUSED` rather than the historical Issue76
label; selection, inventory/source checks, outcome accounting and bounds are
unchanged. Unselected methods stay NOTRUN in each fresh report. Source-attributed
retained evidence remains separate, including every historical nonpass. No old
fixture seal, method identity or historical inventory is regenerated.

## Issue #82 option B current-format extension

All 72 accepted current IDs remain. Four additive Product-context controls bring
the active inventory to 76. Only directly affected selections execute; all other
methods remain NOTRUN in each fresh report. The existing actual failed-CI
correction assertion body is retained by one current-format method, with only
the obsolete public-message regex replaced by strict typed reason/subreason and
no-new-Worker/canonical-change assertions. The sealed historical test and its
original FAIL results remain unchanged; the finite shared allowance is unchanged. Historical inventories,
seals, source-attributed receipts and nonpasses are not rewritten. Current
prospective personal prompts use version 4; old version 3 inputs remain evidence
at their original source, not a migration or compatibility execution path.

## Issue #83 foreground and prospective capacity

All original76 current IDs remain. Six additive foreground/lease properties and
one prospective-capacity property bring the active inventory to83. D2a was
independently reviewed at b97a395 with original2/3 allowances; its scoped evidence
and every earlier ERROR/FAIL remain source-attributed. D2b separately issues4/4
only in new ordinary plans, preserves protected old2/3 contracts without
normalization, and retains signed/episode/M2 limits. The existing current-format
manual failed-CI correction method creates a fresh grant: its formerly expected
Product-budget refusal becomes Product success under the explicitly approved4/4
policy. Earlier source/CI/counter/one-PR assertions remain. The original2/3
negative and every historical nonpass stay at their original source; they are
not reclassified as new-policy completion evidence. New controlled full
correction, terminal/NEXT and late-boundary evidence is separately required by
D3. Focused runner reports unselected methods NOTRUN; no complete suite is implied.

D3 adds two actual automatic-correction methods, bringing the active inventory
to85 with the original76-ID prefix intact. The CI-failure case on Python3.11
and Product-rejection case on Python3.12 both remain ERROR: the unchanged CI
Guard reaches its third stall in mandatory premerge accounting. Their reached
assertions are not whole-method PASS. Remaining runtime selections stop for the
operator's M2 accounting-contract disposition; they remain NOTRUN. No qualifier
threshold, fixture seal or original outcome is weakened or regenerated.

## Issue #83 F1/F2 repair and remaining D3

The exact active current-format inventory is90: all85 previous IDs remain as a
prefix, followed by four CI-stage properties and one foreground-window/status
property. Existing qualifier/source preflights remain the only mechanism; no
original seal or historical inventory is regenerated. All unselected methods
remain NOTRUN.

Four F1 control methods passed on each supported interpreter at source5b/401,
with exact unchanged-dependency retention to767. The3.12 matrix's intended
unqualified-PASS case actually returned UNKNOWN/False; its whole-method PASS is
not fresh proof of PASS/False. The actual3.11 predicate and identical selector
support explicitly scoped retention. The first2793 fixture ERROR and all old
nonpasses remain. Both actual late-window/concurrent-status methods passed.

The ordinary3.11 method at767 remains ERROR at foreground NEXT after actual
merge/accepted completion/REPORT and explicit native-base synchronization.
Reached manual-MERGE and qualified premerge-CI assertions are retained facts,
not whole-method PASS. New correction runs, ordinary3.12 and new matched
measurements stopped NOTRUN for operator disposition; no further product repair
or full qualification is implied. See the [repair report](../operations/PERSONAL_ADVANCE_REPAIR_QUALIFICATION.md).
