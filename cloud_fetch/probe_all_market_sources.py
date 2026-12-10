#!/usr/bin/env python3
"""Probe free-source coverage for the all-A-share and index expansion.

Diagnostic only: this script never publishes partial universe data or merges providers.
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
CLIST_URL = "https://push2.eastmoney.com/api/qt/clist/get"
HEADERS = {
    "User-Agent": "Mozilla/5.0 Chrome/131.0 Safari/537.36",
    "Referer": "https://data.eastmoney.com/",
}
SAMPLE_CODES = ["002028", "600519", "000001", "300750", "688981", "601398",
                "000858", "002594", "300124", "600036", "601899", "688111"]


def eastmoney_probe(code: str) -> dict:
    suffix = ".SH" if code.startswith(("5", "6", "9")) else ".SZ"
    params = {
        "reportName": "RPT_VALUEANALYSIS_DET", "columns": "ALL",
        "filter": f'(SECUCODE="{code}{suffix}")',
        "sortColumns": "TRADE_DATE", "sortTypes": "-1",
        "pageSize": "5", "pageNumber": "1",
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
            "api_code": payload.get("code"), "count": result.get("count"),
            "returned_rows": len(rows),
            "columns": sorted({k for row in rows for k in row}),
            "sample": rows[:1], "status": "success" if rows else "empty",
        })
    except Exception as exc:
        item.update({"status": "error", "error": repr(exc)})
    return item


def _frame_summary(df):
    return {
        "row_count": int(len(df)),
        "columns": [str(c) for c in df.columns],
        "sample": df.head(3).astype(object).where(df.notna(), None).to_dict("records"),
    }


def universe_probe() -> dict:
    attempts = []
    # AKShare's legacy name-list endpoint may be unavailable independently of Eastmoney.
    for name in ["stock_info_a_code_name", "stock_zh_a_spot_em"]:
        fn = getattr(ak, name, None)
        if fn is None:
            attempts.append({"source": name, "status": "not_available"})
            continue
        try:
            df = fn()
            if df is not None and not df.empty:
                return {"status": "success", "source": f"AKShare.{name}",
                        **_frame_summary(df), "attempts": attempts}
            attempts.append({"source": name, "status": "empty"})
        except Exception as exc:
            attempts.append({"source": name, "status": "error", "error": repr(exc)})

    # Direct Eastmoney quote-list fallback; fields include code, market and name.
    try:
        params = {
            "pn": "1", "pz": "10000", "po": "1", "np": "1",
            "fltt": "2", "invt": "2", "fid": "f3",
            "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23",
            "fields": "f12,f13,f14",
        }
        response = requests.get(CLIST_URL, params=params, headers=HEADERS, timeout=30)
        response.raise_for_status()
        payload = response.json()
        data = payload.get("data") or {}
        diff = data.get("diff") or []
        rows = list(diff.values()) if isinstance(diff, dict) else diff
        if rows:
            return {
                "status": "success", "source": "Eastmoney push2 clist (SH/SZ A-share boards)",
                "row_count": len(rows), "total": data.get("total"),
                "columns": sorted({k for row in rows for k in row}),
                "sample": rows[:5], "attempts": attempts,
                "scope_note": "Exchange filters must be validated for board completeness; BSE inclusion is not yet confirmed.",
            }
        attempts.append({"source": "Eastmoney push2 clist", "status": "empty",
                         "payload_keys": list(payload.keys())})
    except Exception as exc:
        attempts.append({"source": "Eastmoney push2 clist", "status": "error", "error": repr(exc)})
    return {"status": "error", "attempts": attempts}


def index_probe() -> dict:
    # AKShare 1.20.x renamed several index functions; probe current and legacy names.
    candidates = [
        "index_value_csindex", "stock_zh_index_value_csindex",
        "index_value_hist_funddb", "index_value_name_funddb",
        "stock_zh_index_value_hist_funddb", "stock_zh_index_value_name_funddb",
    ]
    available = sorted(name for name in dir(ak)
                       if name.startswith("index_") and any(k in name for k in ("value", "valuation", "pe", "pb")))
    out = {"provider": "AKShare index valuation interfaces",
           "available_related_functions": available, "functions": {}}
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
                kwargs["symbol"] = "H30374" if "csindex" in name else "沪深300"
            if "indicator" in params:
                kwargs["indicator"] = "市盈率"
            df = fn(**kwargs)
            entry["status"] = "success"
            entry.update(_frame_summary(df))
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
        "a_share_universe": universe_probe(),
    }
    report["eastmoney_samples"] = []
    for code in SAMPLE_CODES:
        report["eastmoney_samples"].append(eastmoney_probe(code))
        time.sleep(0.35)
    report["index_valuation"] = index_probe()
    output = OUT / "universe_source_probe.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "universe": report["a_share_universe"],
        "eastmoney": [{"code": x["code"], "status": x["status"], "count": x.get("count")}
                      for x in report["eastmoney_samples"]],
        "index_functions": report["index_valuation"]["functions"],
        "related_index_functions": report["index_valuation"]["available_related_functions"],
    }, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
