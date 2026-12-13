"""Evaluate CSV predictions against independently retrieved evidence and case traces."""

import argparse
import csv
import io
import json
import os
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Optional, Protocol, Sequence

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent import _source_text, json_text, parse_decision_facts
from creative import clearance_view, matches_media_reference, media_reference_parts
from evidence import CaseEvidence, CaseRequest, EvidenceStore
from main import _ChatProvider, _backend, _codex_provider, _rate, _visual_detail
from metrics import DecisionFacts, MetricCalculator, active_limits, comparison_payload, comparison_summary
from schema import CampaignPlan, OutputValidator

_AXES = ("Evidence", "Reasoning", "Decision")


@dataclass(frozen=True)
class EvaluationRun:
    case_id: str
    plan: Optional[CampaignPlan]
    trace: Optional[dict]
    schema_issues: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReviewRequest:
    evidence: CaseEvidence
    plan: CampaignPlan
    trace: tuple[dict, ...]
    reference: Optional[CampaignPlan]
    arms: dict


class RubricReviewer(Protocol):
    def review(self, request: ReviewRequest) -> tuple[str, ...]:
        """Return evidence-grounding issues; an unverified required claim is an issue."""
        ...


@dataclass(frozen=True)
class CaseVerdict:
    case_id: str
    evidence: tuple[str, ...]
    reasoning: tuple[str, ...]
    decision: tuple[str, ...]
    steps: tuple[str, ...]
    checks: dict[str, bool]
    reference: Optional[str] = None

    @property
    def passed(self):
        return not (self.evidence or self.reasoning or self.decision)


@dataclass(frozen=True)
class EvaluationResult:
    verdicts: tuple[CaseVerdict, ...]
    run_issues: tuple[str, ...]
    evaluation_md: str
    usage_report_md: str

    @property
    def passed(self):
        return not self.run_issues and all(verdict.passed for verdict in self.verdicts)


class Evaluator:
    def __init__(self, *, evidence: EvidenceStore, metrics: MetricCalculator,
                 reviewer: Optional[RubricReviewer] = None, references: Optional[dict[str, CampaignPlan]] = None):
        self._evidence = evidence
        self._metrics = metrics
        self._reviewer = reviewer or EvidenceRubric()
        self._references = references or {}

    def evaluate(self, cases: Sequence[CaseRequest], runs: Sequence[EvaluationRun]) -> EvaluationResult:
        expected = {case.case_id for case in cases}
        if len(expected) != len(cases):
            raise ValueError("Expected requests must have unique case IDs.")
        counts = Counter(run.case_id for run in runs)
        index = {run.case_id: run for run in runs if counts[run.case_id] == 1}
        run_issues = [f"Unexpected case {case_id}" for case_id in sorted(counts.keys() - expected)]
        run_issues.extend(f"Duplicate run for {case_id}" for case_id, count in counts.items() if count > 1)
        prior_reviews = len(getattr(self._reviewer, "usage", ()))
        verdicts = tuple(self._evaluate_case(case, index.get(case.case_id)) for case in cases)
        usage = _usage_report(cases, index, getattr(self._reviewer, "usage", ())[prior_reviews:])
        return EvaluationResult(verdicts, tuple(run_issues), _evaluation_report(verdicts, run_issues), usage)

    def _evaluate_case(self, case, run):
        schema_ok = run is not None and not run.schema_issues and run.plan is not None
        checks = {"Schema": schema_ok, "Budget": False, "Guardrail": False}
        if not schema_ok:
            detail = ("Missing prediction or duplicate run",) if run is None else (
                run.schema_issues or ("Missing valid prediction",)
            )
            return CaseVerdict(case.case_id, ("No verifiable plan",), ("No metrics to verify",), detail, (), checks)
        plan = run.plan
        evidence = self._evidence.load_case(case)
        trace = run.trace or {}
        auditing = _audit_trace(evidence, plan, trace)
        evidence_issues = list(auditing.issues)
        reasoning, decision_issues = [], []
        facts = DecisionFacts()
        calculation = next((step for step in reversed(auditing.steps) if step.get("step") == "calculation"), None)
        if calculation is None:
            evidence_issues.append("Trace has no decision calculation.")
            reasoning.append("Calculation inputs are missing.")
        else:
            try:
                facts = parse_decision_facts(calculation["validated_fact_sources"], evidence,
                                             auditing.exposed, auditing.inspections)
            except (ValueError, KeyError, TypeError, ArithmeticError):
                evidence_issues.append("Trace decision facts are not supported by visible source excerpts.")
        decision = self._metrics.calculate(evidence, facts)

        for issue in self._metrics.validate_plan(plan, decision).issues:
            message = f"{issue.field} · {issue.message}"
            if issue.field in ("allocations_json", "unallocated_budget_usd"):
                decision_issues.append(message)
            elif issue.field in ("evidence_refs_json", "case_id"):
                evidence_issues.append(message)
            else:
                reasoning.append(message)
        amounts = _amounts(plan)
        spent = sum(amounts.values(), Decimal(0))
        checks["Budget"] = (
            len(amounts) == len(plan.allocations)
            and spent <= case.budget_usd
            and spent + plan.unallocated_budget_usd == case.budget_usd
            and all(amount * 100 == (amount * 100).to_integral_value() for amount in amounts.values())
        )
        if not checks["Budget"]:
            decision_issues.append("Rollout spend and the remaining balance do not reconcile in cents.")

        hard_issues, guardrails_ok = _hard_decision(evidence, facts, decision, amounts)
        checks["Guardrail"] = guardrails_ok
        decision_issues.extend(hard_issues)
        reference = self._references.get(case.case_id)
        comparison = None
        if reference is not None:
            comparisons = _compare_reference(plan, reference)
            comparison = "Matches worked allocation and decision metrics." if not comparisons else " ".join(comparisons)
        arm_metrics = {
            row["comparison_id"]: self._metrics.comparison_arms(evidence, facts, row["comparison_id"])
            for row in plan.comparisons if row["status"] == "analyzed"
        }
        reasoning.extend(self._reviewer.review(ReviewRequest(evidence, plan, auditing.steps, reference, arm_metrics)))
        relevant = tuple(dict.fromkeys(_step_label(step) for step in auditing.steps
                                      if step.get("step") in ("tool_result", "calculation", "finish")
                                      and step.get("tool") != "finish"))
        return CaseVerdict(case.case_id, _unique(evidence_issues), _unique(reasoning), _unique(decision_issues),
                           relevant, checks, comparison)


