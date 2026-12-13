"""Deterministic case metrics and funding decisions."""

import re
from dataclasses import asdict, dataclass, replace
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from itertools import combinations
from typing import Optional

from evidence import CaseEvidence, CaseRequest
from schema import CampaignPlan, ValidationIssue, _validate_plan_shape


@dataclass(frozen=True)
class RouteRule:
    scope_id: str
    ad_id: str
    capacity_unit: Optional[str] = None
    cleared: Optional[bool] = True
    source_ids: tuple[str, ...] = ()
    contribution_per_outcome: Optional[Decimal] = None
    contribution_includes_incentive: bool = False
    minimum_outcomes: Optional[int] = None
    clearance_verified: bool = False


@dataclass(frozen=True)
class SharedCap:
    routes: tuple[tuple[str, str], ...]
    amount_usd: Decimal
    source_ids: tuple[str, ...]


@dataclass(frozen=True)
class BookingLine:
    scope_id: str
    ad_id: str
    price_usd: Decimal
    projected_outcomes: Optional[int] = None
    projected_numerator: Optional[int] = None
    projected_denominator: Optional[int] = None


@dataclass(frozen=True)
class FixedBooking:
    booking_id: str
    lines: tuple[BookingLine, ...]
    source_ids: tuple[str, ...]
    exclusive_groups: tuple[str, ...] = ()
    starts_on: Optional[date] = None
    ends_on: Optional[date] = None


@dataclass(frozen=True)
class BoundRule:
    scope_id: str
    ad_id: str
    known_events: int
    reviewed_count: int
    cohort_size: int
    max_events_per_unresolved: int
    source_ids: tuple[str, ...]


@dataclass(frozen=True)
class ProposedTestTerms:
    arm_costs_usd: Optional[tuple[Decimal, Decimal]]
    source_ids: tuple[str, ...]
    fee_usd: Optional[Decimal] = Decimal(0)
    result_deadline: Optional[date] = None
    starts_on: Optional[date] = None
    delivery_days: Optional[int] = None
    reporting_days: Optional[int] = None
    minimum_per_arm: Optional[int] = None
    available_per_arm: Optional[int] = None
    quoted_total_usd: Optional[Decimal] = None
    test_id: Optional[str] = None


@dataclass(frozen=True)
class OutcomeSeries:
    measurement_prefix: str
    source_ids: tuple[str, ...]


@dataclass(frozen=True)
class PoolRule:
    """Validated assignment of distinct, comparable deliveries to one route."""

    scope_id: str
    ad_id: str
    delivery_ids: tuple[str, ...]


@dataclass(frozen=True)
class DecisionFacts:
    """Verified case-specific directions supplied by the caller."""

    route_rules: tuple[RouteRule, ...] = ()
    shared_caps: tuple[SharedCap, ...] = ()
    fixed_bookings: Optional[tuple[FixedBooking, ...]] = None
    projected_booking_guardrail: bool = False
    market_limit_pct: Optional[Decimal] = None
    bounds: tuple[BoundRule, ...] = ()
    test_terms: tuple[ProposedTestTerms, ...] = ()
    outcome_series: Optional[OutcomeSeries] = None
    pools: tuple[PoolRule, ...] = ()


_FIXED_BOOKING = ("book at most one complete block", "reservations are full-budget alternatives",
                  "signed media plan offers three fixed booking options")
_SHARED_SCOPE = re.compile(r"The shared cap covers ([^.]+?) together\.", re.I)
_SHARED_REVISION = re.compile(
    r"shared cap published(?: and effective)? on (\d{4}-\d{2}-\d{2}) (?:was|is) \$([\d,]+(?:\.\d+)?)", re.I,
)
_PLACEMENT_APPROVAL = re.compile(
    r"\bplacement approval requires\b|\bproduction rule before authorizing spend\b|"
    r"\b(?:signed |current )?(?:creative|artwork|video|crop|caption) clearance\b", re.I,
)
_LIMIT_CLEARANCE = re.compile(
    r"\b(?:only (?:use|run|approve|clear|the)|must (?:show|include|use|display|retain|keep|run)|"
    r"keep (?:the|only) [^.]+ (?:visible|unchanged)|visible in the (?:opening|image|crop|served|first))\b", re.I,
)


