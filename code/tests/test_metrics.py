import json

import pytest

from evidence import CaseRequest, EvidenceStore
from metrics import DecisionFacts, MetricCalculator


@pytest.fixture(scope="module")
def store(dataset):
    return EvidenceStore(dataset)


@pytest.mark.parametrize("index", range(37))
def test_reproduces_worked_case_metrics(index, sample_requests, worked_plans, store):
    row = tuple(sample_requests.values())[index]
    evidence = store.load_case(CaseRequest.from_row(row))
    result = MetricCalculator().calculate(evidence, DecisionFacts())
    actual = {(metric.scope_id, metric.ad_id): metric for metric in result.metrics}

    for worked in json.loads(worked_plans[row["case_id"]]["decision_metrics_json"]):
        metric = actual[worked["scope"]["scope_id"], worked["ad_variant_id"]]
        assert metric.primary.status == worked["primary"]["status"]
        assert metric.secondary.status == worked["secondary"]["status"]
        assert metric.meets_limit is worked["secondary"]["meets_limit"]
        for observed, expected in (
            (metric.primary.value, worked["primary"]["value"]),
            (metric.secondary.value, worked["secondary"]["value"]),
        ):
            if expected is None:
                assert observed is None
            else:
                assert float(observed) == pytest.approx(expected, abs=0.011)


def test_allocates_only_supported_routes_within_scope_ad_and_capacity_limits(sample_requests, worked_plans, store):
    from dataclasses import replace
    from decimal import Decimal

    from metrics import RouteRule

    evidence = store.load_case(CaseRequest.from_row(sample_requests["case_01"]))
    calculator = MetricCalculator()
    facts = DecisionFacts(route_rules=(RouteRule("scope_110", "ad_12", capacity_unit="qualifying_outcomes",
                                                source_ids=("ad-limit_01",)),))
    decision = calculator.calculate(evidence, facts)
    expected = {
        (row["scope"]["scope_id"], row["ad_variant_id"]): row["allocation_usd"] * 100
        for row in json.loads(worked_plans["case_01"]["allocations_json"])
    }
    assert {(a.scope_id, a.ad_id): a.amount_cents for a in decision.allocations} == expected
    assert decision.unallocated_cents == 1500

    lower_capacity = replace(evidence, ad_limits=(replace(evidence.ad_limits[0], remaining_capacity=2),))
    limited = calculator.calculate(lower_capacity, facts)
    assert {a.scope_id: a.amount_cents for a in limited.allocations} == {"scope_29": 11000, "scope_110": 1800}
    assert limited.unallocated_cents == 5200

    closed = replace(evidence, ad_limits=(replace(evidence.ad_limits[0], max_spend_usd=Decimal(0)),))
    decision = calculator.calculate(closed, facts)
    assert {a.scope_id: a.amount_cents for a in decision.allocations} == {"scope_29": 11000}
    assert decision.unallocated_cents == 7000


def test_fixed_quotes_floor_outcomes_and_rank_net_value_after_incentive(sample_requests, store):
    from dataclasses import replace
    from decimal import Decimal

    from metrics import BookingLine, FixedBooking, RouteRule

    evidence = store.load_case(CaseRequest.from_row(sample_requests["case_01"]))
    request = replace(evidence.request, objective="net_value", budget_usd=Decimal(101),
                      outcome_value_usd=Decimal(30), incentive_cost_usd=Decimal(5))
    facts = DecisionFacts(
        route_rules=(RouteRule("scope_110", "ad_12", capacity_unit="qualifying_outcomes",
                               source_ids=("ad-limit_01",)),),
        fixed_bookings=(
            FixedBooking("boston", (BookingLine("scope_110", "ad_12", Decimal(54)),), ("case_01",)),
            FixedBooking("seattle", (BookingLine("scope_29", "ad_13", Decimal(101)),), ("case_01",)),
        ),
    )
    decision = MetricCalculator().calculate(replace(evidence, request=request), facts)
    assert decision.selected_bookings == ("seattle",)
    assert [(f.booking_id, f.qualifying_outcomes, f.net_value_usd) for f in decision.forecasts] == [
        ("boston", 6, Decimal(96)), ("seattle", 16, Decimal(299)),
    ]
    assert decision.allocations[0].amount_cents == 10100
    assert decision.unallocated_cents == 0


