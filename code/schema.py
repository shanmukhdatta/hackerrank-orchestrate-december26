"""Validation of the published output CSV and its JSON cells."""

import csv
import io
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import AbstractSet, Optional


COLUMNS = (
    "case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
    "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale",
)
STATUSES = {"confirmed", "pending", "unavailable", "partial_window", "projected"}


@dataclass(frozen=True)
class CampaignPlan:
    case_id: str
    allocations: list[dict]
    unallocated_budget_usd: Decimal
    decision_metrics: list[dict]
    creative_recommendations: list[dict]
    comparisons: list[dict]
    evidence_refs: list[dict]
    rationale: str


@dataclass(frozen=True)
class ValidationIssue:
    field: str
    message: str
    case_id: Optional[str] = None


@dataclass(frozen=True)
class OutputValidation:
    issues: tuple[ValidationIssue, ...]
    row_count: int

    @property
    def valid(self) -> bool:
        return not self.issues


class OutputValidator:
    def validate_csv(self, payload: bytes, *, expected_case_ids: AbstractSet[str]) -> OutputValidation:
        issues = []
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError:
            return OutputValidation((ValidationIssue("encoding", "Expected UTF-8"),), 0)
        first_line = text.partition("\n")[0]
        if first_line != ",".join(COLUMNS):
            issues.append(ValidationIssue("header", "Expected the exact eight-column header"))
        if "\r" in text or not text.endswith("\n"):
            issues.append(ValidationIssue("line_endings", "Expected LF line endings and a final newline"))

        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        seen = set()
        row_count = 0
        try:
            next(reader, None)
            for fields in reader:
                row_count += 1
                if len(fields) != len(COLUMNS):
                    issues.append(ValidationIssue("row", "Expected eight fields"))
                    continue
                row = dict(zip(COLUMNS, fields))
                case_id = row["case_id"]
                if case_id in seen:
                    issues.append(ValidationIssue("case_id", "Duplicate case", case_id))
                seen.add(case_id)
                issues.extend(_validate_plan_shape(_decode_row(row, issues)))
        except csv.Error as exc:
            issues.append(ValidationIssue("csv", str(exc)))
        for case_id in sorted(expected_case_ids - seen):
            issues.append(ValidationIssue("case_id", "Missing expected case", case_id))
        for case_id in sorted(seen - expected_case_ids):
            issues.append(ValidationIssue("case_id", "Unexpected case", case_id))
        return OutputValidation(tuple(issues), row_count)


def _decode_row(row, issues):
    case_id = row["case_id"]
    values = []
    for name in (field for field in COLUMNS if field.endswith("_json")):
        cell = row[name]
        try:
            if "\n" in cell or "\r" in cell:
                raise ValueError("Expected a single-line JSON cell")
            if any(match[1] for match in re.finditer(r'"(?:\\.|[^"\\])*"|([ \t])', cell)):
                raise ValueError("Expected compact JSON without whitespace between values")
            values.append(json.loads(cell, parse_float=Decimal, parse_constant=_reject_constant,
                                     object_pairs_hook=_unique_object))
        except ValueError as exc:
            issues.append(ValidationIssue(name, f"Invalid JSON: {exc}", case_id))
            values.append([])
    allocations, metrics, creative, comparisons, refs = values
    try:
        unallocated = Decimal(row["unallocated_budget_usd"])
    except InvalidOperation:
        unallocated = None
    return CampaignPlan(case_id, allocations, unallocated, metrics, creative, comparisons, refs, row["rationale"])


def _reject_constant(value):
    raise ValueError(f"Invalid JSON number {value}")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key {key!r}")
        result[key] = value
    return result


def _number(value):
    return type(value) is int or isinstance(value, Decimal) and value.is_finite()


def _nonnegative(value):
    return _number(value) and value >= 0


def _string(value):
    return isinstance(value, str) and bool(value.strip())