def apply_case_requirements(evidence: CaseEvidence, facts: DecisionFacts) -> DecisionFacts:
    """Apply explicit structured wording even when a model omits the corresponding fact."""
    request = evidence.request
    question = request.question
    series = facts.outcome_series
    shared = facts.shared_caps
    bookings = facts.fixed_bookings
    if "latest signed seven-day reconciliation" in question.casefold():
        series = OutcomeSeries("Signed seven-day reconciliation.", (request.case_id,))
    if bookings is None and any(phrase in question.casefold() for phrase in _FIXED_BOOKING):
        bookings = ()
    group = _SHARED_SCOPE.search(question)
    if group:
        ad_ids = set(re.findall(r"\bad_\d+\b", group[1]))
        routes = tuple(sorted({(row.scope_id, row.ad_id) for row in evidence.deliveries if row.ad_id in ad_ids}))
        revisions = [(date.fromisoformat(published), Decimal(amount.replace(",", "")))
                     for published, amount in _SHARED_REVISION.findall(question)]
        available = [revision for revision in revisions if revision[0] <= request.as_of]
        if routes:
            # An unresolved effective amount closes the named group until sourced.
            amount = max(available)[1] if available else Decimal(0)
            named = set(routes)
            shared = tuple(cap for cap in shared
                           if request.case_id not in cap.source_ids or not set(cap.routes) <= named)
            shared = (*shared, SharedCap(routes, amount, (request.case_id,)))
    return replace(facts, outcome_series=series, shared_caps=shared, fixed_bookings=bookings)


def required_clearance_sources(evidence: CaseEvidence, scope_id: str, ad_id: str, start=None, end=None):
    """Return applicable explicit creative restrictions for one route."""
    cutoff = evidence.request.as_of
    first = start or cutoff
    last = end or first
    sources = {limit.source_id for limit in active_limits(evidence, (scope_id, ad_id), first, last)
               if _LIMIT_CLEARANCE.search(limit.reason)}
    if _PLACEMENT_APPROVAL.search(evidence.request.question):
        sources.add(evidence.request.case_id)
    return frozenset(sources)


@dataclass(frozen=True)
class Metric:
    name: str
    value: Optional[Decimal]
    unit: str
    status: str


@dataclass(frozen=True)
class SensitivityBounds:
    best_rate_pct: Decimal
    worst_rate_pct: Decimal
    max_additional_events: Optional[int]
    meets_limit: bool
    source_ids: tuple[str, ...]
    known_events: int
    reviewed_count: int
    cohort_size: int


@dataclass(frozen=True)
class PlacementMetrics:
    scope_id: str
    ad_id: str
    primary: Metric
    secondary: Metric
    meets_limit: Optional[bool]
    spend_usd: Decimal
    qualifying_outcomes: Optional[int]
    numerator: Optional[int]
    denominator: Optional[int]
    source_ids: tuple[str, ...]
    bounds: Optional[SensitivityBounds] = None


@dataclass(frozen=True)
class Allocation:
    scope_id: str
    ad_id: str
    amount_cents: int


@dataclass(frozen=True)
class RejectedRoute:
    scope_id: str
    ad_id: str
    reason: str


@dataclass(frozen=True)
class BookingForecast:
    booking_id: str
    spend_cents: int
    qualifying_outcomes: int
    net_value_usd: Optional[Decimal]
    source_ids: tuple[str, ...]
    routes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class TestFeasibility:
    estimated_cost_usd: Optional[Decimal]
    available_for_test_usd: Decimal
    fits_budget: Optional[bool]
    result_deadline: Optional[date]
    result_on: Optional[date]
    fits_deadline: Optional[bool]
    fits_enrollment: Optional[bool]
    source_ids: tuple[str, ...]
    test_id: Optional[str] = None
    minimum_per_arm: Optional[int] = None
    available_per_arm: Optional[int] = None


@dataclass(frozen=True)
class DecisionMath:
    request: CaseRequest
    metrics: tuple[PlacementMetrics, ...]
    allocations: tuple[Allocation, ...]
    unallocated_cents: int
    rejected_routes: tuple[RejectedRoute, ...]
    source_ids: frozenset[str]
    forecasts: tuple[BookingForecast, ...] = ()
    selected_bookings: tuple[str, ...] = ()
    test_feasibility: tuple[TestFeasibility, ...] = ()


@dataclass(frozen=True)
class PlanValidation:
    issues: tuple[ValidationIssue, ...]

    @property
    def valid(self) -> bool:
        return not self.issues


