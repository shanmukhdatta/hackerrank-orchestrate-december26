import json

from evidence import CaseRequest, EvidenceStore


def test_loads_all_worked_cases_with_cutoff_scoped_typed_evidence(sample_requests, worked_plans, dataset):
    store = EvidenceStore(dataset)
    assert set(sample_requests) == set(worked_plans)
    assert len(sample_requests) == 37

    for case_id, row in sample_requests.items():
        case = store.load_case(CaseRequest.from_row(row))
        assert case.brief.campaign_id == row["campaign_id"]
        assert all(scope.case_id == case_id for scope in case.scopes)
        assert all(delivery.delivery_date <= case.request.as_of for delivery in case.deliveries)
        for group in (case.outcome_reports, case.funnel_reports, case.secondary_reports,
                      case.ad_limits, case.comparisons, case.video_segments):
            assert all(record.reported_on <= case.request.as_of and record.source_id for record in group)
        assert all(report.stage == "outcome" for report in case.outcome_reports)
        assert all(report.stage == "funnel" for report in case.funnel_reports)
        campaign_ads = {ad.ad_id for ad in case.ads if ad.ad_source == "campaign"}
        for allocation in json.loads(worked_plans[case_id]["allocations_json"]):
            assert allocation["ad_variant_id"] in campaign_ads

    starbucks = store.load_case(CaseRequest.from_row(sample_requests["case_01"]))
    assert any(report.source_id == "outcome-report_01" for report in starbucks.funnel_reports)
    assert any(report.source_id == "secondary-report_01" for report in starbucks.secondary_reports)
    assert any(row.source_id == "ab-test_01" for row in starbucks.comparisons)
    assert any(row.source_id == "video-segment_01" for row in starbucks.video_segments)
    assert any(row.source_id == "ad-limit_01" for row in starbucks.ad_limits)


def test_peer_reference_is_readable_but_case_must_match_its_own_campaign(sample_requests, dataset):
    from dataclasses import replace

    import pytest

    store = EvidenceStore(dataset)
    request = CaseRequest.from_row(sample_requests["case_33"])
    evidence = store.load_case(request)
    peer_ids = {ad.ad_id for ad in evidence.ads if ad.ad_source == "peer"}
    assert peer_ids
    assert any(delivery.ad_id in peer_ids for delivery in evidence.reference_deliveries)
    assert all(delivery.ad_id not in peer_ids for delivery in evidence.deliveries)
    with pytest.raises(ValueError, match="campaign"):
        store.load_case(replace(request, campaign_id="campaign_03"))
