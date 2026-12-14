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
    """Fetch the complete available history for one bounded sample security.

    Eastmoney's count field is checked and pagination is followed when needed;
    this is a feasibility probe, not a full-universe download.
    """
    suffix = ".BJ" if code.startswith(("4", "8")) else (".SH" if code.startswith(("5", "6", "9")) else ".SZ")
    page_size = 5000
    item = {"code": code, "provider": "Eastmoney RPT_VALUEANALYSIS_DET",
            "page_size": page_size}
    all_rows = []
    started = time.monotonic()
    try:
        page = 1
        reported_count = None
        while True:
            params = {
                "reportName": "RPT_VALUEANALYSIS_DET", "columns": "ALL",
                "filter": f'(SECUCODE="{code}{suffix}")',
                "sortColumns": "TRADE_DATE", "sortTypes": "-1",
                "pageSize": str(page_size), "pageNumber": str(page),
            }
            response = requests.get(URL, params=params, headers=HEADERS, timeout=40)
            response.raise_for_status()
            payload = response.json()
            result = payload.get("result") or {}
            rows = result.get("data") or []
            if reported_count is None:
                reported_count = result.get("count")
            if not rows:
                break
            all_rows.extend(rows)
            if len(all_rows) >= int(reported_count or 0) or len(rows) < page_size:
                break
            page += 1
            if page > 20:
                raise RuntimeError("pagination safety limit exceeded (20 pages)")
            time.sleep(0.25)
        dates = [str(r.get("TRADE_DATE"))[:10] for r in all_rows if r.get("TRADE_DATE")]
        metric_fields = {"PE_TTM": "valid_pe_ttm_count",
                         "PE_LAR": "valid_static_pe_count",
                         "PB_MRQ": "valid_pb_count"}
        valid_counts = {}
        for field, label in metric_fields.items():
            count = 0
            for row in all_rows:
                try:
                    value = float(row.get(field))
                    if value == value and abs(value) != float("inf") and value > 0:
                        count += 1
                except (TypeError, ValueError):
                    pass
            valid_counts[label] = count
        item.update({
            "http_status": response.status_code if "response" in locals() else None,
            "api_code": payload.get("code") if "payload" in locals() else None,
            "reported_count": reported_count,
            "returned_rows": len(all_rows),
            "pages_fetched": page,
            "count_matches_returned": reported_count is not None and len(all_rows) == int(reported_count),
            "date_min": min(dates) if dates else None,
            "date_max": max(dates) if dates else None,
            "unique_dates": len(set(dates)),
            "duplicate_dates": len(dates) - len(set(dates)),
            **valid_counts,
            "elapsed_seconds": round(time.monotonic() - started, 3),
            "columns": sorted({k for row in all_rows[:1] for k in row}),
            "sample": all_rows[:1],
            "status": "success" if all_rows and len(set(dates)) == len(dates) else "incomplete_or_duplicate",
        })
    except Exception as exc:
        item.update({"status": "error", "error": repr(exc),
                     "elapsed_seconds": round(time.monotonic() - started, 3),
                     "returned_rows": len(all_rows)})
    return item


def _frame_summary(df):
    return {
        "row_count": int(len(df)),
        "columns": [str(c) for c in df.columns],
        "sample": df.head(3).astype(object).where(df.notna(), None).to_dict("records"),
    }


