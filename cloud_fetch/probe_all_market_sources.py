#!/usr/bin/env python3
"""Probe free-source coverage for the all-A-share and index expansion.

This is a diagnostic only. It does not publish partial universe data or merge
providers. Reports source availability, fields, row counts and errors.
"""
from __future__ import annotations

import inspect
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import akshare as ak
import requests

OUT = Path("cloud_fetch/universe_probe")
OUT.mkdir(parents=True, exist_ok=True)
URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
HEADERS = {
    "User-Agent": "Mozilla/5.0 Chrome/131.0 Safari/537.36",
    "Referer": "https://data.eastmoney.com/",
}
# Cross-section: Shanghai, Shenzhen, ChiNext, STAR, bank, new-energy and current pilot.
SAMPLE_CODES = ["002028", "600519", "000001", "300750", "688981", "601398",
                "000858", "002594", "300124", "600036", "601899", "688111"]

def eastmoney_probe(code: str) -> dict:
    suffix = ".SH" if code.startswith(("5", "6", "9")) else ".SZ"
    params = {
        "reportName": "RPT_VALUEANALYSIS_DET",
        "columns": "ALL",
        "filter": f'(SECUCODE="{code}{suffix}")',
        "sortColumns": "TRADE_DATE",
        "sortTypes": "-1",
        "pageSize": "5",
        "pageNumber": "1",
    }
    item = {"code": code, "provider": "Eastmoney RPT_VALUEANALYSIS_DET"}
    try:
        response = requests.get(URL, params=params, headers=HEADERS, timeout=25)
        item["http_status"] = response.status_code
        response.raise_for_status()
        payload = response.json()
        result = payload.get("result") or {}
        rows = result.get("data") or []
        item.update({
            "api_code": payload.get("code"),
            "count": result.get("count"),
            "returned_rows": len(rows),
            "columns": sorted({k for row in rows for k in row}),
            "sample": rows[:1],
            "status": "success" if rows else "empty",
        })
    except Exception as exc:
        item.update({"status": "error", "error": repr(exc)})
    return item

def index_probe() -> dict:
    candidates = [
        "stock_zh_index_value_csindex",
        "stock_zh_index_value_hist_funddb",
        "stock_zh_index_value_name_funddb",
        "index_value_name_funddb",
        "index_value_hist_funddb",
    ]
    out = {"provider": "AKShare index valuation interfaces", "functions": {}}
    for name in candidates:
        fn = getattr(ak, name, None)
        if fn is None:
            out["functions"][name] = {"available": False}
            continue
        entry = {"available": True, "signature": str(inspect.signature(fn))}
        try:
            params = inspect.signature(fn).parameters
            kwargs = {}
            if "symbol" in params:
                p = params["symbol"]
                # CSIndex and funddb both accept index names; use common CSI 300 label.
                kwargs["symbol"] = "沪深300"
            if "indicator" in params:
                kwargs["indicator"] = "市盈率"
            if "date" in params:
                kwargs["date"] = datetime.now().strftime("%Y%m%d")
            df = fn(**kwargs)
            entry["status"] = "success"
            entry["row_count"] = int(len(df))
            entry["columns"] = [str(c) for c in df.columns]
            entry["sample"] = df.head(2).astype(object).where(df.notna(), None).to_dict("records")
        except Exception as exc:
            entry["status"] = "error"
            entry["error"] = repr(exc)
        out["functions"][name] = entry
        time.sleep(0.5)
    return out

def main():
    report = {
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "akshare_version": getattr(ak, "__version__", "unknown"),
        "scope": "source feasibility probe only; no all-market backfill",
        "sample_codes": SAMPLE_CODES,
    }
    try:
        universe = ak.stock_info_a_code_name()
        report["a_share_universe"] = {
            "status": "success",
            "row_count": int(len(universe)),
            "columns": [str(c) for c in universe.columns],
            "sample": universe.head(3).astype(object).where(universe.notna(), None).to_dict("records"),
        }
    except Exception as exc:
        report["a_share_universe"] = {"status": "error", "error": repr(exc)}
    report["eastmoney_samples"] = []
    for code in SAMPLE_CODES:
        report["eastmoney_samples"].append(eastmoney_probe(code))
        time.sleep(0.35)
    report["index_valuation"] = index_probe()
    (OUT / "universe_source_probe.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(json.dumps({
        "output": str(OUT / "universe_source_probe.json"),
        "universe": report["a_share_universe"],
        "eastmoney": [{"code": x["code"], "status": x["status"], "count": x.get("count"),
                       "fields": x.get("columns", [])} for x in report["eastmoney_samples"]],
        "index_functions": report["index_valuation"]["functions"],
    }, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
