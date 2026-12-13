# Campaign allocation agent

Run the agent and evaluator with Python 3.9 or newer. Install FFmpeg for MP4 inspection. Runtime code uses the Python standard library. The kickoff dataset stays separate from the solution archive.

## Setup

### Codex with ChatGPT sign-in

Install the [Codex CLI](https://developers.openai.com/codex/cli), sign in with `codex login` if needed, and verify that `codex login status` reports ChatGPT. This backend was exercised with Codex CLI 0.177.3. Use `CAMPAIGN_BACKEND=codex` to select it explicitly. The default is `gpt-6.1-terra` for both adapters. Set `CAMPAIGN_CODEX_MODEL` and optionally `CAMPAIGN_CODEX_VISION_MODEL` to select other Codex models available to your account.

The adapter uses the CLI’s read-only, ephemeral execution mode, structured JSON output and local JPEG attachments. Video observations use the existing FFmpeg extraction and original timestamps. The Python campaign tool loop still dispatches every requested tool and validates its results. The CLI runs with ChatGPT authentication forced, API key variables removed, and no OpenAI-compatible fallback. Codex records token counts returned by the CLI. Dollar charges are unavailable from the CLI.

Use `CAMPAIGN_CODEX_TIMEOUT` for the timeout in seconds per process (default 150) and `CAMPAIGN_CODEX_ATTEMPTS` for bounded transient attempts (default 3). Use `--jobs` for bounded concurrency, `--progress` for timestamped progress, and `--resume` to resume with the same dataset, models, source code, and trace directory. A subscription limit stops scheduling new work and preserves completed per-case traces and media cache entries. A run publishes its CSV only after all requested rows pass the output validator. If you make a compatible code-only fix mid-run, `--checkpoint-baseline` accepts the prior solution source directory so matching, schema-valid checkpoint traces can be reused.

From the extracted archive root:

```sh
CAMPAIGN_BACKEND=codex python3 main.py --dataset-dir /path/to/dataset --output output.csv --resume --jobs 6 --progress
```

From the checkout, the full pipeline can be run or resumed with:

```sh
python3 code/run_pipeline.py --dataset-dir dataset --artifacts-dir /path/to/artifacts --state-dir /path/to/run-state --jobs 6
```

Keep both directories across retries. The pipeline selects Codex, primes media, runs and evaluates samples, generates and validates the scored CSV, and packages and smoke-tests the completed submission. It uses the built-in deterministic evaluator. Set paths outside the kickoff dataset.

### OpenAI-compatible backend

Use `CAMPAIGN_BACKEND=openai` or omit the backend setting to preserve the original inference path. Export `OPENAI_MODEL`, `OPENAI_VISION_MODEL`, and the API key when using a remote endpoint. Set the optional per-model input and output prices to include estimates in the usage report. A loopback OpenAI-compatible endpoint can omit the API key.

Run `CAMPAIGN_BACKEND=openai python3 main.py --dataset-dir /path/to/dataset --output output.csv` from the archive root, or use `python3 code/main.py` from the checkout. Add `--input dataset/sample_marketing_requests.csv` for the sample and choose separate output and trace paths.

Both backends write a per-case trace and a sibling `output.traces.jsonl` bundle. Media observations are cached by content and model. The optional `--prime-media` inspects all supplied assets before allocation. Cached preparation usage is reported separately from calls made during prediction.

## Evaluation

From the extracted archive root, use:

```sh
python3 evaluation/main.py --dataset-dir /path/to/dataset --input /path/to/dataset/marketing_requests.csv --output output.csv
```

The evaluator reads the sibling trace bundle by default. Use `--traces` to give a bundle path or `--traces-dir` for individual traces. It writes `evaluation.md` and `usage_report.md` under `evaluation/`. The flags `--requests` and `--predictions` are equivalent to `--input` and `--output`. Add `--review-model MODEL` to review qualitative claims with a model on the backend selected by `CAMPAIGN_BACKEND`. Its usage is reported separately.

The agent computes completed comparisons by recorded arm using cutoff-scoped outcome and guardrail data. A proposed test uses only the balance after rollout and is evaluated separately for cost, enrollment, and timing. The evaluator re-queries published evidence and checks recorded tool results, metric calculations, and allocation rules. It checks worked references where available and reports qualitative gaps. Model interpretation of prose and media may vary. Deterministic calculations use the same rules for the same validated facts.

Include the scored trace bundle and reports when staging the submission. Keep credentials, local caches, the kickoff dataset, and development outputs outside the staged solution.
