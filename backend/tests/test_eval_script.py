"""Runs scripts/eval_ai.py offline and checks the report."""

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_eval_script_offline_passes(tmp_path: Path) -> None:
    report = tmp_path / "r.md"
    results = tmp_path / "r.json"
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "eval_ai.py"),
         "--output", str(report), "--json", str(results)],
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert report.exists() and results.exists()
    data = json.loads(results.read_text(encoding="utf-8"))
    assert data["mode"] == "offline"
    assert data["overall_pass_rate"] == 1.0
    assert data["metrics"]["total_cases"] >= 30
