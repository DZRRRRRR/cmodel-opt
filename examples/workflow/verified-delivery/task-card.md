# Autonomous optimization task card

Protocol 68f98f1fcb07bd44d2588094d9bac9e75ae91d7b2345ece28842d0435a2f2737.
Provider local (131ac398645e85d4cdf9ae1a54e9b811cd91d9a5e8a725635ced95a016c89dd5).
Selection policy exact-preferred. Cost unit weighted_llvm_ir_proxy.
Budget 1 rounds × 1 slots per group. Total 1 slots.
IQ asset SHA-256 6b0b190a13b8ef02acba8b0fe2d8a571f086fd3fd0d59717828db33953de6e78. Quality asset SHA-256 acef2c15bcd349db900dffece73e1256e881c4416fc1f2d3a494640183490d9a.

- single-01 · released · baseline proxy 100

## Frozen numeric quality rules

- mae ≤ 1
- max ≤ 3
- p99 ≤ 2

Candidate edit scope: adapter-native-graph. Preserve the frozen input/output contract and IQ.
Prioritize cheaper sample-exact candidates, then quality-bounded candidates if no cheaper exact candidate exists.
Search may disclose source embedded in the original and candidate graphs and development evidence to the selected provider. Independent holdout data and secrets are outside the model request.
A group uses its frozen evaluation and selection rules for every slot. Transport is limited to three attempts per round, with no automatic provider switch.
Independent acceptance is after lock. A failed or interrupted audit restores the original according to the workflow protocol.

## Execution and traceability

Evaluator isolation `sandbox`, timeout 8 s per operation.
Only transient development failures may be retried once. Independent acceptance has a single attempt.
Process mode requires trusted local code. Sandbox mode requires an enforced OS backend.
Baseline graph SHA-256 `61608b7510a137b9a2e9709e3b9b3caebf12f6f5a840c9a45cd4fec58a481d9b`.
Strategy SHA-256 `9c311d05df02da994483a804ef6436c6dd08e1231f508e2dc18119bc7a212681`.
Evaluator SHA-256 `c48d8d0ccb0d4a871d61eca47b6123fd93b387b4fbdd31b6544db56b1b1f18dd`.
A sample-exact result concerns the measured inputs only. Physical area and RTL remain unverified.

## Frozen regression and coverage gates

Development 6 and independent acceptance 4 samples.
Required regression cases 1. Structured design required True.
Relative cost uncertainty limit 0.1.

## Software pilot admission

- Missing · real_project
- Met · isolated_evaluator
- Missing · restricted_provider
- Met · distinct_splits
- Missing · independent_holdout
- Met · sample_contract
- Met · numeric_quality_limits
- Missing · operator_semantics
- Met · structured_design
- Met · required_regressions
- Met · proxy_breakdown
- Met · cost_risk_bound

## Baseline scope

Representation point_kernel. Physical read evidence unavailable.
- equivalence_unproven
- rtl_and_physical_area_unmeasured
- source_reads_are_lexical
- reachability_uses_declared_edges
- physical_consumers_unavailable
- boundary_contract_unspecified
- state_contract_unspecified
- rounding_contract_unspecified
- saturation_contract_unspecified
