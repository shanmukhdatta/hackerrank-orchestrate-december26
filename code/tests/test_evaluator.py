import csv
import json
import shutil

import pytest

from evaluation.main import main as evaluate
from main import main as run_agent
from test_runtime import ScriptedAgent, ScriptedVision


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="Real media proof needs FFmpeg")
def test_case_01_evaluation_keeps_retrieved_comparison_and_inspected_asset_citations(dataset, tmp_path):
    source = dataset / "sample_marketing_requests.csv"
    requests = tmp_path / "case_01.csv"
    with source.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        case = next(row for row in reader if row["case_id"] == "case_01")
    with requests.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(case), lineterminator="\n")
        writer.writeheader()
        writer.writerow(case)
    predictions, traces, reports = tmp_path / "pred.csv", tmp_path / "traces", tmp_path / "evaluation"
    assert run_agent(["--dataset-dir", str(dataset), "--input", str(dataset / "sample_marketing_requests.csv"), "--output", str(predictions), "--traces-dir", str(traces),
                   "--media-cache", str(tmp_path / "cache.json"), "--case-id", "case_01"], model=ScriptedAgent(), vision=ScriptedVision()) == 0
    args = ["--dataset-dir", str(dataset), "--requests", str(requests), "--predictions", str(predictions),
            "--traces-dir", str(traces), "--out-dir", str(reports)]
    assert evaluate(args) == 0
    trace = json.loads((traces / "case_01.json").read_text())
    sources = {ref["source_id"] for ref in trace["plan"]["evidence_refs"]}
    assert "ab-test_01" in sources
    assert "media/starbucks/scheduled-pickup-1094349916323568.mp4" in sources


def _replayed_case(case_id, dataset, tmp_path):
    source = dataset / "sample_marketing_requests.csv"
    requests = tmp_path / "case.csv"
    with source.open(newline="", encoding="utf-8") as file:
        case = next(row for row in csv.DictReader(file) if row["case_id"] == case_id)
    with requests.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(case), lineterminator="\n")
        writer.writeheader()
        writer.writerow(case)
    predictions, traces, reports = tmp_path / "pred.csv", tmp_path / "traces", tmp_path / "evaluation"
    assert run_agent(["--dataset-dir", str(dataset), "--input", str(dataset / "sample_marketing_requests.csv"), "--output", str(predictions), "--traces-dir", str(traces),
                   "--media-cache", str(tmp_path / "cache.json"), "--case-id", case_id], model=ScriptedAgent(), vision=ScriptedVision()) == 0
    args = ["--dataset-dir", str(dataset), "--requests", str(requests), "--predictions", str(predictions),
            "--traces-dir", str(traces), "--out-dir", str(reports)]
    return args, predictions, traces / f"{case_id}.json", reports


def _rewrite_prediction_and_trace(predictions, trace_path, column, plan_key, update):
    with predictions.open(newline="", encoding="utf-8") as file:
        row = next(csv.DictReader(file))
    value = json.loads(row[column])
    update(value)
    row[column] = json.dumps(value, separators=(",", ":"))
    with predictions.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(row), lineterminator="\n")
        writer.writeheader()
        writer.writerow(row)
    trace = json.loads(trace_path.read_text())
    trace["plan"][plan_key] = value
    for step in trace["trace"]:
        if step["step"] == "finish":
            step["plan"][plan_key] = value
    trace_path.write_text(json.dumps(trace), encoding="utf-8")


def test_reasoning_rejects_wrong_arm_metrics_even_when_the_trace_matches(dataset, tmp_path):
    args, predictions, trace, reports = _replayed_case("case_01", dataset, tmp_path)
    def change_claim(comparisons):
        comparisons[0]["finding"] = comparisons[0]["finding"].replace("$6", "$3")
    _rewrite_prediction_and_trace(predictions, trace, "comparisons_json", "comparisons", change_claim)
    assert evaluate(args) == 1
    report = (reports / "evaluation.md").read_text()
    assert "**Evidence** PASS" in report
    assert "**Reasoning** FAIL" in report
    assert "does not match the recorded arm metrics" in report


