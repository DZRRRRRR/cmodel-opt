# ISP optimization workflow 4.1 · project v1 · delivery v2

This interface packages experiment setup, search, comparison, acceptance, and handoff. A local run keeps private working state for reproducibility. The shareable deliverable contains process evidence, metrics, and the decision. Candidate source, sample contents and model inputs are private working state.

The project manifest remains at version 1. The autonomous journal uses revision 3. A completed v1 delivery remains readable by the offline verifier. In-flight runs must use the version and environment that prepared them. A change of provider, runtime, scoring policy or frozen asset calls for a new run.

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
- Strategies are **direct**, **released**, **research**, **planner-b**, and **planner-c**. Comparison requires a system strategy. B/C are MATF strategies registered when the benchmark planner files are present. The default examples retain **released**. Select [research](../../docs/algorithm-research.md) explicitly before initialization to attach source mathematics, information bounds and controlled comparisons to guided requests.
- **cheapest** considers passing lower-cost candidates. **exact-preferred** prefers passing lower-cost candidates that reproduced the development samples and requires observed exactness on independent acceptance if that track is selected. Deterministic ties use development MAE then submission ID.
- The three dataset roles declare each split explicitly. Synthetic datasets can share generator source with separate split rules. For a file-backed split, declare the actual asset or a verified inventory covering its contents. Blinding requires the adapter to keep held-out material unavailable during baseline, normalization, development evaluation and planning.
- The IQ and quality files declare the applicable operating limits and acceptance thresholds. An area-tool entry identifies the scorer configuration, implementation or executable. The adapter validates that the declared assets match what it uses. An optional asset path list named **dependencies** can cover additional implementation files or inputs. For an external tool the adapter identity also records the actual version/settings.
- The **matf-arch** adapter accepts the preset **matf-arch-v1** as the assets value. The preset resolves to repository files describing the original graph, IQ, frozen quality rules, independent scene generation and area proxy. The preset declares the fixed repository setup. Private CModel or data needs a trusted adapter implementing its own checked input/evaluation contract.
- Initialization hashes the manifest semantics, selected planner, adapter implementation and declared assets. The run stores experiment identity and baseline evidence. Mutating commands verify the frozen identity before use. Edit the project then initialize a fresh run for another strategy or independent repeat.

## Trusted adapter

A trusted adapter is a local Python module explicitly accepted with the initialization flag **--trust-local-adapter**. Review the module and its declared dependencies before launch. Autonomous runs start a fresh worker for each adapter operation. Default `process` mode grants the worker the user's local file and network access. Explicit `sandbox` mode stages the declared files, withholds the holdout role until audit, and requires an operating system backend. Manual workflows load the trusted adapter locally. See [worker limits and dependencies](../../docs/isolation.md).

The adapter factory signature is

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

### Independent research modes

A managed research project may opt into one of three extensions. Lead research also supports comparison mode, where only the system arm receives the research context. All bind the owner-authorized brief and the implementation to the frozen protocol. No extension changes the engineering quality policy or grants access to holdout material.

