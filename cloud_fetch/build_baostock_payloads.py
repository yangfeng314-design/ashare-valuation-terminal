#!/usr/bin/env python3
"""Merge separately sourced BaoStock pilot observations into stock payloads.

BaoStock fields remain distinct from Eastmoney fields. Missing values are never
filled and source series are never spliced.
"""
from __future__ import annotations
import csv, gzip, json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def clean(value):
    if value in (None, ""):
        return None
    try:
        number = float(value)
        return number if number == number and abs(number) != float("inf") else None
    except (TypeError, ValueError):
        return None

def ten_year_threshold(day):
    try:
        return day.replace(year=day.year - 10)
    except ValueError:
        return day.replace(year=day.year - 10, day=28)


def main():
    source = ROOT / "cloud_fetch" / "baostock_pilot" / "baostock_pilot_history.csv"
    output = ROOT / "site" / "data" / "stocks"
    if not source.exists():
        print("No BaoStock pilot CSV; nothing to merge.")
        return
    grouped = {}
    with source.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            code, day = row["code"].zfill(6), row["date"]
            grouped.setdefault(code, {})[day] = row
    merged_count = 0
    for code, day_rows in grouped.items():
        path = output / f"{code}.json.gz"
        if path.exists():
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                payload = json.load(handle)
        else:
            sample = next(iter(day_rows.values()))
            payload = {
                "security": {"code": code, "name": sample.get("name", ""), "board": sample.get("board", "")},
                "source": "BaoStock pilot + Eastmoney where available",
                "generated_at_utc": datetime.now(timezone.utc).isoformat(),
                "date_range": {},
                "data_quality": {"rows": 0, "valid_positive": {}, "missing_values_filled": False, "date_duplicates": 0, "full_10y_coverage": False},
                "records": []
            }
        records = {r["date"]: r for r in payload.get("records", [])}
        for day, row in day_rows.items():
            rec = records.setdefault(day, {"date": day, "close": clean(row.get("close"))})
            rec["pe_ttm_baostock"] = clean(row.get("pe_ttm_baostock"))
            rec["pb_mrq_baostock"] = clean(row.get("pb_mrq_baostock"))
        ordered = [records[k] for k in sorted(records)]
        payload["records"] = ordered
        payload["source"] = "Eastmoney + BaoStock（分来源独立序列）"
        payload["generated_at_utc"] = datetime.now(timezone.utc).isoformat()
        payload["date_range"] = {"start": ordered[0]["date"], "end": ordered[-1]["date"]}
        quality = payload.setdefault("data_quality", {})
        quality["rows"] = len(ordered)
        quality["missing_values_filled"] = False
        quality["date_duplicates"] = 0
        quality["valid_positive"] = {
            "pe_ttm_baostock": sum(1 for r in ordered if (r.get("pe_ttm_baostock") or 0) > 0),
            "pb_mrq_baostock": sum(1 for r in ordered if (r.get("pb_mrq_baostock") or 0) > 0),
            **{k:v for k,v in quality.get("valid_positive", {}).items() if k not in ("pe_ttm_baostock","pb_mrq_baostock")}
        }
        from datetime import date
        end = date.fromisoformat(ordered[-1]["date"])
        try:
            threshold = end.replace(year=end.year-10)
        except ValueError:
            threshold = end.replace(year=end.year-10, day=28)
        quality["full_10y_coverage"] = date.fromisoformat(ordered[0]["date"]) <= threshold
        source_coverage = {}
        for key in ("pe_ttm_baostock", "pb_mrq_baostock", "pe_ttm_eastmoney", "pe_static_eastmoney", "pb_mrq_eastmoney"):
            valid_dates = [date.fromisoformat(r["date"]) for r in ordered if (r.get(key) or 0) > 0]
            if valid_dates:
                first, last = min(valid_dates), max(valid_dates)
                source_coverage[key] = {
                    "start": first.isoformat(),
                    "end": last.isoformat(),
                    "valid_observations": sum(1 for r in ordered if (r.get(key) or 0) > 0),
                    "span_10y": first <= ten_year_threshold(last),
                }
            else:
                source_coverage[key] = {"start": None, "end": None, "valid_observations": 0, "span_10y": False}
        quality["source_coverage"] = source_coverage
        with gzip.open(path, "wt", encoding="utf-8", compresslevel=6) as handle:
            json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
        merged_count += 1
    print(json.dumps({"baostock_securities_merged": merged_count, "missing_values_filled": False}, ensure_ascii=False))

if __name__ == "__main__":
    main()
