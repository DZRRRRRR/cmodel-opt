# Exploration interfaces

The engine owns each run’s ledger, graph decoding, evaluation, selection and final audit. Its planner and provider can be replaced without giving them filesystem or evaluator access through the interface.

- planner.plan(context) returns a JSON object with recommended_parents and instructions. It may return other structured guidance.
- provider.get_provider(spec) returns an object with propose(request). A proposal request has context, plan, slots and response_schema. The provider returns {"candidates":[...]} and must supply one entry for each slot.
- Each entry has parent (original or an earlier cNNN), hypothesis, and exactly one of graph or edits. A graph is an entire task-native object. MATF edits are replace_node, patch_node, insert_node, remove_node and set_output. The request's response_schema describes fields. An edit operates on graph data, never an executable script.
- A task adapter supplies objective, baseline(), normalize(graph), evaluate(graph) and audit(graph, seed). Development results contain passes, exact, cost, error and diagnostics. Exact refers to measured samples. The audit may additionally return data summaries. It does not become search context.

Example context with graph payloads abbreviated

```json
{
  "task": "matf-arch",
  "objective": {"description": "Reduce full-architecture cost under frozen IQ", "selection": "exact-preferred"},
  "baseline": {"id": "original", "graph": {"version": 1, "nodes": [], "output": "out"},
    "evaluation": {"passes": true, "exact": true, "cost": 63847, "error": {"mae": 0, "p99": 0, "max": 0}}},
  "parents": [],
  "history": [{"id": "c004", "parent": "c002", "round": 2, "slot": 2, "status": "scored",
    "category": "quality_failed", "evaluation": {"passes": false, "exact": false, "cost": 20000,
      "error": {"mae": 1.2, "p99": 8, "max": 42}, "diagnostics": {"quality_failures": [
        {"measure": "pixel_vs_original_max", "observed": 42, "limit": 36}]}}}],
  "remaining": {"rounds": 1, "slots": 2}, "round": 3, "slots": 2
}
```

The actual request contains the original graph and targeted parent sources, including compiled integer node bodies and ordered input ports. Historical evidence is bounded, with priority given to the exact and bounded frontier and a recent repairable failure. The active round is fixed before the provider sees it. Failed and repeated candidates consume slots. Transport or provider failures leave the request pending with a finite automatic attempt count, and a human may complete that round with tell. For MATF, the objective includes graph-language rules, the resource proxy and limits, and observable quality semantics. A pre-scoring failure keeps its raw reason. Recognized layout and LLVM errors may include failure_guidance with the scoring stage, code, suggested repairs and relevant declared paths or suspected source locations. Recent invalid and error attempts remain in plan.evidence.selected_history even when their graphs are not proposed as next-round parents. The committed holdout runs after selection and is unavailable to planning.
