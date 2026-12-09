import importlib.util
from pathlib import Path
import pytest
P=Path(__file__).parents[1]/"fetch_siyuan.py"
spec=importlib.util.spec_from_file_location("fetch_siyuan",P)
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
class FakeRS:
    error_code="0"; error_msg=""; fields=["date","code","close","peTTM","pbMRQ"]
    def __init__(self): self.rows=iter([["2026-12-08","sz.002028","100","25.2","5.1"],["2026-12-09","sz.002028","101","","5.2"]])
    def next(self):
        try: self.current=next(self.rows); return True
        except StopIteration: return False
    def get_row_data(self): return self.current
class FakeBS:
    def login(self): return type("R",(),{"error_code":"0","error_msg":""})()
    def query_history_k_data_plus(self,*a,**kw): self.args=(a,kw); return FakeRS()
    def logout(self): self.logged_out=True
def test_normalize(): assert m.normalize_code("002028")=="sz.002028"
def test_reject_bad_code():
    with pytest.raises(ValueError): m.normalize_code("ABC")
def test_fetch_and_logout():
    b=FakeBS(); rows=m.fetch("002028","2026-12-01","2026-12-09",b)
    assert len(rows)==2 and b.logged_out and b.args[0][0]=="sz.002028"
def test_quality_report_does_not_fill_missing():
    rows=[{"date":"2026-12-08","peTTM":"25","pbMRQ":"5"},{"date":"2026-12-09","peTTM":"","pbMRQ":"5.2"}]
    r=m.build_report(rows,"002028","2026-12-01","2026-12-09")
    assert r["valid_pe_ttm_count"]==1 and r["valid_pb_mrq_count"]==2
    assert r["missing_values_are_not_filled"] is True and r["static_pe"]=="not_provided_by_endpoint"

def test_fetch_retries_transient_login_failure():
    class FlakyBS(FakeBS):
        def __init__(self):
            self.login_calls = 0
        def login(self):
            self.login_calls += 1
            code = "0" if self.login_calls == 3 else "1"
            return type("R",(),{"error_code":code,"error_msg":"temporary network error"})()
    b = FlakyBS()
    rows = m.fetch("002028", "2026-12-01", "2026-12-09", b, retries=3, retry_delay=0)
    assert len(rows) == 2
    assert b.login_calls == 3
    assert b.logged_out