- [Lead-directed research](../../docs/lead-research.md) uses `leadResearch` with `version=1` or `version=2`, `brief` (1–2000 characters), `maxActionsPerRound` (2–40), `lead`, optional `reviewer` (each `local` or `openai-compatible`), and optional boolean `developmentProbes` (default false). Set the dedicated `ISPOPT_LEAD_` and `ISPOPT_REVIEWER_` provider variables. The command's regular provider generates engineering proposals. Role fingerprints are frozen individually. The workflow never infers the deployed model from a role name.
  - `phase=lead` accepts one `hypothesis`, `test`, `probe`, `program`, `review`, `handoff` or `abstain` per response. A review schedules a separate `phase=critique` with a dedicated response schema. Step ids and earlier causal parents are scoped to one group. In standard mode a handoff may select a single grounded hypothesis. The deep contract below requires competing experiments. A negative test or review removes its direct targets from eligibility. Private research text is available only in the working directory and authorized requests.
  - Managed lead, optional reviewer and engineering endpoints use direct IP connections. Trusted local commands are also supported outside the pilot gate. A pilot requires every configured role to use the restricted JSON gateway. Loopback permits HTTP(S), RFC 1918 and IPv6 ULA require HTTPS. No external DNS, proxy or redirect is used. Keep local commands, evaluators and gateway backends within the offline deployment boundary. An external endpoint blocks with `offline_provider_required`.
  - A `program` contains `parents`, `purpose`, `code`, `tolerance` and `target`. The bounded interpreter accepts independent rows and an integer `result`. A node target binds all referenced original ports to up to eight variables and inclusive signed 16-bit ranges. The platform derives the reference from the active original integer return. A trace target requires opt-in and checks every approved row against the hidden output column. Up to one worst failing row, including the bound inputs and reference, may reach authorized providers. A failed program retires a directly cited hypothesis but preserves prior program controls. The latest cited program is compared pointwise only for the identical target, tolerance, inputs and references. See the [program contract and limits](../../docs/lead-research.md).
  - A handoff may predeclare `forecast` as an object with a numeric `at_most` and a `metric` of `total_delta`, `logic_delta`, `memory_delta`, `traffic_delta`, `routing_delta` or `max_error`. Resource changes use the actual submitted parent. Per-candidate feedback describes the submitted batch and cannot establish mechanism adoption. Missing readings are unmeasured. The private notebook includes completed engineering outcomes. Public `trace.leadResearch[group]` carries action metadata, status, coverage, references, timing, hashes and optional bounded comparison readings.
  - Enabling development probes authorizes bounded derived observations including signal names, ranges and numerical witnesses from the declared original development trace. Holdout evidence and the raw table are excluded from provider requests. Local commands are trusted executables and must respect the same access boundary.
- [Deep research](../../docs/ip-research.md) uses `deepResearch` with `version=1`, a nonempty `brief` of at most 2000 characters, and `maxStepsPerRound` in 3–12. Each round starts with four requests whose phase is `understand`, `model`, `challenge`, then `invent`. The following `investigate` requests may test and repair a representation or conclude. Each provider receives a fresh JSON request with its own response schema and projected development context. The source node, bindings, reference law and input domain are fixed for each route. At least two routes must be tested. Only routes supported in their latest test can be selected. Missing or inconclusive research stops before implementation. The public trace includes `investigation[group]` with the measured coverage and outcome of each step.
- Behavior-first research uses `prestudy` with `version=1`, `maxCalls=2` and an approved behavior-only `brief`. Only the first round can call the behavior and critique phases. A failed optional phase falls back to ordinary research. The public trace includes `prestudy[group]`. A first-round candidate may attribute an idea through an exact principle match in a valid new inquiry. This declaration alone does not establish adoption.

Private files store accepted artifacts. Dispatch is journaled before transport. The public response digest binds the sanitized stored artifact to the request, protocol, run and group. The shared verifier checks structure, chronology, projections, numerical bounds and selection consistency. It cannot recover private text or prove a claim's applicability to the whole IP. Provider requests for research are recorded separately from engineering calls and submitted slots.

### Lead protocol v2 and deep research

The v2 policy adds `intervene`, `science`, optional library `transfer` and a mandatory engineering `contract` on handoff. The contract names the structural family and 1–8 expected changes, relative to each actual parent. The optional prototype names a supported node experiment. Costs are relative to the parent unless explicitly attributed to a quality-matched sibling that retained all targeted parent fields. A delivery may preserve inconclusive research.

With `depth="deep"`, set `maxActionsPerRound` to 5–40. Before reading a comparison domain, register two `hypothesis` actions. Each includes `focus`, `observation`, `mechanism`, `model`, `assumption` and an `experiment` object containing the future numerical action except for `parents` and `purpose`. Focus names an original node in `nodes`. Each numerical action must reproduce its plan, cite its hypothesis and use the same reference, bindings, domain and tolerance as its competitor. See [deep research and the numerical examples](../../docs/workflow-4.1.md).