@dataclass(frozen=True)
class _TraceAudit:
    steps: tuple[dict, ...]
    issues: tuple[str, ...]
    exposed: dict[str, str]
    inspections: dict[str, set[str]]


def _records(evidence):
    return (evidence.brief, *evidence.scopes, *evidence.reference_scopes, *evidence.ads, *evidence.deliveries,
            *evidence.reference_deliveries, *evidence.outcome_reports, *evidence.funnel_reports,
            *evidence.secondary_reports, *evidence.ad_limits, *evidence.comparisons, *evidence.video_segments)


def _audit_trace(evidence, plan, trace):
    case = evidence.request
    issues = []
    rows = {}
    for row in _records(evidence):
        rows.setdefault(row.source_id, []).append(row)
    asset_ids = {path for ad in evidence.ads for path in ad.media_paths}
    visible = set(rows) | {case.case_id} | asset_ids
    source_text = {identity: "\n".join(_source_text(row) for row in matches) for identity, matches in rows.items()}
    exposed = {case.case_id: case.question}
    inspections = {}
    original_steps = trace.get("trace")
    steps = tuple(step for step in original_steps if isinstance(step, dict)) if isinstance(original_steps, list) else ()
    if trace.get("case_id") != case.case_id or trace.get("as_of") != case.as_of.isoformat() or trace.get("error"):
        issues.append("Trace is missing, failed, or identifies a different case or cutoff.")
    if trace.get("request") != _portable(case):
        issues.append("Trace request differs from the supplied case.")
    if trace.get("plan") != _portable(plan):
        issues.append("Trace plan differs from the prediction CSV.")

    successful = set()
    pending_call = None
    for step in steps:
        kind, tool = step.get("step"), step.get("tool")
        if kind == "tool_call":
            pending_call = step
        if kind == "load" and (step.get("case_id"), step.get("as_of")) != (case.case_id, case.as_of.isoformat()):
            issues.append("Load step identifies a different case or cutoff.")
        if kind not in ("load", "tool_result", "finish"):
            continue
        reported_ids = step.get("relied_on", ()) if kind == "finish" else step.get("source_ids", ())
        if not isinstance(reported_ids, (list, tuple)) or any(not isinstance(key, str) for key in reported_ids):
            issues.append("Trace includes malformed source IDs.")
            continue
        unknown = sorted(set(reported_ids) - visible)
        if unknown:
            issues.append("Sources outside the visible case evidence: " + ", ".join(unknown))
        if kind != "tool_result" or not isinstance(step.get("result"), dict):
            continue
        if pending_call is None or pending_call.get("tool") != tool:
            issues.append(f"{tool} result does not follow its tool request.")
        arguments = pending_call.get("arguments", {}) if pending_call else {}
        pending_call = None
        payload = step["result"]
        verified = set()
        if tool == "brief":
            if payload.get("brief") != _portable(evidence.brief):
                issues.append("Retrieved brief differs from the campaign brief.")
            else:
                verified.add(evidence.brief.source_id)
            if payload.get("scopes") != _portable(evidence.scopes):
                issues.append("Retrieved scopes differ from the eligible and ineligible case scopes.")
            else:
                verified.update(scope.scope_id for scope in evidence.scopes)
        if tool in ("performance", "comparisons", "brief", "validate_decision"):
            keys = {"performance": ("deliveries", "ads", "reference_scopes", "outcomes", "secondary", "funnel"),
                    "comparisons": ("assignments", "video_segments"), "brief": ("limits",),
                    "validate_decision": ("source_records",)}[tool]
            for key in keys:
                for raw in payload.get(key, ()):
                    candidates = _record_candidates(raw, rows)
                    if not candidates or raw not in candidates:
                        identity = _record_identity(raw)
                        issues.append(f"{tool} returned a changed or cutoff-ineligible {key} record ({identity}).")
                    else:
                        verified.add(_record_identity(raw))
        if tool == "inspect_creative":
            ad_id = payload.get("ad_id")
            variant = next((ad for ad in evidence.ads if ad.ad_id == ad_id), None)
            if variant is not None and (payload.get("copy"), payload.get("cta")) == (variant.ad_copy, variant.cta):
                verified.add(ad_id)
            delivery = next((item for item in (*evidence.deliveries, *evidence.reference_deliveries)
                             if item.delivery_id == arguments.get("delivery_id") and item.ad_id == ad_id), None)
            windows = [segment for segment in evidence.video_segments
                       if delivery and segment.delivery_id == delivery.delivery_id
                       and segment.source_id in payload.get("segment_ids", ())]
            verified.update(segment.source_id for segment in windows)
            window = (min(row.segment_start_ms for row in windows), max(row.segment_end_ms for row in windows)) if windows else None
            if payload.get("served_window_ms") != (list(window) if window else None):
                issues.append("Creative inspection reports a different served window than its segment records.")
            for asset in payload.get("assets", ()):
                if not isinstance(asset, dict):
                    issues.append("Trace includes malformed creative inspection evidence.")
                    continue
                identity = asset.get("source_id")
                if variant is None or identity not in variant.media_paths:
                    issues.append("Creative inspection is linked to the wrong ad asset.")
                elif asset.get("details"):
                    if windows and any(detail.get("timestamp_ms") is not None
                                       and not any(row.segment_start_ms <= detail["timestamp_ms"] <= row.segment_end_ms
                                                   for row in windows) for detail in asset["details"]):
                        issues.append("Creative observation is outside its served segment.")
                        continue
                    if clearance_view(evidence, identity, window, arguments.get("crop_top_pct")):
                        inspections.setdefault(identity, set()).add(ad_id)
                    source_text[identity] = "\n".join(filter(None, (
                        source_text.get(identity), _source_text(asset["details"]),
                    )))
                    verified.add(identity)
        if set(reported_ids) - verified - exposed.keys():
            issues.append(f"{tool} claims exposure without returning the cited records.")
        successful.add(tool)
        exposed.update((identity, source_text[identity]) for identity in verified if identity in source_text)
    for tool in ("brief", "performance"):
        if tool not in successful:
            issues.append(f"No successful {tool} retrieval in the trace.")
    finish = next((step for step in reversed(steps) if step.get("step") == "finish"), None)
    if finish is None or finish.get("plan") != _portable(plan):
        issues.append("Trace has no matching finish step.")
    for ref in plan.evidence_refs:
        identity = ref["source_id"]
        if identity not in exposed:
            issues.append(f"Cited source was not exposed by a tool: {identity}")
    return _TraceAudit(steps, _unique(issues), exposed, inspections)