class _CaseMeasurements:
    def __init__(self, evidence, facts):
        self.sources = _sources(evidence)
        self.request = request = evidence.request
        outcome_reports = evidence.outcome_reports
        if facts.outcome_series is not None:
            series = facts.outcome_series
            outcome_reports = tuple(
                report for report in outcome_reports
                if series.measurement_prefix and series.source_ids and set(series.source_ids) <= self.sources
                and (report.measurement_definition or "").startswith(series.measurement_prefix)
            )
        self.primary = _latest((row for row in outcome_reports if row.stage == "outcome"),
                               "event", request.success_event, request.as_of)
        self.secondary = _latest(evidence.secondary_reports, "metric", request.secondary_metric, request.as_of)

    def measure(self, scope_id, ad_id, deliveries, *, pool, route_rule=None, bound_rule=None):
        request = self.request
        outcome_rows = [self.primary.get(delivery.delivery_id) for delivery in deliveries]
        guardrail_rows = [self.secondary.get(delivery.delivery_id) for delivery in deliveries]
        pool_outcomes = pool and len({row.measurement_definition for row in outcome_rows if row}) <= 1
        pool_secondary = pool and len({row.window_days for row in guardrail_rows if row}) <= 1
        source_ids = tuple(
            row.source_id for row in (*deliveries, *outcome_rows, *guardrail_rows) if row is not None
        )
        spend = sum((delivery.spend_usd for delivery in deliveries), Decimal(0))
        count, primary_status = _measurement(outcome_rows, "count", request.as_of, pool_outcomes)
        numerator, secondary_status = _measurement(guardrail_rows, "numerator", request.as_of, pool_secondary)
        denominator = _denominator(guardrail_rows, pool_secondary)
        value = None
        unit = "count" if request.objective == "max_confirmed_outcomes" else "USD"
        if count is not None:
            if request.objective == "max_confirmed_outcomes":
                value = Decimal(count)
            elif request.objective == "cost_per_outcome" and count:
                value = spend / count
            elif request.objective == "net_value":
                contribution = _contribution(request, route_rule)
                if contribution is not None:
                    value = count * contribution - spend
        if value is None and primary_status == "confirmed":
            primary_status = "unavailable"
        rate = Decimal(100) * numerator / denominator if numerator is not None and denominator else None
        if rate is None and secondary_status == "confirmed":
            secondary_status = "unavailable"
        verdict = _guardrail(numerator, denominator, request.secondary_operator, request.secondary_limit_pct)
        bounds = None
        if bound_rule and bound_rule.source_ids and set(bound_rule.source_ids) <= self.sources:
            bounds = _bounds(bound_rule, request)
            if bounds is not None:
                numerator, denominator = bound_rule.known_events, bound_rule.reviewed_count
                rate = Decimal(100) * numerator / denominator if denominator else None
                secondary_status = "partial_window"
                verdict = bounds.meets_limit
        return PlacementMetrics(
            scope_id, ad_id, Metric(request.objective, value, unit, primary_status),
            Metric(request.secondary_metric, rate, "percent", secondary_status), verdict,
            spend, count, numerator, denominator, source_ids, bounds,
        )


