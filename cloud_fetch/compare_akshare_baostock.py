#!/usr/bin/env python3
"""Compare Baidu/AKShare sampled valuation points with BaoStock daily data.

Exact-date matches are the primary comparison. A secondary backward as-of
comparison is included only to describe Baidu's non-trading-day labels; it is
not treated as an exact same-day observation.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path("cloud_fetch")
BAO_PATH = BASE / "output" / "002028_valuation_daily.csv"
SECONDARY = BASE / "secondary_source_output"
OUT = SECONDARY


def summarize(frame: pd.DataFrame, source_col: str, bao_col: str) -> dict:
    if frame.empty:
        return {"matched_count": 0}
    diff = frame[source_col] - frame[bao_col]
    abs_diff = diff.abs()
    return {
        "matched_count": int(len(frame)),
        "date_start": frame["date"].min().date().isoformat(),
        "date_end": frame["date"].max().date().isoformat(),
        "mean_absolute_difference": round(float(abs_diff.mean()), 6),
        "median_absolute_difference": round(float(abs_diff.median()), 6),
        "maximum_absolute_difference": round(float(abs_diff.max()), 6),
        "within_0_01_count": int((abs_diff <= 0.01).sum()),
        "within_0_01_pct": round(float((abs_diff <= 0.01).mean() * 100), 3),
        "equal_to_baostock_rounded_2dp_count": int(
            np.isclose(frame[source_col], frame[bao_col].round(2), atol=1e-9).sum()
        ),
        "equal_to_baostock_rounded_2dp_pct": round(
            float(np.isclose(frame[source_col], frame[bao_col].round(2), atol=1e-9).mean() * 100),
            3,
        ),
    }


def main():
    if not BAO_PATH.exists():
        raise FileNotFoundError(f"BaoStock daily CSV missing: {BAO_PATH}")

    bao = pd.read_csv(BAO_PATH, parse_dates=["date"]).sort_values("date")
    report = {
        "security_code": "002028",
        "primary_source": "BaoStock",
        "secondary_source": "Baidu valuation via AKShare stock_zh_valuation_baidu",
        "comparison_method": (
            "Exact same date is primary. Backward as-of within 3 calendar days is "
            "reported separately for sampled dates falling on non-trading days."
        ),
        "metrics": {},
        "limitations": [
            "Baidu endpoint returns a 5-calendar-day sampled series (not daily data).",
            "Only exact-date observations are treated as same-day cross-checks.",
            "Two providers' displayed values may share upstream calculations; this test "
            "does not establish independence of their underlying raw data."
        ],
    }

    for fname, secondary_col, bao_col, metric in [
        ("baidu_pe_ttm.csv", "value", "peTTM", "PE-TTM"),
        ("baidu_pb.csv", "value", "pbMRQ", "PB-MRQ"),
    ]:
        path = SECONDARY / fname
        if not path.exists():
            report["metrics"][metric] = {"status": "missing_secondary_file"}
            continue

        sec = pd.read_csv(path, parse_dates=["date"]).sort_values("date")
        exact = sec.merge(bao[["date", bao_col]], on="date", how="inner")
        exact = exact.rename(columns={secondary_col: "secondary_value", bao_col: "baostock_value"})
        exact_path = OUT / f"{fname.replace('.csv', '')}_exact_date_comparison.csv"
        exact.to_csv(exact_path, index=False, encoding="utf-8-sig")

        asof = pd.merge_asof(
            sec.rename(columns={secondary_col: "secondary_value"}).sort_values("date"),
            bao[["date", bao_col]].rename(columns={bao_col: "baostock_value"}).sort_values("date"),
            on="date",
            direction="backward",
            tolerance=pd.Timedelta(days=3),
        ).dropna(subset=["baostock_value"])
        asof_path = OUT / f"{fname.replace('.csv', '')}_previous_trading_day_comparison.csv"
        asof.to_csv(asof_path, index=False, encoding="utf-8-sig")

        report["metrics"][metric] = {
            "status": "compared",
            "secondary_sample_count": int(len(sec)),
            "secondary_date_start": sec["date"].min().date().isoformat(),
            "secondary_date_end": sec["date"].max().date().isoformat(),
            "date_interval_days_mode": int(sec["date"].diff().dt.days.mode().iloc[0]) if len(sec) > 1 else None,
            "exact_same_date": summarize(
                exact.rename(columns={"secondary_value": "sec", "baostock_value": "bao"}),
                "sec", "bao"
            ),
            "previous_trading_day_within_3d": summarize(
                asof.rename(columns={"secondary_value": "sec", "baostock_value": "bao"}),
                "sec", "bao"
            ),
            "comparison_files": [exact_path.name, asof_path.name],
        }

    (OUT / "source_comparison_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
