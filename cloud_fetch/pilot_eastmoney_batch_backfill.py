#!/usr/bin/env python3
"""Bounded, resumable-by-artifact pilot for Eastmoney A-share valuation history.

This is a source/scale pilot only. It does not publish data to the production site
or overwrite the validated Siyuan/industry-index histories.
"""
from __future__ import annotations
import argparse, concurrent.futures, csv, json, math, time
from datetime import datetime, timezone
from pathlib import Path
import requests
import pandas as pd

HERE=Path(__file__).resolve().parent

URL="https://datacenter-web.eastmoney.com/api/data/v1/get"
CLIST_URL="https://push2.eastmoney.com/api/qt/clist/get"
HEADERS={"User-Agent":"Mozilla/5.0 Chrome/131.0 Safari/537.36","Referer":"https://data.eastmoney.com/"}
FIELDS=["SECURITY_CODE","SECURITY_NAME_ABBR","TRADE_DATE","CLOSE_PRICE","PE_TTM","PE_LAR","PB_MRQ"]
OUT=HERE/"pilot_backfill"

def suffix(code):
    return ".BJ" if code.startswith(("4","8")) else (".SH" if code.startswith(("5","6","9")) else ".SZ")

def sample_evenly(rows,n):
    if len(rows)<=n: return rows
    if n<=1: return [rows[len(rows)//2]]
    idx=sorted(set(round(i*(len(rows)-1)/(n-1)) for i in range(n)))
    return [rows[i] for i in idx]

def eastmoney_board_universe(board,code_col,name_col):
    """Fallback to Eastmoney's paginated public A-share directory."""
    filters={
        "SH主板":"m:1+t:2",
        "科创板":"m:1+t:23",
        "深交所A股":"m:0+t:6,m:0+t:80",
        "北交所":"m:0+t:81",
    }
    fs=filters[board]
    collected=[]
    total=None
    for page in range(1,61):
        params={"pn":str(page),"pz":"100","po":"1","np":"1","fltt":"2","invt":"2",
                "fid":"f3","fs":fs,"fields":"f12,f13,f14"}
        response=requests.get(CLIST_URL,params=params,headers=HEADERS,timeout=20)
        response.raise_for_status()
        data=(response.json().get("data") or {})
        diff=data.get("diff") or []
        rows=list(diff.values()) if isinstance(diff,dict) else diff
        if total is None: total=data.get("total")
        if not rows: break
        for row in rows:
            code=str(row.get("f12") or "").strip()
            name=str(row.get("f14") or "").strip()
            if code: collected.append({code_col:code,name_col:name})
        if len(collected)>=int(total or 0) or len(rows)<100: break
        time.sleep(0.15)
    if not collected:
        raise RuntimeError(f"Eastmoney clist returned no securities for {board} ({fs})")
    return pd.DataFrame(collected)


def fetch_one(item,timeout):
    code=item["code"]
    started=time.monotonic()
    result={"code":code,"name":item.get("name",""),"board":item.get("board_source",""),
            "provider":"Eastmoney RPT_VALUEANALYSIS_DET"}
    observations=[]
    # Eastmoney returned API code 9201 / empty data for all tested BSE symbols.
    # Mark this source as unsupported rather than misclassifying it as no history.
    if item.get("board_source")=="北交所":
        result.update({"status":"unsupported_by_source","reason":"Eastmoney RPT_VALUEANALYSIS_DET returned API code 9201 / empty data for the BSE sample; route to a separately validated source."})
        result["elapsed_seconds"]=round(time.monotonic()-started,3)
        return result,observations
    try:
        page=1; reported=None; api_code=None; message=None
        while True:
            params={"reportName":"RPT_VALUEANALYSIS_DET","columns":"ALL",
                    "filter":f'(SECUCODE="{code}{suffix(code)}")',
                    "sortColumns":"TRADE_DATE","sortTypes":"-1",
                    "pageSize":"5000","pageNumber":str(page)}
            response=None
            for attempt in range(3):
                try:
                    response=requests.get(URL,params=params,headers=HEADERS,timeout=timeout)
                    if response.status_code in (429,500,502,503,504):
                        raise RuntimeError(f"retryable_http_{response.status_code}")
                    response.raise_for_status()
                    break
                except Exception:
                    if attempt==2: raise
                    time.sleep(1.5*(attempt+1))
            payload=response.json()
            api_code=payload.get("code")
            message=payload.get("message")
            block=payload.get("result") or {}
            rows=block.get("data") or []
            if reported is None: reported=block.get("count")
            if not rows:
                if reported in (None,0,"0"): break
                raise RuntimeError(f"empty_page_with_reported_count={reported}; api_code={api_code}; message={message}")
            for row in rows:
                date=str(row.get("TRADE_DATE") or "")[:10]
                if not date or date=="None": continue
                observations.append({
                    "code":code,"name":row.get("SECURITY_NAME_ABBR") or item.get("name",""),
                    "board":item.get("board_source",""),"date":date,
                    "close":row.get("CLOSE_PRICE"),"pe_ttm":row.get("PE_TTM"),
                    "pe_static":row.get("PE_LAR"),"pb_mrq":row.get("PB_MRQ")
                })
            if len(observations)>=int(reported or 0) or len(rows)<5000: break
            page+=1
            if page>20: raise RuntimeError("pagination_safety_limit_exceeded")
            time.sleep(0.2)
        if api_code not in (None,0,"0") and not observations:
            raise RuntimeError(f"eastmoney_api_code={api_code}; message={message}")
        dates=[r["date"] for r in observations]
        duplicate=len(dates)-len(set(dates))
        count_ok=reported is None or len(observations)==int(reported)
        def valid(field):
            n=0
            for r in observations:
                try:
                    v=float(r[field])
                    if math.isfinite(v) and v>0:n+=1
                except (TypeError,ValueError):pass
            return n
        result.update({
            "status":"success" if observations and duplicate==0 and count_ok else ("no_history" if not observations else ("duplicate_dates" if duplicate else "count_mismatch")),
            "api_code":api_code,"api_message":message,
            "reported_count":int(reported) if reported is not None else None,
            "returned_rows":len(observations),"pages_fetched":page,
            "count_matches_returned":reported is not None and count_ok,
            "date_min":min(dates) if dates else None,"date_max":max(dates) if dates else None,
            "unique_dates":len(set(dates)),"duplicate_dates":duplicate,
            "valid_pe_ttm":valid("pe_ttm"),"valid_static_pe":valid("pe_static"),
            "valid_pb":valid("pb_mrq"),"elapsed_seconds":round(time.monotonic()-started,3)
        })
    except Exception as exc:
        result.update({"status":"error","error":repr(exc),"returned_rows":len(observations),
                       "elapsed_seconds":round(time.monotonic()-started,3)})
    return result,observations

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--limit-per-board",type=int,default=5)
    ap.add_argument("--workers",type=int,default=5)
    ap.add_argument("--timeout",type=int,default=20)
    ap.add_argument("--offset",type=int,default=0)
    ap.add_argument("--batch-size",type=int,default=0,help="Contiguous universe slice; 0 keeps the even-per-board pilot")
    ap.add_argument("--flush-rows",type=int,default=25000,help="Write CSV rows incrementally after this buffer size")
    args=ap.parse_args()
    if args.limit_per_board<1 or args.workers<1 or args.workers>5 or args.offset<0 or args.batch_size<0 or args.flush_rows<1000:
        raise ValueError("limit-per-board must be >=1; workers must be 1..5")
    OUT.mkdir(parents=True,exist_ok=True)
    selected=[]
    # Fetch the complete board lists once, with bounded retries. Shenzhen's
    # consolidated A-share list is used only as a documented fallback.
    import akshare as ak
    calls=[
        ("stock_info_sh_name_code",{"symbol":"主板A股"},"证券代码","证券简称","SH主板"),
        ("stock_info_sh_name_code",{"symbol":"科创板"},"证券代码","证券简称","科创板"),
        ("stock_info_sz_name_code",{"symbol":"A股列表"},"A股代码","A股简称","深交所A股"),
        ("stock_info_bj_name_code",{},"证券代码","证券简称","北交所"),
    ]
    all_rows={}
    universe_sources={}
    for fn_name,kwargs,code_col,name_col,board in calls:
        df=None; last_error=None; source_used=fn_name
        for attempt in range(3):
            try:
                df=getattr(ak,fn_name)(**kwargs)
                if df is None or df.empty or code_col not in df.columns:
                    raise RuntimeError("empty response or missing code column")
                break
            except Exception as exc:
                last_error=exc
                if attempt<2: time.sleep(1.5*(attempt+1))
        if df is None or df.empty or code_col not in df.columns:
            # Exchange-native endpoints can be unreachable from hosted runners.
            # Eastmoney's own paginated security directory is the first fallback.
            try:
                df=eastmoney_board_universe(board,code_col,name_col)
                source_used="eastmoney_clist"
            except Exception as fallback_error:
                last_error=fallback_error
        if df is None or df.empty or code_col not in df.columns:
            # Last-resort AKShare consolidated lists, filtered strictly by board.
            for fallback_name in ("stock_info_a_code_name","stock_zh_a_spot_em"):
                try:
                    fallback=getattr(ak,fallback_name)()
                    fcode=next((col for col in fallback.columns if str(col) in ("code","代码","证券代码","A股代码")),None)
                    fname=next((col for col in fallback.columns if str(col) in ("name","名称","证券简称","A股简称")),None)
                    if not fcode:
                        continue
                    norm=fallback[fcode].astype(str).str.extract(r"(\d{6})",expand=False).fillna("")
                    if board=="SH主板": mask=norm.str.startswith("60")
                    elif board=="科创板": mask=norm.str.startswith(("688","689"))
                    elif board=="深交所A股": mask=norm.str.startswith(("00","30"))
                    else: mask=norm.str.startswith(("4","8","92"))
                    if not mask.any():
                        continue
                    df=fallback.loc[mask].copy()
                    df[code_col]=norm.loc[mask].values
                    if fname: df[name_col]=fallback.loc[mask,fname].astype(str).values
                    source_used=fallback_name
                    break
                except Exception as fallback_error:
                    last_error=fallback_error
        if df is None or df.empty or code_col not in df.columns:
            raise RuntimeError(f"Universe source failed: {fn_name} {board}: {last_error!r}")
        universe_sources[board]=source_used
        print(f"Universe {board}: {len(df)} securities via {source_used}",flush=True)
        for _,r in df.iterrows():
            raw=str(r[code_col]).split(".")[0].replace(".0","").zfill(6)
            if len(raw)==6 and raw.isdigit():
                all_rows.setdefault(raw,{"code":raw,"name":str(r[name_col]) if name_col in df.columns else "",
                                          "board_source":board})
        time.sleep(0.35)
    boards={}
    for row in all_rows.values():boards.setdefault(row["board_source"],[]).append(row)
    ordered_by_board={board:sorted(rows,key=lambda x:x["code"]) for board,rows in boards.items()}
    if args.batch_size:
        # Round-robin the exchange boards so every early batch tests all available boards.
        interleaved=[]
        max_len=max((len(rows) for rows in ordered_by_board.values()),default=0)
        for idx in range(max_len):
            for board in sorted(ordered_by_board):
                if idx<len(ordered_by_board[board]):
                    interleaved.append(ordered_by_board[board][idx])
        selected=interleaved[args.offset:args.offset+args.batch_size]
        if not selected: raise ValueError(f"Empty universe slice: offset={args.offset}, batch_size={args.batch_size}")
    else:
        for board,rows in ordered_by_board.items():
            selected.extend(sample_evenly(rows,args.limit_per_board))
        selected=sorted(selected,key=lambda x:(x["board_source"],x["code"]))
    report={"retrieved_at_utc":datetime.now(timezone.utc).isoformat(),
            "scope":"bounded pilot only; no production publication",
            "universe_count":len(all_rows),"board_counts":{k:len(v) for k,v in boards.items()},"universe_sources":universe_sources,
            "sample_count":len(selected),"limit_per_board":args.limit_per_board,
            "universe_offset":args.offset,"batch_size":args.batch_size or None,
            "batch_end_exclusive":args.offset+len(selected),
            "workers":args.workers,"results":[]}
    OUT.mkdir(parents=True,exist_ok=True)
    csv_path=OUT/"eastmoney_pilot_history.csv"
    observations_buffer=[]
    rows_returned=0
    duplicate_keys=0
    started=time.monotonic()
    with csv_path.open("w",newline="",encoding="utf-8-sig") as csv_file:
        writer=csv.DictWriter(csv_file,fieldnames=["code","name","board","date","close","pe_ttm","pe_static","pb_mrq"])
        writer.writeheader()
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures={pool.submit(fetch_one,item,args.timeout):item for item in selected}
            for completed,future in enumerate(concurrent.futures.as_completed(futures),start=1):
                result,rows=future.result()
                report["results"].append(result)
                observations_buffer.extend(rows)
                rows_returned+=len(rows)
                duplicate_keys+=int(result.get("duplicate_dates",0))
                print("[{}/{}] {} {} {} rows={}".format(completed,len(futures),result.get("board"),result.get("code"),result.get("status"),result.get("returned_rows",0)),flush=True)
                if len(observations_buffer)>=args.flush_rows:
                    observations_buffer.sort(key=lambda x:(x["code"],x["date"]))
                    writer.writerows(observations_buffer)
                    csv_file.flush()
                    observations_buffer.clear()
        if observations_buffer:
            observations_buffer.sort(key=lambda x:(x["code"],x["date"]))
            writer.writerows(observations_buffer)
            csv_file.flush()
    report["results"].sort(key=lambda x:(x["board"],x["code"]))
    report["elapsed_seconds"]=round(time.monotonic()-started,3)
    report["success_count"]=sum(x["status"]=="success" for x in report["results"])
    report["error_count"]=sum(x["status"]=="error" for x in report["results"])
    report["no_history_count"]=sum(x["status"]=="no_history" for x in report["results"])
    report["unsupported_count"]=sum(x["status"]=="unsupported_by_source" for x in report["results"])
    report["rows_returned"]=rows_returned
    report["duplicate_code_date_keys"]=duplicate_keys
    report_path=OUT/"eastmoney_pilot_report.json"
    report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k!="results"},ensure_ascii=False,indent=2))
    print(json.dumps({"board_results":[{"board":b,"count":sum(x["board"]==b for x in report["results"]),
        "success":sum(x["board"]==b and x["status"]=="success" for x in report["results"]),
        "errors":sum(x["board"]==b and x["status"]=="error" for x in report["results"]),
        "unsupported":sum(x["board"]==b and x["status"]=="unsupported_by_source" for x in report["results"])} for b in boards]},ensure_ascii=False,indent=2))
    if report["duplicate_code_date_keys"]:
        raise RuntimeError("Duplicate (code,date) keys found in pilot output.")

if __name__=="__main__":main()