def _record_identity(raw):
    if not isinstance(raw, dict):
        return "malformed"
    return next((raw[key] for key in ("source_id", "delivery_id", "ad_id", "scope_id") if key in raw), None)


def _record_candidates(raw, rows):
    identity = _record_identity(raw)
    if not isinstance(identity, str):
        return ()
    return tuple(_portable(item) for item in rows.get(identity, ()))


def _hard_decision(evidence, facts, decision, amounts):
    issues = []
    passing = True
    by_scope = {scope.scope_id: scope for scope in evidence.scopes}
    by_ad = {ad.ad_id: ad for ad in evidence.ads}
    metrics = {(m.scope_id, m.ad_id): m for m in decision.metrics}
    accepted = {(row.scope_id, row.ad_id): Decimal(row.amount_cents) / 100 for row in decision.allocations}
    for (scope_id, ad_id), amount in amounts.items():
        scope, ad, metric = by_scope.get(scope_id), by_ad.get(ad_id), metrics.get((scope_id, ad_id))
        if not scope or not scope.eligible or not ad or ad.ad_source != "campaign" or metric is None:
            issues.append(f"{scope_id}/{ad_id} is ineligible or has no campaign delivery.")
        if metric is None or (metric.meets_limit is not True and not (
                facts.projected_booking_guardrail and accepted.get((scope_id, ad_id)) == amount
        )):
            issues.append(f"{scope_id}/{ad_id} has an unresolved or failed guardrail.")
            passing = False
        if not facts.fixed_bookings:
            for limit in active_limits(evidence, (scope_id, ad_id), evidence.request.as_of, evidence.request.as_of):
                if limit.remaining_capacity == 0 or limit.max_spend_usd is not None and amount > limit.max_spend_usd:
                    issues.append(f"{scope_id}/{ad_id} exceeds the active cap {limit.source_id}.")
        if accepted.get((scope_id, ad_id), Decimal(0)) < amount:
            issues.append(f"{scope_id}/{ad_id} exceeds independently supported spend.")
    for scope_id, scope in by_scope.items():
        if scope.max_spend_usd is not None and sum(amount for (sid, _), amount in amounts.items()
                                                   if sid == scope_id) > scope.max_spend_usd:
            issues.append(f"{scope_id} exceeds its scope spend cap.")
    for cap in facts.shared_caps:
        if sum(amounts.get(route, Decimal(0)) for route in cap.routes) > cap.amount_usd:
            issues.append("Combined spend exceeds a shared cap.")
    return issues, passing


