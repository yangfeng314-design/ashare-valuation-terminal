#!/usr/bin/env python3
"""Pilot BaoStock's historical valuation coverage across the current SH/SZ A-share universe.

BaoStock PE-TTM and PB-MRQ are kept as separate provider series; they are never
spliced into Eastmoney values. Static PE is not supplied by this endpoint.
"""
from __future__ import annotations

import argparse
import csv
from collections import Counter
import json
import math
import time
from datetime import date, datetime, timezone
from pathlib import Path

import baostock as bs
import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "cloud_fetch" / "baostock_pilot"
MANIFEST_URL = "https://yangfeng314-design.github.io/ashare-valuation-terminal/data/stocks/manifest.json"
FIELDS = "date,code,close,peTTM,pbMRQ"


def sample_evenly(rows: list[dict], count: int) -> list[dict]:
    rows = sorted(rows, key=lambda item: item["code"])
    if len(rows) <= count:
        return rows
    if count <= 1:
        return [rows[len(rows) // 2]]
    indices = sorted({round(i * (len(rows) - 1) / (count - 1)) for i in range(count)})
    return [rows[index] for index in indices]


def provider_code(code: str) -> str:
    if code.startswith(("60", "68")):
        return "sh." + code
    if code.startswith(("00", "30")):
        return "sz." + code
    raise ValueError(f"BaoStock pilot excludes unsupported board/code: {code}")


def ten_year_threshold(end_day: str) -> date:
    end_date = date.fromisoformat(end_day)
    try:
        return end_date.replace(year=end_date.year - 10)
    except ValueError:
        return end_date.replace(year=end_date.year - 10, day=28)


def numeric_valid(rows: list[dict], field: str) -> int:
    count = 0
    for row in rows:
        try:
            value = float(row.get(field, ""))
            if math.isfinite(value) and value > 0:
                count += 1
        except (TypeError, ValueError):
            pass
    return count


def fetch_one(item: dict, start: str, end: str) -> tuple[dict, list[dict]]:
    code = item["code"]
    result = {
        "code": code,
        "name": item.get("name", ""),
        "board": item.get("board", ""),
        "provider_code": provider_code(code),
    }
    last_error = None
    for attempt in range(3):
        try:
            rs = bs.query_history_k_data_plus(
                result["provider_code"], FIELDS,
                start_date=start, end_date=end,
                frequency="d", adjustflag="3",
            )
            if getattr(rs, "error_code", "1") != "0":
                raise RuntimeError(getattr(rs, "error_msg", "BaoStock query failed"))
            rows = []
            while rs.next():
                rows.append(dict(zip(rs.fields, rs.get_row_data())))
                if getattr(rs, "error_code", "0") != "0":
                    raise RuntimeError(getattr(rs, "error_msg", "BaoStock page read failed"))
            dates = [row.get("date", "") for row in rows if row.get("date")]
            duplicate_dates = len(dates) - len(set(dates))
            if not rows:
                result.update({"status": "no_history", "returned_rows": 0})
                return result, []
            if duplicate_dates:
                result.update({"status": "duplicate_dates", "returned_rows": len(rows),
                               "duplicate_dates": duplicate_dates})
                return result, []
            result.update({
                "status": "success",
                "returned_rows": len(rows),
                "date_start": min(dates),
                "date_end": max(dates),
                "unique_dates": len(set(dates)),
                "duplicate_dates": 0,
                "valid_pe_ttm": numeric_valid(rows, "peTTM"),
                "valid_pb_mrq": numeric_valid(rows, "pbMRQ"),
                "full_10y_coverage": min(dates) <= ten_year_threshold(max(dates)).isoformat(),
            })
            normalized = [{
                "code": code,
                "name": item.get("name", ""),
                "board": item.get("board", ""),
                "date": row.get("date"),
                "close": row.get("close") or None,
                "pe_ttm_baostock": row.get("peTTM") or None,
                "pb_mrq_baostock": row.get("pbMRQ") or None,
            } for row in rows]
            return result, normalized
        except Exception as exc:
            last_error = repr(exc)
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    result.update({"status": "error", "error": last_error})
    return result, []


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", default="cloud_fetch/input/manifest.json")
    parser.add_argument("--sample-per-board", type=int, default=30)
    parser.add_argument("--include-codes", default="", help="Comma-separated priority security codes to include in addition to balanced board samples")
    parser.add_argument("--batch-index", type=int, default=0, help="Zero-based all-market batch index")
    parser.add_argument("--batch-count", type=int, default=0, help="Partition each board into this many exhaustive batches; 0 keeps balanced sampling")
    parser.add_argument("--start", default="2016-12-09")
    parser.add_argument("--end", default=(date.today()).isoformat())
    parser.add_argument("--previous-csv", default="cloud_fetch/baostock_pilot_previous/baostock_pilot_history.csv")
    args = parser.parse_args()
    if args.sample_per_board < 1 or args.start > args.end or args.batch_count < 0 or (args.batch_count and not 0 <= args.batch_index < args.batch_count):
        raise ValueError("Invalid sample size, batch index/count, or date range")

    manifest_path = Path(args.manifest)
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        response = requests.get(MANIFEST_URL, timeout=30)
        response.raise_for_status()
        manifest = response.json()
    securities = manifest.get("securities", [])
    if len(securities) < 5000:
        raise RuntimeError(f"Published stock manifest is incomplete: {len(securities)} securities")

    eligible = [item for item in securities if item.get("board") in ("SH主板", "科创板", "深交所A股")]
    boards: dict[str, list[dict]] = {}
    for item in eligible:
        boards.setdefault(item["board"], []).append(item)
    selected = []
    for board in ("SH主板", "科创板", "深交所A股"):
        board_rows = sorted(boards.get(board, []), key=lambda item: item["code"])
        if args.batch_count:
            start_index = (args.batch_index * len(board_rows)) // args.batch_count
            end_index = ((args.batch_index + 1) * len(board_rows)) // args.batch_count
            selected.extend(board_rows[start_index:end_index])
        else:
            selected.extend(sample_evenly(board_rows, args.sample_per_board))
    selected_by_code = {item["code"]: item for item in selected}
    eligible_by_code = {item["code"]: item for item in eligible}
    priority_codes = sorted({code.strip().zfill(6) for code in args.include_codes.split(",") if code.strip()})
    missing_priority_codes = [code for code in priority_codes if code not in eligible_by_code]
    if missing_priority_codes:
        raise RuntimeError(f"Priority codes missing from eligible manifest: {missing_priority_codes}")
    for code in priority_codes:
        selected_by_code[code] = eligible_by_code[code]
    selected = sorted(selected_by_code.values(), key=lambda item: (item.get("board", ""), item["code"]))
    if not selected:
        raise RuntimeError("No BaoStock-eligible securities found in manifest")

    OUT.mkdir(parents=True, exist_ok=True)
    login = bs.login()
    if getattr(login, "error_code", "1") != "0":
        raise RuntimeError("BaoStock login failed: " + getattr(login, "error_msg", "unknown"))
    results, observations = [], []
    started = time.monotonic()
    try:
        for index, item in enumerate(selected, start=1):
            result, rows = fetch_one(item, args.start, args.end)
            results.append(result)
            observations.extend(rows)
            print(f"[{index}/{len(selected)}] {result['board']} {result['code']} "
                  f"{result['status']} rows={result.get('returned_rows', 0)}", flush=True)
            time.sleep(0.12)
    finally:
        bs.logout()

    csv_path = OUT / "baostock_pilot_history.csv"
    fields = ["code", "name", "board", "date", "close", "pe_ttm_baostock", "pb_mrq_baostock"]

    # Carry forward the previous successful artifact, then upsert this run by
    # (security code, trading date). New observations replace only the same
    # source/date key; historical dates not fetched in this run are retained.
    accumulated = {}
    previous_path = Path(args.previous_csv)
    if previous_path.exists():
        with previous_path.open(encoding="utf-8-sig", newline="") as handle:
            for old in csv.DictReader(handle):
                key = (old.get("code", "").zfill(6), old.get("date", ""))
                if key[0] and key[1]:
                    accumulated[key] = {field: old.get(field) or None for field in fields}
    for row in observations:
        key = (row["code"].zfill(6), row["date"])
        accumulated[key] = {field: row.get(field) for field in fields}
    merged_observations = sorted(accumulated.values(), key=lambda row: (row["code"], row["date"]))
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(merged_observations)
    counts = Counter(row["code"] for row in merged_observations)
    accumulated_codes = sorted(counts)
    accumulated_code_counts = dict(counts)

    board_summary = {}
    for board in ("SH主板", "科创板", "深交所A股"):
        subset = [row for row in results if row.get("board") == board]
        starts = sorted(row["date_start"] for row in subset if row.get("date_start"))
        board_summary[board] = {
            "sample_count": len(subset),
            "success_count": sum(row.get("status") == "success" for row in subset),
            "full_10y_coverage_count": sum(row.get("full_10y_coverage", False) for row in subset),
            "earliest_history_start": starts[0] if starts else None,
            "latest_history_start": starts[-1] if starts else None,
            "median_rows": sorted(row["returned_rows"] for row in subset if row.get("status") == "success")[len([row for row in subset if row.get("status") == "success"]) // 2] if any(row.get("status") == "success" for row in subset) else 0,
            "valid_pe_ttm_observations": sum(row.get("valid_pe_ttm", 0) for row in subset),
            "valid_pb_mrq_observations": sum(row.get("valid_pb_mrq", 0) for row in subset),
        }
    report = {
        "board_summary": board_summary,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "balanced_SH_SZ_A_share_source_pilot",
        "provider": "BaoStock",
        "manifest_security_count": manifest.get("security_count"),
        "eligible_security_count": len(eligible),
        "board_counts": {board: len(rows) for board, rows in boards.items()},
        "sample_per_board": args.sample_per_board,
        "batch_index": args.batch_index,
        "batch_count": args.batch_count,
        "priority_included_codes": priority_codes,
        "sample_count": len(selected),
        "requested_start": args.start,
        "requested_end": args.end,
        "success_count": sum(row["status"] == "success" for row in results),
        "no_history_count": sum(row["status"] == "no_history" for row in results),
        "error_count": sum(row["status"] == "error" for row in results),
        "duplicate_security_count": sum(row["status"] == "duplicate_dates" for row in results),
        "rows_returned_this_run": len(observations),
        "accumulated_unique_security_count": len(accumulated_codes),
        "accumulated_unique_code_date_rows": len(merged_observations),
        "accumulated_rows_per_security_min": min(accumulated_code_counts.values()) if accumulated_code_counts else 0,
        "accumulated_rows_per_security_max": max(accumulated_code_counts.values()) if accumulated_code_counts else 0,
        "full_10y_coverage_count": sum(row.get("full_10y_coverage", False) for row in results),
        "missing_values_filled": False,
        "static_pe": "not_provided_by_baostock_endpoint",
        "north_exchange": "not_included; requires a separately validated provider",
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "results": results,
    }
    report_path = OUT / "baostock_pilot_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "results"},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
