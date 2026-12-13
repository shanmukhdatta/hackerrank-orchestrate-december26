"""Run the evidence tools, validate decision facts, and assemble a campaign plan."""

import re
from dataclasses import asdict, dataclass, is_dataclass, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Optional, Protocol

from creative import CreativeInspector, CreativeObservation, CreativeQuery, ModelUsage, clearance_view
from evidence import CaseRequest, EvidenceStore
from metrics import (BookingLine, BoundRule, DecisionFacts, FixedBooking, MetricCalculator,
                     OutcomeSeries, PoolRule, ProposedTestTerms, RouteRule, SharedCap, comparison_payload,
                     comparison_summary, find_test, placement_forecast, required_clearance_sources, test_fields)
from schema import CampaignPlan


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments: dict
    extra_content: Optional[dict] = None


@dataclass(frozen=True)
class AgentTurn:
    messages: tuple[dict, ...]
    available_tools: tuple[str, ...] = ()


@dataclass(frozen=True)
class ModelTurn:
    calls: tuple[ToolCall, ...] = ()
    usage: tuple[ModelUsage, ...] = ()
    error: Optional[str] = None


class AgentModel(Protocol):
    def complete(self, turn: AgentTurn) -> ModelTurn:
        ...


@dataclass(frozen=True)
class CaseRun:
    request: CaseRequest
    plan: Optional[CampaignPlan]
    trace: tuple[dict, ...]
    usage: tuple[ModelUsage, ...]
    cache_updates: tuple[tuple[str, CreativeObservation], ...]
    error: Optional[str] = None


class CampaignAgent:
    def __init__(self, *, evidence: EvidenceStore, metrics: MetricCalculator,
                 creative: CreativeInspector, model: AgentModel):
        self._evidence = evidence
        self._metrics = metrics
        self._creative = creative
        self._model = model

    def run(self, request: CaseRequest) -> CaseRun:
        from prompts import SYSTEM_PROMPT

        evidence = self._evidence.load_case(request)
        case = _CaseTools(evidence, self._metrics, self._creative)
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json_text(request)},
        ]
        case.trace.append({"step": "load", "case_id": request.case_id, "as_of": request.as_of,
                           "source_ids": sorted(case.loaded), "gaps": evidence.gaps})
        repaired = False
        for _ in range(12):
            response = self._model.complete(AgentTurn(tuple(messages), case.available_tools()))
            case.usage.extend(response.usage)
            if response.error:
                return case.run(error=response.error)
            if not response.calls:
                if repaired:
                    return case.run(error="The model did not return a tool call after repair.")
                repaired = True
                messages.append({"role": "user", "content": "Repair the response by calling the next workflow tool."})
                continue
            messages.append({"role": "assistant", "content": None, "tool_calls": [
                {"id": call.call_id, "type": "function",
                 **({"extra_content": call.extra_content} if call.extra_content else {}),
                 "function": {"name": call.name, "arguments": json_text(call.arguments)}}
                for call in response.calls
            ]})
            for call in response.calls:
                try:
                    result = case.dispatch(call)
                except KeyError as exc:
                    result = {"error": f"Missing required field {exc} for {call.name}."}
                except (ValueError, TypeError, ArithmeticError) as exc:
                    hint = (' Call validate_decision with {"facts": []} if no explicit source quote states special terms.'
                            if call.name == "validate_decision" else "")
                    result = {"error": f"{exc}{hint}"}
                if isinstance(result, CampaignPlan):
                    return case.run(plan=result)
                messages.append({"role": "tool", "tool_call_id": call.call_id, "content": json_text(result)})
                if "error" in result:
                    case.trace.append({"step": "tool_error", "tool": call.name, "error": result["error"]})
                    if repaired:
                        return case.run(error=result["error"])
                    repaired = True
        return case.run(error="The tool loop reached its turn limit before a valid plan.")