class EvidenceRubric:
    """Deterministic checks for traceable qualitative and comparison claims."""

    def review(self, request: ReviewRequest) -> tuple[str, ...]:
        e, plan, trace, reference = request.evidence, request.plan, request.trace, request.reference
        issues = []
        citations = {row["source_id"] for row in plan.evidence_refs}
        by_ad = {ad.ad_id: ad for ad in e.ads}
        media = {}
        for step in trace:
            if step.get("step") == "tool_result" and step.get("tool") == "inspect_creative":
                result = step.get("result", {})
                group = media.setdefault(result.get("ad_id"), [])
                group.extend(asset for asset in result.get("assets", ()) if asset.get("details")
                             and asset.get("source_id") in citations)
        for creative in plan.creative_recommendations:
            ad_id = creative["ad_variant_id"]
            if ad_id is not None and ad_id not in by_ad:
                issues.append(f"Creative recommendation uses invisible variant {ad_id}.")
                continue
            if "reference" in creative:
                reference_text = creative["reference"]
                ad = by_ad.get(ad_id)
                copy = (ad.ad_copy or "") + "\n" + (ad.cta or "") if ad else ""
                copy_supported = ad_id in citations and reference_text.casefold() in copy.casefold()
                if ad_id is None:
                    copy_supported = any(
                        variant_id in citations and reference_text.casefold() in
                        ((variant.ad_copy or "") + "\n" + (variant.cta or "")).casefold()
                        for variant_id, variant in by_ad.items()
                    )
                if not copy_supported and not _media_reference(reference_text, ad_id, media, e, citations):
                    issues.append(f"Creative reference for {ad_id} lacks matching inspected or exact copy evidence.")
        known = {}
        for assignment in e.comparisons:
            known.setdefault(assignment.comparison_id, set()).add(assignment.arm_id)
        analyzed = set()
        proposals = []
        for comparison in plan.comparisons:
            if comparison["status"] == "analyzed":
                identity = comparison["comparison_id"]
                analyzed.add(identity)
                if identity not in citations or set(comparison["arms"]) != known.get(identity):
                    issues.append(f"Completed comparison {identity} lacks both recorded arms or a citation.")
                if not comparison["varied"] or not comparison["held_fixed"]:
                    issues.append(f"Completed comparison {identity} needs varied and held-fixed conditions.")
                if not re.search(r"\d", comparison["finding"]):
                    issues.append(f"Completed comparison {identity} needs checkable arm results.")
                elif not _finding_matches_records(comparison, request.arms.get(identity, {})):
                    issues.append(f"Completed comparison {identity} does not match the recorded arm metrics.")
            else:
                proposals.append(comparison)
                if len(set(comparison["arms"])) != 2 or not comparison["varied"] or not comparison["held_fixed"]:
                    issues.append("Proposed test needs two arms, a change, and controls.")
                if "estimated_cost_usd" in comparison:
                    remaining = plan.unallocated_budget_usd
                    cost = comparison["estimated_cost_usd"]
                    fits = None if cost is None else cost <= remaining
                    if comparison["available_for_test_usd"] != remaining or comparison["fits_budget"] is not fits:
                        issues.append("Proposed test cost or fit does not reconcile to the rollout balance.")
        if reference is not None:
            expected_tests = [row for row in reference.comparisons if row["status"] == "proposed"]
            required = {row["comparison_id"] for row in reference.comparisons if row["status"] == "analyzed"}
            if required - analyzed:
                issues.append("Missing completed comparison(s): " + ", ".join(sorted(required - analyzed)))
            if reference.creative_recommendations and not plan.creative_recommendations:
                issues.append("Missing creative recommendation called for in the worked case.")
            if expected_tests and not proposals:
                issues.append("Missing proposed test called for in the worked case.")
            for test in expected_tests:
                if "estimated_cost_usd" in test and not any(
                    proposal.get("estimated_cost_usd") == test["estimated_cost_usd"] for proposal in proposals
                ):
                    issues.append("Missing the worked two-arm test cost.")
                if "fits_deadline" in test and not any("fits_deadline" in proposal for proposal in proposals):
                    issues.append("Missing the requested test deadline check.")
        question = e.request.question.casefold()
        test_question = re.search(r"\b(?:test|experiment|pilot|comparison|arms)\b", question)
        priced = re.search(r"\b(?:per[- ]arm|for each arm|each arm costs|setup fee|signed test quote)\b", question)
        deadline = re.search(r"\b(?:settle|report|results?|readout|decide)\b[^.?!]{0,45}\bby\s+"
                             r"(?:\d{4}-\d{2}-\d{2}|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|"
                             r"jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b",
                             question)
        if test_question and priced and not any("estimated_cost_usd" in proposal for proposal in proposals):
            issues.append("The request gives a two-arm price or fee and needs a cost check.")
        if test_question and deadline and not any("fits_deadline" in proposal for proposal in proposals):
            issues.append("The request sets a test result deadline and needs a timing check.")
        return _unique(issues)


