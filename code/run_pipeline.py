"""Run the sample and scored campaign pipeline, with resumable local artifacts."""

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from schema import COLUMNS, OutputValidator

SOLUTION = Path(__file__).resolve().parent
REPORTS = ("evaluation.md", "usage_report.md")
EXCLUDED_DIRECTORIES = {".git", ".venv", "__pycache__", "dataset", "node_modules",
                        ".pytest_cache", "traces"}


def _log(log, message):
    print(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {message}", file=log, flush=True)


def _command(cwd, args, log, stage):
    _log(log, f"Started {stage}.")
    summary = {}
    with subprocess.Popen([sys.executable, "-u", *map(str, args)], cwd=cwd, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          env={**os.environ, "CAMPAIGN_BACKEND": "codex"}) as process:
        for line in process.stdout:
            if line.startswith("{"):
                try:
                    parsed = json.loads(line)
                except ValueError:
                    parsed = None
                if isinstance(parsed, dict):
                    summary = parsed
            _log(log, line.rstrip())
        status = process.wait()
    _log(log, f"Finished {stage} with exit code {status}.")
    return status, summary


def _generate(stage, cwd, args, log, *, attempts=2):
    for _ in range(attempts):
        status, details = _command(cwd, args, log, stage)
        if not status or details.get("stop_statuses") or not details:
            break
    return status, details


def _evaluate(dataset, requests, predictions, traces, out, log, stage):
    return _command(SOLUTION, [SOLUTION / "evaluation/main.py", "--dataset-dir", dataset,
                    "--requests", requests, "--predictions", predictions, "--traces-dir", traces,
                    "--out-dir", out], log, stage)


def _validate(output, request_file, report):
    if not output.is_file():
        report.write_text("OutputValidator was not run because a complete scored CSV was not generated.\n",
                          encoding="utf-8")
        return None
    with request_file.open(encoding="utf-8", newline="") as stream:
        expected = {row["case_id"] for row in csv.DictReader(stream)}
    result = OutputValidator().validate_csv(output.read_bytes(), expected_case_ids=expected)
    issues = "\n".join(f"{issue.case_id or 'file'} {issue.field} {issue.message}" for issue in result.issues)
    report.write_text(f"OutputValidator: {'PASS' if result.valid else 'FAIL'}\n"
                      f"Expected case IDs: {len(expected)}\nParsed rows: {result.row_count}\n"
                      f"Issues: {len(result.issues)}\n"
                      f"Required header: {','.join(COLUMNS)}\n{issues}", encoding="utf-8")
    return result


def _package(artifacts, state, dataset, cache, log):
    archive = artifacts / "code.zip"
    candidate = state / "code.pending"
    with zipfile.ZipFile(candidate, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for path in sorted(SOLUTION.rglob("*")):
            relative = path.relative_to(SOLUTION)
            if (not path.is_file() or path.is_symlink() or any(part in EXCLUDED_DIRECTORIES for part in relative.parts)
                    or any(part.startswith(".env") for part in relative.parts)
                    or path.suffix.lower() in {".zip", ".pyc"} or path.name == "media_cache.json"
                    or relative.as_posix() in {f"evaluation/{name}" for name in REPORTS}):
                continue
            if path.suffix not in {".py", ".md"} and path.name != "requirements.txt":
                continue
            bundle.write(path, relative.as_posix())
        for name in REPORTS:
            bundle.write(artifacts / "evaluation" / name, f"evaluation/{name}")
        for path in sorted((artifacts / "traces").glob("case_*.json")):
            bundle.write(path, f"traces/{path.name}")

    with zipfile.ZipFile(candidate) as bundle:
        assert bundle.testzip() is None, "Corrupt ZIP member."
        extracted = state / "extracted"
        extracted.mkdir(exist_ok=True)
        bundle.extractall(extracted)
        trace_names = [name for name in bundle.namelist() if name.startswith("traces/")]
        assert len(trace_names) == 500, "Expected 500 packaged scored traces."
    assert candidate.stat().st_size <= 50_000_000, "Archive exceeds HackerRank's 50 MB upload limit."
    for fname in ("README.md", "requirements.txt", "main.py", "evaluation/main.py"):
        assert (extracted / fname).is_file(), f"Missing {fname} in extracted solution."
    scored = dataset / "marketing_requests.csv"
    smoke = state / "zip-smoke.csv"
    with (artifacts / "output.csv").open(encoding="utf-8", newline="") as stream:
        expected = next(csv.DictReader(stream))
    status, details = _command(extracted, ["main.py", "--dataset-dir", dataset, "--input", scored,
        "--output", smoke, "--case-id", expected["case_id"], "--resume",
        "--media-cache", cache, "--traces-dir", extracted / "traces"], log, "extracted agent checkpoint replay")
    assert status == 0 and details.get("resumed") == 1, "Extracted agent failed checkpoint smoke test."
    with smoke.open(encoding="utf-8", newline="") as stream:
        assert next(csv.DictReader(stream)) == expected, "Extracted agent replay changed the scored row."
    status, details = _command(extracted, ["evaluation/main.py", "--dataset-dir", dataset,
        "--requests", scored, "--predictions", artifacts / "output.csv", "--traces-dir",
        extracted / "traces", "--out-dir", state / "extracted-evaluation"], log, "extracted evaluator")
    assert status in (0, 1) and details.get("cases") == 500, "Extracted evaluator failed smoke test."
    for name in REPORTS:
        assert (state / "extracted-evaluation" / name).read_bytes() == (artifacts / "evaluation" / name).read_bytes()
    shutil.move(candidate, archive)
    _log(log, f"ZIP CRC, extracted checkpoint replay, and extracted evaluation passed. ZIP size {archive.stat().st_size} bytes.")


def _partial_reports(dataset, request_path, traces_dir, out):
    from evaluation.main import EvaluationRun, Evaluator, _load_plans
    from evidence import CaseRequest, EvidenceStore
    from main import _csv
    from metrics import MetricCalculator
    from schema import CampaignPlan

    with request_path.open(encoding="utf-8", newline="") as stream:
        requests = tuple(CaseRequest.from_row(row) for row in csv.DictReader(stream))
    records = {}
    for request in requests:
        trace_path = traces_dir / f"{request.case_id}.json"
        if trace_path.is_file():
            trace = json.loads(trace_path.read_text(encoding="utf-8"), parse_float=Decimal)
            if trace.get("plan") and not trace.get("error"):
                records[request.case_id] = trace
    if not records:
        return 0
    plans, problems = _load_plans(_csv(CampaignPlan(**trace["plan"]) for trace in records.values()), set(records))
    completed = tuple(request for request in requests if request.case_id in plans)
    evaluations = [EvaluationRun(request.case_id, plans[request.case_id], records[request.case_id],
                                 problems.get(request.case_id, ())) for request in completed]
    result = Evaluator(evidence=EvidenceStore(dataset), metrics=MetricCalculator()).evaluate(completed, evaluations)
    note = (f"# Partial run ({len(completed)} of {len(requests)} predictions)\n\n"
            "These reports cover the completed, schema-valid checkpoints. "
            "No verdict was produced for requests without a validated prediction.\n\n")
    out.mkdir(parents=True, exist_ok=True)
    (out / "evaluation.partial.md").write_text(note + result.evaluation_md, encoding="utf-8")
    (out / "usage_report.md").write_text(note + result.usage_report_md, encoding="utf-8")
    return len(completed)


def _run(dataset, artifacts, state, jobs, log, report, checkpoint_baselines):
    cache, output = state / "media_cache.json", SOLUTION.parent / "output.csv"
    base = [SOLUTION / "main.py", "--dataset-dir", dataset, "--media-cache", cache,
            "--jobs", jobs, "--progress"]
    resume = ["--resume"]
    for baseline in checkpoint_baselines:
        resume.extend(("--checkpoint-baseline", baseline.resolve()))
    status, details = _generate("media priming", SOLUTION,
        [*base, "--prime-media", "--traces-dir", state / "media-prime-traces"], log)
    if details.get("stop_statuses") or status and not details:
        return 1
    if status:
        _log(log, "Some media did not prime successfully. The agent will retry on demand.")

    samples = dataset / "sample_marketing_requests.csv"
    sample_output, sample_traces = state / "samples.csv", state / "sample-traces"
    status, details = _generate("37 sample requests", SOLUTION,
        [*base, "--input", samples, "--output", sample_output, "--traces-dir", sample_traces, *resume], log)
    if status:
        count = _partial_reports(dataset, samples, sample_traces, artifacts / "sample_evaluation")
        _log(log, f"Preserved {count} validated sample checkpoints.")
        if details.get("stop_statuses") or not details:
            return 1
    if not status:
        _evaluate(dataset, samples, sample_output, sample_traces, artifacts / "sample_evaluation", log,
                  "sample evaluation")

    scored, traces = dataset / "marketing_requests.csv", artifacts / "traces"
    status, _ = _generate("500 scored requests", SOLUTION,
        [*base, "--input", scored, "--output", output, "--traces-dir", traces, *resume], log)
    if status:
        count = _partial_reports(dataset, scored, traces, artifacts / "evaluation")
        report.write_text(f"Complete CSV validation did not run. {count} of 500 scored checkpoints "
                          "passed individual OutputValidator checks. See run.log.\n", encoding="utf-8")
        return status
    shutil.copyfile(output, artifacts / "output.csv")
    result = _validate(artifacts / "output.csv", scored, report)
    if not result or not result.valid:
        return 1
    _log(log, f"OutputValidator passed {result.row_count} scored rows.")
    status, details = _evaluate(dataset, scored, artifacts / "output.csv", traces,
                                artifacts / "evaluation", log, "scored evaluation")
    if status not in (0, 1) or details.get("cases") != result.row_count:
        return 1
    _package(artifacts, state, dataset, cache, log)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", required=True, type=Path)
    parser.add_argument("--artifacts-dir", required=True, type=Path)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--checkpoint-baseline", type=Path, action="append", default=[],
                        help="Reuse checkpoints from a known compatible prior source directory.")
    parser.add_argument("--jobs", type=int, default=6, choices=range(1, 9))
    args = parser.parse_args()
    dataset, artifacts, state = (p.resolve() for p in (args.dataset_dir, args.artifacts_dir, args.state_dir))
    if any(target.is_relative_to(dataset) or dataset.is_relative_to(target) for target in (artifacts, state)):
        parser.error("Artifact and state directories must be outside the dataset.")
    if artifacts == state:
        parser.error("Artifact and state directories must be distinct.")
    artifacts.mkdir(parents=True, exist_ok=True)
    state.mkdir(parents=True, exist_ok=True)
    with (artifacts / "run.log").open("a", encoding="utf-8") as log:
        # Updating the report first prevents stale validation from a prior invocation.
        report = artifacts / "validation_report.txt"
        report.write_text("OutputValidator has not yet validated a complete scored CSV for this invocation.\n",
                          encoding="utf-8")
        try:
            code = _run(dataset, artifacts, state, args.jobs, log, report, args.checkpoint_baseline)
        except (OSError, ValueError, AssertionError, zipfile.BadZipFile) as exc:
            _log(log, f"Pipeline failed: {exc}")
            return 1
        if code and report.read_text(encoding="utf-8").startswith("OutputValidator has not yet"):
            report.write_text("OutputValidator did not run on a complete scored CSV. "
                              "The pipeline stopped before scored CSV generation. See run.log.\n",
                              encoding="utf-8")
        _log(log, f"Pipeline exited with status {code}.")
        return code


if __name__ == "__main__":
    raise SystemExit(main())
