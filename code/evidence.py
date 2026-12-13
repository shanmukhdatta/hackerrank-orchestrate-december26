"""Read-only case evidence from the marketing dataset."""

import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Mapping, Optional


@dataclass(frozen=True)
class CaseRequest:
    case_id: str
    campaign_id: str
    question: str
    as_of: date
    decision_deadline: date
    budget_usd: Decimal
    objective: str
    success_event: str
    outcome_value_usd: Optional[Decimal]
    incentive_cost_usd: Optional[Decimal]
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: Decimal

    @classmethod
    def from_row(cls, row: Mapping[str, str]) -> "CaseRequest":
        values = dict(row)
        for field in ("as_of", "decision_deadline"):
            values[field] = date.fromisoformat(row[field])
        for field in ("budget_usd", "secondary_limit_pct"):
            values[field] = Decimal(row[field])
        for field in ("outcome_value_usd", "incentive_cost_usd"):
            values[field] = Decimal(row[field]) if row[field] else None
        return cls(**values)


@dataclass(frozen=True)
class CampaignBrief:
    campaign_id: str
    source_id: str
    text: str


@dataclass(frozen=True)
class Scope:
    scope_id: str
    case_id: Optional[str]
    country: str
    region: str
    audience: str
    platform: str
    channel: str
    device: str
    os: str
    language: str
    age_band: str
    eligible: bool
    max_spend_usd: Optional[Decimal]

    @property
    def source_id(self) -> str:
        return self.scope_id


@dataclass(frozen=True)
class AdVariant:
    ad_id: str
    campaign_id: str
    ad_copy: Optional[str]
    cta: Optional[str]
    media_paths: tuple[str, ...]
    ad_source: str
    brand: str

    @property
    def source_id(self) -> str:
        return self.ad_id


@dataclass(frozen=True)
class Delivery:
    delivery_id: str
    scope_id: str
    delivery_date: date
    impressions: int
    clicks: int
    interactions: int
    video_starts: int
    spend_usd: Decimal
    ad_id: str

    @property
    def source_id(self) -> str:
        return self.delivery_id


@dataclass(frozen=True)
class OutcomeReport:
    source_id: str
    delivery_id: str
    event: str
    stage: str
    count: Optional[int]
    reported_on: date
    settles_on: Optional[date]
    measurement_definition: Optional[str]


@dataclass(frozen=True)
class SecondaryReport:
    source_id: str
    delivery_id: str
    metric: str
    numerator: Optional[int]
    denominator: Optional[int]
    window_days: int
    reported_on: date
    settles_on: Optional[date]


@dataclass(frozen=True)
class AdLimit:
    source_id: str
    scope_id: str
    ad_id: str
    max_spend_usd: Optional[Decimal]
    remaining_capacity: Optional[int]
    effective_on: date
    reported_on: date
    reason: str


@dataclass(frozen=True)
class ComparisonAssignment:
    source_id: str
    arm_id: str
    delivery_id: str
    assignment_method: str
    changed_element: str
    held_fixed: str
    reported_on: date

    @property
    def comparison_id(self) -> str:
        return self.source_id


@dataclass(frozen=True)
class VideoSegment:
    source_id: str
    delivery_id: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: int
    playbacks_at_end: int
    cta_clicks: int
    reported_on: date


@dataclass(frozen=True)
class CaseEvidence:
    request: CaseRequest
    brief: CampaignBrief
    scopes: tuple[Scope, ...]
    ads: tuple[AdVariant, ...]
    deliveries: tuple[Delivery, ...]
    outcome_reports: tuple[OutcomeReport, ...]
    funnel_reports: tuple[OutcomeReport, ...]
    secondary_reports: tuple[SecondaryReport, ...]
    ad_limits: tuple[AdLimit, ...]
    comparisons: tuple[ComparisonAssignment, ...]
    video_segments: tuple[VideoSegment, ...]
    reference_deliveries: tuple[Delivery, ...]
    reference_scopes: tuple[Scope, ...]
    gaps: tuple[str, ...]


_TABLES = {
    Scope: ("case_scopes", "scope_id"),
    AdVariant: ("ads", "ad_id"),
    Delivery: ("delivery_report", "delivery_id"),
    OutcomeReport: ("outcome_reports", "report_id"),
    SecondaryReport: ("secondary_reports", "report_id"),
    AdLimit: ("ad_limits", "limit_id"),
    ComparisonAssignment: ("ab_tests", "comparison_id, arm_id, delivery_id"),
    VideoSegment: ("video_segment_metrics", "segment_report_id"),
}


