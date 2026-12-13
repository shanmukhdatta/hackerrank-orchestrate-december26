# Marketing Budget & Creative Strategy Agent

An evidence-grounded AI agent for multi-campaign marketing budget allocation, guardrail enforcement, A/B comparison analysis, and multimodal creative strategy.

## Problem & Use Case

Marketing teams manage dozens of active campaigns across multiple markets, audiences, and creative formats (copy, stills, and video). Deciding where to allocate the next dollar requires more than picking the ad with the lowest cost or most clicks—each decision must:

- Respect **point-in-time (`as_of`) cutoffs** so pending or post-cutoff reports never leak into today's decision.
- Optimize the client's **primary objective** (e.g., lower cost per qualifying outcome, higher net value after incentives) while strictly enforcing **secondary guardrails** (e.g., 7-day uninstall rate `<= 10%`, return rate `<= 8%`) and **spend/capacity caps**.
- Inspect **actual creative assets** (`.jpg` stills and timestamped `.mp4` video segments) to recommend creative edits, served-window cuts, or follow-up A/B tests.
- Leave unsupported spend **unallocated** rather than forcing bad placements, and cite every claim back to its source record.

---

## System Architecture

The system uses a **hybrid deterministic + agentic architecture**: the LLM handles tool orchestration, qualitative creative interpretation, and rationale generation, while deterministic Python modules own all SQLite joins, cutoff filtering, and cent-exact financial math.

```mermaid
flowchart TD
    Req["CaseRequest (CSV row)"] --> Store["EvidenceStore (evidence.py)"]
    Store -->|"8 SQLite DBs + Briefs (as_of cutoff)"| Agent["CampaignAgent (agent.py)"]

    Agent <-->|"Gated Tools: brief, performance, comparisons"| LLM["OpenAI-Compatible LLM (main.py)"]
    Agent -->|"inspect_creative"| Creative["CreativeInspector (creative.py)"]
    Creative -->|"media_cache.json or ffmpeg + VLM"| VLM["Vision Model"]

    Agent -->|"validate_decision(facts)"| Calc["MetricCalculator (metrics.py)"]
    Calc -->|"Exact Cents, Guardrails, Test Fit"| Agent

    Agent -->|"finish"| Out["output.csv + traces/<case_id>.json"]
    Out --> Eval["Evaluator (evaluation/main.py)"]
    Eval -->|"Independent Re-check"| Reports["evaluation.md + usage_report.md"]
```

### Core Modules (`code/`)

| Module | File | Responsibility |
| --- | --- | --- |
| **EvidenceStore** | `code/evidence.py` | Read-only joins across 8 SQLite tables and campaign briefs, enforcing `as_of`, `reported_on`, and `delivery_date` cutoffs. |
| **MetricCalculator** | `code/metrics.py` | Pure deterministic calculations in `Decimal` cents: qualifying outcomes vs. funnel events, settlement statuses, `ad_limits`, `net_value`, guardrails, and test feasibility. |
| **CreativeInspector** | `code/creative.py` | Content-hashed (`sha256`) creative cache (`media_cache.json`), `ffmpeg` MP4 frame extraction, served-window filtering, and VLM batching. |
| **CampaignAgent** | `code/agent.py` | State-machine tool loop (`brief` → `performance` → `comparisons` → `inspect_creative` → `validate_decision` → `finish`) with `source_id` provenance tracking and single-turn repair. |
| **Evaluator** | `code/evaluation/main.py` | Independently reloads evidence and recalculates metrics to grade every trace across **Evidence**, **Reasoning**, and **Decision**, plus token/cost reporting. |

---

## Quickstart

### 1. Prerequisites
- **Python 3.11+** (runtime uses Python standard library only; `pytest` is used for tests)
- **FFmpeg** on `PATH` for `.mp4` video frame inspection (e.g., `brew install ffmpeg`)

### 2. Configure Environment
Copy `.env.example` to `.env` and add your API key (supports OpenAI, Gemini OpenAI-compatible, Groq, or local Ollama):

```bash
cp .env.example .env
# Edit .env with your OPENAI_API_KEY and model settings
set -a && source .env && set +a
```

### 3. Run the Test Suite
```bash
PYTHONPATH=code uv run --with pytest pytest code/tests -q
```
*(Or `PYTHONPATH=code python3 -m pytest code/tests -q` if `pytest` is installed globally.)*

### 4. Run on the Sample Dataset (37 Cases)
Optionally prime the creative cache once across all media assets:
```bash
python3 code/main.py --dataset-dir dataset --prime-media
```

Run the agent on the 37 sample requests:
```bash
python3 code/main.py \
  --dataset-dir dataset \
  --input dataset/sample_marketing_requests.csv \
  --output /tmp/sample_output.csv \
  --traces-dir /tmp/sample_traces
```

### 5. Run the Evaluator
```bash
python3 code/evaluation/main.py \
  --dataset-dir dataset \
  --input dataset/sample_marketing_requests.csv \
  --output /tmp/sample_output.csv \
  --traces-dir /tmp/sample_traces \
  --out-dir /tmp/sample_eval
```
This generates `evaluation.md` (per-case verdicts across Evidence, Reasoning, and Decision) and `usage_report.md` (per-model call, token, and cost breakdown).
