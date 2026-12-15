# ISP optimization workflow v1

This interface packages experiment setup, search, comparison, acceptance, and handoff. A local run keeps private working state for reproducibility. The shareable deliverable contains process evidence, metrics, and the decision. Candidate source, sample contents and model inputs are private working state.

## Project manifest

A human owner prepares a versioned UTF-8 JSON file. Relative asset paths are resolved against the manifest directory and refer to files, with the MATF preset as an explicit alternative.

~~~json
{
  "version": 1,
  "mode": "single",
  "intent": "smoke",
  "adapter": "trusted:adapter.py:create_adapter",
  "assets": {
    "original": "original.json",
    "iq": "iq.json",
    "train": "train.json",
    "development": "dev.json",
    "holdout": "holdout.py",
    "quality": "quality.json",
    "area_tool": "area.py"
  },
  "strategy": "released",
  "budget": {"rounds": 2, "batch": 1, "repeats": 1},
  "selection": "exact-preferred"
}
~~~

- Mode is **single** for one search per repeat or **comparison** for paired direct and system searches. In comparison, the configured strategy controls the system arm. The direct arm gets neutral results and no planner recommendations or system diagnostics.
- Intent is **smoke** for the scripted mechanics demonstration or **exploration** for human/AI experiment proposals. A smoke result demonstrates the protocol with a prewritten test adapter, not model-generated discovery.
- Strategies are **direct**, **released**, **planner-b**, and **planner-c**. Comparison requires a system strategy. B/C are MATF strategies registered when the benchmark planner files are present. Choosing them requires an explicit project field.
- **cheapest** considers passing lower-cost candidates. **exact-preferred** prefers passing lower-cost candidates that reproduced the development samples and requires observed exactness on independent acceptance if that track is selected. Deterministic ties use development MAE then submission ID.
- The three dataset roles declare each split explicitly. Synthetic datasets can share generator source with separate split rules. For a file-backed split, declare the actual asset or a verified inventory covering its contents. Blinding requires the adapter to keep held-out material unavailable during baseline, normalization, development evaluation and planning.
- The IQ and quality files declare the applicable operating limits and acceptance thresholds. An area-tool entry identifies the scorer configuration, implementation or executable. The adapter validates that the declared assets match what it uses. An optional asset path list named **dependencies** can cover additional implementation files or inputs. For an external tool the adapter identity also records the actual version/settings.
- The **matf-arch** adapter accepts the preset **matf-arch-v1** as the assets value. The preset resolves to repository files describing the original graph, IQ, frozen quality rules, independent scene generation and area proxy. The preset declares the fixed repository setup. Private CModel or data needs a trusted adapter implementing its own checked input/evaluation contract.
- Initialization hashes the manifest semantics, selected planner, adapter implementation and declared assets. The run stores experiment identity and baseline evidence. Mutating commands verify the frozen identity before use. Edit the project then initialize a fresh run for another strategy or independent repeat.

## Trusted adapter

A trusted adapter is a local Python module explicitly accepted with the initialization flag **--trust-local-adapter**. Python is loaded from the human-controlled declaration only, after file verification on subsequent invocations. It is ordinary trusted code with local process privileges. Its entry factory is:

~~~python
def create_adapter(config: dict, project_dir: pathlib.Path):
    ...  # Return an Engine-compatible task adapter.
~~~

Minimum adapter surface:

| Member | Contract |
| --- | --- |
| name | Stable task identifier |
| objective | JSON object describing the task, graph semantics, quality and resource rules available to the planner |
| identity() | Deterministic JSON identity for actual rule/data/tool dependencies, without fetching holdout inputs |
| baseline() | Return the normalized original graph and a passing, sample-exact development evaluation |
| normalize(graph) | Validate the object and return a canonical graph for hashing |
| evaluate(graph) | Compile or execute the validated representation and return development evaluation |
| audit(graph_or_none, seed) | Evaluate the lock on the independent sample, or the original if graph is None. Return the evaluation and independent sample count |

The public objective can use **audit_sample_unit** with **samples** or **frame_pairs**. MATF defaults to frame pairs and other adapters default to samples. The shared Engine historical **frame_pairs** key carries the count internally. The portable summary emits **sample_count** and **sample_unit**. For shareable resource breakdowns, use standard numeric **logic**, **routing**, **memory**, or **traffic** components. Task-specific counters may be supplied in private diagnostics.

Evaluation fields are **passes**, **exact**, positive **cost**, **error** (finite nonnegative **mae**, **p99**, **max**) and optional **diagnostics** following the existing exploration engine shape. Adapters can attach evidence that is safe to expose to their system planner. Audit-only data must stay in the audit return value. Models submit task-native graph objects or supported graph edits. The adapter must reject unsupported forms before compiling. A trusted graph/compiler adapter is required for each representation. The workflow does not turn arbitrary C into a safe or editable model.

## Commands and working state

All commands run from the repository checkout via **python3 -m ispopt.workflow**. Specify **--group GROUP** for group-scoped commands in a comparison or repeated run. A single group defaults to **single-01**. Comparison groups are **direct-01**, **system-01**, and so on with one-based repeats.

