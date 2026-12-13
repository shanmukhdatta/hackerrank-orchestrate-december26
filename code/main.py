"""Run the campaign agent from the checkout or an extracted solution directory."""

import argparse
import base64
import csv
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing
from datetime import datetime
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from threading import Event
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from agent import CampaignAgent, ModelTurn, ToolCall, json_text
from creative import CreativeInspector, CreativeObservation, ModelUsage, VisionResult, VisualDetail
from evidence import CaseRequest, EvidenceStore
from metrics import MetricCalculator
from prompts import TOOLS, VISION_PROMPT
from schema import COLUMNS, CampaignPlan, OutputValidator

_SOLUTION = Path(__file__).resolve().parent
_GROQ_HOST = "api.groq.com"
_GROQ_IMAGE_LIMIT = 3


def _loopback(url):
    return url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")


class _ChatProvider:
    """Chat Completions transport and per-attempt accounting."""

    def __init__(self, kind, base_url, api_key, model, prices):
        url = urlsplit(base_url)
        if ((url.scheme != "https" and not _loopback(url)) or not url.hostname
                or url.username or url.password or url.query or url.fragment):
            raise ValueError("Use HTTPS or loopback HTTP for OPENAI_BASE_URL, without credentials or a query.")
        self.kind, self.model = kind, model
        self.local = _loopback(url)
        self.groq = url.scheme == "https" and url.hostname == _GROQ_HOST
        self.ollama_native = self.local and url.path.rstrip("/") == "/api"
        self.provider_name = "OpenAI" if url.hostname == "api.openai.com" else url.hostname
        self.endpoint = base_url.rstrip("/") + ("/chat" if self.ollama_native else "/chat/completions")
        self._key, self._prices = api_key, prices
        self.identity = f"openai-compatible/{hashlib.sha256(self.endpoint.encode()).hexdigest()}/{model}"

    def complete(self, messages, **options):
        if self.ollama_native:
            body = self._native_body(messages, options)
        else:
            body = {"model": self.model, "messages": messages, **options}
        headers = {"Content-Type": "application/json", "User-Agent": "campaign-orchestrate/1.0"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        request = Request(self.endpoint, data=json_text(body).encode(), method="POST", headers=headers)
        usage = []
        for attempt in range(6):
            delay = min(30.0, 0.5 * 2 ** attempt)
            try:
                with urlopen(request, timeout=180) as response:
                    payload = json.load(response)
            except HTTPError as exc:
                status = f"http_{exc.code}"
                retry = exc.code in (408, 429, 500, 502, 503, 504)
                if self.groq and exc.code == 400:
                    try:
                        error = json.loads(exc.read()).get("error")
                    except (ValueError, AttributeError):
                        error = None
                    if isinstance(error, dict) and error.get("code") == "tool_use_failed":
                        status = "tool_use_failed"
                if exc.code == 429:
                    header = exc.headers.get("Retry-After", "")
                    try:
                        pause = float(header)
                    except ValueError:
                        pass
                    else:
                        retry = 0 <= pause <= 60
                        if retry:
                            delay = max(delay, pause)
                exc.close()
            except (URLError, TimeoutError):
                status, retry = "transport_error", True
            except (ValueError, UnicodeError):
                status, retry = "invalid_response", False
            else:
                if not isinstance(payload, dict):
                    payload = {}
                if self.ollama_native:
                    inputs, outputs = _token_count(payload, "prompt_eval_count"), _token_count(payload, "eval_count")
                    message = self._native_reply(payload.get("message"))
                else:
                    stats = payload.get("usage") or {}
                    inputs, outputs = _token_count(stats, "prompt_tokens"), _token_count(stats, "completion_tokens")
                    choices = payload.get("choices")
                    message = (choices[0].get("message")
                               if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None)
                model = payload.get("model")
                model = model if isinstance(model, str) else self.model
                cost = None
                if inputs is not None and outputs is not None and None not in self._prices:
                    cost = (inputs * self._prices[0] + outputs * self._prices[1]) / 1_000_000
                status = "ok" if isinstance(message, dict) else "invalid_response"
                usage.append(ModelUsage(self.kind, self.provider_name, model, inputs, outputs, cost, status))
                return (message if status == "ok" else None), tuple(usage)
            usage.append(ModelUsage(self.kind, self.provider_name, self.model, None, None, None, status))
            if not retry or attempt == 5:
                break
            time.sleep(delay)
        return None, tuple(usage)

    def _native_body(self, messages, options):
        history, tools = [], {}
        for message in messages:
            content = message.get("content") or ""
            row = {"role": message["role"], "content": content}
            if isinstance(content, list):
                row["content"] = "\n".join(item["text"] for item in content if item["type"] == "text")
                row["images"] = [item["image_url"]["url"].split(",", 1)[1] for item in content
                                 if item["type"] == "image_url"]
            if message.get("tool_calls"):
                calls = []
                for call in message["tool_calls"]:
                    function = call["function"]
                    tools[call["id"]] = function["name"]
                    calls.append({"function": {"name": function["name"], "arguments": json.loads(function["arguments"])}})
                row["tool_calls"] = calls
            if message["role"] == "tool":
                row["tool_name"] = tools[message["tool_call_id"]]
            history.append(row)
        body = {"model": self.model, "messages": history, "stream": False, "think": False,
                "options": {"temperature": 0, "num_ctx": 16384, "num_predict": 2500}}
        if options.get("tools"):
            body["tools"] = options["tools"]
        if options.get("response_format"):
            body["format"] = "json"
        return body

    @staticmethod
    def _native_reply(message):
        if not isinstance(message, dict):
            return None
        reply = {"content": message.get("content")}
        if message.get("tool_calls"):
            try:
                reply["tool_calls"] = [
                    {"id": f"local-{index}-{time.monotonic_ns()}",
                     "function": {"name": item["function"]["name"], "arguments": json_text(item["function"]["arguments"])}}
                    for index, item in enumerate(message["tool_calls"])
                ]
            except (KeyError, TypeError, ValueError):
                return None
        return reply

def _token_count(stats, key):
    value = stats.get(key) if isinstance(stats, dict) else None
    return value if type(value) is int and value >= 0 else None


class _LanguageAdapter:
    def __init__(self, provider):
        self.provider = provider

    def complete(self, turn):
        options = {"tools": TOOLS, "parallel_tool_calls": False}
        if turn.available_tools:
            options["tools"] = tuple(tool for tool in TOOLS if tool["function"]["name"] in turn.available_tools)
        if self.provider.local:
            options.update(temperature=0, reasoning_effort="none")
        elif self.provider.groq and self.provider.model.startswith("openai/gpt-oss-"):
            options["reasoning_effort"] = "low"
            if len(options["tools"]) == 1:
                options["tool_choice"] = {"type": "function", "function": {"name": turn.available_tools[0]}}
        message, usage = self.provider.complete(turn.messages, **options)
        if message is None:
            if not usage:
                return ModelTurn(error="Language model stopped after a subscription limit.")
            if usage[-1].status == "tool_use_failed":
                return ModelTurn(usage=usage)
            return ModelTurn(usage=usage, error=f"Language model request failed ({usage[-1].status}).")
        try:
            calls = tuple(ToolCall(item["id"], item["function"]["name"],
                                   json.loads(item["function"]["arguments"], parse_float=Decimal),
                                   item.get("extra_content"))
                          for item in message.get("tool_calls") or ())
        except (ValueError, KeyError, TypeError):
            return ModelTurn(usage=usage)
        if any(not isinstance(call.arguments, dict) for call in calls):
            return ModelTurn(usage=usage)
        return ModelTurn(calls, usage)


class _VisionAdapter:
    def __init__(self, provider):
        self.provider = provider
        self.image_limit = getattr(provider, "image_limit", None)
        if provider.groq or getattr(provider, "ollama_native", False):
            self.image_limit = _GROQ_IMAGE_LIMIT
        self.identity = (f"{provider.identity}/batches-{self.image_limit}"
                         if self.image_limit else provider.identity)

    def inspect(self, request):
        if not request.frames:
            return VisionResult((), error="No images available for inspection.")
        size = self.image_limit or len(request.frames)
        details, usage = [], []
        for start in range(0, len(request.frames), size):
            batch = self._inspect_batch(request.source_id, request.frames[start:start + size])
            usage.extend(batch.usage)
            if batch.error:
                return VisionResult((), tuple(usage), batch.error)
            details.extend(batch.details)
        return VisionResult(tuple(details), tuple(usage))

    def _inspect_batch(self, source_id, frames):
        content = [{"type": "text", "text": f"Asset: {source_id}. Frames follow."}]
        timestamps = {frame.timestamp_ms for frame in frames}
        for frame in frames:
            label = "Still image" if frame.timestamp_ms is None else f"timestamp_ms={frame.timestamp_ms}"
            content.append({"type": "text", "text": label})
            content.append({"type": "image_url", "image_url": {
                "url": "data:image/jpeg;base64," + base64.b64encode(frame.image).decode("ascii"),
            }})
        messages = [{"role": "system", "content": VISION_PROMPT}, {"role": "user", "content": content}]
        usage = []
        for _ in range(2):
            message, calls = self.provider.complete(messages, response_format={"type": "json_object"})
            usage.extend(calls)
            if message is None:
                return VisionResult((), tuple(usage), f"Vision model request failed ({calls[-1].status if calls else 'stopped'}).")
            try:
                rows = json.loads(message["content"])["details"]
                if not isinstance(rows, list) or not rows:
                    raise ValueError("Expected visual details.")
                details = tuple(_visual_detail(row) for row in rows)
                if any(detail.timestamp_ms not in timestamps for detail in details):
                    raise ValueError("Vision timestamps must match the supplied frames.")
                return VisionResult(details, tuple(usage))
            except (KeyError, TypeError, ValueError):
                messages.append({"role": "user", "content": "Return the requested nonempty details array with valid timestamps."})
        return VisionResult((), tuple(usage), "Vision model returned invalid observations.")


def _visual_detail(row):
    desc = row["description"]
    text = row.get("on_screen_text", "")
    timestamp = row["timestamp_ms"]
    if (not isinstance(desc, str) or not desc.strip() or not isinstance(text, str)
            or timestamp is not None and (type(timestamp) is not int or timestamp < 0)):
        raise ValueError("Invalid visual detail.")
    bounds = row.get("vertical_bounds_pct")
    if bounds is not None:
        if (not isinstance(bounds, (list, tuple)) or len(bounds) != 2
                or any(type(value) not in (int, float, Decimal) for value in bounds)
                or not 0 <= bounds[0] <= bounds[1] <= 100):
            raise ValueError("Invalid image bounds.")
        bounds = tuple(bounds)
    return VisualDetail(desc, text, timestamp, bounds)


def _backend():
    backend = os.getenv("CAMPAIGN_BACKEND", "openai")
    if backend not in ("codex", "openai"):
        raise ValueError("CAMPAIGN_BACKEND must be codex or openai.")
    return backend


def _codex_provider(kind, model=None, *, stop=None):
    from codex_backend import DEFAULT_MODEL, CodexProvider

    base_model = os.getenv("CAMPAIGN_CODEX_MODEL") or DEFAULT_MODEL
    if kind == "VLM":
        base_model = os.getenv("CAMPAIGN_CODEX_VISION_MODEL") or base_model
    return CodexProvider(kind, model or base_model,
                         timeout=float(os.getenv("CAMPAIGN_CODEX_TIMEOUT", "150")),
                         attempts=int(os.getenv("CAMPAIGN_CODEX_ATTEMPTS", "3")), stop=stop)


def _configured_model(kind, *, stop=None):
    adapter = _LanguageAdapter if kind == "LLM" else _VisionAdapter
    if _backend() == "codex":
        return adapter(_codex_provider(kind, stop=stop))
    common_base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    base = os.getenv("OPENAI_VISION_BASE_URL", common_base) if kind == "VLM" else common_base
    endpoint = urlsplit(base)
    local = _loopback(endpoint)
    groq = endpoint.scheme == "https" and endpoint.hostname == _GROQ_HOST
    key_var = ("GROQ_API_KEY" if groq else "OPENAI_VISION_API_KEY" if base != common_base else "OPENAI_API_KEY")
    key = os.environ.get(key_var)
    model_var = "OPENAI_MODEL" if kind == "LLM" else "OPENAI_VISION_MODEL"
    model = os.environ.get(model_var)
    if not model or not key and not local:
        raise ValueError(f"Set {key_var} and {model_var} for a live {kind} run.")
    rates = tuple(_rate(f"CAMPAIGN_{kind}_{direction}_USD_PER_MTOK") for direction in ("INPUT", "OUTPUT"))
    provider = _ChatProvider(kind, base, key, model, rates)
    return adapter(provider)


def _rate(name):
    value = os.getenv(name)
    if value is None:
        return None
    try:
        rate = Decimal(value)
    except InvalidOperation:
        raise ValueError(f"{name} must be a finite nonnegative number.") from None
    if not rate.is_finite() or rate < 0:
        raise ValueError(f"{name} must be a finite nonnegative number.")
    return rate


def _read_cache(path):
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
    if not isinstance(data, dict):
        raise ValueError("Media cache must contain an object.")
    return {key: CreativeObservation(tuple(_visual_detail(row) for row in value["details"]),
                                     tuple(ModelUsage(**call) for call in value.get("usage", ())))
            for key, value in data.items()}


def _atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
            pending = Path(file.name)
            file.write(data)
        pending.replace(path)
    finally:
        if pending is not None and pending.exists():
            pending.unlink()


def _line(value):
    return (json_text(value) + "\n").encode("utf-8")


def _csv(plans):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(COLUMNS)
    for plan in plans:
        writer.writerow((plan.case_id, json_text(plan.allocations), str(plan.unallocated_budget_usd),
                         json_text(plan.decision_metrics), json_text(plan.creative_recommendations),
                         json_text(plan.comparisons), json_text(plan.evidence_refs), plan.rationale))
    return stream.getvalue().encode("utf-8")


def _usage_summary(usage):
    groups = {}
    for item in usage:
        key = item.kind, item.provider, item.model
        counts = groups.setdefault(key, {"kind": item.kind, "provider": item.provider, "model": item.model,
                                        "calls": 0, "input_tokens_recorded": 0, "output_tokens_recorded": 0,
                                        "token_counts_unavailable": 0, "estimated_cost_usd_recorded": Decimal(0),
                                        "costs_unavailable": 0})
        counts["calls"] += 1
        counts["input_tokens_recorded"] += item.input_tokens or 0
        counts["output_tokens_recorded"] += item.output_tokens or 0
        counts["token_counts_unavailable"] += item.input_tokens is None or item.output_tokens is None
        counts["estimated_cost_usd_recorded"] += item.cost_usd or 0
        counts["costs_unavailable"] += item.cost_usd is None
    return list(groups.values())


def main(argv=None, *, model=None, vision=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "Select CAMPAIGN_BACKEND=codex for ChatGPT sign-in or openai for OpenAI-compatible inference. "
        "FFmpeg on PATH decodes MP4 assets. Supply optional per-model tariffs as "
        "CAMPAIGN_{LLM,VLM}_{INPUT,OUTPUT}_USD_PER_MTOK."
    ))
    parser.add_argument("--dataset-dir", type=Path, default=Path("dataset"))
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path, default=Path("output.csv"))
    parser.add_argument("--case-id", action="append", help="Restrict a development run to these IDs.")
    parser.add_argument("--traces-dir", type=Path, default=_SOLUTION / "traces")
    parser.add_argument("--media-cache", type=Path, default=_SOLUTION / "media_cache.json")
    parser.add_argument("--resume", action="store_true", help="Reuse validated matching per-case traces.")
    parser.add_argument("--checkpoint-baseline", type=Path, action="append", default=[],
                        help="Trust checkpoints from a known compatible copy of the prior source directory.")
    parser.add_argument("--jobs", type=int, default=1, help="Run 1–8 independent cases or assets at once.")
    parser.add_argument("--progress", action="store_true", help="Log timestamped progress without model content.")
    parser.add_argument("--prime-media", action="store_true", help="Fill the cache for all media assets and exit.")
    options = parser.parse_args(argv)
    try:
        return _run(options, model, vision)
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
        print(f"Campaign run failed: {exc}", file=sys.stderr)
        return 1



