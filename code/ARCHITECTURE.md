# Campaign allocation architecture

Proposed interfaces for confirmation before Step 6. The [glossary](../GLOSSARY.md) and [design](DESIGN.md) govern terminology and policy. [Research notes](RESEARCH_NOTES.md) document the source data and worked examples.

## Interfaces at a glance

| Module | Location | Public operations |
| --- | --- | --- |
| EvidenceStore | `evidence.py` | `load_case(request)` |
| MetricCalculator | `metrics.py` | `calculate(evidence, facts)`, `validate_plan(plan, decision)` |
| CreativeInspector | `creative.py` | `inspect(evidence, query)` |
| CampaignAgent | `agent.py`, with CLI in `main.py` | `run(request)` |
| Evaluator | `evaluation/main.py` | `evaluate(cases, runs)` |

The signatures below are declarations for discussion. Results are typed values with stable ordering for the same inputs. An expected evidence gap is a typed result with a reason. Invalid input contracts and unreadable required files are explicit errors. Modules return calculations, observations, trace data, and report text. The executables write artifacts.

## 1. EvidenceStore

```python
EvidenceStore(dataset_dir: Path)
EvidenceStore.load_case(request: CaseRequest) -> CaseEvidence
```

**Input.** `CaseRequest` carries the parsed scored or sample row, including its case and campaign IDs, question, cutoff, deadline, budget, objective, qualifying event, economic terms, and guardrail. `dataset_dir` points at the provided input tree. Tests inject a temporary tree with actual SQLite files and briefs.

**Result.** `CaseEvidence` contains the request, campaign brief, case scopes, variant and delivery records, outcome and secondary snapshots, cap revisions, comparison assignments, segment records, resolved reference deliveries, and evidence gaps. Each sourced record carries its typed identity and `source_id`, plus applicable publication and effective dates. Use original record IDs where provided and stable dataset-relative identifiers for briefs and assets. Keep peer and reference evidence distinct from eligible funding candidates.

**Implementation.** Open the eight SQLite files read-only and read the campaign brief indexed by campaign ID. Own the joins, row decoding, publication and delivery cutoff filters, and deterministic record ordering. Resolve named references with their actual catalog identity. Return visible history so a later choice of authoritative series can distinguish an operational export from a signed reconciliation. Keep visible future-effective cap revisions for explicitly dated bookings. Decision-specific selection and arithmetic belong to MetricCalculator. Missing scoped evidence returns a gap. An unreadable database, invalid schema, or broken required case identity fails explicitly. Query the case and its relevant references together so model tool requests can reuse one evidence bundle.

**Deletion test.** Removing this module moves eight-file joins, case isolation, date visibility, ID reconciliation, and path resolution into the agent and evaluator. A generic SQL passthrough would move the same complexity into both callers.

## 2. MetricCalculator

```python
MetricCalculator()
MetricCalculator.calculate(evidence: CaseEvidence, facts: DecisionFacts) -> DecisionMath
MetricCalculator.validate_plan(plan: CampaignPlan, decision: DecisionMath) -> PlanValidation
```

**Input.** `DecisionFacts` contains source-linked, validated facts needed to interpret prose or media. Examples include signed economic terms, report series, booking dates, fixed quotes, shared limits, and clearance. Every accepted fact carries the evidence IDs and a supporting excerpt or observation. An unresolved fact stays explicit. `CampaignPlan` is the canonical row value with five JSON arrays and the rationale.

**Result.** `DecisionMath` contains selected evidence IDs, historical metrics and statuses, forecast and bounds calculations, eligible and rejected options with reasons, allocations in cents, unallocated cents, and applicable test feasibility. `PlanValidation` contains structured issues by field or rule. Validation checks schema, required and conditional JSON fields, case identity, references against the visible evidence and validated observation IDs carried by the decision, and agreement with the authoritative amounts, metrics, and verdicts. A legitimate infeasibility can yield a valid zero-spend plan.

