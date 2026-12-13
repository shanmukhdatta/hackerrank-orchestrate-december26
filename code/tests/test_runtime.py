import csv
import json
import shutil
from decimal import Decimal
from pathlib import Path

from agent import ModelTurn, ToolCall
from creative import CreativeInspector, CreativeQuery, ModelUsage, VisionResult, VisualDetail
from evidence import CaseRequest, EvidenceStore
from main import main
from schema import OutputValidator


class ScriptedVision:
    identity = "test/scripted-vision-v1"

    def inspect(self, request):
        if request.source_id.endswith(".mp4"):
            assert 3500 in {frame.timestamp_ms for frame in request.frames}
            detail = VisualDetail("Phone screen in the pickup sequence", "", 3500)
        else:
            assert request.frames[0].image.startswith(b"\xff\xd8")
            detail = VisualDetail("Featured Apple product assortment", "", vertical_bounds_pct=(20, 65))
        return VisionResult((detail,), (ModelUsage("VLM", "scripted-test", self.identity, 0, 0, Decimal(0)),))


class ScriptedAgent:
    def complete(self, turn):
        case_id = json.loads(turn.messages[1]["content"])["case_id"]
        completed = sum(message["role"] == "tool" for message in turn.messages)
        steps = self._steps(case_id)
        name, arguments = steps[completed]
        return ModelTurn((ToolCall(f"call-{completed}", name, arguments),),
                         (ModelUsage("LLM", "scripted-test", "tool-script-v1", 0, 0, Decimal(0)),))

    def _steps(self, case_id):
        steps = [("brief", {}), ("performance", {"include_funnel": True}), ("comparisons", {})]
        if case_id == "case_01":
            steps.append(("inspect_creative", {"ad_id": "ad_13", "cue": "pickup phone shot",
                                               "delivery_id": "delivery_03", "segment_id": "video-segment_02"}))
            finish = {
                "rationale": ("Fund the settled Seattle video. Seattle text is pending at the cutoff. The cheaper "
                              "Boston video fails the guardrail. Keep Boston text on hold until the capacity unit is verified."),
                "evidence_refs": [
                    {"source_id": "secondary-report_04", "detail": "Seattle text was still pending."},
                    {"source_id": "ad-limit_01", "detail": "Boston text has a $55 cap and a capacity constraint."},
                ],
                "creative_recommendations": [],
                "comparisons": [
                    {"status": "analyzed", "comparison_id": "ab-test_01", "arms": ["arm_01", "arm_02"],
                     "varied": ["video attachment"], "held_fixed": ["copy", "CTA", "offer", "audience", "placement", "spend"],
                     "finding": "Boston video cost $6 per outcome with a 12% uninstall rate. Text cost $9 at 4% and passed."},
                    {"status": "proposed", "comparison_id": None, "arms": ["current opening", "pickup phone shot first"],
                     "varied": ["video opening"], "held_fixed": ["Seattle audience", "copy", "CTA", "offer", "placement"],
                     "decision_rule": "Switch if cost per fulfilled order falls and seven-day uninstalls are at most 10%."},
                ],
            }
            if shutil.which("ffmpeg"):
                finish["evidence_refs"].append({"source_id": "video-segment_02", "detail": "00:03–00:04 test cue."})
                finish["creative_recommendations"].append({
                    "ad_variant_id": "ad_13", "element": "opening", "proposed_change": "Try the pickup phone shot first.",
                    "reference": "00:03–00:04",
                })
        else:
            assert case_id == "case_03"
            steps.append(("inspect_creative", {"ad_id": "ad_06", "cue": "Apple assortment"}))
            finish = {
                "rationale": ("The Chicago challenger recorded four late orders from 23. At a 6% limit the maximum "
                              "is one. Fund only the eligible Chicago ad_06 and keep the closed Twin Cities balance open."),
                "evidence_refs": [
                    {"source_id": "secondary-report_39", "detail": "Four of 23 late in the reviewed Chicago cohort."},
                    {"source_id": "secondary-report_40", "detail": "The approved option had one late order from 24."},
                ], "creative_recommendations": [], "comparisons": [],
            }
        return [*steps, ("validate_decision", {"facts": []}), ("finish", finish)]


def run_smoke(dataset, output, traces, cache):
    args = [
        "--dataset-dir", str(dataset), "--input", str(dataset / "sample_marketing_requests.csv"),
        "--output", str(output), "--case-id", "case_01", "--case-id", "case_03",
        "--traces-dir", str(traces), "--media-cache", str(cache),
    ]
    return main(args, model=ScriptedAgent(), vision=ScriptedVision())


