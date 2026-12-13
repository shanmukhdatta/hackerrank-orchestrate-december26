# Campaign allocation design

This design records the decisions agreed in the four grilling rounds. The [glossary](../GLOSSARY.md) defines the business vocabulary. The [problem statement](../problem_statement.md), [JSON field guide](../dataset/output_json.md), [submission guide](../SUBMISSION.md), and [research notes](RESEARCH_NOTES.md) supply the contract and observed examples.

## Evidence and dates

1. Start with the scored request. Join its `case_id` to scopes, `scope_id` to deliveries, and each delivery's `ad_id` to the catalog. Join reports and comparison assignments on `delivery_id`. Retrieve the brief by `campaign_id`. Treat the request as the authority for the case objective, available budget, and named metrics. Apply scope eligibility, signed terms, and clearance together.
2. Use inclusive date visibility. A record with `reported_on <= as_of` can be considered, and historical deliveries require `delivery_date <= as_of`. Apply the publication gate to reports, comparison assignments, and dated approvals. `decision_deadline` is the rollout decision deadline. A separately stated test-result deadline governs test settlement.
3. Use the latest visible applicable snapshot in the authoritative series for the delivery and event or metric. Select the series named by the request where specified. A newer pending snapshot in that series controls the current status. An older settled snapshot can remain historical context. For example, the signed seven-day reconciliation governs cases 164 and 323, while case 189 explicitly uses the latest published audit, including a pending audit.
4. `settles_on` is the expected settlement date. A pending row with a null count or numerator remains pending after that date until a usable report is published. A report published after the cutoff cannot supply today's value. An observed zero count stays numeric zero. A ratio with a zero denominator has no usable value.
5. For dated limits on immediate rollout, require both `reported_on <= as_of` and `effective_on <= as_of`. For an explicitly dated booking, freeze publication at `as_of` and apply visible revisions on their effective dates throughout the stated flight. A booking can be split only when the terms allow it and each portion is feasible. Cite both sources and hold affected spend if applicable instructions conflict without a clear precedence rule.

| Metric status | Value and decision treatment |
| --- | --- |
| `confirmed` | Settled result visible by the cutoff. Use numeric `0` for a measured zero. |
| `pending` | Visible evidence says the result is still expected. Emit `null` while it remains unknown. |
| `unavailable` | No usable result exists at the cutoff, including a missing report or an undefined ratio. Emit `null`. |
| `partial_window` | Observed evidence covers only part of the applicable window. Hold spend on an unresolved guardrail unless the request explicitly authorizes a bounds-based decision and the worst permitted case passes. |
| `projected` | A forecast for a future booking or scenario. Preserve the historical metric separately wherever the forecast relies on it. |

## Metrics and calculation

Use `stage = 'outcome'` and the exact `success_event` for the primary qualifying count. Match the exact `secondary_metric` and applicable measurement window. A request or signed source may explicitly supply a different mapping or calculation. Cite it when used. Use `stage = 'funnel'` for explaining intermediate activity. Pool matching deliveries only when assignment, population, metric definition, and window support pooling. Sum matching spend and counts before division.

| Objective | Historical calculation | Booking decision |
| --- | --- | --- |
| `cost_per_outcome` | Matching historical media spend ÷ settled qualifying outcomes. A settled count of zero makes the ratio unavailable. | Prefer lower cost per outcome among supported eligible options. |
| `max_confirmed_outcomes` | Settled qualifying outcome count in the requested counting unit. | Rank divisible spend by qualifying outcomes per historical media dollar. For a fixed quote requiring a derived whole-count projection, use `floor(quoted spend × matching historical qualifying outcomes ÷ matching historical spend)`. Keep supplied fixed projections as quoted. |
| `net_value` | `qualifying outcomes × (contribution per outcome − applicable incentive per outcome) − media spend`. Use `outcome_value_usd` when it supplies the applicable contribution and use valid signed ad-specific terms when given. Subtract `incentive_cost_usd` only when the chosen contribution excludes that incentive. | Rank divisible spend by incremental net value per dollar. For fixed alternatives, use projected qualifying outcomes and quoted spend in the same formula, flooring outcomes where the request requires it. Compare total net value unless the request asks for net value per dollar. Honor any requirement to book only when net value is positive. |

For secondary rates, calculate `100 × numerator ÷ denominator`. Apply the inclusive `secondary_operator` against `secondary_limit_pct` at full precision. For a supported aggregate guardrail, sum underlying numerators and denominators before division. Enforce market-specific constraints as well when given. For cases 642 and 643, use the fixed 100-checkout denominator and the request's bound of at most one misroute per unresolved checkout. Their respective ranges are 0%–2% and 1%–3%. Only the first range meets the 2% ceiling across all permitted outcomes. [Scored requests](../dataset/marketing_requests.csv) · [Research notes on request variations](RESEARCH_NOTES.md#3-scored-request-constraints)

## Funding and test feasibility

