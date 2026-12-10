#!/usr/bin/env python3
"""Build the static JSON payload for the first-stage PWA.

Missing source values remain JSON null. No interpolation, forward-fill or
back-fill is performed.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd


def number_or_none(value, digits=8):
    if pd.isna(value):
        return None
    value = float(value)
    if not pd.notna(value) or value in (float("inf"), float("-inf")):
        return None
    return round(value, digits)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="site/data/002028.json")
    args = parser.parse_args()

    bao_path = Path("cloud_fetch/output/002028_valuation_daily.csv")
    em_path = Path("cloud_fetch/secondary_source_output/eastmoney_valuation_daily.csv")
    if not bao_path.exists():
        raise FileNotFoundError(f"Required BaoStock file missing: {bao_path}")

    bao = pd.read_csv(bao_path, parse_dates=["date"])
    if bao["date"].duplicated().any():
        raise ValueError("BaoStock daily file contains duplicate dates")
    for col in ["close", "peTTM", "pbMRQ"]:
        if col not in bao.columns:
            raise ValueError(f"BaoStock required field missing: {col}")

    eastmoney_rows = 0
    if em_path.exists():
        em = pd.read_csv(em_path)
        if "TRADE_DATE" not in em.columns:
            raise ValueError("Eastmoney data is missing TRADE_DATE")
        em["date"] = pd.to_datetime(em["TRADE_DATE"], errors="coerce")
        em = em.dropna(subset=["date"])
        if em["date"].duplicated().any():
            raise ValueError("Eastmoney daily file contains duplicate dates")
        for col in ["PE_TTM", "PE_LAR", "PB_MRQ"]:
            if col not in em.columns:
                em[col] = pd.NA
        em = em[["date", "PE_TTM", "PE_LAR", "PB_MRQ"]].copy()
        for col in ["PE_TTM", "PE_LAR", "PB_MRQ"]:
            em[col] = pd.to_numeric(em[col], errors="coerce")
        eastmoney_rows = len(em)
        merged = bao.merge(em, on="date", how="left", validate="one_to_one")
    else:
        merged = bao.copy()
        for col in ["PE_TTM", "PE_LAR", "PB_MRQ"]:
            merged[col] = pd.NA

    merged = merged.sort_values("date")
    records = []
    for row in merged.itertuples(index=False):
        records.append({
            "date": row.date.strftime("%Y-%m-%d"),
            "close": number_or_none(row.close, 4),
            "pe_ttm_baostock": number_or_none(row.peTTM),
            "pb_mrq_baostock": number_or_none(row.pbMRQ),
            "pe_ttm_eastmoney": number_or_none(row.PE_TTM),
            "pe_static_eastmoney": number_or_none(row.PE_LAR),
            "pb_mrq_eastmoney": number_or_none(row.PB_MRQ),
        })

    obj = {
        "security": {"code": "002028", "name": "思源电气", "exchange": "SZ"},
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "date_range": {"start": records[0]["date"], "end": records[-1]["date"]},
        "data_quality": {
            "baostock_rows": int(len(bao)),
            "eastmoney_rows": int(eastmoney_rows),
            "eastmoney_available": bool(eastmoney_rows),
            "missing_values_filled": False,
            "merge_rule": "exact trade-date join only",
        },
        "sources": {
            "pe_ttm_baostock": "BaoStock peTTM; daily",
            "pb_mrq_baostock": "BaoStock pbMRQ; daily",
            "pe_ttm_eastmoney": "Eastmoney RPT_VALUEANALYSIS_DET PE_TTM; daily",
            "pe_static_eastmoney": "Eastmoney RPT_VALUEANALYSIS_DET PE_LAR (latest annual report / LYR); daily",
            "pb_mrq_eastmoney": "Eastmoney RPT_VALUEANALYSIS_DET PB_MRQ; daily",
        },
        "records": records,
    }

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "records": len(records),
        "date_range": obj["date_range"],
        "data_quality": obj["data_quality"],
        "latest": records[-1],
        "bytes": output.stat().st_size,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