| Command | Effect |
| --- | --- |
| init RUN PROJECT [--trust-local-adapter] | Validate and freeze the project, prepare independent group ledgers and a shared holdout commitment |
| prepare RUN PROJECT --provider PROVIDER [--trust-local-adapter] [--format json\|markdown] | Freeze the autonomous task and provider identity, reproduce the baseline and show the task card without calling the provider |
| auto RUN [PROJECT --provider PROVIDER] [--trust-local-adapter] | Start or resume autonomous search, lock, independent audit and atomic portable delivery |
| status RUN | Show phase and group budgets |
| ask RUN [--group GROUP] | Obtain the persisted request for one pending round |
| tell RUN FILE [--group GROUP] | Submit one complete batch. Use a hyphen for stdin |
| run RUN --provider PROVIDER [--group GROUP] [--max-rounds N] | Advance one group with the explicitly selected existing provider |
| resume RUN [--group GROUP] | Resume evaluation of a batch accepted before interruption |
| lock RUN | Verify every group exhausted the same predeclared budget, then lock exactly one result per group |
| audit RUN | After every lock is complete, share the private experiment seed with the group evaluators. Reopen verified prior decisions without re-evaluation |
| report RUN [--format json\|markdown] | Render the sanitized process summary without calling an evaluator |
| export RUN OUTPUT | Create a sanitized portable process package |

Internally the workflow wraps the existing **Engine**. Each group has its own proposal ledger, development history and selected graph. Group proposals never include other groups' history. Direct requests retain the common task, public original, available parent graphs and neutral measurements, with the same candidate schema and budgets. An external provider starts only after explicit selection and has the same submitted round interface as the manual route. For a model comparison, supply separate model contexts per group and keep provider/model settings equivalent. The workflow equalizes candidate slots rather than inference token counts. Malformed submitted, failed and duplicate candidates consume slots. Transport failures leave the round pending.

For autonomous tasks, **auto** is the launch confirmation. The prepared provider and runtime are frozen for search. Non-direct groups receive recorded autonomous guidance. New runs bind accepted batches to ledger slots before locking. Three transport attempts per round are allowed. Exhaustion or identity conflicts block the run rather than changing providers or accepting a manual batch. Read-only **status**, **report**, and **export** remain available. A verified existing delivery can be reopened without model calls or a second audit. [Autonomous operation and recovery](../../docs/autonomous-workflow.md)

A project-level lock serializes phase transitions. Lock preflight verifies all groups before switching the experiment out of search. Only the auditor needs the root seed. Child ledgers receive the shared commitment during setup. Their provisional per-child seeds are removed before the experiment becomes visible. The wrapper stages the shared seed for a child only after the experiment-wide lock and removes it after audit work. Interrupted staging is reconciled before resuming. Search-phase child directories contain no seed file usable by the legacy single-run audit. The same experiment seed produces the same audit draw across groups when the adapter implements that contract. The audit uses each unique lock selected before the seed opens. Failed or interrupted acceptance falls back to the original according to Engine policy. The workflow closes search once locking begins. A fresh init creates an independent seed and fresh ledgers. Owners control the local filesystem and trusted code. File permissions and phase gates do not emulate a separately managed auditor or sandbox local programs.

## Review interface

The orchestrator calls **review.summarize(experiment, groups)** followed by **review.markdown(summary)** or **review.export(summary, output)**. Experiment includes **mode**, **intent**, adapter kind (**matf-arch** or **local**), **selection**, **budget**, **phase** (**search**, **locked**, or **audited**), and **protocol_hash**. Each group has **id**, **arm**, **repeat**, **strategy**, and the **Engine.report()** object. Review uses an explicit allowlist of output fields, so intermediate or complete raw audit data is never serialized automatically. Output must exclude sample contents, inputs and paths, candidate source, proposal and model-response text, hidden values and credentials. A copy of an internal ledger does not qualify as the portable package.

**acceptance.status** remains the historical execution phase. **acceptance.outcome** is the review decision, with values **passed**, **failed**, **execution_error**, **interrupted**, or **unverified**. A recognized failure or contradictory measurement can produce **failed** even when execution status is **complete** and the original is the recorded retained version. **reason_code** is a fixed code, translated to report prose without including raw exceptions. **retained** reports the ledger identity. Effective **cost** and **saving_pct** require a verified success or a recorded candidate-to-original fallback at the baseline cost. Only those dispositions enter paired comparisons. Each acceptance uses only its own sample count.

Each repeat in a paired comparison requires equal valid holdout commitments, positive equal baseline costs, identical sample units and equal valid sample counts. A verified execution-failure or interruption fallback may contribute its protocol-defined zero savings without a sample count. **fallback_sources** records which arm used that exception and its reason code. Unmatched repeats appear in **unpaired** with a fixed **reason_code**. The report publishes overall means only when every declared repeat is comparable.

The first two checkout examples are planned at **examples/workflow/project.json** for the offline non-MATF demonstration and **examples/workflow/matf-arch.json** for the public MATF task. The offline example uses a local prewritten proposal adapter. Real model calls are opt-in through the existing provider options.