class _CaseTools:
    def __init__(self, evidence, metrics, creative):
        self.evidence = evidence
        self.metrics = metrics
        self.creative = creative
        self.loaded = _source_registry(evidence)
        self.exposed = {evidence.request.case_id: evidence.request.question}
        self.trace = []
        self.usage = []
        self.cache_updates = {}
        self.retrieved = set()
        self.decision = None
        self.facts = DecisionFacts()
        self.inspections = {}
        self.creative_results = []

    def dispatch(self, call):
        handlers = {"brief": self.brief, "performance": self.performance, "comparisons": self.comparisons,
                    "inspect_creative": self.inspect, "validate_decision": self.validate, "finish": self.finish}
        if call.name not in handlers:
            raise ValueError("Unknown tool.")
        self.trace.append({"step": "tool_call", "tool": call.name, "arguments": call.arguments})
        data, ids = handlers[call.name](**call.arguments)
        if ids:
            self.exposed.update((identity, self.loaded[identity]) for identity in ids)
        self.retrieved.add(call.name)
        self.trace.append({"step": "tool_result", "tool": call.name, "source_ids": sorted(ids), "result": data})
        return data

    def available_tools(self):
        if "brief" not in self.retrieved:
            return ("brief",)
        if "performance" not in self.retrieved:
            return ("performance",)
        if self.evidence.comparisons and "comparisons" not in self.retrieved:
            return ("comparisons",)
        if self.decision is None:
            return ("performance", "comparisons", "inspect_creative", "validate_decision")
        return ("finish", "inspect_creative", "validate_decision")

    def run(self, *, plan=None, error=None):
        if error:
            self.trace.append({"step": "error", "detail": error})
        return CaseRun(self.evidence.request, plan, tuple(self.trace), tuple(self.usage),
                       tuple(self.cache_updates.items()), error)

    def brief(self, **_):
        e = self.evidence
        rows = (e.brief, *e.scopes, *e.ad_limits)
        return {"request": e.request, "brief": e.brief, "scopes": e.scopes, "limits": e.ad_limits}, _ids(rows)

    def performance(self, scope_ids=(), delivery_ids=(), include_funnel=False):
        e = self.evidence
        deliveries = tuple(row for row in (*e.deliveries, *e.reference_deliveries)
                           if (not scope_ids or row.scope_id in scope_ids)
                           and (not delivery_ids or row.delivery_id in delivery_ids))
        delivery_keys = {row.delivery_id for row in deliveries}
        variants = {row.ad_id for row in deliveries}
        scopes = {row.scope_id for row in deliveries}
        ads = tuple(row for row in e.ads if row.ad_id in variants)
        reference_scopes = tuple(row for row in e.reference_scopes if row.scope_id in scopes)
        outcomes = tuple(row for row in e.outcome_reports if row.delivery_id in delivery_keys)
        secondary = tuple(row for row in e.secondary_reports if row.delivery_id in delivery_keys)
        funnel = tuple(row for row in e.funnel_reports if row.delivery_id in delivery_keys) if include_funnel else ()
        return ({"deliveries": deliveries, "ads": ads, "reference_scopes": reference_scopes,
                 "outcomes": outcomes, "secondary": secondary, "funnel": funnel},
                _ids((*deliveries, *ads, *reference_scopes, *outcomes, *secondary, *funnel)))

    def comparisons(self, comparison_ids=()):
        e = self.evidence
        available = {row.comparison_id for row in e.comparisons}
        arms = tuple(row for row in e.comparisons if not comparison_ids or row.comparison_id in comparison_ids)
        if comparison_ids and not arms:
            arms = e.comparisons
        return {"assignments": arms, "video_segments": e.video_segments,
                "unmatched_comparison_ids": sorted(set(comparison_ids) - available)}, _ids((*arms, *e.video_segments))

    def inspect(self, **arguments):
        result = self.creative.inspect(self.evidence, CreativeQuery(**arguments))
        self.creative_results.append(result)
        self.usage.extend(result.usage)
        self.cache_updates.update(result.cache_updates)
        for asset in result.observations:
            if asset.details:
                if clearance_view(self.evidence, asset.source_id, result.served_window_ms, arguments.get("crop_top_pct")):
                    self.inspections.setdefault(asset.source_id, set()).add(result.ad_id)
                self.loaded[asset.source_id] = "\n".join(
                    filter(None, (self.loaded.get(asset.source_id), _source_text(asset.details)))
                )
        ids = {asset.source_id for asset in result.observations if asset.details}
        ids.update(result.segment_ids)
        if result.ad_id in self.loaded:
            ids.add(result.ad_id)
        return {"ad_id": result.ad_id, "copy": result.copy, "cta": result.cta,
                "assets": result.observations, "served_window_ms": result.served_window_ms,
                "segment_ids": result.segment_ids, "unresolved": result.unresolved}, ids

    def validate(self, facts):
        if not {"brief", "performance"} <= self.retrieved:
            raise ValueError("Retrieve brief and performance before validating.")
        typed = parse_decision_facts(facts, self.evidence, self.exposed, self.inspections)
        decision = self.metrics.calculate(self.evidence, typed)
        self.decision = decision
        self.facts = typed
        self.trace.append({"step": "calculation", "facts": typed, "validated_fact_sources": facts,
                           "decision": decision})
        exposed = {source for metric in decision.metrics for source in metric.source_ids}
        evidence = self.evidence
        extra_records = [row for group in (evidence.deliveries, evidence.reference_deliveries,
                                           evidence.outcome_reports, evidence.secondary_reports)
                         for row in group if row.source_id in exposed and row.source_id not in self.exposed]
        return {"allocations": decision.allocations, "unallocated_cents": decision.unallocated_cents,
                "metrics": [_metric_row(metric, decision.request) for metric in decision.metrics],
                "rejected": decision.rejected_routes, "forecasts": decision.forecasts,
                "metric_sources": [{"scope_id": metric.scope_id, "ad_id": metric.ad_id,
                                    "source_ids": metric.source_ids} for metric in decision.metrics],
                "source_records": extra_records, "test_feasibility": decision.test_feasibility}, exposed

    def finish(self, rationale, evidence_refs, creative_recommendations, comparisons):
        decision = self.decision
        if decision is None:
            raise ValueError("Validate the decision before finishing.")
        if not isinstance(evidence_refs, list) or not isinstance(comparisons, list):
            raise ValueError("Evidence references and comparisons are arrays.")
        for ref in evidence_refs:
            if not isinstance(ref, dict) or ref.get("source_id") not in self.exposed:
                raise ValueError("Cite a source_id exposed by a tool.")
        refs = list(evidence_refs)
        cited = {ref["source_id"] for ref in refs}

        def cite(source_id, detail):
            if source_id not in cited:
                refs.append({"source_id": source_id, "detail": detail})
                cited.add(source_id)

        for metric in decision.metrics:
            for source in (*metric.source_ids, *(metric.bounds.source_ids if metric.bounds else ())):
                cite(source, f"Metric input for {metric.ad_id} in {metric.scope_id}.")
        if any(not isinstance(row, dict) for row in comparisons):
            raise ValueError("Every comparison must be an object.")
        comparisons = [dict(row) for row in comparisons]
        for row in comparisons:
            if row.get("status") == "analyzed":
                expected = {arm.arm_id for arm in self.evidence.comparisons
                            if arm.comparison_id == row.get("comparison_id")}
                if "comparisons" not in self.retrieved or not expected or expected != set(row.get("arms", ())):
                    raise ValueError("Cite the retrieved recorded comparison and every recorded arm ID.")
                cite(row["comparison_id"], "Recorded assignments and controls for the completed comparison.")
                measured = self.metrics.comparison_arms(self.evidence, self.facts, row["comparison_id"])
                row["arm_results"] = comparison_payload(measured)
                original = row.get("finding", "")
                row["finding"] = comparison_summary(measured)
                if isinstance(original, str) and original and not re.search(r"\d|\b(?:caused|proved|proves)\b", original, re.I):
                    row["finding"] += " " + original
                for metric in measured.values():
                    for source in metric.source_ids:
                        if source in self.exposed:
                            cite(source, "Visible measurement used in the completed arm.")
        for row in comparisons:
            if row.get("status") == "proposed":
                test = find_test(decision, row)
                if test is not None:
                    row.update(test_fields(test))
        if not isinstance(creative_recommendations, list):
            raise ValueError("Creative recommendations must be an array.")
        for recommendation in creative_recommendations:
            if not isinstance(recommendation, dict):
                raise ValueError("Every creative recommendation must be an object.")
            reference = recommendation.get("reference")
            if isinstance(reference, str):
                self._cite_creative_reference(recommendation.get("ad_variant_id"), reference, cite)
            if "reference" in recommendation and not (
                recommendation.get("ad_variant_id") in cited or any(
                    recommendation.get("ad_variant_id") in self.inspections.get(source, ())
                    for source in cited
                ) or any(source in cited for source in _ids(self.evidence.video_segments))
            ):
                raise ValueError("Cite a copy, inspected asset, or served segment for the creative reference.")
        plan = CampaignPlan(decision.request.case_id,
                            [{"ad_variant_id": item.ad_id, "scope": {"scope_id": item.scope_id},
                              "allocation_usd": Decimal(item.amount_cents) / 100} for item in decision.allocations],
                            Decimal(decision.unallocated_cents) / 100,
                            [_metric_row(item, decision.request) for item in decision.metrics],
                            creative_recommendations, comparisons, refs, rationale)
        if decision.forecasts:
            for item in plan.decision_metrics:
                forecast = placement_forecast(decision, item["scope"]["scope_id"], item["ad_variant_id"])
                if forecast is not None:
                    item["forecast"] = forecast
        validation = self.metrics.validate_plan(plan, decision)
        self.trace.append({"step": "validation", "validation": validation})
        if not validation.valid:
            raise ValueError("Invalid plan: " + "; ".join(f"{i.field}: {i.message}" for i in validation.issues))
        self.trace.append({"step": "finish", "relied_on": sorted(cited), "plan": plan})
        return plan, set()

    def _cite_creative_reference(self, ad_id, reference, cite):
        stamps = [
            int(minutes) * 60000 + int(seconds) * 1000 + int((fraction or "0").ljust(3, "0"))
            for minutes, seconds, fraction in re.findall(r"\b(\d+):([0-5]\d)(?:\.(\d{1,3}))?", reference)
        ]
        for result in self.creative_results:
            if result.ad_id != ad_id:
                continue
            text = "\n".join((result.copy or "", result.cta or ""))
            if reference.casefold() in text.casefold():
                cite(ad_id, "Catalog copy or CTA supports the creative reference.")
            for asset in result.observations:
                if stamps:
                    matched = any(detail.timestamp_ms is not None
                                  and min(stamps) <= detail.timestamp_ms <= max(stamps)
                                  for detail in asset.details)
                else:
                    matched = any(reference.casefold() in
                                  f"{detail.description} {detail.on_screen_text}".casefold()
                                  for detail in asset.details)
                if matched:
                    cite(asset.source_id, f"Inspected creative observation for {reference}.")
                    for segment_id in result.segment_ids:
                        cite(segment_id, "Served segment used to locate the cited creative detail.")