def universe_probe() -> dict:
    """Build a deduplicated A-share universe from exchange-native lists first."""
    attempts = []
    exchange_calls = [
        ("sh_main", "stock_info_sh_name_code", {"symbol": "主板A股"}, "证券代码", "证券简称", "SH主板"),
        ("sh_star", "stock_info_sh_name_code", {"symbol": "科创板"}, "证券代码", "证券简称", "科创板"),
        ("sz", "stock_info_sz_name_code", {"symbol": "A股列表"}, "A股代码", "A股简称", "深交所A股"),
        ("bj", "stock_info_bj_name_code", {}, "证券代码", "证券简称", "北交所"),
    ]
    records = []
    source_details = {}
    all_ok = True
    for label, name, kwargs, code_col, name_col, board in exchange_calls:
        fn = getattr(ak, name, None)
        if fn is None:
            source_details[label] = {"status": "not_available", "function": name}
            attempts.append({"source": f"AKShare.{name}", "status": "not_available"})
            all_ok = False
            continue
        df = None
        last_error = None
        # A transient reset of the Shenzhen exchange endpoint was observed.
        # Retry it with bounded backoff, then use AKShare's consolidated A-share
        # code/name list as a fallback and filter Shenzhen prefixes only.
        for attempt_no in range(3):
            try:
                df = fn(**kwargs)
                if df is None or df.empty or code_col not in df.columns:
                    raise ValueError(f"empty result or missing code column {code_col}")
                break
            except Exception as exc:
                last_error = exc
                if attempt_no < 2:
                    time.sleep(1.5 * (attempt_no + 1))
        used_fallback = False
        if (df is None or df.empty or code_col not in df.columns) and label == "sz":
            fallback = getattr(ak, "stock_info_a_code_name", None)
            if fallback is not None:
                try:
                    fallback_df = fallback()
                    fallback_code_col = next((c for c in fallback_df.columns if str(c) in ("code", "代码", "证券代码")), None)
                    fallback_name_col = next((c for c in fallback_df.columns if str(c) in ("name", "名称", "证券简称")), None)
                    if fallback_code_col:
                        fallback_codes = fallback_df[fallback_code_col].astype(str).str.replace(r"\\.0$", "", regex=True).str.zfill(6)
                        mask = fallback_codes.str.startswith(("00", "30"))
                        df = fallback_df.loc[mask].copy()
                        df[code_col] = fallback_codes.loc[mask].values
                        if fallback_name_col:
                            df[name_col] = fallback_df.loc[mask, fallback_name_col].astype(str).values
                        used_fallback = not df.empty
                except Exception as fallback_exc:
                    attempts.append({"source": "AKShare.stock_info_a_code_name(SZ fallback)", "status": "error", "error": repr(fallback_exc)})
        if df is None or df.empty or code_col not in df.columns:
            all_ok = False
            err = repr(last_error) if last_error else "no usable response"
            source_details[label] = {"status": "error", "function": name, "error": err}
            attempts.append({"source": f"AKShare.{name}({label})", "status": "error", "error": err})
            continue
        codes = df[code_col].astype(str).str.replace(r"\\.0$", "", regex=True).str.zfill(6)
        names = df[name_col].astype(str) if name_col in df.columns else [""] * len(df)
        clean = []
        for code, stock_name in zip(codes, names):
            if len(code) == 6 and code.isdigit():
                clean.append({"code": code, "name": stock_name, "board_source": board})
        source_details[label] = {
            "status": "fallback_success" if used_fallback else "success",
            "function": "stock_info_a_code_name(SZ filtered)" if used_fallback else name,
            "row_count": int(len(df)), "valid_codes": len(clean),
            "unique_codes": len({x["code"] for x in clean}),
            "duplicate_code_count": len(clean) - len({x["code"] for x in clean}),
        }
        records.extend(clean)
        time.sleep(0.5)

    if records:
        by_code = {}
        duplicate_codes = []
        for row in records:
            if row["code"] in by_code:
                duplicate_codes.append(row["code"])
            else:
                by_code[row["code"]] = row
        unique_records = list(by_code.values())
        board_counts = {}
        for row in unique_records:
            board_counts[row["board_source"]] = board_counts.get(row["board_source"], 0) + 1
        return {
            "status": "success" if all_ok and len(source_details) == 4 else "partial",
            "source": "AKShare exchange-native lists (SH main + STAR + SZ A-share + BSE)",
            "row_count_raw": len(records), "unique_codes": len(unique_records),
            "duplicate_code_count_global": len(duplicate_codes),
            "board_counts": board_counts, "sources": source_details,
            "sample": unique_records[:10],
            "probe_codes_by_board": {
                board: (lambda codes: [row["code"] for row in codes[::max(1, len(codes) // 10)][:10]])(
                    sorted([row for row in unique_records if row["board_source"] == board],
                           key=lambda row: row["code"])
                )
                for board in board_counts
            },
            "attempts": attempts,
            "scope_note": "Official exchange-native stock lists are the preferred universe source; successful retrieval of all four lists is required for complete-universe status.",
        }

    # Fallback diagnostic only. A Push2 result is not considered authoritative
    # until pagination and board completeness have been independently verified.
    for name in ["stock_info_a_code_name", "stock_zh_a_spot_em"]:
        fn = getattr(ak, name, None)
        if fn is None:
            attempts.append({"source": name, "status": "not_available"})
            continue
        try:
            df = fn()
            if df is not None and not df.empty:
                return {"status": "fallback_only", "source": f"AKShare.{name}",
                        **_frame_summary(df), "attempts": attempts}
            attempts.append({"source": name, "status": "empty"})
        except Exception as exc:
            attempts.append({"source": name, "status": "error", "error": repr(exc)})
    return {"status": "error", "sources": source_details, "attempts": attempts}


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
    # A single ten-year request can exceed the upstream endpoint's response
    # window. Fetch bounded calendar-year slices, then deduplicate exact
    # (index_code, date) keys; never interpolate missing dates or values.
    if fn is not None:
        yearly = []
        year_status = []
        for year in range(2016, 2027):
            start = "20161209" if year == 2016 else f"{year}0101"
            end = "20261211" if year == 2026 else f"{year}1231"
            try:
                part = fn(symbol="市场表征", start_date=start, end_date=end)
                if part is not None and not part.empty:
                    yearly.append(part)
                year_status.append({"year": year, "status": "success",
                                    "row_count": int(len(part)) if part is not None else 0})
            except Exception as exc:
                year_status.append({"year": year, "status": "error", "error": repr(exc)})
            time.sleep(0.35)
        try:
            import pandas as pd
            hist = pd.concat(yearly, ignore_index=True) if yearly else pd.DataFrame()
            date_col = next((c for c in hist.columns if "日期" in str(c)), None)
            code_col = next((c for c in hist.columns if "代码" in str(c)), None)
            pe_col = next((c for c in hist.columns if "市盈率" in str(c)), None)
            pb_col = next((c for c in hist.columns if "市净率" in str(c)), None)
            duplicate_count = 0
            if date_col and code_col and not hist.empty:
                duplicate_count = int(hist.duplicated(subset=[code_col, date_col]).sum())
                hist = hist.drop_duplicates(subset=[code_col, date_col], keep="last")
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
                        "valid_pe_count": int(part[pe_col].notna().sum()) if pe_col else 0,
                        "valid_pb_count": int(part[pb_col].notna().sum()) if pb_col else 0,
                    })
            out["sw_index_daily_analysis"]["full_range"] = {
                "status": "success" if not hist.empty and all(x["status"] == "success" for x in year_status) else "partial",
                "requested_start": "2016-12-09", "requested_end": "2026-12-11",
                "yearly_requests": year_status,
                "raw_row_count": int(sum(len(x) for x in yearly)),
                "row_count": int(len(hist)), "duplicate_key_count_removed": duplicate_count,
                "date_min": str(hist[date_col].min()) if date_col and not hist.empty else None,
                "date_max": str(hist[date_col].max()) if date_col and not hist.empty else None,
                "unique_dates": int(hist[date_col].nunique()) if date_col and not hist.empty else None,
                "unique_index_codes": int(hist[code_col].nunique()) if code_col and not hist.empty else None,
                "index_codes": sorted(hist[code_col].dropna().astype(str).unique().tolist()) if code_col and not hist.empty else [],
                "valid_pe_count": int(hist[pe_col].notna().sum()) if pe_col and not hist.empty else 0,
                "valid_pb_count": int(hist[pb_col].notna().sum()) if pb_col and not hist.empty else 0,
                "per_index_coverage": per_index,
                "sample": hist.head(5).astype(object).where(hist.head(5).notna(), None).to_dict("records") if not hist.empty else [],
            }
        except Exception as exc:
            out["sw_index_daily_analysis"]["full_range"] = {"status": "error", "yearly_requests": year_status, "error": repr(exc)}

    # Inventory possible AKShare Beijing-exchange valuation interfaces without
    # assuming that a function name implies usable historical data.
    bj_candidates = sorted(
        name for name in dir(ak)
        if "bj" in name.lower() and any(token in name.lower() for token in ("value", "valuation", "pe", "pb"))
    )
    out["bj_valuation_interfaces"] = [
        {"function": name, "signature": str(inspect.signature(getattr(ak, name)))}
        for name in bj_candidates if callable(getattr(ak, name, None))
    ]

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

    # Full SW industry-history downloads expand into thousands of per-index
    # requests and can run for hours. Keep this feasibility probe bounded:
    # the market-representative history above is retained; industry universes
    # will be inventoried separately before any historical backfill.
    out["sw_index_daily_analysis"]["category_ranges"] = {
        "status": "deferred",
        "reason": "Full 一级/二级/三级行业 history probe is intentionally split out; upstream endpoint expands into a very large request set and previously exceeded the workflow window.",
    }
    return out


def main():
    universe = universe_probe()
    # Extend the fixed blue-chip sample with deterministic, evenly spaced
    # securities from each exchange board. This tests delisted/older/newer
    # names and the Beijing exchange suffix without downloading the whole market.
    dynamic_codes = []
    for board_codes in (universe.get("probe_codes_by_board") or {}).values():
        dynamic_codes.extend(board_codes)
    sample_codes = list(dict.fromkeys(SAMPLE_CODES + dynamic_codes))
    report = {
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "akshare_version": getattr(ak, "__version__", "unknown"),
        "scope": "bounded 50-ish security historical feasibility probe only; no all-market backfill",
        "sample_codes": sample_codes,
        "sample_count": len(sample_codes),
        "a_share_universe": universe,
    }
    report["eastmoney_samples"] = []
    for code in sample_codes:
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