def test_plan_validation_reconciles_worked_plan_and_rejects_tampering(sample_requests, worked_plans, store):
    from dataclasses import replace
    from decimal import Decimal

    from metrics import RouteRule
    from schema import CampaignPlan

    calculator = MetricCalculator()
    evidence = store.load_case(CaseRequest.from_row(sample_requests["case_01"]))
    decision = calculator.calculate(evidence, DecisionFacts(
        route_rules=(RouteRule("scope_110", "ad_12", "qualifying_outcomes", source_ids=("ad-limit_01",)),),
    ))
    row = worked_plans["case_01"]
    plan = CampaignPlan(
        row["case_id"], json.loads(row["allocations_json"], parse_float=Decimal),
        Decimal(row["unallocated_budget_usd"]), json.loads(row["decision_metrics_json"], parse_float=Decimal),
        json.loads(row["creative_recommendations_json"]), json.loads(row["comparisons_json"]),
        json.loads(row["evidence_refs_json"]), row["rationale"],
    )
    validation = calculator.validate_plan(plan, decision)
    assert validation.valid, validation.issues
    invalid = replace(plan, unallocated_budget_usd=Decimal(14),
                      evidence_refs=[{"source_id": "future-or-invented", "detail": "Unverified."}])
    validation = calculator.validate_plan(invalid, decision)
    assert not validation.valid
    assert {issue.field for issue in validation.issues} >= {"unallocated_budget_usd", "evidence_refs_json"}


def test_fixed_bundles_respect_aggregate_and_market_guardrails(scored_requests, store):
    from decimal import Decimal

    from metrics import BookingLine, FixedBooking

    for case_id, seattle, boston, ceiling, selected, unallocated in (
        ("case_293", "scope_291", "scope_292", None, ("boston", "seattle"), 0),
        ("case_442", "scope_293", "scope_294", Decimal(12), ("bundle",), 2000),
    ):
        evidence = store.load_case(CaseRequest.from_row(scored_requests[case_id]))
        facts = DecisionFacts(
            fixed_bookings=(
                FixedBooking("seattle", (BookingLine(seattle, "ad_13", Decimal(60), 12, 3, 20),),
                             (case_id,), ("seattle",)),
                FixedBooking("boston", (BookingLine(boston, "ad_12", Decimal(60), 8, 1, 20),),
                             (case_id,), ("boston",)),
                FixedBooking("bundle", (BookingLine(seattle, "ad_13", Decimal(42), 10, 1, 12),
                                        BookingLine(boston, "ad_12", Decimal(58), 7, 1, 18)),
                             (case_id,), ("seattle", "boston")),
            ), projected_booking_guardrail=True, market_limit_pct=ceiling,
        )
        result = MetricCalculator().calculate(evidence, facts)
        assert result.selected_bookings == selected
        assert result.unallocated_cents == unallocated


def test_fixed_cohort_bounds_authorize_only_worst_case_passes(scored_requests, store):
    from decimal import Decimal

    from metrics import BoundRule

    for case_id, scope, known, worst, passes, funded in (
        ("case_642", "scope_1462", 0, 2, True, "ad_191"),
        ("case_643", "scope_1464", 1, 3, False, "ad_107"),
    ):
        evidence = store.load_case(CaseRequest.from_row(scored_requests[case_id]))
        facts = DecisionFacts(bounds=(BoundRule(scope, "ad_191", known, 98, 100, 1, (case_id,)),))
        decision = MetricCalculator().calculate(evidence, facts)
        metric = next(m for m in decision.metrics if (m.scope_id, m.ad_id) == (scope, "ad_191"))
        assert metric.secondary.status == "partial_window"
        assert metric.bounds.best_rate_pct == Decimal(known)
        assert metric.bounds.worst_rate_pct == Decimal(worst)
        assert metric.bounds.max_additional_events == 2 - known
        assert metric.meets_limit is passes
        assert decision.allocations[0].ad_id == funded


