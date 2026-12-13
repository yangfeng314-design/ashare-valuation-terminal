#!/usr/bin/env python3
"""Incrementally refresh persisted Siyuan Electric valuation history."""
from __future__ import annotations
import argparse, json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import pandas as pd
from fetch_siyuan import fetch
from validate_siyuan import validate_file

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "cloud_fetch" / "data"
CSV_PATH = DATA / "002028_valuation_daily.csv"
REPORT_PATH = DATA / "002028_incremental_status.json"
FIELDS = ["date", "code", "close", "peTTM", "pbMRQ"]

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--end", default=(date.today() - timedelta(days=1)).isoformat())
    parser.add_argument("--initial-start", default="2016-12-09")
    parser.add_argument("--overlap-days", type=int, default=10)
    args = parser.parse_args()
    DATA.mkdir(parents=True, exist_ok=True)
    if CSV_PATH.exists():
        old = pd.read_csv(CSV_PATH, dtype={"date": str, "code": str})
        if old.empty or "date" not in old:
            raise RuntimeError("Persisted history is empty or malformed; refusing to overwrite.")
        old["date"] = pd.to_datetime(old["date"], errors="raise").dt.strftime("%Y-%m-%d")
        start = (date.fromisoformat(old["date"].max()) - timedelta(days=args.overlap_days)).isoformat()
        mode = "incremental_overlap"
    else:
        old = pd.DataFrame(columns=FIELDS)
        start = args.initial_start
        mode = "initial_backfill"
    if start > args.end:
        raise ValueError(f"start {start} is after end {args.end}")
    fresh = pd.DataFrame(fetch("002028", start, args.end), columns=FIELDS)
    combined = pd.concat([old[FIELDS], fresh[FIELDS]], ignore_index=True)
    combined["date"] = pd.to_datetime(combined["date"], errors="raise").dt.strftime("%Y-%m-%d")
    before = len(combined)
    combined = combined.sort_values("date").drop_duplicates(subset=["date"], keep="last")[FIELDS]
    if combined.empty:
        raise RuntimeError("No observations available; preserving previous valid history.")
    tmp = CSV_PATH.with_suffix(".tmp")
    combined.to_csv(tmp, index=False, encoding="utf-8-sig")
    validation = validate_file(tmp, combined["date"].min(), args.end)
    if not validation.get("passed"):
        tmp.unlink(missing_ok=True)
        raise RuntimeError("Incremental coverage validation failed: " + "; ".join(validation.get("errors", [])))
    tmp.replace(CSV_PATH)
    status = {
        "security_code": "002028", "provider": "BaoStock", "mode": mode,
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "requested_start": start, "requested_end": args.end,
        "last_successful_trade_date": combined["date"].max(),
        "rows": int(len(combined)), "fresh_rows_received": int(len(fresh)),
        "duplicate_dates_removed": int(before-len(combined)),
        "validation_passed": True, "missing_values_filled": False,
        "validation": validation
    }
    REPORT_PATH.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k:v for k,v in status.items() if k!="validation"}, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
