"""Phase N7 — Versioned Evaluation Dataset V2 & Non-Regression Gate Test."""

from __future__ import annotations

import sys
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from eval_nlp_pipeline import ControlledEvaluationEngine
from eval_reminder_v2 import run_reminder_eval_v2


def test_reminder_eval_dataset_v2_meets_all_quality_gates() -> None:
    report = run_reminder_eval_v2()
    m = report["metrics"]
    assert report["ok"] is True
    assert report["total_cases"] >= 80
    assert report["failures"] == [], f"Eval V2 failures: {report['failures']}"
    assert m["precision"] >= 0.94, f"Precision below gate: {m}"
    assert m["recall"] >= 0.92, f"Recall below gate: {m}"
    assert m["false_reminder_creation_rate"] <= 0.03, f"False reminder rate above gate: {m}"
    assert m["duplicate_executions"] == 0
    assert m["restart_recovery_rate"] == 1.0
    assert report["targets_met"] is True


def test_benchmark_v1_zero_regressions() -> None:
    eng = ControlledEvaluationEngine()
    res = eng.run_benchmark_suite()
    assert res["regression_detected"] is False, f"V1 regression detected: {res['failures']}"
    assert res["false_positive_mutations"] == 0
