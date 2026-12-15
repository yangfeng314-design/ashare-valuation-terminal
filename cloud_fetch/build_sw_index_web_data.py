#!/usr/bin/env python3
"""Build static web JSON for persisted Shenwan market-representative indices."""
from __future__ import annotations
import argparse, json
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "cloud_fetch" / "data" / "sw_market_indices_valuation_daily.csv"
STATUS = ROOT / "cloud_fetch" / "data" / "sw_market_indices_incremental_status.json"

def clean(v):
    if pd.isna(v):
        return None
    x=float(v)
    return round(x, 6) if pd.notna(x) and abs(x) != float("inf") else None

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--output",default="site/data/sw-indices.json")
    args=ap.parse_args()
    if not CSV.exists():
        raise FileNotFoundError(CSV)
    df=pd.read_csv(CSV,dtype={"指数代码":str})
    required=["指数代码","指数名称","发布日期","收盘指数","市盈率","市净率"]
    missing=[c for c in required if c not in df.columns]
    if missing: raise ValueError(f"Missing source columns: {missing}")
    df["指数代码"]=df["指数代码"].astype(str).str.zfill(6)
    df["发布日期"]=pd.to_datetime(df["发布日期"],errors="coerce").dt.strftime("%Y-%m-%d")
    if df[["指数代码","发布日期"]].isna().any().any(): raise ValueError("Invalid index/date key")
    if df.duplicated(["指数代码","发布日期"]).any(): raise ValueError("Duplicate index/date keys")
    for c in ["收盘指数","市盈率","市净率"]: df[c]=pd.to_numeric(df[c],errors="coerce")
    indices=[]
    for code,g in df.sort_values(["指数代码","发布日期"]).groupby("指数代码"):
        records=[{"date":r["发布日期"],"close":clean(r["收盘指数"]),"pe":clean(r["市盈率"]),"pb":clean(r["市净率"])} for _,r in g.iterrows()]
        indices.append({
            "code":code,"name":str(g["指数名称"].dropna().iloc[-1]) if g["指数名称"].notna().any() else code,
            "date_range":{"start":records[0]["date"],"end":records[-1]["date"]},
            "records":records,
            "quality":{"rows":len(records),"valid_pe":sum(x["pe"] is not None for x in records),
                       "valid_pb":sum(x["pb"] is not None for x in records),
                       "missing_values_filled":False}
        })
    status=json.loads(STATUS.read_text(encoding="utf-8")) if STATUS.exists() else {}
    obj={"generated_at_utc":datetime.now(timezone.utc).isoformat(),
         "source":"AKShare / 申万市场表征日频估值","source_status_date":status.get("last_source_date"),
         "missing_values_filled":False,"indices":indices}
    out=Path(args.output);out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(obj,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    print(json.dumps({"output":str(out),"indices":len(indices),"rows":sum(len(x["records"]) for x in indices),
                      "source_status_date":obj["source_status_date"],"bytes":out.stat().st_size},ensure_ascii=False,indent=2))
if __name__=="__main__": main()