class MetricCalculator:
    def calculate(self, evidence: CaseEvidence, facts: DecisionFacts) -> DecisionMath:
        facts = apply_case_requirements(evidence, facts)
        request = evidence.request
        rules = {(rule.scope_id, rule.ad_id): rule for rule in facts.route_rules}
        pools = {(pool.scope_id, pool.ad_id): set(pool.delivery_ids) for pool in facts.pools}
        bound_rules = {(rule.scope_id, rule.ad_id): rule for rule in facts.bounds}
        measurements = _CaseMeasurements(evidence, facts)
        visible_sources = measurements.sources
        grouped = {}
        for delivery in evidence.deliveries:
            grouped.setdefault((delivery.scope_id, delivery.ad_id), []).append(delivery)
        metrics = [
            measurements.measure(*route, deliveries,
                                 pool=pools.get(route) == {delivery.delivery_id for delivery in deliveries},
                                 route_rule=rules.get(route), bound_rule=bound_rules.get(route))
            for route, deliveries in sorted(grouped.items())
        ]
        candidates, rejected = _candidates(evidence, facts, metrics)
        remaining = _cents(request.budget_usd)
        if facts.fixed_bookings is not None:
            allocations, forecasts, selected = _fixed_plan(evidence, facts, metrics, remaining)
            remaining -= sum(allocation.amount_cents for allocation in allocations)
            return DecisionMath(request, tuple(metrics), allocations, remaining, tuple(rejected),
                                visible_sources, forecasts, selected, _test_feasibility(facts.test_terms, remaining))
        scope_caps = {scope.scope_id: _cents(scope.max_spend_usd) for scope in evidence.scopes
                      if scope.max_spend_usd is not None}
        shared_remaining = [_cents(group.amount_usd) for group in facts.shared_caps]
        allocations = []
        for metric, ceiling in candidates:
            scope_id = metric.scope_id
            groups = [i for i, group in enumerate(facts.shared_caps) if (scope_id, metric.ad_id) in group.routes]
            amount = min(remaining, scope_caps.get(scope_id, remaining), ceiling,
                         *(shared_remaining[i] for i in groups))
            if amount > 0:
                allocations.append(Allocation(scope_id, metric.ad_id, amount))
                remaining -= amount
                if scope_id in scope_caps:
                    scope_caps[scope_id] -= amount
                for index in groups:
                    shared_remaining[index] -= amount
        return DecisionMath(request, tuple(metrics), tuple(allocations), remaining, tuple(rejected), visible_sources,
                            test_feasibility=_test_feasibility(facts.test_terms, remaining))

    def comparison_arms(self, evidence: CaseEvidence, facts: DecisionFacts, comparison_id: str):
        """Compute assigned-arm metrics from visible reports using the rollout measurement rules."""
        facts = apply_case_requirements(evidence, facts)
        measurements = _CaseMeasurements(evidence, facts)
        available = {delivery.delivery_id: delivery for delivery in (*evidence.deliveries, *evidence.reference_deliveries)}
        groups = {}
        for assignment in evidence.comparisons:
            if assignment.comparison_id == comparison_id and assignment.delivery_id in available:
                groups.setdefault(assignment.arm_id, {})[assignment.delivery_id] = available[assignment.delivery_id]
        rules = {(rule.scope_id, rule.ad_id): rule for rule in facts.route_rules}
        result = {}
        for arm_id, group in sorted(groups.items()):
            deliveries = tuple(group.values())
            routes = {(delivery.scope_id, delivery.ad_id) for delivery in deliveries}
            route = next(iter(routes)) if len(routes) == 1 else ("", "")
            contributions = {_contribution(evidence.request, rules.get(key)) for key in routes}
            rule = rules.get(route)
            if len(contributions) > 1 and evidence.request.objective == "net_value":
                rule = RouteRule(*route, contribution_per_outcome=Decimal(0), contribution_includes_incentive=True)
                metric = measurements.measure(*route, deliveries, pool=True, route_rule=rule)
                metric = replace(metric, primary=replace(metric.primary, value=None, status="unavailable"))
            else:
                if len(routes) > 1 and contributions and None not in contributions:
                    rule = RouteRule(*route, contribution_per_outcome=next(iter(contributions)),
                                     contribution_includes_incentive=True)
                metric = measurements.measure(*route, deliveries, pool=True, route_rule=rule)
            result[arm_id] = metric
        return result

    def validate_plan(self, plan: CampaignPlan, decision: DecisionMath) -> PlanValidation:
        issues = _validate_plan_shape(plan)
        if issues:
            return PlanValidation(tuple(issues))

        def add(field, message):
            issues.append(ValidationIssue(field, message, plan.case_id))

        if plan.case_id != decision.request.case_id:
            add("case_id", "Plan and decision identify different cases")
        if Fraction(plan.unallocated_budget_usd) * 100 != decision.unallocated_cents:
            add("unallocated_budget_usd", "Does not match the balance after rollout")
        planned = {
            (row["scope"]["scope_id"], row["ad_variant_id"]): Fraction(row["allocation_usd"]) * 100
            for row in plan.allocations
        }
        if len(planned) != len(plan.allocations) or planned != _allocation_totals(decision.allocations):
            add("allocations_json", "Allocations do not match the calculated plan")
        observed = {(metric.scope_id, metric.ad_id): metric for metric in decision.metrics}
        covered = set()
        for row in plan.decision_metrics:
            key = (row["scope"]["scope_id"], row["ad_variant_id"])
            metric = observed.get(key)
            if metric is None or key in covered:
                add("decision_metrics_json", f"Unexpected or duplicate placement {key}")
                continue
            covered.add(key)
            primary, secondary = row["primary"], row["secondary"]
            if not _matches_metric(primary, metric.primary):
                add("decision_metrics_json.primary", f"Does not match the calculated metric for {key}")
            if (not _matches_metric(secondary, metric.secondary) or secondary["meets_limit"] is not metric.meets_limit
                    or secondary["operator"] != decision.request.secondary_operator
                    or secondary["limit"] != decision.request.secondary_limit_pct):
                add("decision_metrics_json.secondary", f"Does not match the calculated guardrail for {key}")
            if ("spend_usd" in row and row["spend_usd"] != metric.spend_usd
                    or "qualifying_outcomes" in row and row["qualifying_outcomes"] != metric.qualifying_outcomes):
                add("decision_metrics_json", f"Incorrect supporting inputs for {key}")
            for field in ("numerator", "denominator"):
                if field in secondary and secondary[field] != getattr(metric, field):
                    add(f"decision_metrics_json.secondary.{field}", f"Incorrect underlying count for {key}")
            expected_bounds = asdict(metric.bounds) if metric.bounds else None
            if not _same_exported_values(row.get("bounds"), expected_bounds):
                add("decision_metrics_json.bounds", f"Bounds differ from the capacity audit for {key}")
            if not _same_exported_values(row.get("forecast"), placement_forecast(decision, *key)):
                add("decision_metrics_json.forecast", f"Forecast differs from the selected bookings for {key}")
        if observed.keys() - covered:
            add("decision_metrics_json", "A considered placement has no supporting metric entry")
        for ref in plan.evidence_refs:
            if ref["source_id"] not in decision.source_ids:
                add("evidence_refs_json", f"Evidence is unavailable at the cutoff: {ref['source_id']}")
        proposed = []
        for comparison in plan.comparisons:
            if comparison["status"] == "analyzed":
                if comparison["comparison_id"] not in decision.source_ids:
                    add("comparisons_json", "Analyzed comparison is unavailable at the cutoff")
            else:
                proposed.append(comparison)
                if ("available_for_test_usd" in comparison
                        and Fraction(comparison["available_for_test_usd"]) * 100 != decision.unallocated_cents):
                    add("comparisons_json", "Available test budget does not match the post-rollout balance")
        if decision.test_feasibility:
            identified = [find_test(decision, comparison) for comparison in proposed]
            if (not proposed or any(test is None for test in identified)
                    or len(set(identified)) != len(identified)
                    or any(not _matches_test(comparison, test) for comparison, test in zip(proposed, identified))):
                add("comparisons_json", "Proposed tests must match distinct calculated feasibility records")
        return PlanValidation(tuple(issues))


