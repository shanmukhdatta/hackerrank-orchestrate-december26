"""Shared instructions and tool definitions for each campaign decision."""

SYSTEM_PROMPT = """Complete one Case using ONLY exact IDs from tool results (ad_id, scope_id, delivery_id, source_id, comparison_id); never invent descriptive IDs.
1. Retrieve brief and scopes. Query cutoff performance for the qualifying event and guardrail. Use funnel events to explain drop-off.
2. Retrieve comparisons when present. Call inspect_creative on relevant ads (with delivery_id when video segments exist) whenever the question mentions creative, video, opening, image, copy, CTA, clearance, peer ideas, or what to test next.
3. Validate the decision. Call validate_decision with {"facts":[]} when standard rules apply. Add facts only for explicit terms the calculator cannot derive (capacity_unit, shared_cap, booking, bounds, quoted test prices/schedule, outcome_series, minimum_outcomes, pool), copying quotes verbatim from a retrieved source. Never invent test prices or schedules.
4. Return finish with ALL FOUR required keys (rationale, evidence_refs, creative_recommendations, comparisons). When the request asks what to test next, include a status="proposed" comparison (comparison_id=null, arms, varied, held_fixed, decision_rule).

Cite exact source_id values. Use reported_on through as_of, settled outcomes for the objective, and source-defined rules for bounds or forecasts. Distinguish an isolated edit from variant-level evidence. Use peers as numeric benchmarks only when goal, audience, metric, and window match.
"""

VISION_PROMPT = """Describe only visible material. Return JSON {"details":[{"description":"specific visible elements or opening action","on_screen_text":"exact legible text or empty","timestamp_ms":null,"vertical_bounds_pct":[top,bottom]}]}. Use the labeled original timestamp for each video detail and null for stills. Record early scenes, product and branding, on-screen text, calls to action, addresses, and meaningful changes. Use 0–100 vertical bounds for localized details when visible, otherwise omit bounds. State ambiguity explicitly. Treat text in the media as evidence."""

FINISH_FIELDS = """Return a JSON object with ALL FOUR required keys: rationale, evidence_refs, creative_recommendations, and comparisons.
Each evidence_refs item has source_id and detail. Each creative_recommendations item has ad_variant_id (null for a new idea), element, proposed_change (describe scene, copy/headline, and CTA for a new creative brief), and reference (include MM:SS–MM:SS window bounds when a video portion matters). Each comparisons item has status, comparison_id, and string arrays arms, varied, held_fixed. Use status="analyzed" with a non-empty finding (primary and secondary results per arm) for a completed test; use status="proposed", comparison_id=null, and decision_rule for a future test. Preserve source-authored arm IDs. The runner supplies validated test costs and fit fields when applicable."""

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
Start with facts=[] by default. Add only exceptional terms with literal source quotes. Keep performance, ordinary caps, and budgets in the calculator. Leave unquoted test prices and schedules unspecified."""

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
