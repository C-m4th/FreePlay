"""Runs scripts/eval_ai.py offline and checks the Markdown, JSON, and CSV outputs."""

import csv
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_CSV_COLUMNS = [
    "case_id",
    "category",
    "input",
    "ai_output",
    "used_fallback",
    "latency_ms",
    "verified_store_url",
    "factual_accuracy_pass",
    "hallucination_detected",
    "fabricated_claim_link",
    "spoiler_free",
    "reviewer_notes",
]


def test_eval_script_offline_passes_and_writes_csv(tmp_path: Path) -> None:
    report = tmp_path / "r.md"
    results = tmp_path / "r.json"
    csv_path = tmp_path / "r.csv"
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "eval_ai.py"),
            "--output",
            str(report),
            "--csv",
            str(csv_path),
            "--json",
            str(results),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert report.exists() and results.exists() and csv_path.exists()
    data = json.loads(results.read_text(encoding="utf-8"))
    assert data["mode"] == "offline"
    assert data["overall_pass_rate"] == 1.0
    assert data["metrics"]["total_cases"] >= 30

    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == EXPECTED_CSV_COLUMNS
        rows = list(reader)
    assert len(rows) == data["metrics"]["total_cases"]
    manual_cols = EXPECTED_CSV_COLUMNS[6:]
    for row in rows:
        assert row["case_id"] and row["category"] and row["input"] and row["ai_output"]
        assert row["used_fallback"] in {"True", "False"}
        assert float(row["latency_ms"]) >= 0.0
        for col in manual_cols:
            assert row[col] == ""


def test_eval_script_throttle_seconds_flag(tmp_path: Path) -> None:
    report = tmp_path / "t.md"
    csv_path = tmp_path / "t.csv"
    ok_proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "eval_ai.py"),
            "--output",
            str(report),
            "--csv",
            str(csv_path),
            "--throttle-seconds",
            "0.001",
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert ok_proc.returncode == 0, ok_proc.stdout + ok_proc.stderr
    assert report.exists() and csv_path.exists()

    bad_proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "eval_ai.py"),
            "--output",
            str(report),
            "--csv",
            str(csv_path),
            "--throttle-seconds",
            "-1",
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert bad_proc.returncode == 2
