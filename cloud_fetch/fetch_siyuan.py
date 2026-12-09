"""Fetch Siyuan Electric daily valuation history from free BaoStock API."""
from __future__ import annotations
import argparse, csv, json, time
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

