# Local M3 observation and execution — Issue #78

One local coordinator stage constructs one typed `Plan` using its actual closed
`RepositorySnapshot`. This changes neither public policy semantics nor the
authority, consent, role, schema, storage or finite-budget contracts. A plan is
an exact proposed action, never an enduring ALLOW.

## Removed call chains

On accepted #79, `PersonalCoordinator.provider()` inspects the repository to
interpret its committed documents. Its caller immediately calls `plan()`,
which inspects the same repository again. A local Git effect then calls
`decide()` and reconstructs a third plan before saving its private intent;
`GitExecutionPort.submit()` independently calls `decide()` for the fourth
inspection. Worker authorization and worktree preparation have three such
inspections. Pre-PR validation additionally has its existing independent entry
and closing request/decision observations. Adoption has its distinct under-lock
copy fence. These are conditional source paths, not inferred runtime counts.

The local factory now accepts the exact `Request`, uses the existing `_snapshot`
operand to build its initial plan and returns `(provider, plan)`, like existing
personal external providers. Its task uses the same observed source ref and
one synchronized owning M1 observation for the task and registered requirement.
The original `_get()` matcher replaces an adjacent `_snapshot()` retrieval;
the synchronized-state check and actual task lookup remain. No result survives
the factory call as a cached authority grant.

For local Git effects only, the immediate stage decision uses existing
`_decide()` with that freshly built plan and **fresh actual safety**. This
preserves current M1/Guard/permit/deadline evaluation after proof issuance,
complete plan comparison and real operation-proof authentication. It removes
only an adjacent repository/plan reconstruction before private PREPARED intent.
The actual execution port still calls public `decide()` independently.

Noncandidate base-personal project validation uses the same existing pure
decision branch as Product authority. Each `request()` still constructs an
actual fresh plan, refreshes safety and authenticates exact operation/policy
evidence. The immediately adjacent second plan is removed; independent request
calls at query entry, closing, reobservation and before trigger dispatch remain.
Borrowed `_plan` admission remains Product-only with its original exact owning
Budget/provider/task conditions. Signed, custom-authority and candidate callers
retain public `decide()`. No earlier request or positive verdict is carried into
a subsequent boundary.

`PersonalAuthority.authorize()` no longer calls `validate_operation()` directly
and then repeats it through `_proof()`. `_proof()` still calls the same full
semantic validator before writing the content-addressed operation evidence.
`verify()` still authenticates the actual retained bytes, subject, principal,
consent, generation and current typed evidence. Required source, operation,
independent progress and project-check receipts remain durable. There is no
memoized verification result or second verifier.

## Observation and authority boundaries

| Boundary | Reused immutable operands | Actual observations retained |
|---|---|---|
| Local factory | Closed snapshot for source claims, task ref and initial plan; one actual M1 task/requirement subject | Actual repository inspection, committed governance inventory, current consent, independent original review, current M1 and reserved safety. |
| Immediate local Git decision | Exact factory plan and its persisted operation evidence | Fresh safety after issuance, actual proof authentication, M1 owner/context, original M2 token/sequence/deadline; no saved ALLOW. |
| Git port submission | Exact action and plan operands | Public `decide()` freshly observes repository/policy/source/index/worktree/refs and safety, reauthenticates authority; exact payload/ref/expected-old checks, actual author, physical administration and native Git checks. |
| Worker admission | Initial factory snapshot only | Public `decide()` after proof work, role/request/source/deadline/containment and actual independent evidence; original durable assignment/permit and no uncertain redispatch. |
| Worktree creation | Initial factory snapshot only | Separate public decision under original reservation, exact destination and private one-use worktree intent, physical Git bindings and subsequent observed administration. |
| Retained-candidate adoption | Initial factory snapshot only | Both existing public decisions remain, including the second under the canonical lock, exact candidate bytes/preimage and final copy fences; source stays unaccepted. |
| Project checks | Initial factory snapshot for exact check-policy evidence | Existing targeted native admission, real `ProjectValidation` request/decision and independent closing observation; actual CI/provenance and current source/policy/Guard checks. |
| Publication/product/REPORT | None introduced by #78 | Existing independent external authority, current native facts, exact CAS, #85 acknowledgment/observation/accounting, predecessor gates and uncertain-effect recovery remain unchanged. |

`ReservedSafety.observe()` retains its closing M1 observation: authenticating a
stored independent approval can execute an authority callback between its first
and closing reads. These are not an adjacent pure lookup. Public/signed
`PolicyProvider.decide()`, `ReservedSafety` and the generic Git execution port
retain their original late-boundary semantics. The generic Git policy adapter's
document parser is shared without changing its default behavior. Project validation preserves its independent
request boundaries and its public signed/custom/candidate decision paths.