A handoff chooses an eligible `selection` with `winner`, `rival`, `support`, `challenge` and a private `reason`. Cite the winner and supporting measurement as parents. The contract must change or remove the winning focus node. A supplied prototype must equal the support action. Public steps use opaque plan, mechanism and panel digests, numeric measurements and causal action IDs. Full expressions and source observations stay local. A positive scoped comparison authorizes an engineering test. It cannot establish whole-image fidelity.

For authorized local review, `study RUN --private --format html` writes a standalone expert report to standard output. The input must be a verified local lead notebook. This opt-in export can contain IP-specific algorithms and selected development witnesses. Keep its output separate from shareable delivery directories.

A v2 library reference pins `path`, `sha256` and the exact `lineage` in its bytes. The lineage has `complete`, `families`, `originals` and `baselines`. All three identity arrays contain sorted, distinct lowercase SHA-256 strings. Unknown ancestors prevent use as evidence of unseen-module generalization. See [promotion and rollback](../../docs/promotion.md).

### Paired development intervention panels

Set `leadResearch.developmentInterventions=true` only with a trusted adapter supplying `baseline().evaluation.diagnostics.development_interventions`. The checked adapter requires sample-exact baseline reproduction. Bind the panels to the normalized graph. Serialize canonical JSON with sorted keys following `ispopt.explore.engine.fingerprint`. In an isolated external adapter compute those digests in its own authorized code. The service validates the resulting object via [development_panel.py](development_panel.py). The two development splits never use audit data.

| Object | Required fields and bounds |
| --- | --- |
| Sealed table | `version=1`, `graph_digest`, 1–8 `panels`, and `digest` over the object without `digest`. At most 1,024 rows in total |
| Panel | Unique `id`, distinct `source_node` and `observation_node` (the graph output), `change` with `kind` of `fix` or `mask` and an integer `value`, two-element `output_range`, 1–8 `columns` with `name/min/max`, and 4–256 `rows` |
| Row | Opaque 24-digit lowercase hexadecimal `sequence`, `frame`, `block` and `point` IDs, `split` of `development` or `challenge`, ordered integer `inputs`, `original` and `changed`. Use at least two distinct sequences per split. Every panel shares the same points, splits and original outputs |
| Prediction | `intervene.spec` contains `replay` matching the panel ID, `bindings` mapping aliases to distinct input columns, an integer `prediction` of changed minus original output, and optional nonnegative `tolerance` |

The adapter must supply observable inputs only, preserve coordinates and state reset semantics, and keep challenge sequences out of other model-visible trace inputs. Raw rows and worst-point observations are private. Authorized research packets get options and aggregate readings. A deep selection compares at least four challenge points. The challenge split is still development data. Consult [the MATF adapter](../explore/matf.py) for one implementation.

### Optional research input

Declare ordered, unique, model-visible signal names under `objective.information_columns`. The last name must be `original_output`. Supply `evaluation.diagnostics.information_trace` on the original development baseline with integer `version=1`, matching `columns` and a rectangular `rows` array of 1–512 rows, each containing 1–8 signals and one target. Each value must be a signed 32-bit integer. See the [example objective](../../examples/workflow/research/objective.json) and [synthetic rows](../../examples/workflow/research/trace.json).

Only a passing, sample-exact baseline may contribute an information study. A missing trace disables that study. A malformed trace supplies no usable signal evidence. Baseline reproduction compares the trace as well as the existing measurements. Names and aggregate observations may enter `plan.research.information_study` on the research arm. The public Studio view uses column indexes. Keep raw rows, labels that should remain confidential and any held-out signals out of descriptions, source comments, hypotheses and other model-visible fields.

The optional `schedule_study` contrasts a change of computation under matched explicit storage and a storage change under matched computation. It can recommend one unseen control in the existing budget. It cannot grant eligibility to a failed graph. A model's reply still follows the task's graph and design contracts. Only measured outcomes can affect selection.

### Research hypotheses and executable ancestry

Research requests expose `plan.research.challenges`, `inquiry_graph`, and a nullable `next_inquiry`. A behavior question uses public limits only. Dependency questions use a bounded backward slice of the original integer functions when pycparser is available. The project freezes this capability and the parser version. These questions share a request with the reference graph. They do not constitute a blinded comparison.