- A funded placement needs an eligible case scope, a campaign ad linked through delivery, usable supporting evidence, and applicable creative clearance. A missing cap adds no constraint at that level. An applicable zero-dollar cap or zero remaining capacity closes the route. Treat positive capacity in its stated unit. Convert it to a spend ceiling only with a compatible historical rate. Hold a booking whose compliance cannot be established.
- Apply scope, ad, shared, and request-budget limits together. Multiple ads may share a scope when each has supported spend and the booking permits it. For divisible spend, rank by the objective, then break exact ties by greater guardrail headroom, larger settled evidence volume, and stable scope and ad IDs. Use full precision for ranking and limit checks. Emit payable amounts in cents without exceeding any cap.
- Compare complete feasible combinations of fixed bookings. Enforce quoted sizes, overlaps, mutually exclusive slots, and both local and aggregate limits where applicable. Honor fixed forecasts and leave unsupported spend unallocated. Compute `unallocated_budget_usd = budget_usd − sum(emitted allocation_usd)`.
- Price both proposed test arms and any one-time fees against the post-rollout balance. Check eligible enrollment and minimum sample sizes, delivery time, and reporting lag. Honor any stated test selection rule, such as choosing the largest feasible sample. Mark a required fit verdict `null` when a required fact is missing and explain what would resolve it. A proposed test does not reduce the CSV's unallocated balance.

## Creative and comparison evidence

- Inspect creative on demand when it affects clearance, a decision, or a requested test. Verify the original asset and relevant served window or approved crop. Cite original-video timestamps and both window bounds when material, the specific still or carousel frame, or exact wording and CTA. Cache observations by asset content and inspected window or crop. Keep ad copy, CTA, and placement clearance tied to the variant and booking. Inspect ambiguous cues more closely and hold the placement if a requirement remains unverified.
- Verify the catalog identity behind a named reference delivery. Use peer performance as a numeric benchmark when the goal, audience, measurement window, and metric definition are comparable. Cite verified creative inspiration even when numeric comparability fails. Peer evidence does not establish placement eligibility.
- Explain both completed arms, their primary and secondary results, the verdict on the guardrail, what varied, and what was held fixed. Show pending results and report inconclusive findings when the evidence warrants them. Attribute a specific change only when the comparison isolates it. For translation, inspect the copy language and audience language separately. Use any proposed test's decision rule to state what settled outcome would change the plan and what guardrail must pass.

## CSV and JSON contract

Generate one record per scored request. Use this exact ordered header.

```csv
case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale
```

Write UTF-8 with LF line endings and compact single-line JSON inside the CSV cells. Use CSV quoting for JSON strings. Each `_json` cell is an array of objects, using `[]` when empty. Use JSON `null` for a populated field with no reportable value and numeric `0` for a measured zero. Write `rationale` as plain text that explains the decision in terms of its objective, limits, and evidence.

| Cell | Required or conditional fields |
| --- | --- |
| `allocations_json` | Each funded placement has `ad_variant_id`, `scope` containing `scope_id`, and numeric `allocation_usd`. |
| `decision_metrics_json` | Each decision-relevant ad and scope has `ad_variant_id`, `scope.scope_id`, `primary`, and `secondary`. Both metrics contain `name`, `value`, `unit`, and `status`. Secondary also contains `operator`, `limit`, and `meets_limit` as `true`, `false`, or `null`. Include the supporting spend and counts when needed. The design adds `forecast` and `bounds` objects to the relevant decision metric entry when requested. Include the calculation inputs, projected value or range, and applicable verdict while retaining the historical metric. |
| `creative_recommendations_json` | Each entry has `ad_variant_id`, `element`, and `proposed_change`. Use `ad_variant_id: null` for a new idea with no base ad. Use `reference` for the timestamp, image detail, or line of copy when material and cite its source in `evidence_refs_json`. |
| `comparisons_json` | Each entry has `status`, `comparison_id`, and string arrays `arms`, `varied`, and `held_fixed`. Use `analyzed` for completed comparisons with recorded IDs and `finding`. Use `proposed` with `comparison_id: null`, named arms, and `decision_rule`. When prices are provided, include `estimated_cost_usd`, `available_for_test_usd`, and `fits_budget`. Include `fits_deadline` only for a stated test-result deadline, and include sample sizes and timing when they affect feasibility. |
| `evidence_refs_json` | Each entry has `source_id` and `detail` identifying the specific claim the record supports. Cite the snapshots, terms, and assets used for material decisions. |

[Published output contract](../problem_statement.md#required-output) · [JSON field guide](../dataset/output_json.md) · [Submission format](../SUBMISSION.md#output-csv)

## Decision ownership and evaluator

Python owns evidence filtering, arithmetic, constraints, ranking, final allocations, and CSV validation. The language and vision models interpret case wording and assets, supply cited structured observations, and draft explanations and test designs. Validate decision-critical model observations before use. Retry transient model failures and allow one targeted repair for malformed structured output. Withhold affected spend when required evidence remains unresolved.

Give the evaluator retrieved record IDs, cutoff, cited creative evidence, calculation inputs, and the emitted decision. Independently recompute hard checks and use a rubric for qualitative claims. Record one overall verdict per scored case and a reason for each axis.

| Axis | Pass condition |
| --- | --- |
| Evidence | The relevant brief, scope, deliveries, reports, approvals, and creative references are retrieved and valid by the cutoff. |
| Reasoning | Metrics are reproducible, creative and comparison claims follow from evidence, and proposed tests address the question with required feasibility checks. |
| Decision | The funded plan follows the objective and respects scope, clearance, cap, capacity, budget, and guardrail constraints. |

All three axes must pass. An unresolved required check is recorded on its axis and makes the case fail overall. [Evaluator requirements](../problem_statement.md#evaluationmd-inside-codezip)