def test_test_cost_uses_balance_after_rollout_without_debiting_it(sample_requests, worked_plans, store):
    from decimal import Decimal

    from metrics import ProposedTestTerms

    for case_id in ("case_636", "case_637"):
        evidence = store.load_case(CaseRequest.from_row(sample_requests[case_id]))
        fact = ProposedTestTerms((Decimal(25), Decimal(25)), source_ids=(case_id,))
        decision = MetricCalculator().calculate(evidence, DecisionFacts(test_terms=(fact,)))
        expected = json.loads(worked_plans[case_id]["comparisons_json"])[0]
        test = decision.test_feasibility[0]
        assert test.estimated_cost_usd == expected["estimated_cost_usd"]
        assert test.available_for_test_usd == expected["available_for_test_usd"]
        assert test.fits_budget is expected["fits_budget"]
        assert test.fits_deadline is None
        assert decision.unallocated_cents == int(worked_plans[case_id]["unallocated_budget_usd"]) * 100


def test_authoritative_report_series_excludes_newer_operational_dashboard(scored_requests, store):
    from metrics import OutcomeSeries

    evidence = store.load_case(CaseRequest.from_row(scored_requests["case_164"]))
    facts = DecisionFacts(outcome_series=OutcomeSeries("Signed seven-day reconciliation.", ("case_164",)))
    decision = MetricCalculator().calculate(evidence, facts)
    selected = next(metric for metric in decision.metrics if "delivery_923" in metric.source_ids)
    assert selected.qualifying_outcomes == 23
    assert "outcome-report_1879" in selected.source_ids
    assert "outcome-report_5212" not in selected.source_ids


def test_plan_validation_checks_proposed_test_against_calculated_balance(sample_requests, worked_plans, store):
    from decimal import Decimal

    from metrics import ProposedTestTerms
    from schema import CampaignPlan

    case_id = "case_637"
    calculator = MetricCalculator()
    evidence = store.load_case(CaseRequest.from_row(sample_requests[case_id]))
    decision = calculator.calculate(evidence, DecisionFacts(test_terms=(
        ProposedTestTerms((Decimal(25), Decimal(25)), source_ids=(case_id,)),
    )))
    row = worked_plans[case_id]
    proposal = json.loads(row["comparisons_json"])[0]
    proposal["fits_budget"] = True
    plan = CampaignPlan(
        case_id, json.loads(row["allocations_json"]), Decimal(row["unallocated_budget_usd"]),
        json.loads(row["decision_metrics_json"], parse_float=Decimal),
        [], [proposal], json.loads(row["evidence_refs_json"]), row["rationale"],
    )
    assert "comparisons_json" in {issue.field for issue in calculator.validate_plan(plan, decision).issues}


def test_pools_only_documented_compatible_deliveries_using_counts(sample_requests, store):
    from dataclasses import replace
    from datetime import date
    from decimal import Decimal

    from metrics import PoolRule

    evidence = store.load_case(CaseRequest.from_row(sample_requests["case_01"]))
    original = next(row for row in evidence.deliveries if row.delivery_id == "delivery_01")
    outcome = next(row for row in evidence.outcome_reports if row.source_id == "outcome-report_02")
    secondary = next(row for row in evidence.secondary_reports if row.source_id == "secondary-report_01")
    other = "later-cohort"
    evidence = replace(
        evidence,
        deliveries=(*evidence.deliveries, replace(original, delivery_id=other, delivery_date=date(2026, 5, 27),
                                                  spend_usd=Decimal(48))),
        outcome_reports=(*evidence.outcome_reports, replace(outcome, source_id="later-outcome", delivery_id=other,
                                                            count=8)),
        secondary_reports=(*evidence.secondary_reports, replace(secondary, source_id="later-secondary",
                                                                 delivery_id=other, numerator=7, denominator=75)),
    )
    facts = DecisionFacts(pools=(PoolRule("scope_110", "ad_13", ("delivery_01", other)),))
    decision = MetricCalculator().calculate(evidence, facts)
    metric = next(row for row in decision.metrics if (row.scope_id, row.ad_id) == ("scope_110", "ad_13"))
    assert metric.primary.value == 6
    assert (metric.numerator, metric.denominator, metric.secondary.value, metric.meets_limit) == (10, 100, 10, True)