**Implementation.** Pure computation with no constructor dependencies. Own snapshot precedence, metric identity, rollups, sensitivity to unresolved counts, exact guardrail comparisons, effective cap selection, capacity, optimization and tie-breaking, cent reconciliation, and fit checks. Validate against the published JSON contract from typed values. Use the same interface in tests and production. Tests pass `CaseEvidence` and `DecisionFacts` directly.

**Deletion test.** Removing this module makes the agent or model and evaluator reimplement objective math, guardrails, booking feasibility, and validation. Splitting those into public one-formula wrappers would make callers coordinate rules that must agree.

## 3. CreativeInspector

```python
CreativeInspector(dataset_dir: Path, *, vision: VisionModel,
                  cache: Mapping[CreativeCacheKey, CreativeObservation])
CreativeInspector.inspect(evidence: CaseEvidence, query: CreativeQuery) -> CreativeInspection
```

**Input.** `CreativeQuery` names a variant, an optional delivery ID, and the cue to verify. It can specify a served window, approved crop, or carousel frame when the source evidence calls for one. Catalog copy, CTA, asset paths, and video segment records come from the cutoff-scoped `CaseEvidence`. The injected `VisionModel.inspect(request: VisionRequest) -> VisionResult` returns structured observations and per-attempt usage. Use a configured VLM adapter for scored runs and a scripted or replayed adapter in tests.

**Result.** `CreativeInspection` contains observations with source IDs and exact copy, frame, crop, or original-video timestamp when material. It also carries unresolved cues, model usage, and cache updates. Text-only inspections use catalog evidence directly. A missing asset or unverified cue stays unresolved. Placement-level clearance is established by comparing the observations to the signed requirements.

**Implementation.** Resolve catalog media paths under `dataset_dir`, preserve carousel order, prepare stills or video frames within the requested window, and expand inspection when a material cue is unclear. Use ordinary local media fixtures for the decoding path. Cache visual observations by asset content hash, inspected region or window, cue, and model or inspection version. Copy, CTA, and case clearance keep their own identities. The executable loads and merges cache entries in memory between cases, then writes `media_cache.json` beside `main.py`. That path is `code/media_cache.json` in the checkout and `media_cache.json` in the archive layout. Tests inject a plain mapping. Provider calls are explicit through `vision` and the inspector returns cache updates instead of writing the cache file.

**Deletion test.** Removing this module makes each creative tool and caller reconcile copy, attachment order, delivery windows, frame evidence, and cache identity. The vision adapter alone only performs inference.

## 4. CampaignAgent

```python
CampaignAgent(*, evidence: EvidenceStore, metrics: MetricCalculator,
              creative: CreativeInspector, model: AgentModel)
CampaignAgent.run(request: CaseRequest) -> CaseRun
```

**Input.** One `CaseRequest` and injected collaborators. `AgentModel.complete(turn: AgentTurn) -> ModelTurn` returns structured tool requests, cited proposed facts, or draft text and per-attempt usage. Use a configured language-model adapter in scored runs and a scripted adapter in tests.

**Result.** `CaseRun` carries the input identity, one validated `CampaignPlan` for a valid completed case, its structured trace, usage ledger, and creative cache updates. An unrecoverable run returns its error, trace, and usage with no plan and prevents publishing a complete scored CSV. An evidence gap can yield a validated plan that withholds affected spend. The trace distinguishes records loaded, records exposed by each tool call, and records relied on. It includes cutoff, request and tool steps, sourced facts, calculations, final validation, and the emitted plan. Exclude secrets and credentials. Usage preserves provider, model, call count, input and output tokens, and estimated cost or an explicit unknown per attempt. A local cache hit records no new model call.

**Implementation.** Load evidence once. Execute bounded tool calls for brief and performance evidence, comparisons, and creative observations. Validate proposed facts against retrieved sources before passing them to MetricCalculator. Assemble the plan from its deterministic result and source-grounded language. Retry transient model failures and allow one targeted structured-output repair. Validate the full plan before returning it. SQLite cursors, file writes, and allocation authority remain outside model tools. Keep tool dispatch and bounded repair internal to the module.

