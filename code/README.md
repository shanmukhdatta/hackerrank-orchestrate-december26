# Campaign allocation agent

Run the agent and evaluator with Python 3.9 or newer. Install FFmpeg for MP4 inspection. Runtime code uses the Python standard library. The kickoff dataset stays separate from the solution archive.

## Setup

Copy `.env.example` to a local file outside the archive and export the values in your shell. Set `OPENAI_MODEL` to a model that supports function tools and `OPENAI_VISION_MODEL` to a model that accepts images. Set the input and output prices per million tokens if you want cost estimates. Missing prices appear as unknown in the reports. A loopback OpenAI-compatible endpoint can use local model names and omit the API key.

From the extracted archive root, reproduce the submitted CSV with:

```sh
python3 main.py --dataset-dir /path/to/dataset --output output.csv
```

In the checkout use `python3 code/main.py --dataset-dir dataset --output output.csv`. To run the development sample, add `--input dataset/sample_marketing_requests.csv` in the checkout and choose a separate output path.

The agent writes one trace per case plus a sibling `output.traces.jsonl` bundle. It caches creative inspection locally by asset content and model. The optional `--prime-media` command inspects all supplied assets before allocation. Cached preparation usage is reported separately from calls made during prediction.

## Evaluation

From the extracted archive root, use:

```sh
python3 evaluation/main.py --dataset-dir /path/to/dataset --input /path/to/dataset/marketing_requests.csv --output output.csv
```

The evaluator reads the sibling trace bundle by default. Use `--traces` to give a bundle path or `--traces-dir` for individual traces. It writes `evaluation.md` and `usage_report.md` under `evaluation/`. The flags `--requests` and `--predictions` are equivalent to `--input` and `--output`. Add `--review-model MODEL` to review qualitative claims with an OpenAI-compatible model. Its usage is reported separately.

The agent computes completed comparisons by recorded arm using cutoff-scoped outcome and guardrail data. A proposed test uses only the balance after rollout and is evaluated separately for cost, enrollment, and timing. The evaluator re-queries published evidence and checks recorded tool results, metric calculations, and allocation rules. It checks worked references where available and reports qualitative gaps. Model interpretation of prose and media may vary. Deterministic calculations use the same rules for the same validated facts.

Include the scored trace bundle and reports when staging the submission. Keep credentials, local caches, the kickoff dataset, and development outputs outside the staged solution.