def _matches_test(comparison, test):
    if test.estimated_cost_usd is not None or "estimated_cost_usd" in comparison:
        if (comparison.get("estimated_cost_usd") != test.estimated_cost_usd
                or comparison.get("available_for_test_usd") != test.available_for_test_usd
                or "fits_budget" not in comparison or comparison["fits_budget"] is not test.fits_budget):
            return False
    return all(_same_exported_values(comparison.get(key), value) for key, value in test_fields(test).items()) and (
        test.result_deadline is not None or "fits_deadline" not in comparison
    )


def find_test(decision, comparison):
    if not decision.test_feasibility:
        return None
    identifier = comparison.get("test_id")
    if identifier is None and len(decision.test_feasibility) == 1:
        return decision.test_feasibility[0]
    return next((test for test in decision.test_feasibility if test.test_id == identifier and identifier is not None), None)


def test_fields(test):
    fields = {}
    if test.estimated_cost_usd is not None:
        fields.update(estimated_cost_usd=test.estimated_cost_usd, available_for_test_usd=test.available_for_test_usd,
                      fits_budget=test.fits_budget)
    if test.result_deadline is not None:
        fields.update(result_deadline=test.result_deadline.isoformat(), fits_deadline=test.fits_deadline)
        if test.result_on is not None:
            fields["result_on"] = test.result_on.isoformat()
    if test.minimum_per_arm is not None or test.available_per_arm is not None:
        fields.update(minimum_per_arm=test.minimum_per_arm, available_per_arm=test.available_per_arm,
                      fits_enrollment=test.fits_enrollment)
    return fields


def placement_forecast(decision, scope_id, ad_id):
    bookings = [asdict(booking) for booking in decision.forecasts
                if booking.booking_id in decision.selected_bookings and (scope_id, ad_id) in booking.routes]
    return {"status": "projected", "bookings": bookings} if bookings else None


def comparison_payload(arms):
    return {
        arm_id: {
            "primary": asdict(metric.primary), "secondary": asdict(metric.secondary),
            "meets_limit": metric.meets_limit, "spend_usd": metric.spend_usd,
            "qualifying_outcomes": metric.qualifying_outcomes,
        } for arm_id, metric in arms.items()
    }


def comparison_summary(arms):
    def display(metric):
        if metric.value is None:
            return metric.status
        if metric.unit == "count":
            return f"{metric.value} ({metric.status})"
        if metric.unit == "USD":
            return f"${metric.value:.2f} ({metric.status})"
        return f"{metric.value:.2f}% ({metric.status})"

    return " ".join(
        f"{arm_id}: {metric.primary.name} {display(metric.primary)}, "
        f"{metric.secondary.name} {display(metric.secondary)}, "
        f"guardrail { {True: 'pass', False: 'fail', None: 'unresolved'}[metric.meets_limit]}."
        for arm_id, metric in arms.items()
    )


def _same_exported_values(observed, expected):
    if isinstance(expected, dict):
        return (isinstance(observed, dict) and observed.keys() == expected.keys()
                and all(_same_exported_values(observed[key], value) for key, value in expected.items()))
    if isinstance(expected, (tuple, list)):
        return (isinstance(observed, (tuple, list)) and len(observed) == len(expected)
                and all(_same_exported_values(left, right) for left, right in zip(observed, expected)))
    if type(expected) is bool:
        return observed is expected
    if isinstance(expected, Decimal):
        return isinstance(observed, (int, Decimal)) and type(observed) is not bool and abs(observed - expected) <= Decimal("0.00000001")
    return observed == expected