**Executable adapter.** `main.py` parses requests, constructs adapters, runs cases in input order, aggregates cache updates and usage, checks exact case coverage, and writes the validated CSV and a trace bundle for the same run. Resolve path arguments against the invocation directory. Default `--dataset-dir` to `./dataset`, `--input` to `marketing_requests.csv` under that dataset directory, and `--output` to `./output.csv`. Require a separate supplied dataset when running an extracted archive. Place the trace bundle beside the output as `<output stem>.traces.jsonl`. Cache and generated submissions are excluded from the staged solution archive, which includes the scored trace bundle.

```sh
# From the repository root
python3 code/main.py --dataset-dir dataset --input dataset/marketing_requests.csv --output output.csv

# From the extracted archive root, with the same input tree supplied separately
python3 main.py --dataset-dir /path/to/dataset --input /path/to/dataset/marketing_requests.csv --output output.csv
```

Both invocations use the same argument handling and pipeline. The same validated evidence and facts produce the same allocation. Model-dependent creative observations and prose can vary. Run layout tests with scripted adapters or replayed observations and the same tiny dataset.

**Deletion test.** Removing CampaignAgent moves tool sequencing, provenance, repair, usage, and plan assembly into both executable and test callers. Keep the executable as a composition and artifact-writing adapter, without a second orchestration interface.

## 5. Evaluator

```python
Evaluator(*, evidence: EvidenceStore, metrics: MetricCalculator,
          reviewer: RubricReviewer)
Evaluator.evaluate(cases: Sequence[CaseRequest], runs: Sequence[CaseRun]) -> EvaluationResult
```

**Input.** Expected cases and the matching scored runs that produced the CSV. Match by case ID. The evaluator executable verifies the trace's plan against the parsed CSV row. `RubricReviewer.review(request: ReviewRequest) -> ReviewResult` reviews qualitative grounding with cited evidence and returns findings and usage. Inject a rubric model adapter for scored reviews and a scripted reviewer for tests.

**Result.** `EvaluationResult` contains verdicts in expected case order, run-level issues, the rendered `evaluation.md`, and the rendered `usage_report.md`. Each expected case receives a verdict with Evidence, Reasoning, and Decision findings. Missing, duplicate, or mismatched traces cannot yield a passing case. Extra case IDs are run-level errors. Agent-run usage includes all recorded attempts and creative calls used to produce the CSV, with per-model totals and per-request averages. Track reviewer usage separately from submitted CSV generation usage. Report unavailable prices explicitly.

**Implementation.** Reload cutoff-scoped evidence independently of the agent. Verify the trace's cited and tool-exposed records against it, reconstruct supported inputs and decisions without using the agent's computed totals as an oracle, and check the emitted plan. Reuse MetricCalculator's deterministic rules with independently established inputs. The reviewer grades qualitative claims under the same evidence and cannot override a failed hard check. Any unresolved required axis fails the overall verdict. The command adapter takes `--dataset-dir`, `--input`, `--output` for the emitted CSV to verify, and optional `--traces` defaulting to its sibling bundle. It writes `evaluation/evaluation.md` and `evaluation/usage_report.md` under the solution directory. Module calls return their contents.

**Deletion test.** Removing Evaluator shifts trace coverage, evidence reconstruction, three-axis scoring, and full-run usage reconciliation into report scripts. Keeping them behind one call lets tests verify verdicts and report contents from the same inputs.

## Cross-seam contracts for Step 6

- Carry IDs, dates, reported counts and unit information across seams. Expose typed evidence and facts rather than database rows, arbitrary model prose, or provider payloads. Money uses exact cents for allocation and full precision for ratios. Identify trace and output records by case ID.
- Use filesystem and SQLite fixtures for local dependencies. Use scripted adapters for model and reviewer calls. Python calculation tests use typed values with no filesystem or model setup.
- Drive tests through the documented interfaces. Start with cutoff and pending revisions, known zero versus missing, cap and shared booking precedence, the fixed Stripe bound, and creative clearance with paired carousel or served-window evidence. Exercise the evaluator with a valid trace and versions containing future evidence, an unsupported creative claim, and an invalid allocation.