class ModelRubric:
    """Optional qualitative review after deterministic checks have passed."""

    def __init__(self, provider):
        self._provider = provider
        self.usage = []

    def review(self, request):
        issues = EvidenceRubric().review(request)
        if issues:
            return issues
        if not (request.plan.creative_recommendations or request.plan.comparisons):
            return ()
        citations = {item["source_id"] for item in request.plan.evidence_refs}
        evidence = [row for row in _records(request.evidence) if row.source_id in citations]
        creative = [step["result"] for step in request.trace
                    if step.get("step") == "tool_result" and step.get("tool") == "inspect_creative"]
        message, calls = self._provider.complete(
            [{"role": "system", "content": (
                "Review the campaign plan's qualitative creative and comparison claims against the supplied evidence. "
                "Require exact support for the placement, served media, claimed isolated changes, and proposed test controls. "
                "Return a JSON object with an issues array of specific unsupported or unresolved claims."
            )}, {"role": "user", "content": json_text({"question": request.evidence.request.question,
                "plan": request.plan, "evidence": evidence, "inspections": creative})}],
            response_format={"type": "json_object"},
        )
        self.usage.extend(calls)
        try:
            findings = json.loads(message["content"])["issues"]
            if isinstance(findings, list) and all(isinstance(item, str) and item.strip() for item in findings):
                return tuple(findings)
        except (TypeError, ValueError, KeyError):
            pass
        return ("The qualitative reviewer did not produce a verifiable result.",)


def _finding_matches_records(comparison, arms):
    # The runner emits canonical per-arm findings. Verify both structured fields and prose.
    if not arms or set(arms) != set(comparison["arms"]):
        return False
    return (comparison.get("arm_results") == _portable(comparison_payload(arms))
            and comparison["finding"].startswith(comparison_summary(arms)))


def _media_reference(reference, ad_id, media, evidence, citations):
    parts = media_reference_parts(reference)
    if len(parts) > 1:
        return all(_media_reference(part, ad_id, media, evidence, citations) for part in parts)
    asset_groups = media.items() if ad_id is None else ((ad_id, media.get(ad_id, ())),)
    stamps = [int(minutes) * 60000 + int(seconds) * 1000 + int((fraction or "0").ljust(3, "0"))
              for minutes, seconds, fraction in re.findall(r"\b(\d+):([0-5]\d)(?:\.(\d{1,3}))?", reference)]
    for variant_id, assets in asset_groups:
        if stamps:
            deliveries = {row.delivery_id for row in (*evidence.deliveries, *evidence.reference_deliveries)
                          if row.ad_id == variant_id}
            windows = [(row.segment_start_ms, row.segment_end_ms) for row in evidence.video_segments
                       if row.delivery_id in deliveries and row.source_id in citations]
            if windows and not all(any(start <= stamp <= end for start, end in windows) for stamp in stamps):
                continue
        for asset in assets:
            try:
                details = tuple(_visual_detail(detail) for detail in asset["details"])
            except (KeyError, TypeError, ValueError):
                continue
            if matches_media_reference(reference, asset["source_id"], details):
                return True
    return False