class EvidenceStore:
    def __init__(self, dataset_dir: Path):
        self._root = Path(dataset_dir).resolve()
        self._briefs = self._read_briefs()

    def _read_briefs(self):
        briefs = {}
        for path in sorted((self._root / "campaign_briefs").glob("*.md")):
            text = path.read_text(encoding="utf-8")
            identity = re.search(r"\*\*Campaign ID\*\*\s*`(campaign_\d+)`", text)
            if identity is None or identity[1] in briefs:
                raise ValueError(f"Missing or duplicate campaign identity in brief {path.name}")
            campaign_id = identity[1]
            briefs[campaign_id] = CampaignBrief(campaign_id, path.relative_to(self._root).as_posix(), text)
        return briefs

    def _read(self, record_type, where, parameters):
        table, order = _TABLES[record_type]
        uri = (self._root / f"{table}.sqlite").as_uri() + "?mode=ro&immutable=1"
        try:
            with closing(sqlite3.connect(uri, uri=True)) as conn:
                rows = conn.execute(f"SELECT * FROM {table} WHERE {where} ORDER BY {order}", parameters)
                return tuple(_decode(record_type, row) for row in rows)
        except sqlite3.Error as exc:
            raise ValueError(f"Cannot read {table}.sqlite/{table}: {exc}") from exc

    def load_case(self, request: CaseRequest) -> CaseEvidence:
        if request.campaign_id not in self._briefs:
            raise ValueError(f"No campaign brief for {request.campaign_id}")
        cutoff = request.as_of.isoformat()
        scopes = self._read(Scope, "case_id = ?", (request.case_id,))
        campaign_ads = self._read(AdVariant, "campaign_id = ?", (request.campaign_id,))
        scope_ids = tuple(scope.scope_id for scope in scopes)
        deliveries = self._read(
            Delivery, f"scope_id IN ({_placeholders(scope_ids)}) AND delivery_date <= ?", (*scope_ids, cutoff)
        )
        client_ad_ids = {ad.ad_id for ad in campaign_ads if ad.ad_source == "campaign"}
        if any(delivery.ad_id not in client_ad_ids for delivery in deliveries):
            raise ValueError(f"Case {request.case_id} has a delivery outside campaign {request.campaign_id}")
        refs = tuple(sorted(set(re.findall(r"\bdelivery_\d+\b", request.question))))
        peers = tuple(ad.ad_id for ad in campaign_ads if ad.ad_source == "peer")
        references = self._read(
            Delivery,
            f"(delivery_id IN ({_placeholders(refs)}) OR ad_id IN ({_placeholders(peers)})) AND delivery_date <= ?",
            (*refs, *peers, cutoff),
        )
        case_delivery_ids = {delivery.delivery_id for delivery in deliveries}
        references = tuple(delivery for delivery in references if delivery.delivery_id not in case_delivery_ids)
        all_delivery_ids = tuple(sorted(case_delivery_ids | {delivery.delivery_id for delivery in references}))
        referenced_scope_ids = tuple(sorted({delivery.scope_id for delivery in references} - set(scope_ids)))
        reference_scopes = self._read(Scope, f"scope_id IN ({_placeholders(referenced_scope_ids)})", referenced_scope_ids)
        ad_ids = tuple(sorted({delivery.ad_id for delivery in (*deliveries, *references)}))
        ads = self._read(AdVariant, f"ad_id IN ({_placeholders(ad_ids)})", ad_ids)
        dated_filter = f"delivery_id IN ({_placeholders(all_delivery_ids)}) AND reported_on <= ?"
        dated_params = (*all_delivery_ids, cutoff)
        outcomes = self._read(OutcomeReport, dated_filter, dated_params)
        limits = self._read(AdLimit, f"scope_id IN ({_placeholders(scope_ids)}) AND reported_on <= ?", (*scope_ids, cutoff))
        gaps = [f"Reference {ref} is unavailable at the cutoff" for ref in refs if ref not in all_delivery_ids]
        if not scopes:
            gaps.append("No case scopes")
        if not deliveries:
            gaps.append("No case deliveries at the cutoff")
        return CaseEvidence(
            request, self._briefs[request.campaign_id], scopes, ads, deliveries,
            tuple(report for report in outcomes if report.stage == "outcome"),
            tuple(report for report in outcomes if report.stage == "funnel"),
            self._read(SecondaryReport, dated_filter, dated_params), limits,
            self._read(ComparisonAssignment, dated_filter, dated_params),
            self._read(VideoSegment, dated_filter, dated_params), references, reference_scopes, tuple(gaps),
        )


def _placeholders(values) -> str:
    return ", ".join("?" for _ in values)


def _decode(record_type, row):
    values = list(row)
    positions = {
        Delivery: (2,), OutcomeReport: (5, 6), SecondaryReport: (6, 7),
        AdLimit: (5, 6), ComparisonAssignment: (6,), VideoSegment: (7,),
    }
    for index in positions.get(record_type, ()):
        if values[index] is not None:
            values[index] = date.fromisoformat(values[index])
    money_index = {Scope: 12, Delivery: 7, AdLimit: 3}.get(record_type)
    if money_index is not None and values[money_index] is not None:
        values[money_index] = Decimal(str(values[money_index]))
    if record_type is Scope:
        values[11] = bool(values[11])
    elif record_type is AdVariant:
        values[4] = tuple(values[4].splitlines())
    return record_type(*values)
