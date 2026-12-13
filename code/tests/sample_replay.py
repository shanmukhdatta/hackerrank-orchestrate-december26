"""Run the sample CLI pipeline with deterministic model test doubles."""

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path

SOLUTION = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOLUTION))

from agent import ModelTurn, ToolCall
from creative import ModelUsage
from main import main
from creative import VisionResult


class SampleReplay:
    def complete(self, turn):
        results = [json.loads(message["content"]) for message in turn.messages if message["role"] == "tool"]
        index = len(results)
        if index == 0:
            name, args = "brief", {}
        elif index == 1:
            name, args = "performance", {"include_funnel": True}
        elif index == 2:
            name, args = "comparisons", {}
        elif index == 3:
            name, args = "validate_decision", {"facts": []}
        else:
            decision = results[3]
            funded = ", ".join(f"{item['ad_id']} in {item['scope_id']}" for item in decision["allocations"])
            rationale = f"Fund {funded} using eligible, settled metrics." if funded else "Hold unsupported spend."
            groups = {}
            for record in results[2]["assignments"]:
                groups.setdefault(record["source_id"], {})[record["arm_id"]] = record
            comparisons = [
                {"status": "analyzed", "comparison_id": identity, "arms": list(arms),
                 "varied": list(dict.fromkeys(arm["changed_element"] for arm in arms.values())),
                 "held_fixed": list(dict.fromkeys(arm["held_fixed"] for arm in arms.values())),
                 "finding": ""}
                for identity, arms in groups.items() if len(arms) == 2
            ]
            name, args = "finish", {"rationale": rationale, "evidence_refs": [],
                                   "creative_recommendations": [], "comparisons": comparisons}
        return ModelTurn((ToolCall(f"call-{index}", name, args),),
                         (ModelUsage("LLM", "scripted-test", "sample-replay-v1", 0, 0, Decimal(0)),))


class UnavailableVision:
    identity = "scripted-replay-no-vision"

    def inspect(self, request):
        return VisionResult((), error="The offline replay does not generate vision claims.")


def replay(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, default=SOLUTION.parent / "dataset")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--traces-dir", type=Path, required=True)
    parser.add_argument("--media-cache", type=Path, required=True)
    parser.add_argument("--case-id", action="append", default=[])
    options = parser.parse_args(argv)
    args = ["--dataset-dir", str(options.dataset_dir), "--input",
            str(options.dataset_dir / "sample_marketing_requests.csv"), "--output", str(options.output),
            "--traces-dir", str(options.traces_dir), "--media-cache", str(options.media_cache)]
    for case_id in options.case_id:
        args.extend(("--case-id", case_id))
    return main(args, model=SampleReplay(), vision=UnavailableVision())


if __name__ == "__main__":
    raise SystemExit(replay(sys.argv[1:]))