def _test_feasibility(terms, balance_cents):
    result = []
    available = Decimal(balance_cents) / 100
    for term in terms:
        cost = term.quoted_total_usd
        if cost is None and term.arm_costs_usd is not None and term.fee_usd is not None:
            cost = sum(term.arm_costs_usd) + term.fee_usd
        result_on = None
        if term.starts_on is not None and term.delivery_days is not None and term.reporting_days is not None:
            result_on = term.starts_on + timedelta(days=term.delivery_days + term.reporting_days)
        fits_deadline = None if result_on is None or term.result_deadline is None else result_on <= term.result_deadline
        fits_enrollment = None
        if term.minimum_per_arm is not None and term.available_per_arm is not None:
            fits_enrollment = term.available_per_arm >= term.minimum_per_arm
        result.append(TestFeasibility(cost, available, None if cost is None else cost <= available,
                                      term.result_deadline, result_on, fits_deadline, fits_enrollment, term.source_ids,
                                      term.test_id, term.minimum_per_arm, term.available_per_arm))
    return tuple(result)


def _sources(evidence):
    groups = (evidence.scopes, evidence.reference_scopes, evidence.ads, evidence.deliveries,
              evidence.reference_deliveries, evidence.outcome_reports, evidence.funnel_reports,
              evidence.secondary_reports, evidence.ad_limits, evidence.comparisons, evidence.video_segments)
    sources = {evidence.request.case_id, evidence.brief.source_id}
    sources.update(row.source_id for group in groups for row in group)
    sources.update(path for ad in evidence.ads for path in ad.media_paths)
    return frozenset(sources)


def _matches_metric(field, metric):
    if (field["name"], field["unit"], field["status"]) != (metric.name, metric.unit, metric.status):
        return False
    if field["value"] is None or metric.value is None:
        return field["value"] is metric.value
    if metric.unit == "count":
        return field["value"] == metric.value
    return abs(Decimal(field["value"]) - metric.value) <= Decimal("0.005")


def _cents(amount):
    if not amount.is_finite() or amount < 0:
        raise ValueError("A monetary limit must be nonnegative and finite")
    return int(Fraction(amount) * 100)


def _contribution(request, rule):
    signed = rule is not None and rule.contribution_per_outcome is not None
    unit_value = rule.contribution_per_outcome if signed else request.outcome_value_usd
    if unit_value is None:
        return None
    incentive = 0 if signed and rule.contribution_includes_incentive else (request.incentive_cost_usd or 0)
    return unit_value - incentive


def active_limits(evidence, key, start, end):
    revisions = sorted(
        (limit for limit in evidence.ad_limits
         if (limit.scope_id, limit.ad_id) == key and limit.reported_on <= evidence.request.as_of
         and limit.effective_on <= end),
        key=lambda limit: (limit.effective_on, limit.reported_on, limit.source_id),
    )
    effective = {limit.effective_on: limit for limit in revisions}
    current = [limit for limit in effective.values() if limit.effective_on <= start]
    later = [limit for limit in effective.values() if limit.effective_on > start]
    return (*current[-1:], *later)


def _route_ceiling(evidence, metric, scope, ad, rule, start, end, *,
                   require_historical_guardrail=True, convert_capacity=True):
    if not scope.eligible or ad.ad_source != "campaign":
        return 0, "Ineligible scope or peer ad"
    key = (metric.scope_id, metric.ad_id)
    limits = active_limits(evidence, key, start, end)
    if scope.max_spend_usd == 0 or any(limit.max_spend_usd == 0 or limit.remaining_capacity == 0 for limit in limits):
        return 0, "Closed route"
    if rule is not None and rule.cleared is not True:
        return 0, "Creative clearance unresolved or denied"
    required = required_clearance_sources(evidence, *key, start, end)
    if required and (rule is None or not required <= set(rule.source_ids) or not rule.clearance_verified):
        return 0, "Creative restriction lacks affirmative observed clearance"
    if rule and rule.minimum_outcomes is not None and (metric.qualifying_outcomes or 0) < rule.minimum_outcomes:
        return 0, "Minimum settled qualifying outcomes not met"
    if require_historical_guardrail and metric.meets_limit is not True:
        return 0, "Secondary limit failed or unresolved"
    cap = _cents(evidence.request.budget_usd)
    for limit in limits:
        if limit.max_spend_usd is not None:
            cap = min(cap, _cents(limit.max_spend_usd))
        if limit.remaining_capacity is not None:
            if rule is None or rule.capacity_unit != "qualifying_outcomes" or limit.source_id not in rule.source_ids:
                return 0, "Capacity unit or matching rate unresolved"
            if not convert_capacity:
                continue
            if not metric.qualifying_outcomes or metric.spend_usd <= 0:
                return 0, "Capacity unit or matching rate unresolved"
            capacity_cents = int(Fraction(metric.spend_usd) * 100 * limit.remaining_capacity
                                 / metric.qualifying_outcomes)
            cap = min(cap, capacity_cents)
    return cap, None


