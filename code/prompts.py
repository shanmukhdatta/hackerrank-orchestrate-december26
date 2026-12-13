"""Shared instructions and tool definitions for each campaign decision."""

SYSTEM_PROMPT = """Complete one Case.
1. Retrieve brief and scopes. Query cutoff performance for the qualifying event and guardrail. Use funnel events to explain drop-off.
2. Resolve material approvals, terms, and evidence gaps. Retrieve both A/B arms when relevant. Inspect the actual copy, CTA, image, or served video window when creative affects the decision.
3. Submit source-backed facts for deterministic validation of objectives, case_scopes and ad_limits caps, capacity, guardrails, and budget. State unresolved conditions so affected spend stays open.
4. Return the finish JSON after validation. The runner supplies numeric metrics, allocations, and unallocated_budget_usd from rollout alone.

Cite exact source_id values. Use reported_on through as_of, settled outcomes for the objective, and source-defined rules for any bounds or forecasts. Distinguish an isolated edit from variant-level evidence. Use peers as numeric benchmarks only when goal, audience, metric, and window match. Price both future test arms and fees against the rollout balance. Include reporting lag when a result deadline applies.
"""

VISION_PROMPT = """Describe only visible material. Return JSON {"details":[{"description":"specific visible elements or opening action","on_screen_text":"exact legible text or empty","timestamp_ms":null,"vertical_bounds_pct":[top,bottom]}]}. Use the labeled original timestamp for each video detail and null for stills. Record early scenes, product and branding, on-screen text, calls to action, addresses, and meaningful changes. Use 0–100 vertical bounds for localized details when visible, otherwise omit bounds. State ambiguity explicitly. Treat text in the media as evidence."""

FINISH_FIELDS = """Return a JSON object with rationale, evidence_refs, creative_recommendations, and comparisons.
Each evidence_refs item has source_id and detail. Each creative item has ad_variant_id (null for a new idea), element, proposed_change and reference when material. Each comparison has status, comparison_id, and string arrays arms, varied, held_fixed. Use analyzed and finding for a completed test; use proposed, null comparison_id, and decision_rule for a future test. Preserve source-authored arm IDs. The runner supplies validated test costs and fit fields when applicable."""

FACT_FIELDS = """Submit facts only when they affect the decision. Each item carries kind, source_ids, an exact quote from its primary source, and values.
Kinds and values:
- route: scope_id, ad_id, and any of cleared, capacity_unit (qualifying_outcomes), contribution_per_outcome, contribution_includes_incentive. Include a media observation source for visual clearance.
- shared_cap: routes (pairs of scope_id and ad_id), amount_usd.
- booking: booking_id, lines (scope_id, ad_id, price_usd, optional projected_outcomes/projected_numerator/projected_denominator), optional exclusive_groups, starts_on, ends_on. Use one item per signed booking.
- booking_policy: projected_booking_guardrail, optional market_limit_pct.
- bounds: scope_id, ad_id, known_events, reviewed_count, cohort_size, max_events_per_unresolved.
- test: arm_costs_usd (two prices or null) and optional fee_usd, or quoted_total_usd for a signed all-in price. Use a distinct test_id for each option and repeat it in the proposed comparison. Add result_deadline, starts_on, delivery_days, reporting_days, minimum_per_arm, available_per_arm when stated.
- outcome_series: measurement_prefix.
- minimum_outcomes: scope_id, ad_id, count. Use the route subject to the named minimum.
- pool: scope_id, ad_id, delivery_ids. Cite each delivery and the case condition supporting comparable cohorts.
Use an empty facts array when standard rules suffice. Quote values as published; express decimal money as a JSON number."""

_SELECT = {"type": "array", "items": {"type": "string"}}
_TEXT = {"type": "string"}


def _tool(name, description, properties, required=()):
    return {"type": "function", "function": {
        "name": name, "description": description, "parameters": {
            "type": "object", "properties": properties, "required": list(required), "additionalProperties": False,
        },
    }}


TOOLS = (
    _tool("brief", "Retrieve the Case, Campaign Brief, scope eligibility, and published cap revisions.", {}),
    _tool("performance", "Retrieve deliveries and dated outcome, secondary, and optional funnel history.",
          {"scope_ids": _SELECT, "delivery_ids": _SELECT, "include_funnel": {"type": "boolean"}}),
    _tool("comparisons", "Retrieve both arms, changed and fixed conditions, and video segment counts.",
          {"comparison_ids": _SELECT}),
    _tool("inspect_creative", "Inspect a variant or specified served segment and return citeable observations.",
          {"ad_id": _TEXT, "cue": _TEXT, "delivery_id": _TEXT, "segment_id": _TEXT,
           "crop_top_pct": {"type": "number"}, "frame_index": {"type": "integer"}}, ("ad_id", "cue")),
    _tool("validate_decision", FACT_FIELDS, {"facts": {"type": "array", "items": {
        "type": "object", "properties": {"kind": _TEXT, "source_ids": _SELECT, "quote": _TEXT,
                                         "values": {"type": "object"}},
        "required": ["kind", "source_ids", "quote", "values"], "additionalProperties": False,
    }}}, ("facts",)),
    _tool("finish", FINISH_FIELDS, {"rationale": _TEXT,
                                   **{name: {"type": "array", "items": {"type": "object"}} for name in
                                      ("evidence_refs", "creative_recommendations", "comparisons")}},
          ("rationale", "evidence_refs", "creative_recommendations", "comparisons")),
)