def _progress(enabled, **fields):
    if enabled:
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        print(f"{stamp} {json_text(fields)}", file=sys.stderr, flush=True)


def _bounded(work, function, jobs, stop):
    items = iter(work)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        pending = {pool.submit(function, item) for _, item in zip(range(jobs), items)}
        while pending:
            finished, pending = wait(pending, return_when=FIRST_COMPLETED)
            for task in finished:
                yield task.result()
            if not stop.is_set():
                pending.update(pool.submit(function, item)
                               for _, item in zip(finished, items))


def _checkpoint_id(root, source, model, vision, source_dir=_SOLUTION):
    identity = hashlib.sha256()
    for adapter in (model, vision):
        provider = getattr(adapter, "provider", adapter)
        key = getattr(adapter, "identity", getattr(provider, "identity", type(adapter).__qualname__))
        identity.update(str(key).encode() + b"\0")
    paths = [source, *sorted(root.glob("*.sqlite")),
             *sorted((root / "campaign_briefs").rglob("*.md")),
             *sorted(path for path in (root / "media").rglob("*") if path.is_file()),
             *sorted(source_dir.glob("*.py"))]
    for path in paths:
        identity.update(path.name.encode() + b"\0")
        identity.update(hashlib.sha256(path.read_bytes()).digest())
    return identity.hexdigest()