def _candidates(evidence, facts, metrics):
    request = evidence.request
    scopes = {scope.scope_id: scope for scope in evidence.scopes}
    ads = {ad.ad_id: ad for ad in evidence.ads}
    rules = {(rule.scope_id, rule.ad_id): rule for rule in facts.route_rules}
    candidates = []
    rejected = []
    for metric in metrics:
        key = (metric.scope_id, metric.ad_id)
        cap, reason = _route_ceiling(evidence, metric, scopes[metric.scope_id], ads[metric.ad_id],
                                     rules.get(key), request.as_of, request.as_of)
        if reason is None and (metric.primary.status != "confirmed" or not metric.qualifying_outcomes
                               or metric.spend_usd <= 0):
            reason = "No supported qualifying outcome rate"
        if reason is None and request.objective == "net_value" and metric.primary.value <= 0:
            reason = "No positive incremental net value"
        if reason:
            rejected.append(RejectedRoute(*key, reason))
        else:
            candidates.append((metric, cap))
    candidates.sort(key=lambda pair: _rank(pair[0], request))
    return candidates, rejected


def _fixed_plan(evidence, facts, metrics, budget):
    request = evidence.request
    by_route = {(metric.scope_id, metric.ad_id): metric for metric in metrics}
    scopes = {scope.scope_id: scope for scope in evidence.scopes}
    ads = {ad.ad_id: ad for ad in evidence.ads}
    rules = {(rule.scope_id, rule.ad_id): rule for rule in facts.route_rules}
    eligible = []
    capacity_checks = {}
    for booking in sorted(facts.fixed_bookings, key=lambda option: option.booking_id):
        start = booking.starts_on or request.as_of
        end = booking.ends_on or start
        if not booking.lines or end < start:
            continue
        allocations = []
        ceilings = {}
        line_capacities = []
        projected = 0
        contribution = Decimal(0)
        for line in booking.lines:
            key = (line.scope_id, line.ad_id)
            metric = by_route.get(key)
            if metric is None:
                break
            cap, reason = _route_ceiling(evidence, metric, scopes[line.scope_id], ads[line.ad_id],
                                         rules.get(key), start, end,
                                         require_historical_guardrail=not facts.projected_booking_guardrail,
                                         convert_capacity=False)
            amount = _cents(line.price_usd)
            if reason or amount > cap or not amount or Fraction(line.price_usd) * 100 != amount:
                break
            count = line.projected_outcomes
            if count is None:
                if metric.qualifying_outcomes is None or metric.spend_usd <= 0:
                    break
                count = int(Fraction(line.price_usd) * metric.qualifying_outcomes / Fraction(metric.spend_usd))
            if count < 0:
                break
            capacities = [limit.remaining_capacity for limit in active_limits(evidence, key, start, end)
                          if limit.remaining_capacity is not None]
            capacity = min(capacities) if capacities else None
            if capacity is not None and count > capacity:
                break
            unit_value = _contribution(request, rules.get(key))
            if request.objective == "net_value" and unit_value is None:
                break
            contribution += count * (unit_value or 0) - line.price_usd
            projected += count
            allocations.append(Allocation(*key, amount))
            ceilings[key] = cap
            line_capacities.append((key, count, capacity))
        else:
            forecast = BookingForecast(booking.booking_id, sum(a.amount_cents for a in allocations), projected,
                                       contribution if request.objective == "net_value" else None,
                                       booking.source_ids, tuple(sorted(ceilings)))
            eligible.append((booking, tuple(allocations), ceilings, forecast))
            capacity_checks[booking.booking_id] = line_capacities

    best = ()
    best_score = None
    scope_caps = {scope.scope_id: _cents(scope.max_spend_usd) for scope in evidence.scopes
                  if scope.max_spend_usd is not None}
    for size in range(1, len(eligible) + 1):
        for group in combinations(eligible, size):
            groups = [label for booking, _, _, _ in group for label in booking.exclusive_groups]
            if len(set(groups)) != len(groups):
                continue
            spend = sum(forecast.spend_cents for _, _, _, forecast in group)
            if spend > budget:
                continue
            totals = _allocation_totals(allocation for _, allocations, _, _ in group for allocation in allocations)
            if any(totals.get(route, 0) > cap for _, _, caps, _ in group for route, cap in caps.items()):
                continue
            if any(sum(value for (scope_id, _), value in totals.items() if scope_id == key) > cap
                   for key, cap in scope_caps.items()):
                continue
            if any(sum(totals.get(key, 0) for key in cap.routes) > _cents(cap.amount_usd) for cap in facts.shared_caps):
                continue
            projected_lines = [line for booking, _, _, _ in group for line in capacity_checks[booking.booking_id]]
            if not _within_capacity(projected_lines):
                continue
            if facts.projected_booking_guardrail and not _projected_guardrails(
                (line for booking, _, _, _ in group for line in booking.lines), scopes, request, facts.market_limit_pct
            ):
                continue
            count = sum(forecast.qualifying_outcomes for _, _, _, forecast in group)
            if not count:
                continue
            if request.objective == "net_value":
                value = sum(forecast.net_value_usd for _, _, _, forecast in group)
                if value <= 0:
                    continue
                objective = -value
            elif request.objective == "cost_per_outcome":
                objective = Fraction(spend, count)
            else:
                objective = -count
            score = (objective, -count, tuple(booking.booking_id for booking, _, _, _ in group))
            if best_score is None or score < best_score:
                best, best_score = group, score
    totals = _allocation_totals(allocation for _, allocations, _, _ in best for allocation in allocations)
    return (
        tuple(Allocation(*route, amount) for route, amount in sorted(totals.items())),
        tuple(forecast for _, _, _, forecast in eligible),
        tuple(booking.booking_id for booking, _, _, _ in best),
    )


