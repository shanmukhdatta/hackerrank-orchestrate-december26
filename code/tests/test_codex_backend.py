import json
import shutil
import subprocess
from pathlib import Path

import pytest

from agent import AgentTurn, ModelTurn
from codex_backend import CodexProvider, _read_events, _response
from creative import VisionRequest, _frames
from main import _LanguageAdapter, _VisionAdapter, _backend, main
from prompts import TOOLS
from test_runtime import ScriptedAgent, ScriptedVision


def _mock_cli(monkeypatch, requests, *, login="Logged in using ChatGPT"):
    monkeypatch.setattr("codex_backend.shutil.which", lambda _: "/test/codex")

    def run(command, **kwargs):
        assert "OPENAI_API_KEY" not in kwargs["env"]
        assert "CODEX_API_KEY" not in kwargs["env"]
        if command[-2:] == ["login", "status"]:
            return subprocess.CompletedProcess(command, 0, login, "")
        assert 'forced_login_method="chatgpt"' in command
        assert 'model_provider="openai"' in command
        assert command[-2:] == ["--", "-"]
        assert "read-only" in command and "--ignore-user-config" in command
        return requests(command, kwargs)

    monkeypatch.setattr("codex_backend.subprocess.run", run)


def _succeed(command, payload):
    result = Path(command[command.index("--output-last-message") + 1])
    result.write_text(json.dumps(payload), encoding="utf-8")
    usage = {"input_tokens": 300, "cached_input_tokens": 149,
             "output_tokens": 18, "reasoning_output_tokens": 2}
    return subprocess.CompletedProcess(command, 0, json.dumps({"type": "turn.completed", "usage": usage}), "")


def test_structured_tool_turn_forces_chatgpt_and_preserves_messages(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "ignored")
    monkeypatch.setenv("CODEX_API_KEY", "ignored")

    def request(command, kwargs):
        assert '"content":"preserve me"' in kwargs["input"]
        schema = json.loads(Path(command[command.index("--output-schema") + 1]).read_text())
        assert schema["properties"]["tool"]["enum"] == ["validate_decision"]
        return _succeed(command, {"tool": "validate_decision", "arguments_json": '{"facts":[]}'})

    _mock_cli(monkeypatch, request)
    adapter = _LanguageAdapter(CodexProvider("LLM", "test-model"))
    turn = adapter.complete(AgentTurn(({"role": "system", "content": "preserve me"},), ("validate_decision",)))
    assert [(call.name, call.arguments) for call in turn.calls] == [("validate_decision", {"facts": []})]
    assert len(turn.usage) == 1
    call = turn.usage[0]
    assert (call.input_tokens, call.output_tokens, call.cached_input_tokens, call.reasoning_output_tokens) == (300, 18, 149, 2)
    assert call.cost_usd is None and call.model == "test-model"


@pytest.mark.parametrize("raw", [
    '{"tool":"finish","arguments_json":"{}"}',
    '{"tool":"brief","tool":"brief","arguments_json":"{}"}',
    '{"tool":"brief","arguments_json":"[]"}',
    '{"tool":"brief","arguments_json":"{\\"unrecognized\\":0}"}',
], ids=["unexpected-tool", "duplicate-keys", "non-object-arguments", "unknown-argument"])
def test_structured_parser_rejects_invalid_calls(raw):
    with pytest.raises(ValueError):
        _response(raw, {"brief": TOOLS[0]["function"]})


def test_vision_transports_jpeg_and_ffmpeg_frames_in_order(dataset, monkeypatch):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg is required to test the video decoding path.")
    still = next((dataset / "media").rglob("*.jpg"))
    video = next((dataset / "media").rglob("*.mp4"))
    sequence = [VisionRequest(str(still), _frames(still)), VisionRequest(str(video), _frames(video)[:3])]
    observed = []

    def request(command, kwargs):
        files = command[command.index("--image") + 1].split(",")
        frames = sequence[len(observed)].frames
        assert [Path(file).read_bytes() for file in files] == [frame.image for frame in frames]
        assert all(f"[attached image {index}]" in kwargs["input"] for index in range(1, len(files) + 1))
        assert all(f"timestamp_ms={frame.timestamp_ms}" in kwargs["input"]
                   for frame in frames if frame.timestamp_ms is not None)
        timestamps = [frame.timestamp_ms for frame in frames]
        observed.append(timestamps)
        return _succeed(command, {"details": [{"description": "fixture", "timestamp_ms": stamp,
                    "on_screen_text": "", "vertical_bounds_pct": None} for stamp in timestamps]})

    _mock_cli(monkeypatch, request)
    adapter = _VisionAdapter(CodexProvider("VLM", "test-model"))
    for sample in sequence:
        result = adapter.inspect(sample)
        assert result.error is None
        assert [detail.timestamp_ms for detail in result.details] == [frame.timestamp_ms for frame in sample.frames]
    assert len(observed) == 2 and observed[1] == [0, 500, 1000]


