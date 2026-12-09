import importlib.util
from pathlib import Path

import pandas as pd

P = Path(__file__).parents[1] / "validate_siyuan.py"
spec = importlib.util.spec_from_file_location("validate_siyuan", P)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_complete_calendar_coverage(tmp_path):
    path = tmp_path / "sample.csv"
    pd.DataFrame([
        {"date": "2026-12-08", "code": "sz.002028", "close": 100, "peTTM": 25, "pbMRQ": 5},
        {"date": "2026-12-09", "code": "sz.002028", "close": 101, "peTTM": 26, "pbMRQ": 5.1},
    ]).to_csv(path, index=False)
    report = m.validate_file(path, "2026-12-08", "2026-12-09")
    assert report["passed"] is True
    assert report["expected_exchange_sessions"] == 2
    assert report["missing_exchange_sessions"] == []


def test_missing_session_fails(tmp_path):
    path = tmp_path / "sample.csv"
    pd.DataFrame([
        {"date": "2026-12-08", "code": "sz.002028", "close": 100, "peTTM": 25, "pbMRQ": 5},
    ]).to_csv(path, index=False)
    report = m.validate_file(path, "2026-12-08", "2026-12-09")
    assert report["passed"] is False
    assert report["missing_exchange_sessions"] == ["2026-12-09"]


def test_duplicate_date_fails(tmp_path):
    path = tmp_path / "sample.csv"
    row = {"date": "2026-12-08", "code": "sz.002028", "close": 100, "peTTM": 25, "pbMRQ": 5}
    pd.DataFrame([row, row]).to_csv(path, index=False)
    report = m.validate_file(path, "2026-12-08", "2026-12-08")
    assert report["passed"] is False
    assert report["duplicate_date_count"] == 1