def _metric_row(metric, request):
    row = {"ad_variant_id": metric.ad_id, "scope": {"scope_id": metric.scope_id},
           "primary": asdict(metric.primary), "secondary": asdict(metric.secondary),
           "spend_usd": metric.spend_usd, "qualifying_outcomes": metric.qualifying_outcomes}
    row["secondary"].update(operator=request.secondary_operator, limit=request.secondary_limit_pct,
                            meets_limit=metric.meets_limit, numerator=metric.numerator, denominator=metric.denominator)
    if metric.bounds is not None:
        row["bounds"] = asdict(metric.bounds)
    if metric.numerator is not None and metric.denominator and request.secondary_operator == "<=":
        row["secondary"]["tolerated_numerator"] = int(request.secondary_limit_pct * metric.denominator / 100)
    return row


def _ids(records):
    return {row.source_id for row in records}


def _source_text(obj):
    if is_dataclass(obj):
        return _source_text(asdict(obj))
    if isinstance(obj, dict):
        return "\n".join(_source_text(value) for value in obj.values() if value is not None)
    if isinstance(obj, (tuple, list)):
        return "\n".join(_source_text(value) for value in obj)
    return str(obj)


def _source_registry(evidence):
    registry = {evidence.request.case_id: evidence.request.question}
    for group in (evidence.scopes, evidence.reference_scopes, evidence.ads, evidence.deliveries,
                  evidence.reference_deliveries, evidence.outcome_reports, evidence.funnel_reports,
                  evidence.secondary_reports, evidence.ad_limits, evidence.comparisons, evidence.video_segments,
                  (evidence.brief,)):
        for row in group:
            current = registry.get(row.source_id)
            registry[row.source_id] = "\n".join(filter(None, (current, _source_text(row))))
    return registry