def _allocation_totals(allocations):
    totals = {}
    for allocation in allocations:
        key = (allocation.scope_id, allocation.ad_id)
        totals[key] = totals.get(key, 0) + allocation.amount_cents
    return totals


def _projected_guardrails(lines, scopes, request, market_limit):
    markets = {}
    for line in lines:
        numerator, denominator = line.projected_numerator, line.projected_denominator
        if numerator is None or denominator is None or not 0 <= numerator <= denominator or denominator == 0:
            return False
        scope = scopes[line.scope_id]
        key = (scope.country, scope.region)
        old_numerator, old_denominator = markets.get(key, (0, 0))
        markets[key] = old_numerator + numerator, old_denominator + denominator
    if market_limit is not None and not all(
        _guardrail(n, d, request.secondary_operator, market_limit) is True for n, d in markets.values()
    ):
        return False
    return _guardrail(sum(n for n, _ in markets.values()), sum(d for _, d in markets.values()),
                      request.secondary_operator, request.secondary_limit_pct) is True


def _within_capacity(lines):
    totals = {}
    for route, count, _ in lines:
        totals[route] = totals.get(route, 0) + count
    return all(capacity is None or totals[route] <= capacity for route, _, capacity in lines)


def _rank(metric, request):
    if request.objective == "cost_per_outcome":
        objective = Fraction(metric.spend_usd) / metric.qualifying_outcomes
    elif request.objective == "net_value":
        objective = -Fraction(metric.primary.value) / Fraction(metric.spend_usd)
    else:
        objective = -Fraction(metric.qualifying_outcomes) / Fraction(metric.spend_usd)
    if metric.bounds is not None:
        rate = Fraction(metric.bounds.worst_rate_pct)
    else:
        rate = Fraction(100 * metric.numerator, metric.denominator)
    threshold = Fraction(request.secondary_limit_pct)
    headroom = threshold - rate if request.secondary_operator == "<=" else rate - threshold
    return objective, -headroom, -metric.qualifying_outcomes, metric.scope_id, metric.ad_id


def _latest(rows, name_field, expected, cutoff):
    chosen = {}
    for row in rows:
        if row.reported_on > cutoff or getattr(row, name_field) != expected:
            continue
        previous = chosen.get(row.delivery_id)
        if previous is None or row.reported_on > previous.reported_on:
            chosen[row.delivery_id] = row
    return chosen


def _measurement(rows, field, cutoff, pool):
    if (len(rows) != 1 and not pool) or any(row is None for row in rows):
        return None, "unavailable"
    values = []
    pending = False
    for row in rows:
        value = getattr(row, field)
        if row.settles_on is not None and (value is None or row.settles_on > cutoff):
            pending = True
        elif value is None:
            return None, "unavailable"
        else:
            values.append(value)
    return (None, "pending") if pending else (sum(values), "confirmed")


def _denominator(rows, pool):
    if (len(rows) != 1 and not pool) or any(row is None or row.denominator is None for row in rows):
        return None
    return sum(row.denominator for row in rows)


def _bounds(rule, request):
    if not 0 <= rule.known_events <= rule.reviewed_count < rule.cohort_size or rule.max_events_per_unresolved < 0:
        return None
    low = rule.known_events
    high = low + (rule.cohort_size - rule.reviewed_count) * rule.max_events_per_unresolved
    if request.secondary_operator == "<=":
        best, worst = low, high
        allowed = max(0, int(Fraction(request.secondary_limit_pct) * rule.cohort_size / 100) - low)
    else:
        best, worst = high, low
        allowed = None
    passed = _guardrail(worst, rule.cohort_size, request.secondary_operator, request.secondary_limit_pct)
    return SensitivityBounds(Decimal(100) * best / rule.cohort_size, Decimal(100) * worst / rule.cohort_size,
                             allowed, passed, rule.source_ids, low, rule.reviewed_count, rule.cohort_size)


def _guardrail(numerator, denominator, operator, threshold):
    if numerator is None or denominator is None or denominator <= 0:
        return None
    left = 100 * numerator
    right = threshold * denominator
    if operator == "<=":
        return left <= right
    if operator == ">=":
        return left >= right
    raise ValueError(f"Unsupported secondary operator {operator!r}")