def _compare_reference(plan, reference):
    differences = []
    if _amounts(plan) != _amounts(reference) or plan.unallocated_budget_usd != reference.unallocated_budget_usd:
        differences.append("Rollout differs from the worked allocation or balance.")
    actual = {(row["scope"]["scope_id"], row["ad_variant_id"]): row for row in plan.decision_metrics}
    mismatches = 0
    for observed in reference.decision_metrics:
        key = observed["scope"]["scope_id"], observed["ad_variant_id"]
        row = actual.get(key)
        if row is None or row["secondary"]["meets_limit"] != observed["secondary"]["meets_limit"]:
            mismatches += 1
            continue
        for metric in ("primary", "secondary"):
            a, b = row[metric], observed[metric]
            x, y = a["value"], b["value"]
            if a["status"] != b["status"] or (x is None) != (y is None) or x is not None and abs(x - y) > Decimal(".00500001"):
                mismatches += 1
                break
    if mismatches:
        differences.append(f"{mismatches} worked metric entries differ or are absent.")
    return differences


def _unique(issues):
    return tuple(dict.fromkeys(issues))


def _amounts(plan):
    return {(row["scope"]["scope_id"], row["ad_variant_id"]): Decimal(row["allocation_usd"])
            for row in plan.allocations}


def _portable(value):
    return json.loads(json_text(value), parse_float=Decimal)


def _step_label(step):
    if step.get("step") == "tool_result":
        return f"{step.get('tool')} ({len(step.get('source_ids', []))} sources)"
    return step["step"]


def _evaluation_report(verdicts, issues):
    count = len(verdicts)
    lines = ["# Campaign evaluation", "", "| Axis or check | Passed | Failed |", "| --- | ---: | ---: |"]
    for axis in _AXES:
        passed = sum(not getattr(verdict, axis.lower()) for verdict in verdicts)
        lines.append(f"| {axis} | {passed} | {count-passed} |")
    for key in ("Schema", "Budget", "Guardrail"):
        passed = sum(verdict.checks[key] for verdict in verdicts)
        lines.append(f"| {key} compliance | {passed} | {count-passed} |")
    passed = sum(verdict.passed for verdict in verdicts)
    lines.extend((f"| Overall | {passed} | {count-passed} |", ""))
    if issues:
        lines.extend(["## Run issues", "", *(f"- {issue}" for issue in issues), ""])
    for verdict in verdicts:
        lines.extend((f"## {verdict.case_id} — {'PASS' if verdict.passed else 'FAIL'}", ""))
        for axis in _AXES:
            problems = getattr(verdict, axis.lower())
            lines.append(f"- **{axis}** {'FAIL · ' + ' '.join(problems) if problems else 'PASS'}")
        if verdict.reference:
            lines.append(f"- **Worked reference** {verdict.reference}")
        lines.extend((f"- **Relevant trace steps** {', '.join(verdict.steps) or 'Unavailable'}", ""))
    return "\n".join(lines) + "\n"


def _accumulate_usage(totals, call):
    if not isinstance(call, dict):
        return
    key = tuple(str(call.get(field, "unknown")) for field in ("kind", "provider", "model"))
    total = totals.setdefault(key, [0, 0, 0, Decimal(0), 0, 0])
    total[0] += 1
    inputs, outputs, cost = (call.get(field) for field in ("input_tokens", "output_tokens", "cost_usd"))
    total[1] += inputs or 0
    total[2] += outputs or 0
    total[3] += Decimal(cost or 0)
    total[4] += inputs is None or outputs is None
    total[5] += cost is None