def _nullable_string(value):
    return value is None or _string(value)


def _optional_number(value):
    return value is None or _number(value)


def _nullable_bool(value):
    return value is None or type(value) is bool


def _status(value):
    return isinstance(value, str) and value in STATUSES


def _strings(value):
    return isinstance(value, list) and all(_string(item) for item in value)


def _scope(value):
    return isinstance(value, dict) and _string(value.get("scope_id"))


def _metric(value):
    return (
        isinstance(value, dict)
        and {"name", "value", "unit", "status"} <= value.keys()
        and _string(value["name"]) and _string(value["unit"]) and _status(value["status"])
        and _optional_number(value["value"])
        and (value["status"] not in ("pending", "unavailable") or value["value"] is None)
        and (value["status"] != "confirmed" or value["value"] is not None)
    )


def _secondary(value):
    return (
        _metric(value) and {"operator", "limit", "meets_limit"} <= value.keys()
        and value["operator"] in ("<=", ">=") and _number(value["limit"])
        and _nullable_bool(value["meets_limit"])
        and (value["status"] not in ("pending", "unavailable") or value["meets_limit"] is None)
    )


_FIELDS = {
    "allocations_json": {"ad_variant_id": _string, "scope": _scope,
                         "allocation_usd": lambda value: _number(value) and value > 0},
    "decision_metrics_json": {"ad_variant_id": _string, "scope": _scope, "primary": _metric, "secondary": _secondary},
    "creative_recommendations_json": {"ad_variant_id": _nullable_string, "element": _string, "proposed_change": _string},
    "comparisons_json": {"status": lambda value: value in ("analyzed", "proposed"),
                         "comparison_id": _nullable_string, "arms": _strings, "varied": _strings, "held_fixed": _strings},
    "evidence_refs_json": {"source_id": _string, "detail": _string},
}


def _validate_plan_shape(plan):
    issues = []
    if not _nonnegative(plan.unallocated_budget_usd):
        issues.append(ValidationIssue("unallocated_budget_usd", "Expected a nonnegative number", plan.case_id))
    if not _string(plan.rationale):
        issues.append(ValidationIssue("rationale", "Expected a nonempty explanation", plan.case_id))
    for field, items in (
        ("allocations_json", plan.allocations), ("decision_metrics_json", plan.decision_metrics),
        ("creative_recommendations_json", plan.creative_recommendations), ("comparisons_json", plan.comparisons),
        ("evidence_refs_json", plan.evidence_refs),
    ):
        if not isinstance(items, list):
            issues.append(ValidationIssue(field, "Expected a JSON array", plan.case_id))
            continue
        for index, item in enumerate(items):
            prefix = f"{field}[{index}]"
            if not isinstance(item, dict):
                issues.append(ValidationIssue(prefix, "Expected an object", plan.case_id))
                continue
            rules = dict(_FIELDS[field])
            if field == "comparisons_json":
                rules.update(_comparison_fields(item))
            if field == "creative_recommendations_json" and "reference" in item:
                rules["reference"] = _string
            for key, predicate in rules.items():
                if key not in item or not predicate(item[key]):
                    issues.append(ValidationIssue(f"{prefix}.{key}", "Missing or invalid field", plan.case_id))
    return issues


def _comparison_fields(item):
    rules = {}
    if item.get("status") == "analyzed":
        rules.update(comparison_id=_string, finding=_string)
    if item.get("status") == "proposed":
        rules.update(comparison_id=lambda value: value is None, decision_rule=_string)
    budget_fields = {"estimated_cost_usd", "available_for_test_usd", "fits_budget"}
    if budget_fields.intersection(item):
        rules.update(estimated_cost_usd=lambda value: value is None or _nonnegative(value),
                     available_for_test_usd=_nonnegative, fits_budget=_nullable_bool)
    if "fits_deadline" in item:
        rules["fits_deadline"] = _nullable_bool
    return rules
