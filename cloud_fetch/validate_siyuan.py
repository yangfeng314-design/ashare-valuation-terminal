"""Validate Siyuan valuation CSV against an independent China exchange calendar."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import exchange_calendars as xc
import numpy as np
import pandas as pd

REQUIRED = ["date", "code", "close", "peTTM", "pbMRQ"]


def validate_file(csv_path: str | Path, start: str, end: str) -> dict:
    df = pd.read_csv(csv_path, dtype={"date": str, "code": str})
    missing_columns = [c for c in REQUIRED if c not in df.columns]
    if missing_columns:
        return {"passed": False, "errors": [f"缺少字段: {missing_columns}"]}

    errors: list[str] = []
    dates = pd.to_datetime(df["date"], errors="coerce")
    if dates.isna().any():
        errors.append(f"存在{int(dates.isna().sum())}条无效日期")
    valid_dates = dates.dropna()
    if not valid_dates.is_monotonic_increasing:
        errors.append("日期未按升序排列")
    duplicate_count = int(df["date"].duplicated().sum())
    if duplicate_count:
        errors.append(f"存在{duplicate_count}条重复日期")

    calendar = xc.get_calendar("XSHG")
    expected = pd.to_datetime(calendar.sessions_in_range(start, end)).strftime("%Y-%m-%d")
    actual = set(df["date"].dropna().astype(str))
    expected_set = set(expected)
    missing_sessions = sorted(expected_set - actual)
    unexpected_dates = sorted(actual - expected_set)
    if missing_sessions:
        errors.append(f"缺少交易日数据: {len(missing_sessions)}天")
    if unexpected_dates:
        errors.append(f"出现非交易日/区间外日期: {len(unexpected_dates)}天")

    numeric = {}
    for field in ("close", "peTTM", "pbMRQ"):
        values = pd.to_numeric(df[field], errors="coerce")
        finite = values[np.isfinite(values)]
        numeric[field] = {
            "valid_count": int(len(finite)),
            "missing_or_nonfinite_count": int(len(values) - len(finite)),
        }
        if field == "close" and (finite <= 0).any():
            errors.append("收盘价存在小于等于0的值")
        if field == "pbMRQ" and (finite <= 0).any():
            errors.append("PB-MRQ存在小于等于0的值")

    valuation = {}
    for field in ("peTTM", "pbMRQ"):
        values = pd.to_numeric(df[field], errors="coerce")
        sample = values[np.isfinite(values) & (values > 0)]
        last_value = values.iloc[-1] if len(values) else np.nan
        latest = float(last_value) if np.isfinite(last_value) and last_value > 0 else None
        valuation[field] = {
            "positive_sample_count": int(len(sample)),
            "excluded_nonpositive_or_missing": int(len(df) - len(sample)),
            "latest_positive_value": float(latest) if latest is not None else None,
            "historical_percentile_le_latest_pct": (
                round(float((sample <= latest).mean() * 100), 4)
                if latest is not None else None
            ),
            "p20": float(sample.quantile(0.20)) if len(sample) else None,
            "p50": float(sample.quantile(0.50)) if len(sample) else None,
            "p80": float(sample.quantile(0.80)) if len(sample) else None,
        }

    return {
        "passed": not errors,
        "security_code": "002028",
        "calendar": "exchange_calendars XSHG",
        "requested_start": start,
        "requested_end": end,
        "actual_start": str(valid_dates.min().date()) if len(valid_dates) else None,
        "actual_end": str(valid_dates.max().date()) if len(valid_dates) else None,
        "row_count": int(len(df)),
        "unique_dates": int(df["date"].nunique()),
        "expected_exchange_sessions": int(len(expected)),
        "missing_exchange_sessions": missing_sessions,
        "unexpected_dates": unexpected_dates,
        "duplicate_date_count": duplicate_count,
        "numeric_quality": numeric,
        "valuation_statistics": valuation,
        "errors": errors,
        "method_note": "交易日覆盖以独立XSHG交易日历核验；估值分位按有效且为正的日频样本计算，未填补缺失值。",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", default="cloud_fetch/output/002028_valuation_daily.csv")
    parser.add_argument("--start", default="2016-12-09")
    parser.add_argument("--end", required=True)
    parser.add_argument("--report", default="cloud_fetch/output/002028_coverage_validation.json")
    args = parser.parse_args()

    report = validate_file(args.csv, args.start, args.end)
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