def test_settlement_needs_a_visible_value_and_preserves_confirmed_zero(sample_requests, store):
    from dataclasses import replace
    from datetime import date

    calculator = MetricCalculator()
    request = CaseRequest.from_row(sample_requests["case_01"])
    before = store.load_case(replace(request, as_of=date(2026, 6, 7)))
    after = store.load_case(replace(request, as_of=date(2026, 6, 8)))
    assert all(report.source_id != "secondary-report_05" for report in before.secondary_reports)

    overdue = replace(before, request=after.request)
    for evidence, state, value, verdict in (
        (before, "pending", None, None),
        (overdue, "pending", None, None),
        (after, "confirmed", 0, True),
    ):
        result = calculator.calculate(evidence, DecisionFacts())
        metric = next(row for row in result.metrics if (row.scope_id, row.ad_id) == ("scope_29", "ad_12"))
        assert (metric.secondary.status, metric.secondary.value, metric.meets_limit) == (state, value, verdict)


def test_fixed_projection_cannot_exceed_remaining_capacity(sample_requests, store):
    from dataclasses import replace
    from decimal import Decimal

    from metrics import BookingLine, FixedBooking, RouteRule

    evidence = store.load_case(CaseRequest.from_row(sample_requests["case_01"]))
    evidence = replace(evidence, ad_limits=(replace(evidence.ad_limits[0], remaining_capacity=2),))
    facts = DecisionFacts(
        route_rules=(RouteRule("scope_110", "ad_12", "qualifying_outcomes", source_ids=("ad-limit_01",)),),
        fixed_bookings=(FixedBooking("signed", (BookingLine("scope_110", "ad_12", Decimal(15), 3),),
                                     ("case_01",)),),
    )
    decision = MetricCalculator().calculate(evidence, facts)
    assert decision.selected_bookings == ()
    assert decision.unallocated_cents == 18000


def test_explicit_case_terms_survive_empty_model_facts(scored_requests, store):
    signed = next(row for row in scored_requests.values()
                  if "latest signed seven-day reconciliation" in row["question"].casefold())
    evidence = store.load_case(CaseRequest.from_row(signed))
    decision = MetricCalculator().calculate(evidence, DecisionFacts())
    used = {identity for metric in decision.metrics for identity in metric.source_ids}
    signed_reports = {row.source_id for row in evidence.outcome_reports
                      if (row.measurement_definition or "").startswith("Signed seven-day reconciliation.")}
    dashboard_reports = {row.source_id for row in evidence.outcome_reports
                         if (row.measurement_definition or "").startswith("Operational dashboard")}
    assert used & signed_reports and not used & dashboard_reports

    import re
    request = next(row for row in scored_requests.values() if "The shared cap covers" in row["question"])
    evidence = store.load_case(CaseRequest.from_row(request))
    terms = re.findall(r"shared cap published and effective on (\d{4}-\d{2}-\d{2}) (?:was|is) \$(\d+)",
                       request["question"], re.I)
    expected = max((published, int(usd)) for published, usd in terms if published <= request["as_of"])[1]
    result = MetricCalculator().calculate(evidence, DecisionFacts())
    assert sum(row.amount_cents for row in result.allocations) <= expected * 100