Each research candidate may supply `inquiry` with exactly five fields. `principle`, `assumption` and `counterexample` are nonblank strings up to 480 characters each. `relation` and `sources` describe a new claim (`new`, no sources), a revision (`refine`, one source), a combination (`combine`, two to three distinct sources), or one further implementation of an unmeasured claim (`retry`, one source). Source IDs refer to earlier rounds in this group. A new node takes the first candidate's numeric suffix, for example `c003` yields `h003`. A valid retry appends to the existing hypothesis. Unknown or malformed declarations yield unlinked observations. A legacy failure can be retried when the ledger identifies a specific intent and a usable prior program.

The executable `parent` always refers to a real program. Declarative metadata never changes its hash or the measured selection rule. Managed runs can also submit the independent numerical `design` contract. Manual research proposals accept `inquiry` without the managed design extension. The full text remains private to the group. Studio and replay expose only identifiers, enumerated relations and development outcomes for this graph. The [research guide](../../docs/algorithm-research.md) explains the dispatch priorities and evidence limits.

### Autonomous controls

- Declare the input frames and boundary, state, rounding and saturation contracts in `objective.graph`. Keep the representation and CModel validation in the adapter. The workflow checks common ordered DAG dependencies and records [semantics and resource evidence](../../docs/semantics.md).
- Declare numerical limits in `objective.quality_limits`. A passing evaluation must meet them. A sample-exact evaluation must record zero aggregate errors. Every required `external_probe_limits` measurement must be present. Image maximum error is derived from the per-image maxima.
- Optional `objective.assurance` binds development and holdout counts, units, required regressions, the design requirement and cost uncertainty. Optional `objective.qualification` declares the module, bit depth, raster and holdout split. See [the integration guide and examples](../../docs/production-workflow.md).
- Both arms receive the same [design contract](../../docs/hypothesis.md). If `requireDesign` is true, each proposal must specify a mechanism family, affected paths, expected proxy deltas relative to its actual parent, preserved invariants and a measurable falsifier. Only guided requests carry the additional recommendations.
- At independent audit, record `diagnostics.sample_set_hash` over the actual measured input samples. The [reference implementation](../../examples/workflow/sample_identity.py) keeps sample multiplicity and frame order. Pilot acceptance requires every group to identify the same measured sample set. A seed commitment alone cannot establish this.

## Commands and working state

All commands run from the repository checkout via **python3 -m ispopt.workflow**. Specify **--group GROUP** for group-scoped commands in a comparison or repeated run. A single group defaults to **single-01**. Comparison groups are **direct-01**, **system-01**, and so on with one-based repeats.

| Command | Effect |
| --- | --- |
| scaffold DIRECTORY | Create a project from the trusted point-kernel demonstration without overwriting a project |
| doctor PROJECT [--provider PROVIDER] [--isolation MODE] | Check declared assets and static configuration without loading the adapter or calling a model |
| init RUN PROJECT [--trust-local-adapter] | Validate and freeze the project, prepare independent group ledgers and a shared holdout commitment |
| prepare RUN PROJECT --provider PROVIDER [--trust-local-adapter] [--isolation MODE] [--worker-timeout SECONDS] [--require-pilot] | Freeze the autonomous task, runtime and provider, reproduce the baseline and show the task card without calling the provider |
| auto RUN [PROJECT --provider PROVIDER] [--trust-local-adapter] [--require-pilot] | Start or resume autonomous search, lock, independent audit and atomic portable delivery. A new project also accepts the preparation worker options |
| inspect RUN | Read the saved position, blocker and recovery guidance without waiting for the writer |
| study RUN [--group GROUP] [--private] [--format markdown] | Read the research record. Private mode includes confidential hypotheses, mathematical laws and witnesses |
| research --matf | Read the bundled original graph without invoking any evaluator |
| research --graph FILE [--objective FILE] [--trace FILE] | Analyze a version 1 graph and optional development trace. A trace requires matching declarations in the objective |
| replay RUN [--group GROUP] [--strategy research] | Recompute planning against the saved development history available before each round. The optional override applies only to guided groups |
| verify DELIVERY [--expected-sha256 DIGEST] [--require-pilot] [--require-improvement] | Validate an offline delivery and apply any requested gates |
| promote MATRIX | Return a read-only strategy promotion, fallback or blocking decision from pinned comparison deliveries |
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

