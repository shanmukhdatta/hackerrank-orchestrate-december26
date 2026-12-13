import csv
import sys
from pathlib import Path

import pytest

SOLUTION = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOLUTION))
DATASET = SOLUTION.parent / "dataset"


@pytest.fixture(scope="session")
def dataset():
    return DATASET


@pytest.fixture(scope="session")
def sample_requests(dataset):
    with (dataset / "sample_marketing_requests.csv").open(encoding="utf-8", newline="") as file:
        return {row["case_id"]: row for row in csv.DictReader(file)}


@pytest.fixture(scope="session")
def worked_plans(dataset):
    with (dataset / "sample_output.csv").open(encoding="utf-8", newline="") as file:
        return {row["case_id"]: row for row in csv.DictReader(file)}


@pytest.fixture(scope="session")
def scored_requests(dataset):
    with (dataset / "marketing_requests.csv").open(encoding="utf-8", newline="") as file:
        return {row["case_id"]: row for row in csv.DictReader(file)}