def test_evaluator_rejects_guardrail_breach_and_future_source_independently(dataset, tmp_path):
    args, predictions, trace_path, reports = _replayed_case("case_03", dataset, tmp_path)
    def fund_rejected_ad(allocations):
        allocations[0]["ad_variant_id"] = "ad_08"
    _rewrite_prediction_and_trace(predictions, trace_path, "allocations_json", "allocations", fund_rejected_ad)
    trace = json.loads(trace_path.read_text())
    trace["trace"][0]["source_ids"].append("secondary-report_05")
    trace_path.write_text(json.dumps(trace), encoding="utf-8")
    assert evaluate(args) == 1
    report = (reports / "evaluation.md").read_text()
    assert "**Evidence** FAIL" in report and "secondary-report_05" in report
    assert "**Decision** FAIL" in report and "unresolved or failed guardrail" in report
    assert "| Budget compliance | 1 | 0 |" in report
    assert "| Guardrail compliance | 0 | 1 |" in report


def test_usage_aggregates_provider_attempts_and_keeps_unavailable_cost_visible(dataset, tmp_path):
    args, _, trace_path, reports = _replayed_case("case_03", dataset, tmp_path)
    trace = json.loads(trace_path.read_text())
    trace["usage"] = [
        {"kind": "LLM", "provider": "fixture", "model": "text", "input_tokens": 60,
         "output_tokens": 10, "cost_usd": 0.04},
        {"kind": "VLM", "provider": "fixture", "model": "vision", "input_tokens": 20,
         "output_tokens": 5, "cost_usd": 0.015},
    ]
    trace_path.write_text(json.dumps(trace), encoding="utf-8")
    assert evaluate(args) == 0
    usage_path = reports / "usage_report.md"
    usage = usage_path.read_text()
    total = next(line for line in usage.splitlines() if line.startswith("| **Total**"))
    assert [cell.strip() for cell in total.strip("|").split("|")] == [
        "**Total**", "", "", "2", "80", "15", "0.055", "0", "0", "95.0000", "0.05500000",
    ]
    assert "Average total tokens/request: 95.0000." in usage
    trace["usage"][1]["cost_usd"] = None
    trace_path.write_text(json.dumps(trace), encoding="utf-8")
    assert evaluate(args) == 0
    usage = usage_path.read_text()
    assert "Average total tokens/request: 95.0000." in usage
    assert "Average estimated USD/request: unavailable with incomplete costs." in usage


def test_swapped_arm_results_and_unreturned_evidence_fail(dataset, tmp_path):
    args, predictions, trace_path, reports = _replayed_case("case_01", dataset, tmp_path)

    def swap_arms(comparisons):
        arms = comparisons[0]["arm_results"]
        left, right = sorted(arms)
        arms[left], arms[right] = arms[right], arms[left]

    _rewrite_prediction_and_trace(predictions, trace_path, "comparisons_json", "comparisons", swap_arms)
    trace = json.loads(trace_path.read_text())
    performance = next(step for step in trace["trace"]
                       if step.get("step") == "tool_result" and step.get("tool") == "performance")
    performance["result"]["secondary"].pop(0)
    trace_path.write_text(json.dumps(trace), encoding="utf-8")
    assert evaluate(args) == 1
    report = (reports / "evaluation.md").read_text()
    assert "claims exposure without returning the cited records" in report
    assert "does not match the recorded arm metrics" in report


def test_evaluator_bundle_matches_individual_trace_files(dataset, tmp_path):
    args, predictions, _, reports = _replayed_case("case_03", dataset, tmp_path)
    assert evaluate(args) == 0
    from_directory = (reports / "evaluation.md").read_bytes()
    index = args.index("--traces-dir")
    del args[index:index + 2]
    assert predictions.with_name(predictions.stem + ".traces.jsonl").is_file()
    assert evaluate(args) == 0
    assert (reports / "evaluation.md").read_bytes() == from_directory
