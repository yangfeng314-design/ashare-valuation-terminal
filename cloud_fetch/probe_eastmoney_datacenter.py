#!/usr/bin/env python3
"""Fetch Eastmoney's public daily valuation report for cross-source validation."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

OUT = Path("cloud_fetch/secondary_source_output")
OUT.mkdir(parents=True, exist_ok=True)
URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"


def main():
    params = {
        "reportName": "RPT_VALUEANALYSIS_DET",
        "columns": "ALL",
        "filter": '(SECUCODE="002028.SZ")',
        "sortColumns": "TRADE_DATE",
        "sortTypes": "-1",
        "pageSize": "5000",
        "pageNumber": "1",
    }
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
        "Referer": "https://data.eastmoney.com/",
    }
    report = {
        "security_code": "002028",
        "provider": "Eastmoney Data Center",
        "endpoint": URL,
        "report_name": "RPT_VALUEANALYSIS_DET",
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "request_params": params,
    }
    try:
        response = requests.get(URL, params=params, headers=headers, timeout=30)
        report["http_status"] = response.status_code
        response.raise_for_status()
        payload = response.json()
        (OUT / "eastmoney_raw_response.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        result = payload.get("result") or {}
        rows = result.get("data") or []
        report["api_code"] = payload.get("code")
        report["api_message"] = payload.get("message")
        report["total_count"] = result.get("count")
        report["row_count"] = len(rows)
        report["columns"] = sorted({key for row in rows for key in row.keys()})
        report["head"] = rows[:2]
        report["tail"] = rows[-2:]
        if rows:
            df = pd.DataFrame(rows)
            df.to_csv(OUT / "eastmoney_valuation_daily.csv", index=False, encoding="utf-8-sig")
            date_col = "TRADE_DATE" if "TRADE_DATE" in df.columns else None
            report["actual_start"] = str(df[date_col].min())[:10] if date_col else None
            report["actual_end"] = str(df[date_col].max())[:10] if date_col else None
            report["available_valuation_fields"] = [
                c for c in df.columns
                if any(token in c.upper() for token in ["PE", "PB", "VALU", "MARKET_CAP"])
            ]
        report["status"] = "success" if rows else "empty"
    except Exception as exc:
        report["status"] = "error"
        report["error"] = repr(exc)
    (OUT / "eastmoney_probe_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