Any subsequent source/policy/checkpoint/reservation/owner transition or new
operation reconstructs the appropriate actual subject. Restart, recovery,
release, interruption and uncertainty cannot reuse an earlier positive decision.
No cache, persisted authority record, ledger, controller, policy implementation,
request predictor or timeout increase is introduced. Limits remain 10/150/128
with all narrower original consent, Worker and Guard bounds.

## Focused evidence

The additive `test_local_policy_observation` controls use real local Git and
actual personal/M1/M2/authority predicates. Only stopped independent Worker
results and external HTTP are disclosed synthetic seams. Forwarding wrappers
count calls or inject specific changes before invoking the actual late boundary;
they do not replace its authority predicate. Matching RUN/fresh/publication
procedures retain accepted #79 workload bodies and original effects/checkpoints.

The private frozen overlay records inspections, plans, decisions, proof APIs,
validation, owning observations and native Git separately. Proof issuance calls
are not distinct file writes. Verification FALSE is not success. Transaction
manager construction timing is not transaction-body timing. Nested inclusive
spans overlap and are never added. Single matched wall/CPU samples include
instrumentation overhead and are neither a distribution nor pilot speedup or
token usage. Existing inventories/seals and historical nonpasses are unchanged.

Exact source, fresh/retained outcomes, measured counts, environment attribution,
complexity and independent review are reported in Issue #78. Inherited H3,
hidden-index-flag and workspace-bound limitations remain outside this scope.
Full qualification, genuine Codex/pilot, installation and merge remain NOTRUN.

## Residual correction: one original judgment per source observation

The exact base `PersonalAuthority` qualifies the original independent scope
judgment once within each local source observation. Initial proof creation and
inspection consume that actual original row and canonical subject. Each later
public inspection independently qualifies anew. Every source still has its own
protected receipt, digest, purpose, subject, governance interpretation and
precedence check, using the same `_verify()` and `_validate()` implementation.
Product and signed/custom authorities retain their default verification path.

The private verifier belongs only to the active call, exact provider, snapshot,
source receipts and owning process/thread identity. The policy core rejects
arbitrary callables and foreign or closed source callbacks. Its implementation
identity is checked against the source-owned closure; this is an internal
trusted-controller type/provenance check, not a signature or a new authority.
No verifier is installed on the provider or stored for another operation.
The stage closes with actual canonical equality, current original pointer and
record metadata, current Worker accounting and consent checks after callbacks.
Interrupted, changed or released subjects cannot reuse it. These are immutable
qualified operands, never a remembered positive decision.

Reuse additionally binds the actual existing M1 owning-view object and its
transaction/lock identities. Releasing and reopening an invocation cannot retain
the old qualification even if checkpoint bytes and owner are identical. Cold
callers without an owning view keep the original fresh per-proof path.

Operation evidence consumes its actual `live()` subject instead of calling
`live()` recursively. The shared operation validator still authenticates the
original judgment and obtains an actual closing canonical observation after
that callback. A supplied stale or foreign subject refuses; source, author,
branch, scope, commit and independent candidate checks remain in that validator.
The actual port and Worker launch keep their separate late public decision.

The local factory supplies only an explicit configuration selection seed. Each
adapter inspection performs actual `Config.discover()` once, including selected
fetch/push endpoints. Local policy documents are projected from the same full
bounded committed governance observation at that inspection's exact HEAD.
This retains the complete path inventory, object IDs, bytes, UTF-8 and size
bounds, and strict regular-file modes. Added governance cannot hide behind the
previously selected paths. No committed-tree or blob cache crosses inspections.
Generic profile, contract and injected-document parsing remains unchanged;
the unbound preparation adapter retains that default parser.

A fresh same-root local effect may share the actual typed Config and canonical
checkout header with the immediately following policy inspection. Default/file
identity is validated before the personal identity override. The shared inspection
body still reads governance at that captured HEAD and closes HEAD/ref/index.
Physical execution-port binding precedes authority callbacks. No entry tuple is
stored or reused by the late public inspection, an existing-effect recovery, an
accounting episode, a different-root action, or a custom coordinator override.
The ordinary closing source stage compares its complete actual canonical subject,
current consent/window, original record pointer and the existing Worker-scope
identity. An inactive ordinary original Guard has no independent clock predicate;
its duplicate accounting projection is removed. Accounting continuation children
retain their separate historical activation/accounting callback.

Non-original same-root Worker admission also shares these entry operands when
the observer is exactly CodexExecRuntime.observe: that native function only reads
receipts/process identity. Actual stop/inventory fencing and late public decide
remain. Original Reviewer, different roots, historical/no-owning and custom
observers retain their original qualification. See LOCAL_POLICY_RESIDUAL_AUDIT.md
for actual native regression, complete Git attribution and explicit provenance.