A project-level lock serializes phase transitions. Lock preflight verifies all groups before switching the experiment out of search. Child ledgers receive the shared commitment during setup. Their provisional per-child seeds are removed before the experiment becomes visible. The wrapper stages the shared seed for a child only after the experiment-wide lock and removes it after audit work. Interrupted staging is reconciled before resuming. The audit evaluates the lock fixed before the seed opens. Failed or interrupted acceptance falls back to the original according to Engine policy. The workflow closes search once locking begins. A fresh init creates an independent seed and fresh ledgers. Owners control the local filesystem and trusted code. Independently administered audit infrastructure remains a separate deployment decision.

## Autonomous delivery

The v2 package contains exactly `delivery.json`, `task-card.json`, `task-card.md`, `nodes.json`, `summary.json`, `report.md`, `studio.json`, `studio.html` and `SHA256SUMS`. The publisher verifies the staged files before atomic publication. Store the returned `sha256sums_sha256` in a separate trusted release record. The read-only verifier cross-checks the underlying evidence, selection, disposition, reports and HTML payload. Follow the [delivery schema](../../docs/contracts/delivery-v2.schema.json), [node schema](../../docs/contracts/nodes-v1.schema.json) and [verification contract](../../docs/verification.md).

Pilot mode applies 12 admission checks before model dispatch. Receipt also requires a trusted digest, a v2 delivery, complete independent acceptance, a shared actual input-set identity and complete pairs for comparison runs. The separate improvement check requires a cheaper independently accepted result in at least one exploration group. A claim of strategy superiority additionally requires the [promotion matrix](../../docs/promotion.md). Neither gate verifies a physical chip implementation.

## Review interface

The orchestrator calls **review.summarize(experiment, groups)** followed by **review.markdown(summary)** or **review.export(summary, output)**. Experiment includes **mode**, **intent**, adapter kind (**matf-arch** or **local**), **selection**, **budget**, **phase** (**search**, **locked**, or **audited**), and **protocol_hash**. Each group has **id**, **arm**, **repeat**, **strategy**, and the **Engine.report()** object. Review uses an explicit allowlist of output fields, so intermediate or complete raw audit data is never serialized automatically. Output must exclude sample contents, inputs and paths, candidate source, proposal and model-response text, hidden values and credentials. A copy of an internal ledger does not qualify as the portable package.

**acceptance.status** remains the historical execution phase. **acceptance.outcome** is the review decision, with values **passed**, **failed**, **execution_error**, **interrupted**, or **unverified**. A recognized failure or contradictory measurement can produce **failed** even when execution status is **complete** and the original is the recorded retained version. **reason_code** is a fixed code, translated to report prose without including raw exceptions. **retained** reports the ledger identity. Effective **cost** and **saving_pct** require a verified success or a recorded candidate-to-original fallback at the baseline cost. Only those dispositions enter paired comparisons. Each acceptance uses only its own sample count.

Each repeat in a paired comparison requires equal valid holdout commitments, positive equal baseline costs, identical sample units and equal valid sample counts. A verified execution-failure or interruption fallback may contribute its protocol-defined zero savings without a sample count. **fallback_sources** records which arm used that exception and its reason code. Unmatched repeats appear in **unpaired** with a fixed **reason_code**. The report publishes overall means only when every declared repeat is comparable.

If either arm reports a sample-set digest, both must report the same valid digest to form a comparable pair. Older deliveries that report neither retain the historical comparison rules and cannot qualify for a software pilot.

Use [the point project](../../examples/workflow/project.json) for local smoke testing, [the MATF project](../../examples/workflow/matf-arch.json) for research and [the sealed delivery](../../examples/workflow/verified-delivery/report.md) for verification without model or evaluator calls.
