"""In-process rolling series for immutable archive replay. Unknown pairs fall back to SQL."""

from bisect import bisect_right
from datetime import datetime, timedelta
from itertools import combinations
import logging
import sqlite3

from . import catalog, linkage as calc, linkage_index


def rolling(changes, size):
    """One backward-looking value per common interval. No centering across windows."""
    import numpy as np

    if len(changes) < size:
        return [None] * len(changes)
    blocks = np.lib.stride_tricks.sliding_window_view(changes, size, axis=0)
    centered = blocks - blocks.mean(axis=2, keepdims=True)
    x, y = centered[:, 0, :], centered[:, 1, :]
    denom = np.sqrt(np.einsum("ij,ij->i", x, x) * np.einsum("ij,ij->i", y, y))
    num = np.einsum("ij,ij->i", x, y)
    valid = (denom > 0) & (np.ptp(blocks, axis=2) > 0).all(axis=1)
    result = np.divide(num, denom, out=np.zeros_like(num), where=valid)
    result = result.clip(-1, 1).astype(object)
    result[~valid] = None
    return [None] * (size - 1) + result.tolist()


class Pair:
    def __init__(self, a, b, prices, available, assets):
        import numpy as np

        self.a, self.b = a, b
        fields = (assets[a]["field"], assets[b]["field"])
        self.rows, invalid = calc.aligned(prices[a], prices[b], fields, len(prices[a]))
        def ready(bar):
            return max(available[a][bar["end"]], available[b][bar["end"]])
        self.times = [ready(r) for r in self.rows]
        self.invalid = [(ready(r), r) for r in invalid]
        changes = np.array([(r["x"], r["y"]) for r in self.rows])
        self.values = {n: rolling(changes, n) for n in (20, 60)}

    def window(self, clock, n):
        stop = bisect_right(self.times, clock)
        if stop < n:
            return None
        return {"a": self.a, "b": self.b, "start": self.rows[stop - n]["start"],
                "end": self.rows[stop - 1]["end"], "n": n, "r": self.values[n][stop - 1]}


class Book:
    def __init__(self, con, assets, prices, available):
        self.assets = assets
        self.labels = [{**assets[k], "short": v} for k, v in calc.CORE.items()]
        self.pairs = {(a, b): Pair(a, b, prices, available, assets)
                      for a, b in combinations(calc.CORE, 2)}
        self.times, self.articles, self.excerpts = [], [], {}
        for row in con.execute(
            """SELECT id,title,available_at,published_at,publisher,source_id,substr(body,1,2400) AS body
               FROM document WHERE id IN (SELECT id FROM headlines.candidate)
               AND kind='news' AND published_at IS NOT NULL ORDER BY available_at,id"""
        ):
            doc = dict(row)
            self.times.append(doc["available_at"])
            self.excerpts[doc["id"]] = calc.plain(doc.pop("body"))[:220]
            self.articles.append(doc)

    def read(self, clock, a, b, size):
        if size not in (20, 60):
            return None
        selected = self.pairs.get((a, b)) or self.pairs.get((b, a))
        if not selected:
            return None
        stop = bisect_right(selected.times, clock)
        if stop < max(size * 2, size + 59):
            return None
        cells = [pair.window(clock, size) for pair in self.pairs.values()]
        if None in cells:
            return None
        rows = selected.rows[stop - 2 * size:stop]
        if selected.a != a:
            rows = [dict(r, x=r["y"], y=r["x"]) for r in rows]
        trend = [{"date": selected.rows[i]["end"], "r": selected.values[size][i]}
                 for i in range(stop - 60, stop)]
        invalid = [r for ts, r in selected.invalid if ts <= clock]
        pair = [self.assets[a], self.assets[b]]
        lower = (datetime.fromisoformat(clock) - timedelta(hours=72)).isoformat()
        left, right = bisect_right(self.times, lower), bisect_right(self.times, clock)
        visible = (self.articles[i] for i in range(right - 1, left - 1, -1)
                   if self.articles[i]["published_at"] <= clock)
        articles = calc.match_titles(visible, pair, lambda d: self.excerpts[d["id"]])
        return calc.response(clock, size, pair, rows, invalid, trend, self.labels, cells, articles)


def prepare():
    if not linkage_index.target().is_file():
        return None
    try:
        with catalog.db("market") as con:
            if not linkage_index.attach(con, linkage_index.signature(con, calc.ALIASES)[0]):
                return None
            assets = {r["asset_id"]: dict(r) for r in con.execute(
                "SELECT asset_id,name,field FROM asset WHERE asset_id IS NOT NULL AND status='ok'"
            )}
            if not calc.CORE.keys() <= assets.keys():
                return None
            prices, available = {}, {}
            for key in calc.CORE:
                prices[key], available[key] = {}, {}
                # The main calendar spans 3,602 decisions. Earlier or sparse requests
                # automatically use the unbounded SQL reader when history runs short.
                last = None
                for day, value, ts in con.execute(
                    """SELECT date,value,available_at FROM price
                       WHERE asset_id=? ORDER BY date DESC LIMIT 4800""", (key,)
                ):
                    if not ts or ts[:10] < day or (last is not None and ts > last):
                        # A revised or out-of-order archive requires per-request filtering.
                        return None
                    prices[key][day], available[key][day], last = value, ts, ts
            return Book(con, assets, prices, available)
    except (ImportError, sqlite3.Error, OSError):
        logging.getLogger(__name__).warning("使用逐时点 SQL 联动查询", exc_info=True)
        return None
