# Issue #83 — first bounded test-only correction cycle

Binding [operator diagnosis and correction design](https://github.com/oduwan/adp_codex/issues/83#issuecomment-7345359739)
and [finite authority](https://github.com/oduwan/adp_codex/issues/83#issuecomment-7338097281).
Starting delivery HEAD941554f69136d174c168ce30cbcd3f1c7fb0dd29 and product
e510df074dc8093e1ff122268d5452620e59c53c were verified clean.

Actual operator jobs01–04 passed; job05 FAILed at the original assertion selecting
the first Product record from records(). All five have authentic selected-suite,
stdout-hash-bound1200s supervisor return/stop/reap evidence. None is a timeout or
the historical lost-tool UNKNOWN. Original artifacts remain unchanged.

| Job | Python | Actual selected outcome | Supervisor seconds | GNU time real/user/sys seconds |
|---|---|---|---:|---|
|01 interrupted NEXT |3.11.10 |PASS/rc0 |329.411609 |352.14/49.14/20.59 |
|02 interrupted NEXT |3.12.16 |PASS/rc0 |323.841157 |337.03/46.69/18.70 |
|03 CI-failure correction |3.11.10 |PASS/rc0 |338.274854 |356.92/48.32/20.33 |
|04 CI-failure correction |3.12.16 |PASS/rc0 |340.857255 |357.35/49.74/18.87 |
|05 Product-rejection correction |3.11.10 |FAIL/rc1 |252.781831 |267.32/37.06/14.14 |

Actual test source for those five jobs is8beb305052838e6e3833b2a007c9d69aa6e0f452,
with unchanged producte510df0. Every suite selects exactly one unchanged inventory
ID and has no fixture failures. The four PASSes retain original source/dependency
attribution; no new execution is substituted. Job05 unittest elapsed251.587s is
an incomplete lifecycle prefix, not a comparable full correction performance.
GNU time process-tree resources and supervisor elapsed have different regions;
no difference is assigned to an unmeasured cause or live speedup.

## Confirmed test defect and narrow correction

PersonalWorkers._rows reads sorted filenames, save names files by request.id,
and execute uses random token_hex IDs. records() has no chronological ordering
contract. The test callback correctly rejects the first actually dispatched
Product request; its old next(product record) selector can instead choose the
later PASS record. Job05 actually observed PASS != FAIL at that selector after
PRODUCT_REVIEWED/nine accounted distinct Workers/two Product dispatches/new source/
same PR/corrected CI assertions passed. No different product defect is established.

The original temporary fixture was cleaned up. Its two Product request IDs/order
and per-ID verdicts were not retained in the available stdout. CI review_binding
values are digests, not recoverable Worker IDs. Do not invent historical identities
or qualify final premerge/acceptance from this failed prefix. The source explanation
is independently established; it is not reconstructed historical per-ID telemetry.

The correction filters the existing chronological self.requests list for Product
purpose and retrieves those exact IDs from the already authenticated workers
inventory. It requires exactly two distinct Product requests and records, original
first FAIL/approved=False/empty criteria on the earlier revision, second
PASS/approved=True/criteria=[product] on the corrected revision, observation request
identity and row.review equal to the second actual request ID. It never searches
for some FAIL, sorts IDs/timestamps, changes product ordering or adds a verifier.

Existing stage-evidence capture records actual Product dispatch IDs/revisions/
results only on the Product-rejection branch, after the operation unwinds and
before post-operation assertions/fixture cleanup. The corrected selection also
prints original/corrected source and actual final review binding before its checks.
No timed dispatch, authority, result, reservation or independent judgment changes.
All original material assertions remain. The CI-failure branch does not execute
the new selector or diagnostics; its completed PASS evidence remains applicable.

## Allowance and operator continuation

**First additional test-only cycle consumed:1/2 used,1 remaining TOTAL.**
This consumes the authorized correction cycle; its single fresh replacement
execution is pending, not credited PASS. No allowance reset or automatic retry.
Further concrete test-only defects need the original independent diagnosis/review
rules; possible product defect, unresolved cause, real budget/authority/recovery
failure, material property change or exhaustion requires HOLD.

Do not rerun original one-shot wrapper or jobs01–04. Preserve original job05 FAIL.
The continuation must start with a fresh05b Product-rejection3.11 invocation using
the exact reviewed corrected source, then original06 Product-rejection3.12,
07 ordinary3.11,08 ordinary3.12, then09–14 frozen comparison profiles. Positive NEXT
methods are retained and excluded. Every invocation keeps its own1200s supervisor;
the next starts only after actual terminal PASS and confirmed stop/reap evidence.
Original output, suite, receipt, timestamps and real/user/sys artifacts remain.

Product, qualification inventory/seals, original roles/grants,5000ms CI,10/150/128,
M2 thresholds/counters and deadlines are unchanged. Frozen matched procedure is
unchanged. No long test/profile is executed through the Codex tool in this cycle.
All remaining outcomes are NOTRUN until the stable operator terminal executes
the reviewed continuation. Historical FAIL/ERROR/TIMEOUT/NOTRUN/UNKNOWN and the
documented3.12 direct-case limitation remain. Final handback provides exact source
identities, continuation command, retained evidence and independent review.

No product changes/optimization, new diagnostic framework, full inventory/full58,
genuine pilot, old-state recovery, installation, newPR, integration merge, #83
closure or84. Keep PR62 Draft; D3 acceptance remains pending.

## Reviewed continuation source and preparation

Corrected test source is commit `4bc053c110c769eb0057084ccbaa4166b84df3eb`,
tree `90561d8d8eb8ffae9992359a248ea09b3be46097`, unchanged product
`e510df074dc8093e1ff122268d5452620e59c53c`. The later delivery commit adds only
this continuation documentation and wrapper; it does not change the pinned test
or product. The exact final delivery identity and independent reviews are bound
in the Issue83 handback, without a self-referential source seal.

The new [continuation wrapper](run_issue83_cycle1.sh) uses a clean independent
clone at `/root/work/adp_codex/private-issue83-cycle1/source-4bc053c`, detached
at the corrected commit, with no remotes, alternates, shared Git administration
or shared object-file inodes. The old source clone, original wrapper and all
original jobs remain unchanged. The new job05b directory and jobs06–14 do not
exist yet; each exclusive mkdir refuses reuse of an existing invocation.

Run once in the original stable operator foreground terminal:

```bash
/usr/bin/bash /root/work/adp_codex/issue-57-historical-cutover/docs/operations/run_issue83_cycle1.sh
```

Wrapper SHA256: `b68fcb0e42f6cc477119578639201b84eeb60a1eea3b31d5ed1a65646b93459a`.
Its run_case function is byte-identical to the original reviewed wrapper. It
keeps clean per-job HOME/TMP/XDG, exact argv, stdout/unittest/suite/stop receipts,
UTC timestamps and GNU time, validates each original terminal result and
wait/reap before advancing, and stops on any nonpass. Every invocation has its
own 1200 seconds. The frozen matched procedure and historical ed3 comparison
source are unchanged. No retry, repair, runtime limit or qualification framework
is added. Cases are exactly05b,06,07,08,09,10,11,12,13,14 in the original order.

Fresh checks here are Bash syntax, Python AST parsing, exact source/product and
tool pins, clean/disjoint clone checks and execution of only the read-only
wrapper prefix ending before run_case. No qualifier selection or measurement
has executed. No new method IDs, original inventories, denominators or seals
change. Net product code is zero; the test diff is23 added lines/one deleted,
plus this operations documentation and a133-line fixed continuation script.

## Original evidence and retained applicability

Original artifact root is `/root/work/adp_codex/private-issue83-sequential/jobs`.
The audit hashes all60 original regular files and five lossless derived record
extracts. Manifest SHA256:
`b54117fc0a6c361e9fa6ffd82b4fc50d864aa1fdc4ba0d1fda9181f9daeda3a1`.
All65 entries were rechecked unchanged after preparation. These are selected
one-method PASS results, not full-suite PASS: each original92-method inventory
retains91 NOTRUN and its conservative aggregate FAIL disposition.

Jobs01/02 retain actual interrupted NEXT/recovery and no automatic retry.
Their intentional interrupted operation root ERROR is distinct from the final
selected-method PASS. Jobs03/04 retain actual post-PR CI-failure correction,
eight accounted independent contexts, final qualified premerge CI PASS,
four consumed CI observations, CI counters failures/stalls1/1, one MERGE,
explicit accepted completion, REPORT and terminal original. The original source
and lane attribution remains8beb305/e510df0; product, shared fixtures,
interrupted NEXT method and the CI-failure branch are unchanged here.
The new selector and diagnostic projection execute only on reject_product=True.

The historical job05 FAIL remains terminal and unchanged. Its two qualified CI
PASS observations and reached PRODUCT_REVIEWED prefix do not qualify the
unreached premerge/MERGE/accepted-completion tail. Historical Product IDs are
NOT_RETAINED. Replacement05b,06–14 and final current4/4 comparisons are NOTRUN.
No new actual model execution, token/turn savings or comparable full-lifecycle
performance result is claimed.

Private allowance ledger is
`/root/work/adp_codex/private-issue83-cycle1/ADDITIONAL_REPAIR_ALLOWANCE_CYCLE1.json`,
SHA256 `717919cc546d1bd56ab3506761bac12157711615dd89c466fb1f33cbabc2ebe2`.
It binds the original job05 FAIL, corrected exact source and pending fresh05b.
Allocation is1/2 used and1 remaining TOTAL; no historical0/2 record is rewritten.
Disposition: **HOLD / reviewed correction ready for operator continuation**.
Only actual remaining D3 qualification can establish REVIEW_READY.
