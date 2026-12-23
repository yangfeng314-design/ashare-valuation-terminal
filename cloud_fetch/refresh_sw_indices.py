#!/usr/bin/env python3
"""Persist daily PE/PB history for active Shenwan market-representative indices.

Source values are kept as published. Missing values remain empty; no interpolation,
forward fill, provider splicing, or synthetic observations are performed.
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import akshare as ak
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "cloud_fetch" / "data"
CSV_PATH = DATA / "sw_market_indices_valuation_daily.csv"
STATUS_PATH = DATA / "sw_market_indices_incremental_status.json"
ACTIVE_CODES = {
    "801001", "801002", "801003", "801005", "801250",
    "801260", "801270", "801280", "801300",
}
CODE_COL = "指数代码"
NAME_COL = "指数名称"
DATE_COL = "发布日期"
PE_COL = "市盈率"
PB_COL = "市净率"
FIELDS = [CODE_COL, NAME_COL, DATE_COL, "收盘指数", PE_COL, PB_COL]


def fetch_range(start: date, end: date) -> pd.DataFrame:
    """Fetch year-bounded intervals to avoid long-request timeouts."""
    frames = []
    for year in range(start.year, end.year + 1):
        lo = max(start, date(year, 1, 1))
        hi = min(end, date(year, 12, 31))
        if lo > hi:
            continue
        frame = None
        last_error = None
        # The upstream Shenwan endpoint occasionally stalls. Retry transient
        # request failures with bounded backoff; never fabricate a response.
        for attempt in range(4):
            try:
                frame = ak.index_analysis_daily_sw(
                    symbol="市场表征",
                    start_date=lo.strftime("%Y%m%d"),
                    end_date=hi.strftime("%Y%m%d"),
                )
                last_error = None
                break
            except Exception as exc:
                last_error = exc
                if attempt == 3:
                    raise
                delay = 5 * (attempt + 1)
                print(f"Shenwan request failed for {lo}..{hi} "
                      f"(attempt {attempt + 1}/4): {exc}; retrying in {delay}s",
                      flush=True)
                time.sleep(delay)
        if last_error is not None:
            raise last_error
        if frame is None or frame.empty:
            continue
        missing = [col for col in FIELDS if col not in frame.columns]
        if missing:
            raise RuntimeError(f"SW source schema missing columns: {missing}")
        frames.append(frame[FIELDS].copy())
    if not frames:
        return pd.DataFrame(columns=FIELDS)
    return pd.concat(frames, ignore_index=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--end", default=(date.today() - timedelta(days=1)).isoformat())
    parser.add_argument("--initial-start", default="2016-12-09")
    parser.add_argument("--overlap-days", type=int, default=14)
    args = parser.parse_args()

    end = date.fromisoformat(args.end)
    DATA.mkdir(parents=True, exist_ok=True)
    if CSV_PATH.exists():
        old = pd.read_csv(CSV_PATH, dtype={CODE_COL: str})
        if old.empty or not {CODE_COL, DATE_COL}.issubset(old.columns):
            raise RuntimeError("Existing SW index history is malformed; refusing to overwrite.")
        old[DATE_COL] = pd.to_datetime(old[DATE_COL], errors="raise").dt.strftime("%Y-%m-%d")
        last_date = date.fromisoformat(old[DATE_COL].max())
        start = max(date.fromisoformat(args.initial_start), last_date - timedelta(days=args.overlap_days))
        mode = "incremental_overlap"
    else:
        old = pd.DataFrame(columns=FIELDS)
        start = date.fromisoformat(args.initial_start)
        mode = "initial_backfill"
    if start > end:
        raise ValueError(f"Requested start {start} is after end {end}.")

    fresh = fetch_range(start, end)
    if not fresh.empty:
        fresh[CODE_COL] = fresh[CODE_COL].astype(str).str.replace(r"\\.0$", "", regex=True).str.zfill(6)
        fresh[DATE_COL] = pd.to_datetime(fresh[DATE_COL], errors="coerce").dt.strftime("%Y-%m-%d")
        fresh = fresh[fresh[CODE_COL].isin(ACTIVE_CODES)].copy()
    combined = pd.concat([old.reindex(columns=FIELDS), fresh.reindex(columns=FIELDS)], ignore_index=True)
    if combined.empty:
        raise RuntimeError("No observations returned; previous valid data is preserved.")
    combined[CODE_COL] = combined[CODE_COL].astype(str).str.zfill(6)
    combined[DATE_COL] = pd.to_datetime(combined[DATE_COL], errors="coerce").dt.strftime("%Y-%m-%d")
    combined = combined.dropna(subset=[CODE_COL, DATE_COL])
    combined = combined[combined[CODE_COL].isin(ACTIVE_CODES)]
    before = len(combined)
    combined = combined.sort_values([CODE_COL, DATE_COL]).drop_duplicates([CODE_COL, DATE_COL], keep="last")
    if combined.empty:
        raise RuntimeError("No valid index/date keys after validation.")
    for col in ["收盘指数", PE_COL, PB_COL]:
        combined[col] = pd.to_numeric(combined[col], errors="coerce")
    if combined[[PE_COL, PB_COL]].notna().sum().sum() == 0:
        raise RuntimeError("Both PE and PB are entirely missing; refusing to persist.")

    tmp = CSV_PATH.with_suffix(".tmp")
    combined.to_csv(tmp, index=False, encoding="utf-8-sig")
    # Validate every active index independently; sparse historical coverage is
    # reported, not filled or silently represented as full coverage.
    coverage = []
    for code, part in combined.groupby(CODE_COL):
        coverage.append({
            "index_code": code,
            "index_name": str(part[NAME_COL].dropna().iloc[-1]) if part[NAME_COL].notna().any() else None,
            "rows": int(len(part)),
            "date_min": part[DATE_COL].min(),
            "date_max": part[DATE_COL].max(),
            "unique_dates": int(part[DATE_COL].nunique()),
            "valid_pe": int(part[PE_COL].notna().sum()),
            "valid_pb": int(part[PB_COL].notna().sum()),
        })
    if combined.duplicated([CODE_COL, DATE_COL]).any():
        tmp.unlink(missing_ok=True)
        raise RuntimeError("Duplicate index/date keys remain after deduplication.")
    tmp.replace(CSV_PATH)
    status = {
        "source": "AKShare index_analysis_daily_sw(symbol=市场表征)",
        "mode": mode,
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "requested_start": start.isoformat(),
        "requested_end": end.isoformat(),
        "last_source_date": combined[DATE_COL].max(),
        "rows": int(len(combined)),
        "fresh_rows_received": int(len(fresh)),
        "duplicate_keys_removed": int(before - len(combined)),
        "index_count": int(combined[CODE_COL].nunique()),
        "missing_values_filled": False,
        "coverage": coverage,
    }
    STATUS_PATH.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(status, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