def _restore(target, request, checkpoints):
    if not checkpoints:
        return None
    try:
        trace = json.loads(target.read_bytes(), parse_float=Decimal)
        if (trace["checkpoint"] not in checkpoints or trace["case_id"] != request.case_id or trace["error"]
                or trace["request"] != json.loads(json_text(request), parse_float=Decimal)
                or not isinstance(trace["trace"], list) or not trace["trace"]):
            return None
        plan = CampaignPlan(**trace["plan"])
        if plan.case_id != request.case_id:
            return None
        if not OutputValidator().validate_csv(_csv([plan]), expected_case_ids={request.case_id}).valid:
            return None
        migrated = trace["checkpoint"] != checkpoints[0]
        trace["checkpoint"] = checkpoints[0]
        line = _line(trace)
        usage = tuple(ModelUsage(**row) for row in trace["usage"])
        if migrated:
            _atomic_write(target, line)
        return plan, line, usage
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
        return None

def _run(options, model, vision):
    from codex_backend import STOP_STATUSES

    root = options.dataset_dir.resolve()
    stop = Event()
    if not 1 <= options.jobs <= 8:
        raise ValueError("--jobs must be between 1 and 8.")
    source = (options.input or root / "marketing_requests.csv").resolve()
    output = options.output.resolve()
    cache_path = options.media_cache.resolve()
    trace_path = options.traces_dir.resolve()
    bundle_path = output.with_name(output.stem + ".traces.jsonl")
    targets = {output, cache_path, bundle_path}
    if any(target.is_relative_to(root) for target in (*targets, trace_path)):
        raise ValueError("Write output, cache, and traces outside the dataset directory.")
    if source in targets or len(targets) != 3 or any(target.is_relative_to(trace_path) for target in targets):
        raise ValueError("Use distinct input, output, cache, bundle, and per-case trace locations.")
    if options.prime_media:
        return _prime(root, cache_path, trace_path, vision or _configured_model("VLM", stop=stop),
                      options, stop)
    with source.open(encoding="utf-8", newline="") as file:
        requests = tuple(CaseRequest.from_row(row) for row in csv.DictReader(file))
    ids = {request.case_id for request in requests}
    if len(requests) != len(ids) or any(not re.fullmatch(r"case_\d+", case_id) for case_id in ids):
        raise ValueError("Input requires unique case IDs of the form case_<number>.")
    if options.case_id:
        wanted = set(options.case_id)
        if wanted - ids:
            raise ValueError("A requested case ID is absent from the input.")
        requests = tuple(request for request in requests if request.case_id in wanted)
    if not requests:
        raise ValueError("Input has no cases.")
    if model is None or vision is None:
        if model is not None or vision is not None:
            raise ValueError("Inject both model adapters together.")
        model, vision = _configured_model("LLM", stop=stop), _configured_model("VLM", stop=stop)

    cache = _read_cache(cache_path)
    agent = CampaignAgent(evidence=EvidenceStore(root), metrics=MetricCalculator(),
                          creative=CreativeInspector(root, vision=vision, cache=cache), model=model)
    checkpoints = [_checkpoint_id(root, source, model, vision)] if options.resume else []
    for baseline in options.checkpoint_baseline:
        if not options.resume or not (baseline / "main.py").is_file():
            raise ValueError("--checkpoint-baseline requires --resume and a prior source directory.")
        checkpoints.append(_checkpoint_id(root, source, model, vision, baseline))
    results, pending, errors = {}, [], []
    resumed = 0
    for request in requests:
        target = trace_path / f"{request.case_id}.json"
        if target.resolve() == source or target.resolve().is_relative_to(root):
            raise ValueError("Per-case trace path would overwrite an input.")
        restored = _restore(target, request, checkpoints)
        if restored is None:
            pending.append(request)
        else:
            results[request.case_id] = restored
            resumed += 1
    _progress(options.progress, stage="cases_started", requested=len(requests), resumed=resumed,
              jobs=options.jobs)
    stop_statuses = set()
    with closing(_bounded(pending, agent.run, options.jobs, stop)) as runs:
        for run in runs:
            request = run.request
            trace = {"case_id": request.case_id, "as_of": request.as_of, "request": request, "trace": run.trace,
                     "plan": run.plan, "usage": run.usage, "error": run.error}
            if checkpoints:
                trace["checkpoint"] = checkpoints[0]
            trace_line = _line(trace)
            _atomic_write(trace_path / f"{request.case_id}.json", trace_line)
            if run.cache_updates:
                cache.update(run.cache_updates)
                _atomic_write(cache_path, _line(cache))
            stop_statuses.update(call.status for call in run.usage if call.status in STOP_STATUSES)
            if stop_statuses:
                stop.set()
            if run.plan is None:
                errors.append(request.case_id)
            results[request.case_id] = run.plan, trace_line, run.usage
            _progress(options.progress, case_id=request.case_id, valid=run.plan is not None,
                      completed=len(results), requested=len(requests), statuses=sorted(stop_statuses))

    ordered = [results[request.case_id] for request in requests if request.case_id in results]
    plans = [plan for plan, _, _ in ordered if plan is not None]
    usage = [call for _, _, calls in ordered for call in calls]
    print(json_text({"cases_requested": len(requests), "valid_plans": len(plans), "resumed": resumed,
                     "not_attempted": len(requests) - len(results), "stop_statuses": sorted(stop_statuses),
                     "usage": _usage_summary(usage)}))
    if len(plans) != len(requests):
        if stop_statuses:
            print("Run stopped early. Successful checkpoint traces and cached media are retained.", file=sys.stderr)
        raise ValueError(f"No complete CSV produced. Failed case IDs: {', '.join(errors) or 'none'}; "
                         f"unattempted cases: {len(requests) - len(results)}.")
    payload = _csv(plans)
    validation = OutputValidator().validate_csv(payload, expected_case_ids={row.case_id for row in requests})
    if not validation.valid:
        raise ValueError(f"Output validation failed: {validation.issues}")
    _atomic_write(bundle_path, b"".join(line for _, line, _ in ordered))
    _atomic_write(output, payload)
    return 0


