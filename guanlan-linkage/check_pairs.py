"""Exercise all available two-asset combinations through authenticated local HTTP."""
from contextlib import ExitStack
from itertools import combinations
import json
from pathlib import Path
import sys
import sqlite3
from contextlib import closing
import time

import httpx
import numpy as np
import pandas as pd

def percentile(values, q):
    return round(float(np.quantile(values, q)), 3)


def archive(name):
    return closing(sqlite3.connect(Path(name).resolve().as_uri()+"?mode=ro&immutable=1", uri=True))


def verify():
    with archive("results/research.sqlite") as db:
        clock = db.execute("SELECT MAX(decision_time) FROM regime_snapshot").fetchone()[0]
    with archive("data/market.sqlite") as db:
        fields = dict(db.execute("SELECT asset_id,field FROM asset WHERE status='ok' AND asset_id IS NOT NULL"))
        raw = pd.read_sql_query("""SELECT date,asset_id,value FROM price
                               WHERE available_at<=? AND date<=? ORDER BY date""",
                                db, params=(clock,clock[:10]))
    data = raw.pivot(index="date", columns="asset_id", values="value")
    pairs = list(combinations(sorted(fields), 2))
    times, diff, max_sample_error = [], 0., 0.
    with ExitStack() as stack:
        port = int(sys.argv[1]) if len(sys.argv)>1 else 8000
        base = "http://127.0.0.1:"+str(port)
        sessions = [stack.enter_context(httpx.Client(base_url=base, trust_env=False)) for _ in range(4)]
        for client in sessions:
            client.post("/api/guest").raise_for_status()
        for i, (a,b) in enumerate(pairs):
            common = data[[a,b]].dropna().tail(151).copy()
            for k in (a,b):
                if fields[k] == "close":
                    common[k] = np.log(common[k].where(common[k] > 0))
            changes = (100 * common.diff()).dropna()
            for size in [20,60]:
                start=time.perf_counter()
                response=sessions[i%4].get("/api/context/linkage",
                    params={"as_of":clock,"a":a,"b":b,"window":size})
                times.append((time.perf_counter()-start)*1000)
                response.raise_for_status()
                v=response.json()
                assert [r["asset_id"] for r in v["pair"]]==[a,b]
                assert v["as_of"]==clock and len(v["rows"])==2*size
                assert all(n["available_at"]<=clock and n["published_at"]<=clock for n in v["news"])
                expected = changes.tail(size*2).to_numpy()
                assert [d["end"] for d in v["rows"]]==list(changes.index[-2*size:])
                delta=np.abs(np.asarray([[r["x"],r["y"]] for r in v["rows"]])-expected)
                max_sample_error=max(max_sample_error,float(delta.max()))
                for name,rows in (("previous",expected[:size]),("recent",expected[size:])):
                    error = abs(np.corrcoef(rows.T)[0,1] - v[name]["r"])
                    assert error < 1e-9,(name,a,b,size,error)
                    diff=max(diff,float(error))
                assert delta.max()<1e-9
    record={"decision_utc":clock, "assets":len(fields),"pairs":len(pairs),"windows":[20,60],
            "verified_http_responses":len(times), "checked_correlations":2*len(times),
            "max_r_error":diff, "max_absolute_sample_error":max_sample_error,
            "serial_http_p50_ms":percentile(times,.5), "serial_http_p95_ms":percentile(times,.95),
            "serial_http_max_ms":round(max(times),2),
            "mode":"sequential local reads via four guest sessions"}
    print(json.dumps(record, indent=2))


if __name__=="__main__":
    verify()