def _usage_report(cases, index, review_usage=()):
    totals, cached, cold = {}, {}, set()
    valid_traces = 0
    cached_input = reasoning_output = 0
    for case in cases:
        run = index.get(case.case_id)
        if run is None or not isinstance(run.trace, dict) or not isinstance(run.trace.get("usage"), list):
            continue
        valid_traces += 1
        for step in run.trace.get("trace", ()):
            if step.get("step") != "tool_result" or step.get("tool") != "inspect_creative":
                continue
            for asset in step.get("result", {}).get("assets", ()):
                key = asset.get("cache_key")
                if key and asset.get("cache_hit"):
                    cached.setdefault(key, asset.get("preparation_usage", []))
                elif key:
                    cold.add(key)
        for call in run.trace["usage"]:
            _accumulate_usage(totals, call)
            if isinstance(call, dict) and call.get("provider") == "Codex CLI (ChatGPT)":
                cached_input += call.get("cached_input_tokens") or 0
                reasoning_output += call.get("reasoning_output_tokens") or 0
    columns = [sum(values[i] for values in totals.values()) for i in range(6)]
    count = len(cases)
    scripted = bool(totals) and all(key[1] == "scripted-test" for key in totals)
    lines = ["# Agent usage report", "", f"Requests: {count}. Usage-bearing traces: {valid_traces}.",
             "Run mode: scripted adapters. No remote model calls were made." if scripted else
             "Usage is taken from the supplied traces. Unknown token counts and prices are shown separately.", "",
             "| Kind | Provider | Model | Calls | Input tokens recorded | Output tokens recorded | Estimated USD recorded | Token counts unavailable | Cost unavailable | Tokens/request | USD/request |",
             "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for key, values in (*sorted(totals.items()), (("**Total**", "", ""), columns)):
        complete = count and valid_traces == count
        average_tokens = f"{Decimal(values[1]+values[2]) / count:.4f}" if complete and not values[4] else "unknown"
        average_cost = f"{Decimal(values[3]) / count:.8f}" if complete and not values[5] else "unknown"
        displayed = [*values]
        if values[0] and values[0] == values[5]:
            displayed[3] = "unavailable"
        lines.append("| " + " | ".join(map(str, (*key, *displayed, average_tokens, average_cost))) + " |")
    if any(key[1] == "Codex CLI (ChatGPT)" for key in totals):
        lines.extend(("", "Codex used ChatGPT authentication. The CLI reports tokens, "
                      "and does not provide a USD charge. Unknown costs are excluded from recorded estimates.",
                      f"Recorded Codex cached input tokens: {cached_input}.",
                      f"Recorded Codex reasoning output tokens: {reasoning_output}."))
    if count and valid_traces == count and not columns[4]:
        lines.extend(("", f"Average input tokens/request: {Decimal(columns[1]) / count:.4f}.",
                      f"Average output tokens/request: {Decimal(columns[2]) / count:.4f}.",
                      f"Average total tokens/request: {Decimal(columns[1]+columns[2]) / count:.4f}."))
    else:
        lines.extend(("", "Average tokens/request: unavailable with incomplete token counts."))
    if count and valid_traces == count and not columns[5]:
        lines.append(f"Average estimated USD/request: ${Decimal(columns[3]) / count:.8f}.")
    else:
        lines.append("Average estimated USD/request: unavailable with incomplete costs.")
    lines.append(f"Total input and output tokens recorded: {columns[1] + columns[2]}.")
    prior = {key: calls for key, calls in cached.items() if key not in cold}
    if prior:
        preparation = {}
        for calls in prior.values():
            for call in calls:
                _accumulate_usage(preparation, call)
        lines.extend(("", "## Cached VLM preparation used by this run", "",
                      "Preparation calls are counted once per reused cache key, separate from the run above.",
                      f"Reused assets with unavailable preparation usage: {sum(not calls for calls in prior.values())}.", "",
                      "| Kind | Provider | Model | Calls | Input tokens | Output tokens | Estimated USD | Missing token counts | Missing costs |",
                      "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"))
        for key, values in sorted(preparation.items()):
            displayed = [*values]
            if values[0] and values[0] == values[5]:
                displayed[3] = "unavailable"
            lines.append("| " + " | ".join(map(str, (*key, *displayed))) + " |")
        combined = [columns[i] + sum(row[i] for row in preparation.values()) for i in range(6)]
        estimate = "unavailable" if combined[0] and combined[0] == combined[5] else str(combined[3])
        lines.extend(("", f"Total recorded tokens including cached preparation: {combined[1] + combined[2]}.",
                      f"Total recorded estimated USD including cached preparation: {estimate}."))
    if review_usage:
        reviewed = {}
        for call in review_usage:
            _accumulate_usage(reviewed, asdict(call))
        lines.extend(("", "## Evaluation reviewer usage", "",
                      "Reviewer usage is separate from the model calls that generated the CSV.", "",
                      "| Kind | Provider | Model | Calls | Input tokens | Output tokens | Estimated USD | Missing token counts | Missing costs |",
                      "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"))
        for key, values in sorted(reviewed.items()):
            displayed = [*values]
            if values[0] and values[0] == values[5]:
                displayed[3] = "unavailable"
            lines.append("| " + " | ".join(map(str, (*key, *displayed))) + " |")
    return "\n".join(lines) + "\n"


def _load_plans(payload, expected):
    validation = OutputValidator().validate_csv(payload, expected_case_ids=expected)
    global_issues = tuple(issue.message for issue in validation.issues if issue.case_id is None)
    problems = {}
    for issue in validation.issues:
        if issue.case_id is not None:
            problems.setdefault(issue.case_id, []).append(f"{issue.field}: {issue.message}")
    if global_issues:
        return {}, {case_id: global_issues for case_id in expected}
    plans = {}
    for row in csv.DictReader(io.StringIO(payload.decode("utf-8"), newline="")):
        case_id = row["case_id"]
        if case_id not in expected or case_id in problems:
            continue
        decode = lambda field: json.loads(row[field], parse_float=Decimal)
        plans[case_id] = CampaignPlan(case_id, decode("allocations_json"), Decimal(row["unallocated_budget_usd"]),
                                      decode("decision_metrics_json"), decode("creative_recommendations_json"),
                                      decode("comparisons_json"), decode("evidence_refs_json"), row["rationale"])
    return plans, {identity: tuple(issues) for identity, issues in problems.items()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, default=Path("dataset"))
    parser.add_argument("--requests", "--input", dest="requests", type=Path, required=True)
    parser.add_argument("--predictions", "--output", dest="predictions", type=Path, required=True)
    trace_input = parser.add_mutually_exclusive_group()
    trace_input.add_argument("--traces-dir", type=Path)
    trace_input.add_argument("--traces", type=Path, help="JSONL bundle (defaults to the prediction CSV's sibling bundle).")
    parser.add_argument("--out-dir", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--review-model", help="Optional model for qualitative review using the selected backend.")
    parser.add_argument("--case-id", action="append", help="Evaluate only these cases after validating CSV coverage.")
    options = parser.parse_args(argv)
    try:
        return _run(options)
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
        print(f"Evaluation failed: {exc}", file=sys.stderr)
        return 2


def _load_traces(options):
    traces = {}
    if options.traces_dir:
        for path in sorted(options.traces_dir.glob("*.json")):
            try:
                trace = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
            except (OSError, ValueError):
                trace = None
            traces.setdefault(path.stem, []).append(trace if isinstance(trace, dict) else None)
        return traces
    path = options.traces or options.predictions.with_name(options.predictions.stem + ".traces.jsonl")
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            trace = json.loads(line, parse_float=Decimal)
            if not isinstance(trace, dict) or not isinstance(trace.get("case_id"), str):
                raise ValueError("Trace bundle contains a record with no case identity.")
            traces.setdefault(trace["case_id"], []).append(trace)
    return traces


def _run(options):
    dataset, output = options.dataset_dir.resolve(), options.out_dir.resolve()
    if output.is_relative_to(dataset):
        raise ValueError("Evaluation output must be outside the dataset.")
    for name in ("evaluation.md", "usage_report.md"):
        target = (output / name).resolve()
        if target.is_relative_to(dataset) or target in (options.requests.resolve(), options.predictions.resolve()):
            raise ValueError("Evaluation report path overlaps an input.")
    with options.requests.open(encoding="utf-8", newline="") as stream:
        cases = tuple(CaseRequest.from_row(row) for row in csv.DictReader(stream))
    expected = {case.case_id for case in cases}
    if not cases or len(expected) != len(cases) or any(not re.fullmatch(r"case_\d+", case_id) for case_id in expected):
        raise ValueError("Requests must have unique case IDs of the form case_<number>.")
    plans, problems = _load_plans(options.predictions.read_bytes(), expected)
    sample = dataset / "sample_output.csv"
    references = {}
    if sample.exists():
        raw = sample.read_bytes()
        sample_ids = {row["case_id"] for row in csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""))}
        references, reference_issues = _load_plans(raw, sample_ids)
        if reference_issues:
            raise ValueError("The worked output fixture is malformed.")
    if options.case_id:
        if set(options.case_id) - expected:
            raise ValueError("The selected case is absent from requests.")
        cases = tuple(case for case in cases if case.case_id in options.case_id)
    traces = _load_traces(options)
    selected = {case.case_id for case in cases}
    runs = []
    for identity in sorted(selected | (set(traces) - expected) | (set(problems) - expected)):
        for trace in traces.get(identity, (None,)):
            runs.append(EvaluationRun(identity, plans.get(identity), trace, problems.get(identity, ())))
    reviewer = None
    if options.review_model:
        if _backend() == "codex":
            provider = _codex_provider("Reviewer", options.review_model)
        else:
            base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
            key = os.environ.get("OPENAI_API_KEY")
            prices = tuple(_rate(f"CAMPAIGN_REVIEW_{direction}_USD_PER_MTOK") for direction in ("INPUT", "OUTPUT"))
            provider = _ChatProvider("Reviewer", base, key, options.review_model, prices)
            if not provider.local and not key:
                raise ValueError("Set OPENAI_API_KEY before using a remote review model.")
        reviewer = ModelRubric(provider)
    result = Evaluator(evidence=EvidenceStore(dataset), metrics=MetricCalculator(),
                       reviewer=reviewer, references=references).evaluate(cases, runs)
    output.mkdir(parents=True, exist_ok=True)
    (output / "evaluation.md").write_bytes(result.evaluation_md.encode("utf-8"))
    (output / "usage_report.md").write_bytes(result.usage_report_md.encode("utf-8"))
    scores = {axis: sum(not getattr(v, axis.lower()) for v in result.verdicts) for axis in _AXES}
    scores.update({name: sum(v.checks[name] for v in result.verdicts) for name in ("Schema", "Budget", "Guardrail")})
    print(json_text({"cases": len(cases), "passes": scores, "overall_pass": sum(v.passed for v in result.verdicts)}))
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