def _prime(root, cache_path, trace_path, vision, options, stop):
    from codex_backend import STOP_STATUSES

    cache = _read_cache(cache_path)
    inspector = CreativeInspector(root, vision=vision, cache=cache)
    assets = tuple(inspector.asset_ids())
    if not assets:
        raise ValueError("No JPEG or MP4 assets found in the dataset media directory.")
    usage, trace, stop_statuses = [], [], set()
    failures = hits = 0
    _progress(options.progress, stage="media_started", assets=len(assets), jobs=options.jobs)
    with closing(_bounded(assets, inspector.prime_asset, options.jobs, stop)) as results:
        for result in results:
            usage.extend(result.usage)
            failures += bool(result.error)
            hits += result.cache_hit
            trace.append(_line({"source_id": result.source_id, "cache_hit": result.cache_hit,
                                "error": result.error, "usage": result.usage}))
            if result.cache_update:
                key, observation = result.cache_update
                cache[key] = observation
                _atomic_write(cache_path, _line(cache))
            _atomic_write(trace_path / "media-prime.jsonl", b"".join(trace))
            stop_statuses.update(call.status for call in result.usage if call.status in STOP_STATUSES)
            if stop_statuses:
                stop.set()
            _progress(options.progress, asset=result.source_id, cache_hit=result.cache_hit,
                      completed=len(trace), requested=len(assets), valid=not result.error,
                      statuses=sorted(stop_statuses))
    print(json_text({"assets": len(assets), "inspected": len(trace), "cache_hits": hits,
                     "failed_inspections": failures, "stop_statuses": sorted(stop_statuses),
                     "usage": _usage_summary(usage)}))
    return int(failures > 0 or len(trace) != len(assets))


if __name__ == "__main__":
    raise SystemExit(main())
