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


def deep_coverage_probe() -> dict:
    """Probe paginated SH/SZ/BSE lists and historical SW index valuation."""
    out = {"eastmoney_exchange_lists": {}, "sw_index_daily_analysis": {}}
    session = requests.Session()
    for label, fs in [
        ("sh_sz_a_shares", "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"),
        ("bse_candidate", "m:0+t:81"),
    ]:
        rows, total, pages, errors = [], None, 0, []
        for page in range(1, 61):
            params = {"pn": str(page), "pz": "100", "po": "1", "np": "1",
                      "fltt": "2", "invt": "2", "fid": "f3",
                      "fs": fs, "fields": "f12,f13,f14"}
            try:
                response = session.get(CLIST_URL, params=params, headers=HEADERS, timeout=20)
                response.raise_for_status()
                data = (response.json().get("data") or {})
                diff = data.get("diff") or []
                page_rows = list(diff.values()) if isinstance(diff, dict) else diff
                if total is None:
                    total = data.get("total")
                if not page_rows:
                    break
                rows.extend(page_rows)
                pages += 1
                if len(rows) >= int(total or 0) or len(page_rows) < 100:
                    break
                time.sleep(0.2)
            except Exception as exc:
                errors.append(repr(exc))
                break
        codes = [str(x.get("f12", "")) for x in rows if x.get("f12")]
        out["eastmoney_exchange_lists"][label] = {
            "filter": fs, "reported_total": total, "rows_fetched": len(rows),
            "unique_codes": len(set(codes)), "duplicate_code_count": len(codes)-len(set(codes)),
            "pages_fetched": pages, "sample": rows[:3], "errors": errors,
            "complete_by_reported_total": bool(total is not None and len(rows)==int(total)),
        }
    fn = getattr(ak, "index_analysis_daily_sw", None)
    if fn is None:
        out["sw_index_daily_analysis"] = {"available": False}
    else:
        out["sw_index_daily_analysis"] = {"available": True,
            "signature": str(inspect.signature(fn)), "dates": {}}
        for date in ["20261209", "20201209", "20161209"]:
            try:
                df = fn(symbol="市场表征", start_date=date, end_date=date)
                out["sw_index_daily_analysis"]["dates"][date] = {
                    "status": "success", **_frame_summary(df),
                    "has_pe": any("市盈率" in str(c) or "PE" in str(c).upper() for c in df.columns),
                    "has_pb": any("市净率" in str(c) or "PB" in str(c).upper() for c in df.columns),
                }
            except Exception as exc:
                out["sw_index_daily_analysis"]["dates"][date] = {
                    "status": "error", "error": repr(exc)}
            time.sleep(0.5)
    # Test the complete historical interval in one request, not only isolated dates.
    if fn is not None:
        try:
            hist = fn(symbol="市场表征", start_date="20161209", end_date="20261209")
            date_col = next((c for c in hist.columns if "日期" in str(c)), None)
            code_col = next((c for c in hist.columns if "代码" in str(c)), None)
            pe_col = next((c for c in hist.columns if "市盈率" in str(c)), None)
            pb_col = next((c for c in hist.columns if "市净率" in str(c)), None)
            per_index = []
            if code_col:
                for code, part in hist.groupby(code_col):
                    per_index.append({
                        "index_code": str(code),
                        "index_name": str(part["指数名称"].iloc[0]) if "指数名称" in part.columns and len(part) else None,
                        "row_count": int(len(part)),
                        "unique_dates": int(part[date_col].nunique()) if date_col else None,
                        "date_min": str(part[date_col].min()) if date_col else None,
                        "date_max": str(part[date_col].max()) if date_col else None,
                        "duplicate_date_count": int(part[date_col].duplicated().sum()) if date_col else None,
                        "valid_pe_count": int(part[pe_col].notna().sum()) if pe_col else 0,
                        "valid_pb_count": int(part[pb_col].notna().sum()) if pb_col else 0,
                    })
            out["sw_index_daily_analysis"]["full_range"] = {
                "status": "success", "row_count": int(len(hist)),
                "date_min": str(hist[date_col].min()) if date_col else None,
                "date_max": str(hist[date_col].max()) if date_col else None,
                "unique_dates": int(hist[date_col].nunique()) if date_col else None,
                "unique_index_codes": int(hist[code_col].nunique()) if code_col else None,
                "index_codes": sorted(hist[code_col].dropna().astype(str).unique().tolist()) if code_col else [],
                "valid_pe_count": int(hist[pe_col].notna().sum()) if pe_col else 0,
                "valid_pb_count": int(hist[pb_col].notna().sum()) if pb_col else 0,
                "per_index_coverage": per_index,
                "sample": hist.head(5).astype(object).where(hist.head(5).notna(), None).to_dict("records"),
            }
        except Exception as exc:
            out["sw_index_daily_analysis"]["full_range"] = {"status": "error", "error": repr(exc)}

    # Try exchange-specific name/code lists as a non-Push2 alternative.
    out["exchange_native_lists"] = {}
    exchange_calls = [
        ("sh_main", "stock_info_sh_name_code", {"symbol": "主板A股"}),
        ("sh_star", "stock_info_sh_name_code", {"symbol": "科创板"}),
        ("sz", "stock_info_sz_name_code", {"symbol": "A股列表"}),
        ("bj", "stock_info_bj_name_code", {}),
    ]
    for label, name, kwargs in exchange_calls:
        exchange_fn = getattr(ak, name, None)
        if exchange_fn is None:
            out["exchange_native_lists"][label] = {"available": False}
            continue
        entry = {"available": True, "function": name, "signature": str(inspect.signature(exchange_fn))}
        try:
            df = exchange_fn(**kwargs)
            code_col_native = next((c for c in df.columns if "代码" in str(c)), None)
            codes_native = df[code_col_native].astype(str).str.zfill(6) if code_col_native else []
            entry.update({"status": "success", "row_count": int(len(df)),
                          "unique_codes": int(codes_native.nunique()) if code_col_native else None,
                          "duplicate_code_count": int(codes_native.duplicated().sum()) if code_col_native else None,
                          "columns": [str(c) for c in df.columns],
                          "sample": df.head(3).astype(object).where(df.head(3).notna(), None).to_dict("records")})
        except Exception as exc:
            entry.update({"status": "error", "error": repr(exc)})
        out["exchange_native_lists"][label] = entry
        time.sleep(0.5)

    # Query market and SW industry index groups over the full ten-year interval.
    out["sw_index_daily_analysis"]["category_ranges"] = {}
    if fn is not None:
        for category in ["市场表征", "一级行业", "二级行业", "三级行业"]:
            try:
                frame = fn(symbol=category, start_date="20161209", end_date="20261209")
                date_col_cat = next((c for c in frame.columns if "日期" in str(c)), None)
                code_col_cat = next((c for c in frame.columns if "代码" in str(c)), None)
                pe_col_cat = next((c for c in frame.columns if "市盈率" in str(c)), None)
                pb_col_cat = next((c for c in frame.columns if "市净率" in str(c)), None)
                per_code = []
                if code_col_cat:
                    for code, part in frame.groupby(code_col_cat):
                        per_code.append({
                            "code": str(code),
                            "name": str(part["指数名称"].iloc[0]) if "指数名称" in part.columns and len(part) else None,
                            "rows": int(len(part)),
                            "unique_dates": int(part[date_col_cat].nunique()) if date_col_cat else None,
                            "first_date": str(part[date_col_cat].min()) if date_col_cat else None,
                            "last_date": str(part[date_col_cat].max()) if date_col_cat else None,
                            "missing_pe": int(part[pe_col_cat].isna().sum()) if pe_col_cat else None,
                            "missing_pb": int(part[pb_col_cat].isna().sum()) if pb_col_cat else None,
                        })
                out["sw_index_daily_analysis"]["category_ranges"][category] = {
                    "status": "success", "row_count": int(len(frame)),
                    "unique_dates": int(frame[date_col_cat].nunique()) if date_col_cat else None,
                    "unique_index_codes": int(frame[code_col_cat].nunique()) if code_col_cat else None,
                    "per_index": per_code[:100],
                }
            except Exception as exc:
                out["sw_index_daily_analysis"]["category_ranges"][category] = {
                    "status": "error", "error": repr(exc)}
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
    report["deep_coverage"] = deep_coverage_probe()
    output = OUT / "universe_source_probe.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "universe": report["a_share_universe"],
        "eastmoney": [{"code": x["code"], "status": x["status"], "count": x.get("count")}
                      for x in report["eastmoney_samples"]],
        "index_functions": report["index_valuation"]["functions"],
        "related_index_functions": report["index_valuation"]["available_related_functions"],
        "deep_coverage": report["deep_coverage"],
    }, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