def parse_decision_facts(facts, evidence, exposed, inspections):
    if not isinstance(facts, list):
        raise ValueError("Facts must be an array.")
    routes = {(row.scope_id, row.ad_id) for row in evidence.deliveries}
    limits = {row.source_id: (row.scope_id, row.ad_id) for row in evidence.ad_limits}
    rules, shared, bookings, bounds, test_terms, pools = {}, [], [], [], [], []
    series, projected, market_limit, minimums = None, False, None, {}
    for fact in facts:
        ids, quote, values = tuple(fact["source_ids"]), fact["quote"], fact["values"]
        if not ids or any(identity not in exposed for identity in ids) or not quote.strip() or quote not in exposed[ids[0]]:
            raise ValueError("Each fact needs exposed source IDs and an exact quote from its first source.")
        kind = fact["kind"]
        if kind in ("route", "bounds", "minimum_outcomes", "pool"):
            route = (values["scope_id"], values["ad_id"])
            if route not in routes or any(source in limits and limits[source] != route for source in ids):
                raise ValueError("Fact sources must match the named delivery route.")
        if kind == "route":
            unit = values.get("capacity_unit")
            if unit is not None and unit != "qualifying_outcomes":
                raise ValueError("Unsupported capacity unit.")
            amount = _quoted_money(values.get("contribution_per_outcome"), quote)
            clears = values.get("cleared", True)
            verified = False
            if clears is True and "cleared" in values:
                media = [source for source in ids if route[1] in inspections.get(source, ())]
                ad = next(ad for ad in evidence.ads if ad.ad_id == route[1])
                copy_proof = route[1] in ids and bool(ad.ad_copy or ad.cta)
                required = required_clearance_sources(evidence, *route)
                if not media and not copy_proof:
                    raise ValueError("Positive creative clearance needs an asset observation or catalog copy citation.")
                if required and (not required <= set(ids) or ad.media_paths and not media):
                    raise ValueError("Cite the applicable creative restrictions and inspected asset for clearance.")
                verified = True
            rule = RouteRule(*route, unit, clears, ids, amount, values.get("contribution_includes_incentive", False),
                             clearance_verified=verified)
            if route in rules and rules[route] != rule:
                raise ValueError("Submit one consolidated fact per route.")
            rules[route] = rule
        elif kind == "shared_cap":
            keys = tuple(tuple(key) for key in values["routes"])
            if not keys or any(key not in routes for key in keys):
                raise ValueError("Shared cap routes must be in the case.")
            shared.append(SharedCap(keys, _quoted_money(values["amount_usd"], quote, required=True), ids))
        elif kind == "booking":
            lines = []
            for line in values["lines"]:
                key = (line["scope_id"], line["ad_id"])
                if key not in routes:
                    raise ValueError("Booking names a route outside the case.")
                counts = tuple(_quoted_count(line.get(field), quote) for field in
                               ("projected_outcomes", "projected_numerator", "projected_denominator"))
                lines.append(BookingLine(*key, _quoted_money(line["price_usd"], quote, required=True), *counts))
            bookings.append(FixedBooking(values["booking_id"], tuple(lines), ids,
                                         tuple(values.get("exclusive_groups", ())),
                                         _quoted_date(values.get("starts_on"), quote, evidence.request.as_of),
                                         _quoted_date(values.get("ends_on"), quote, evidence.request.as_of)))
        elif kind == "booking_policy":
            projected = values["projected_booking_guardrail"] is True
            market_limit = _quoted_value(values.get("market_limit_pct"), re.findall(r"(\d+(?:\.\d+)?)\s*%", quote))
        elif kind == "bounds":
            counts = (
                _quoted_count(values["known_events"], quote, required=True),
                _quoted_count(values["reviewed_count"], quote, required=True),
                _quoted_count(values["cohort_size"], quote, required=True),
                _quoted_count(values["max_events_per_unresolved"], quote, required=True),
            )
            bounds.append(BoundRule(*route, *counts, ids))
        elif kind == "test":
            arms = values.get("arm_costs_usd")
            if arms is not None:
                if len(arms) != 2:
                    raise ValueError("Test costs must describe two arms.")
                arms = tuple(_quoted_money(value, quote, required=True) for value in arms)
            fee = _quoted_money(values.get("fee_usd"), quote) if "fee_usd" in values else Decimal(0)
            total = _quoted_money(values.get("quoted_total_usd"), quote)
            if total is not None and (arms is not None or "fee_usd" in values):
                raise ValueError("Submit the signed all-in quote or price its arms and fees.")
            counts = tuple(_quoted_count(values.get(field), quote) for field in
                           ("delivery_days", "reporting_days", "minimum_per_arm", "available_per_arm"))
            test_terms.append(ProposedTestTerms(
                arms, ids, fee, _quoted_date(values.get("result_deadline"), quote, evidence.request.as_of),
                _quoted_date(values.get("starts_on"), quote, evidence.request.as_of), *counts, total, values.get("test_id"),
            ))
        elif kind == "outcome_series":
            prefix = values["measurement_prefix"]
            if not any((report.measurement_definition or "").startswith(prefix) for report in evidence.outcome_reports):
                raise ValueError("The outcome series must match a report definition.")
            series = OutcomeSeries(prefix, ids)
        elif kind == "minimum_outcomes":
            minimums[route] = (_quoted_count(values["count"], quote, required=True), ids)
        elif kind == "pool":
            delivery_ids = tuple(values["delivery_ids"])
            expected = {row.delivery_id for row in evidence.deliveries if (row.scope_id, row.ad_id) == route}
            if len(delivery_ids) < 2 or len(set(delivery_ids)) != len(delivery_ids) or set(delivery_ids) != expected:
                raise ValueError("Pool facts must name all distinct deliveries for that route.")
            if not set(delivery_ids) <= set(ids):
                raise ValueError("Cite each delivery supporting the pool.")
            pools.append(PoolRule(*route, delivery_ids))
        else:
            raise ValueError("Unrecognized decision fact.")
    for route, (minimum, source_ids) in minimums.items():
        rule = rules.get(route, RouteRule(*route))
        rules[route] = replace(rule, minimum_outcomes=minimum, source_ids=tuple(dict.fromkeys((*rule.source_ids, *source_ids))))
    return DecisionFacts(route_rules=tuple(rules.values()), shared_caps=tuple(shared),
                         fixed_bookings=tuple(bookings) if bookings or projected else None,
                         projected_booking_guardrail=projected, market_limit_pct=market_limit,
                         bounds=tuple(bounds), test_terms=tuple(test_terms), outcome_series=series, pools=tuple(pools))


