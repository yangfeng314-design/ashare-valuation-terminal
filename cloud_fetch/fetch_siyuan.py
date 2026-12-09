"""Fetch Siyuan Electric daily valuation history from free BaoStock API."""
from __future__ import annotations

import argparse
import csv
import json
import time
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "cloud_fetch" / "output"
FIELDS = "date,code,close,peTTM,pbMRQ"


def normalize_code(code: str) -> str:
    code = code.strip()
    if len(code) != 6 or not code.isdigit():
        raise ValueError("股票代码必须是6位数字")
    return ("sh." if code.startswith(("5", "6", "9")) else "sz.") + code


def fetch(code: str, start: str, end: str, bs_module=None, retries: int = 3, retry_delay: float = 2.0):
    if bs_module is None:
        import baostock as bs_module
    last_error = None
    for attempt in range(retries):
        login = bs_module.login()
        if getattr(login, "error_code", "1") != "0":
            last_error = RuntimeError(f"BaoStock登录失败: {getattr(login, 'error_msg', '')}")
        else:
            try:
                rs = bs_module.query_history_k_data_plus(
                    normalize_code(code), FIELDS, start_date=start, end_date=end,
                    frequency="d", adjustflag="3"
                )
                if getattr(rs, "error_code", "1") != "0":
                    raise RuntimeError(f"查询失败: {getattr(rs, 'error_msg', '')}")
                rows = []
                while rs.next():
                    rows.append(dict(zip(rs.fields, rs.get_row_data())))
                    if getattr(rs, "error_code", "0") != "0":
                        raise RuntimeError(f"分页读取失败: {getattr(rs, 'error_msg', '')}")
                if not rows:
                    raise RuntimeError("数据源返回0行；不得将空结果视为成功")
                return rows
            except Exception as exc:
                last_error = exc
            finally:
                bs_module.logout()
        if attempt + 1 < retries:
            time.sleep(retry_delay * (2 ** attempt))
    raise RuntimeError(f"BaoStock连续{retries}次尝试失败: {last_error}") from last_error


def build_report(rows, code, start, end):
    dates = sorted({r.get("date", "") for r in rows if r.get("date")})

    def valid(field):
        n = 0
        for r in rows:
            try:
                v = float(r.get(field, ""))
                if v == v and abs(v) != float("inf"):
                    n += 1
            except (TypeError, ValueError):
                pass
        return n

    return {
        "security_code": code,
        "provider_code": normalize_code(code),
        "provider": "BaoStock",
        "retrieved_start": dates[0] if dates else None,
        "retrieved_end": dates[-1] if dates else None,
        "requested_start": start,
        "requested_end": end,
        "row_count": len(rows),
        "unique_trade_dates": len(dates),
        "valid_pe_ttm_count": valid("peTTM"),
        "valid_pb_mrq_count": valid("pbMRQ"),
        "static_pe": "not_provided_by_endpoint",
        "missing_values_are_not_filled": True,
        "note": "覆盖率须以独立交易日历计算；返回行数不等同于完整覆盖率。",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--code", default="002028")
    parser.add_argument("--start", default=(date.today() - timedelta(days=3652)).isoformat())
    parser.add_argument("--end", default=date.today().isoformat())
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    rows = fetch(args.code, args.start, args.end)
    fields = ["date", "code", "close", "peTTM", "pbMRQ"]
    csv_path = OUT / f"{args.code}_valuation_daily.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    report = build_report(rows, args.code, args.start, args.end)
    report_path = OUT / f"{args.code}_quality_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"csv": str(csv_path), "report": str(report_path), **report}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