def test_codex_retries_timeouts_and_stops_at_subscription_limit(monkeypatch):
    calls = []

    def request(command, kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        failure = json.dumps({"type": "error", "message": "You have hit your usage limit"})
        return subprocess.CompletedProcess(command, 1, failure, "")

    _mock_cli(monkeypatch, request)
    provider = CodexProvider("Reviewer", "test-model", attempts=3)
    monkeypatch.setattr(provider._stop, "wait", lambda _: False)
    response, usage = provider.complete([{"role": "user", "content": "Review"}])
    assert response is None
    assert [call.status for call in usage] == ["timeout", "subscription_limit"]
    assert all(call.input_tokens is None for call in usage)
    assert provider.complete([]) == (None, ())
    assert len(calls) == 2


def test_codex_refuses_api_auth_without_starting_inference(monkeypatch):
    _mock_cli(monkeypatch, lambda *_: pytest.fail("Inference started with API authentication"),
              login="Logged in using an API key")
    with pytest.raises(ValueError, match="active ChatGPT login"):
        CodexProvider("LLM", "test-model")


def test_backend_has_strict_selection_and_defaults_to_original(monkeypatch):
    monkeypatch.delenv("CAMPAIGN_BACKEND", raising=False)
    assert _backend() == "openai"
    monkeypatch.setenv("CAMPAIGN_BACKEND", "codex")
    assert _backend() == "codex"
    monkeypatch.setenv("CAMPAIGN_BACKEND", "typo")
    with pytest.raises(ValueError, match="CAMPAIGN_BACKEND"):
        _backend()


def test_event_parser_does_not_invent_missing_usage():
    tokens, errors = _read_events('noise\n{"type":"turn.completed","usage":{"input_tokens":7,"output_tokens":null}}')
    assert tokens == {"input_tokens": 7}
    assert not errors


def test_checkpoint_recovers_only_successful_matching_cases(dataset, tmp_path):
    class RecoveringAgent(ScriptedAgent):
        def __init__(self, fail):
            self.fail = fail
            self.seen = set()

        def complete(self, turn):
            case = json.loads(turn.messages[1]["content"])["case_id"]
            self.seen.add(case)
            if case == self.fail:
                return ModelTurn(error="temporary test failure")
            return super().complete(turn)

    output, traces = tmp_path / "sample.csv", tmp_path / "traces"
    args = ["--dataset-dir", str(dataset), "--input", str(dataset / "sample_marketing_requests.csv"),
            "--case-id", "case_01", "--case-id", "case_03", "--output", str(output), "--resume",
            "--traces-dir", str(traces), "--media-cache", str(tmp_path / "media.json"), "--jobs", "2"]
    first = RecoveringAgent("case_03")
    assert main(args, model=first, vision=ScriptedVision()) == 1
    assert first.seen == {"case_01", "case_03"} and not output.exists()
    saved = (traces / "case_01.json").read_bytes()
    second = RecoveringAgent(None)
    assert main(args, model=second, vision=ScriptedVision()) == 0
    assert second.seen == {"case_03"} and output.exists()
    assert (traces / "case_01.json").read_bytes() == saved
    (traces / "case_01.json").write_text("malformed checkpoint", encoding="utf-8")
    third = RecoveringAgent(None)
    assert main(args, model=third, vision=ScriptedVision()) == 0
    assert third.seen == {"case_01"}


def test_new_creative_can_reference_observed_asset_without_clearance(dataset, sample_requests):
    from agent import ToolCall, _CaseTools
    from creative import CreativeInspector
    from evaluation.main import _media_reference
    from evidence import CaseRequest, EvidenceStore
    from metrics import MetricCalculator

    request = CaseRequest.from_row(sample_requests["case_32"])
    evidence = EvidenceStore(dataset).load_case(request)
    case = _CaseTools(evidence, MetricCalculator(), CreativeInspector(dataset, vision=ScriptedVision(), cache={}))
    case.dispatch(ToolCall("brief", "brief", {}))
    case.dispatch(ToolCall("performance", "performance", {}))
    inspection = case.dispatch(ToolCall("inspect", "inspect_creative", {"ad_id": "ad_102", "cue": "cup framing"}))
    case.dispatch(ToolCall("validate", "validate_decision", {"facts": []}))
    asset, = inspection["assets"]
    other = case.dispatch(ToolCall("inspect-two", "inspect_creative", {"ad_id": "ad_101", "cue": "cup framing"}))
    other_asset, = other["assets"]
    reference = f"{asset.source_id}; {other_asset.source_id}"
    plan = case.dispatch(ToolCall("finish", "finish", {
        "rationale": "Use the budget supported by revealed settled performance.",
        "evidence_refs": [], "comparisons": [],
        "creative_recommendations": [{"ad_variant_id": None, "element": "Framing",
                                      "proposed_change": "Test one cup against two.",
                                      "reference": reference}],
    }))
    citations = {entry["source_id"] for entry in plan.evidence_refs}
    assert {asset.source_id, other_asset.source_id} <= citations
    media = {"ad_102": [{"source_id": asset.source_id,
                         "details": [{"description": asset.details[0].description, "timestamp_ms": None}]}]}
    media["ad_101"] = [{"source_id": other_asset.source_id,
                        "details": [{"description": other_asset.details[0].description, "timestamp_ms": None}]}]
    assert _media_reference(reference, None, media, evidence, citations)
    assert not _media_reference(f"{reference}; media/unseen.jpg", None, media, evidence, citations)
    assert not _media_reference(reference, "ad_101", media, evidence, citations)