def _quoted_date(value, quote, cutoff):
    if value is None:
        return None
    parsed = date.fromisoformat(value)
    if value in quote:
        return parsed
    if parsed.year == cutoff.year or str(parsed.year) in quote:
        month = parsed.strftime("%B")
        day = parsed.day
        if re.search(rf"\b(?:{month}|{month[:3]})\.?\s+0?{day}\b|\b0?{day}\s+(?:{month}|{month[:3]})\b",
                     quote, re.I):
            return parsed
    raise ValueError("The date must be present in the quoted evidence.")


def _quoted_money(value, quote, *, required=False):
    return _quoted_value(value, re.findall(r"(?:\$|USD\s*)([\d,]+(?:\.\d+)?)", quote, re.I), required=required)


def _quoted_value(value, tokens, *, required=False):
    if value is None and not required:
        return None
    if isinstance(value, bool):
        raise ValueError("Expected a numeric amount.")
    try:
        number = Decimal(str(value))
        amounts = {Decimal(str(token).replace(",", "")) for token in tokens}
    except InvalidOperation:
        raise ValueError("Expected a valid numeric amount.") from None
    if not number.is_finite() or number < 0 or number not in amounts:
        raise ValueError("The amount must be present in the quoted evidence.")
    return number


def _quoted_count(value, quote, *, required=False):
    words = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
    tokens = re.findall(r"\d[\d,]*(?:\.\d+)?", quote)
    tokens.extend(index for index, word in enumerate(words) if re.search(rf"\b{word}\b", quote, re.I))
    number = _quoted_value(value, tokens, required=required)
    if number is None:
        return None
    if number != number.to_integral_value():
        raise ValueError("Expected a whole count.")
    return int(number)


def json_text(value):
    import json

    def encode(obj):
        if isinstance(obj, Decimal):
            return int(obj) if obj == obj.to_integral_value() else float(obj)
        if isinstance(obj, date):
            return obj.isoformat()
        if is_dataclass(obj):
            return asdict(obj)
        if isinstance(obj, (set, frozenset)):
            return sorted(obj)
        raise TypeError(f"Unexpected JSON value: {type(obj).__name__}")

    return json.dumps(value, default=encode, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
