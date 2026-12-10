#!/usr/bin/env python3
"""Probe Baidu historical valuation through AKShare for Siyuan Electric.

This is a diagnostic only: it records the upstream response and schema. It does
not silently equate Baidu valuation fields with BaoStock PE-TTM/PB-MRQ.
"""
from __future__ import annotations

import inspect
import json
import re
import traceback
from datetime import datetime, timezone
from pathlib import Path

import akshare as ak
import pandas as pd

CODE = "002028"
OUT = Path("cloud_fetch/secondary_source_output")
OUT.mkdir(parents=True, exist_ok=True)


def json_default(value):
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def main():
    report = {
        "security_code": CODE,
        "provider": "Baidu via AKShare stock_zh_valuation_baidu",
        "akshare_version": getattr(ak, "__version__", "unknown"),
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
        "function_available": hasattr(ak, "stock_zh_valuation_baidu"),
        "results": {},
        "note": (
            "Diagnostic only. Confirm returned field semantics, date coverage, "
            "and accounting basis before comparing with BaoStock PE-TTM/PB-MRQ."
        ),
    }

    if not report["function_available"]:
        report["error"] = "stock_zh_valuation_baidu is not available in installed AKShare"
        (OUT / "akshare_probe_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return

    fn = ak.stock_zh_valuation_baidu
    signature = str(inspect.signature(fn))
    report["function_signature"] = signature
    params = inspect.signature(fn).parameters

    for indicator, filename in [
        ("市盈率(TTM)", "baidu_pe_ttm.csv"),
        ("市盈率(静)", "baidu_pe_static.csv"),
        ("市净率", "baidu_pb.csv"),
    ]:
        item = {"indicator_requested": indicator}
        try:
            kwargs = {"symbol": CODE, "indicator": indicator}
            if "period" in params:
                kwargs["period"] = "近十年"
            try:
                df = fn(**kwargs)
            except Exception as first_error:
                # Some AKShare releases expose no period parameter or accept a
                # narrower indicator vocabulary; preserve the first error.
                item["first_attempt_error"] = repr(first_error)
                kwargs.pop("period", None)
                df = fn(**kwargs)

            if not isinstance(df, pd.DataFrame):
                df = pd.DataFrame(df)
            path = OUT / filename
            df.to_csv(path, index=False, encoding="utf-8-sig")
            item.update({
                "status": "success",
                "row_count": int(len(df)),
                "columns": [str(c) for c in df.columns],
                "file": filename,
                "head": df.head(3).astype(object).where(pd.notna(df.head(3)), None).to_dict("records"),
                "tail": df.tail(3).astype(object).where(pd.notna(df.tail(3)), None).to_dict("records"),
            })
        except Exception as exc:
            item.update({
                "status": "error",
                "error": repr(exc),
                "traceback": traceback.format_exc(limit=4),
            })
        report["results"][indicator] = item

    report["overall_status"] = (
        "data_returned" if any(x.get("status") == "success" for x in report["results"].values())
        else "no_data_returned"
    )
    (OUT / "akshare_probe_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=json_default),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()

# Trigger live provider probe after workflow registration.
