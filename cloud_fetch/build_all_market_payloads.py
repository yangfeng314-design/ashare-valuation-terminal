#!/usr/bin/env python3
"""Build one gzip-compressed JSON file per security from validated daily history.

Input schema: code,name,board,date,close,pe_ttm,pe_static,pb_mrq.
Missing values remain null; no interpolation, forward-fill, or synthetic dates.
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

REQUIRED = ["code", "name", "board", "date", "close", "pe_ttm", "pe_static", "pb_mrq"]
METRICS = ["pe_ttm", "pe_static", "pb_mrq"]


def clean_number(value):
    if pd.isna(value):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="cloud_fetch/data/all_market_valuation_daily.csv")
    parser.add_argument("--output", default="site/data/stocks")
    args = parser.parse_args()

    source = Path(args.input)
    if not source.exists():
        raise FileNotFoundError(source)
    df = pd.read_csv(source, dtype={"code": str, "date": str})
    missing = [column for column in REQUIRED if column not in df.columns]
    if missing:
        raise ValueError(f"Missing required columns: {missing}")
    df = df[REQUIRED].copy()
    df["code"] = df["code"].str.strip().str.zfill(6)
    if not df["code"].str.fullmatch(r"\\d{6}").all():
        raise ValueError("Invalid security code")
    df["date"] = pd.to_datetime(df["date"], errors="raise").dt.strftime("%Y-%m-%d")
    duplicates = df.duplicated(["code", "date"])
    if duplicates.any():
        examples = df.loc[duplicates, ["code", "date"]].head(10).to_dict("records")
        raise ValueError(f"Duplicate code/date keys: {examples}")
    for column in ["close", *METRICS]:
        df[column] = pd.to_numeric(df[column], errors="coerce")

    output = Path(args.output)
    temp = output.with_name(output.name + ".tmp")
    backup = output.with_name(output.name + ".bak")
    if temp.exists():
        shutil.rmtree(temp)
    temp.mkdir(parents=True)
    manifest = []
    generated = datetime.now(timezone.utc).isoformat()

    for code, part in df.groupby("code", sort=True):
        part = part.sort_values("date")
        names = part["name"].dropna().astype(str).unique()
        boards = part["board"].dropna().astype(str).unique()
        if len(names) > 1 or len(boards) > 1:
            raise ValueError(f"Inconsistent identity metadata for {code}")
        records = []
        for row in part.itertuples(index=False):
            records.append({
                "date": row.date,
                "close": clean_number(row.close),
                "pe_ttm_eastmoney": clean_number(row.pe_ttm),
                "pe_static_eastmoney": clean_number(row.pe_static),
                "pb_mrq_eastmoney": clean_number(row.pb_mrq),
            })
        valid = {
            metric: sum(
                1 for value in part[metric]
                if pd.notna(value) and math.isfinite(float(value)) and float(value) > 0
            )
            for metric in METRICS
        }
        start_date, end_date = records[0]["date"], records[-1]["date"]
        ten_year_threshold = (pd.Timestamp(end_date) - pd.DateOffset(years=10)).strftime("%Y-%m-%d")
        security = {
            "code": code,
            "name": names[0] if len(names) else "",
            "board": boards[0] if len(boards) else "",
        }
        obj = {
            "security": security,
            "source": "Eastmoney RPT_VALUEANALYSIS_DET",
            "generated_at_utc": generated,
            "date_range": {"start": start_date, "end": end_date},
            "data_quality": {
                "rows": len(records),
                "valid_positive": valid,
                "missing_values_filled": False,
                "date_duplicates": 0,
                "full_10y_coverage": start_date <= ten_year_threshold,
            },
            "records": records,
        }
        with gzip.open(temp / f"{code}.json.gz", "wt", encoding="utf-8", compresslevel=6) as handle:
            json.dump(obj, handle, ensure_ascii=False, separators=(",", ":"))
        manifest.append({
            **security,
            "date_start": start_date,
            "date_end": end_date,
            "rows": len(records),
            "valid_positive": valid,
            "full_10y_coverage": start_date <= ten_year_threshold,
        })

    manifest_obj = {
        "generated_at_utc": generated,
        "source": "Eastmoney RPT_VALUEANALYSIS_DET",
        "security_count": len(manifest),
        "row_count": int(len(df)),
        "missing_values_filled": False,
        "securities": manifest,
    }
    (temp / "manifest.json").write_text(
        json.dumps(manifest_obj, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )

    if backup.exists():
        shutil.rmtree(backup)
    if output.exists():
        output.replace(backup)
    try:
        temp.replace(output)
    except Exception:
        if backup.exists() and not output.exists():
            backup.replace(output)
        raise
    if backup.exists():
        shutil.rmtree(backup)

    compressed_bytes = sum(path.stat().st_size for path in output.glob("*.json.gz"))
    print(json.dumps({
        "output": str(output),
        "security_count": len(manifest),
        "row_count": int(len(df)),
        "compressed_bytes": compressed_bytes,
        "full_10y_coverage_count": sum(item["full_10y_coverage"] for item in manifest),
        "missing_values_filled": False,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