def test_cli_two_worked_cases_emit_valid_rows_traces_and_persistent_cache(dataset, tmp_path):
    output, traces, cache = tmp_path / "smoke.csv", tmp_path / "traces", tmp_path / "media_cache.json"
    assert run_smoke(dataset, output, traces, cache) == 0
    first = output.read_bytes()
    assert OutputValidator().validate_csv(first, expected_case_ids={"case_01", "case_03"}).valid
    with output.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert [(row["case_id"], row["unallocated_budget_usd"]) for row in rows] == [
        ("case_01", "70"), ("case_03", "112"),
    ]
    expected_calls = {"case_01": int(shutil.which("ffmpeg") is not None), "case_03": 1}
    for case_id, expected in expected_calls.items():
        trace = json.loads((traces / f"{case_id}.json").read_text())
        assert sum(call["kind"] == "VLM" for call in trace["usage"]) == expected
        assert sum(call["kind"] == "LLM" for call in trace["usage"]) == 6
        assert all(call["input_tokens"] == call["output_tokens"] == call["cost_usd"] == 0 for call in trace["usage"])
    assert len(json.loads(cache.read_text())) == sum(expected_calls.values())
    assert run_smoke(dataset, output, traces, cache) == 0
    assert output.read_bytes() == first
    for case_id in expected_calls:
        trace = json.loads((traces / f"{case_id}.json").read_text())
        assert all(call["kind"] != "VLM" for call in trace["usage"])


def test_variants_sharing_asset_reuse_observations_but_keep_variant_identity(dataset, sample_requests):
    evidence = EvidenceStore(dataset).load_case(CaseRequest.from_row(sample_requests["case_03"]))
    inspector = CreativeInspector(dataset, vision=ScriptedVision(), cache={})
    first = inspector.inspect(evidence, CreativeQuery("ad_06", "featured products"))
    second = inspector.inspect(evidence, CreativeQuery("ad_08", "headline", crop_top_pct=50))
    assert len(first.usage) == 1 and not second.usage
    assert first.ad_id == "ad_06" and second.ad_id == "ad_08"
    assert first.observations[0].source_id == second.observations[0].source_id
    assert second.observations[0].cache_hit and not second.observations[0].details
    assert second.unresolved


def test_prime_media_persists_one_observation_for_identical_files(dataset, tmp_path):
    root = tmp_path / "dataset"
    media = root / "media"
    media.mkdir(parents=True)
    filename = "target/apple-holiday-assortment-1332346628909092.jpg"
    payload = (dataset / "media" / filename).read_bytes()
    for name in ("one.jpg", "two.jpg"):
        (media / name).write_bytes(payload)
    traces, cache = tmp_path / "traces", tmp_path / "media_cache.json"
    args = ["--dataset-dir", str(root), "--prime-media", "--traces-dir", str(traces), "--media-cache", str(cache)]
    assert main(args, vision=ScriptedVision()) == 0
    rows = [json.loads(line) for line in (traces / "media-prime.jsonl").read_text().splitlines()]
    assert [row["cache_hit"] for row in rows] == [False, True]
    assert len(json.loads(cache.read_text())) == 1
    assert main(args, vision=ScriptedVision()) == 0
    rows = [json.loads(line) for line in (traces / "media-prime.jsonl").read_text().splitlines()]
    assert all(row["cache_hit"] and row["usage"] == [] for row in rows)


def test_groq_vision_batches_frames_and_accounts_for_each_call():
    from creative import Frame, VisionRequest
    from main import _VisionAdapter

    class GroqProbe:
        groq = True
        identity = "fixture/qwen"

        def __init__(self):
            self.sizes = []

        def complete(self, messages, **options):
            content = messages[1]["content"]
            timestamps = [
                int(part["text"].partition("=")[2])
                for part in content
                if part["type"] == "text" and part["text"].startswith("timestamp_ms=")
            ]
            self.sizes.append(sum(part["type"] == "image_url" for part in content))
            return {"content": json.dumps({"details": [
                {"description": "Visible frame", "timestamp_ms": stamp} for stamp in timestamps
            ]})}, (ModelUsage("VLM", "fixture", self.identity, 1, 1, Decimal(0)),)

    provider = GroqProbe()
    frames = tuple(Frame(stamp, b"jpeg") for stamp in range(0, 3500, 500))
    result = _VisionAdapter(provider).inspect(VisionRequest("fixture.mp4", frames))
    assert not result.error
    assert provider.sizes == [3, 3, 1]
    assert [row.timestamp_ms for row in result.details] == [frame.timestamp_ms for frame in frames]
    assert len(result.usage) == 3


def test_groq_transport_identifies_the_application(monkeypatch):
    from contextlib import nullcontext
    from io import BytesIO

    from main import _ChatProvider

    def receive(request, timeout):
        assert request.get_header("User-agent") == "campaign-orchestrate/1.0"
        payload = b'{"choices":[{"message":{"content":"ok"}}],"usage":{"prompt_tokens":2,"completion_tokens":1}}'
        return nullcontext(BytesIO(payload))

    monkeypatch.setattr("main.urlopen", receive)
    provider = _ChatProvider("LLM", "https://api.groq.com/openai/v1", "dummy", "fixture", (None, None))
    message, usage = provider.complete([{"role": "user", "content": "fixture"}])
    assert message["content"] == "ok"
    assert usage[0].input_tokens == 2 and usage[0].output_tokens == 1
