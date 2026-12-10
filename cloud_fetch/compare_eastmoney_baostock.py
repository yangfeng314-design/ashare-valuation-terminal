#!/usr/bin/env python3
"""Compare Eastmoney daily valuation with BaoStock for exact same trading dates."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path("cloud_fetch")
BAO_PATH = BASE / "output" / "002028_valuation_daily.csv"
EM_PATH = BASE / "secondary_source_output" / "eastmoney_valuation_daily.csv"
OUT = BASE / "secondary_source_output"


def find_column(df: pd.DataFrame, candidates: list[str]):
    lookup = {str(c).upper(): c for c in df.columns}
    for candidate in candidates:
        if candidate.upper() in lookup:
            return lookup[candidate.upper()]
    return None


def summarize(df: pd.DataFrame, em_col: str, bao_col: str) -> dict:
    if df.empty:
        return {"matched_count": 0}
    diff = df[em_col] - df[bao_col]
    abs_diff = diff.abs()
    return {
        "matched_count": int(len(df)),
        "date_start": df["date"].min().date().isoformat(),
        "date_end": df["date"].max().date().isoformat(),
        "mean_absolute_difference": round(float(abs_diff.mean()), 6),
        "median_absolute_difference": round(float(abs_diff.median()), 6),
        "maximum_absolute_difference": round(float(abs_diff.max()), 6),
        "within_0_01_count": int((abs_diff <= 0.01).sum()),
        "within_0_01_pct": round(float((abs_diff <= 0.01).mean() * 100), 3),
    }


def main():
    if not BAO_PATH.exists() or not EM_PATH.exists():
        raise FileNotFoundError("BaoStock or Eastmoney valuation CSV is missing")
    bao = pd.read_csv(BAO_PATH, parse_dates=["date"]).sort_values("date")
    em = pd.read_csv(EM_PATH)
    date_col = find_column(em, ["TRADE_DATE", "DATE"])
    if not date_col:
        raise ValueError(f"Eastmoney date column missing: {list(em.columns)}")
    em["date"] = pd.to_datetime(em[date_col], errors="coerce")
    em = em.dropna(subset=["date"]).sort_values("date")
    report = {
        "security_code": "002028",
        "primary_source": "BaoStock",
        "secondary_source": "Eastmoney Data Center RPT_VALUEANALYSIS_DET",
        "eastmoney_sample_count": int(len(em)),
        "eastmoney_date_start": em["date"].min().date().isoformat() if len(em) else None,
        "eastmoney_date_end": em["date"].max().date().isoformat() if len(em) else None,
        "metrics": {},
    }
    for metric, candidates, bao_col in [
        ("PE-TTM", ["PE_TTM"], "peTTM"),
        ("PB-MRQ", ["PB_MRQ"], "pbMRQ"),
        ("PE-static-or-LYR", ["PE_LYR", "PE_STATIC", "PE"], None),
    ]:
        em_col = find_column(em, candidates)
        if not em_col:
            report["metrics"][metric] = {"status": "field_not_returned", "candidate_fields": candidates}
            continue
        if bao_col is None:
            report["metrics"][metric] = {
                "status": "field_available_no_same_basis_primary_field",
                "eastmoney_field": str(em_col),
                "valid_count": int(pd.to_numeric(em[em_col], errors="coerce").notna().sum()),
            }
            continue
        em[em_col] = pd.to_numeric(em[em_col], errors="coerce")
        m = em[["date", em_col]].merge(bao[["date", bao_col]], on="date", how="inner")
        m[em_col] = pd.to_numeric(m[em_col], errors="coerce")
        m[bao_col] = pd.to_numeric(m[bao_col], errors="coerce")
        m = m.dropna(subset=[em_col, bao_col])
        path = OUT / f"eastmoney_{metric.lower().replace('-', '_')}_exact_date_comparison.csv"
        m.to_csv(path, index=False, encoding="utf-8-sig")
        report["metrics"][metric] = {
            "status": "compared",
            "eastmoney_field": str(em_col),
            "comparison": summarize(m, em_col, bao_col),
            "comparison_file": path.name,
        }
    (OUT / "eastmoney_comparison_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
