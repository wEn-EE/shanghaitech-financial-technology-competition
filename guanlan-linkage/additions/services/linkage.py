"""Point-in-time co-movement of changes between shared quote dates."""

import html
import math
import re
from datetime import datetime, timedelta
from itertools import combinations
from statistics import StatisticsError, correlation

from fastapi import HTTPException

from . import catalog, linkage_index


CORE = {
    "SPX.GI": "标普",
    "000300.SH": "沪深",
    "N225.GI": "日经",
    "GC.CMX": "黄金",
    "CL00.NYM": "原油",
    "USDX.FX": "美元",
    "G0000891": "美债",
}
# Titles are matched locally. Keep broad market terms visible to the user.
ALIASES = {
    "SPX.GI": ("标普500", "标普指数", "全球股市", "美股期货", "美股三大股指"),
    "N225.GI": ("日经225", "日经指数"),
    "GC.CMX": ("COMEX黄金", "黄金期货", "纽约金"),
    "CL00.NYM": ("WTI", "美国原油", "国际油价", "原油期货"),
    "USDX.FX": ("美元指数", "美指DXY"),
    "G0000891": ("10年期美债", "十年期美债", "美国10年期国债", "美债收益率"),
    "B00.IPE": ("布伦特", "Brent"),
    "BTCUSDT.BIN": ("比特币", "BTC"),
    "SPTAUUSDOZ.IDC": ("伦敦金", "现货黄金"),
    "SI.CMX": ("白银期货", "COMEX白银"),
    "HG.CMX": ("COMEX铜", "纽约铜"),
    "NG00.NYM": ("美国天然气", "NYMEX天然气"),
}


def change(start, end, field):
    if start is None or end is None or not (math.isfinite(start) and math.isfinite(end)):
        return None
    if field == "yield":
        # The source quotes percentage points, not fractions.
        return (end - start) * 100
    if min(start, end) <= 0:
        return None
    return 100 * math.log(end / start)


def aligned(left, right, fields, limit):
    """Keep adjacent endpoints intact even when one interval is unusable."""
    days = sorted(left.keys() & right.keys(), reverse=True)
    rows, invalid = [], []
    for end, start in zip(days, days[1:]):
        x = change(left[start], left[end], fields[0])
        y = change(right[start], right[end], fields[1])
        if x is None or y is None:
            invalid.append({"start": start, "end": end})
            continue
        rows.append({"start": start, "end": end, "x": x, "y": y})
        if len(rows) == limit:
            break
    return rows[::-1], invalid[::-1]


def pearson(rows):
    try:
        return max(-1.0, min(1.0, correlation([r["x"] for r in rows], [r["y"] for r in rows])))
    except StatisticsError:  # Too few observations or zero variance
        return None


def describe(rows, size):
    return {
        "n": len(rows),
        "start": rows[0]["start"] if rows else None,
        "end": rows[-1]["end"] if rows else None,
        "r": pearson(rows) if len(rows) == size else None,
    }


def sensitivity(rows, r):
    if r is None:
        return None
    # Recenter after removing one observation in O(n) for all n omissions.
    n = len(rows)
    mx = math.fsum(v["x"] for v in rows) / n
    my = math.fsum(v["y"] for v in rows) / n
    centered = [(v["x"] - mx, v["y"] - my) for v in rows]
    xx = math.fsum(x*x for x, _ in centered)
    yy = math.fsum(y*y for _, y in centered)
    xy = math.fsum(x*y for x, y in centered)
    k = n / (n - 1)
    estimates = []
    for i, (x, y) in enumerate(centered):
        vx, vy = xx - k*x*x, yy - k*y*y
        if vx <= xx * 1e-9 or vy <= yy * 1e-9:
            estimates.append(pearson(rows[:i] + rows[i + 1:]))
        else:
            estimates.append(max(-1., min(1., (xy - k*x*y) / math.sqrt(vx*vy))))
    if None in estimates:
        return {"undefined": estimates.count(None)}
    index = max(range(len(rows)), key=lambda i: abs(estimates[i] - r))
    return {
        "undefined": 0, "omitted": rows[index], "without": estimates[index],
        "min": min(estimates), "max": max(estimates),
    }


def plain(value):
    stripped = re.sub(r"<[^>]*(?:>|$)", " ", value or "")
    return " ".join(html.unescape(stripped).split())


def news(con, pair, clock):
    cutoff = datetime.fromisoformat(clock)
    lower = (cutoff - min(timedelta(hours=72), cutoff - datetime.min)).isoformat()
    extra, args = "", (lower, clock, clock)
    if linkage_index.target().is_file() and linkage_index.attach(
        con, linkage_index.signature(con, ALIASES)[0]
    ):
        extra = " AND id IN (SELECT id FROM headlines.candidate WHERE available_at>? AND available_at<=?)"
        args += (lower, clock)
    candidates = con.execute(
        """SELECT id,title,published_at,available_at,publisher,source_id FROM document
           WHERE kind='news' AND available_at>? AND available_at<=? AND published_at<=?"""
        + extra + " ORDER BY available_at DESC,id DESC", args
    )
    def excerpt(row):
        body = con.execute("SELECT substr(body,1,2400) FROM document WHERE id=?",
                           (row["id"],)).fetchone()[0]
        return plain(body)[:220]
    return match_titles(candidates, pair, excerpt)


def match_titles(candidates, pair, excerpt):
    tokens = [ALIASES.get(a["asset_id"], (a["name"],)) for a in pair]
    found, seen = [], set()
    for row in candidates:
        title = row["title"] or ""
        if not title or title in seen:
            continue
        key = title.upper().replace(" ", "")
        matches = [next((word for word in group if word.upper() in key), None)
                   for group in tokens]
        if any(matches):
            seen.add(title)
            found.append((dict(row), matches))
    # Show joint matches first and reserve room for both sides of the pair.
    chosen = []
    for side in (0, 1):
        if any(item[1][side] for item in chosen):
            continue
        best = next((item for item in found if all(item[1])), None)
        best = best or next((item for item in found if item[1][side]), None)
        if best:
            chosen.append(best)
    for item in found:
        if len(chosen) == 3:
            break
        if item not in chosen:
            chosen.append(item)
    items = []
    for row, matches in chosen:
        items.append({**row, "title": plain(row["title"]),
                      "terms": list(dict.fromkeys(w for w in matches if w)),
                      "excerpt": excerpt(row)})
    return sorted(items, key=lambda d: (d["available_at"], d["id"]), reverse=True)


def snapshot(clock, a, b, size):
    if a == b:
        raise HTTPException(422, "请选择两种不同的资产")
    if size not in (20, 60):
        raise HTTPException(422, "请选择 20 期或 60 期")
    with catalog.db("market") as con:
        assets = {r["asset_id"]: dict(r) for r in con.execute(
            """SELECT asset_id,name,field FROM asset
               WHERE asset_id IS NOT NULL AND status='ok' AND field IN ('close','yield')"""
        )}
        if a not in assets or b not in assets:
            raise HTTPException(404, "未找到可用的资产行情")
        core = [k for k in CORE if k in assets]
        pair = [assets[a], assets[b]]
        quotes = {}

        def load(key, n):
            quotes[key] = dict(con.execute(
                """SELECT date,value FROM price
                   WHERE asset_id=? AND date<=? AND available_at<=?
                   ORDER BY date DESC LIMIT ?""", (key, clock[:10], clock, n)
            ))

        for key in dict.fromkeys([a, b, *core]):
            load(key, 200)

        def sample(i, j, need):
            fields = (assets[i]["field"], assets[j]["field"])
            rows, invalid = aligned(quotes[i], quotes[j], fields, need)
            # Expand the query for sparse calendars instead of imposing a 200-day horizon.
            if len(rows) < need and any(len(quotes[k]) == 200 for k in (i, j)):
                for k in (i, j):
                    if len(quotes[k]) == 200:
                        load(k, -1)
                rows, invalid = aligned(quotes[i], quotes[j], fields, need)
            return rows, invalid

        rows, invalid = sample(a, b, max(2 * size, size + 59))
        trend = [{"date": rows[t - 1]["end"], "r": pearson(rows[t - size:t])}
                 for t in range(size, len(rows) + 1)][-60:]
        cells = []
        for i, j in combinations(core, 2):
            window, _ = sample(i, j, size)
            cells.append({"a": i, "b": j, **describe(window, size)})
        labels = [{**assets[k], "short": CORE[k]} for k in core]
        return response(clock, size, pair, rows, invalid, trend, labels, cells,
                        news(con, pair, clock))


def response(clock, size, pair, rows, invalid, trend, core, cells, articles):
    recent, previous = describe(rows[-size:], size), describe(rows[-2 * size:-size], size)
    if trend:
        trend[-1]["r"] = recent["r"]
    return {
        "as_of": clock, "window": size, "pair": pair,
        "recent": recent, "previous": previous, "trend": trend,
        "sensitivity": sensitivity(rows[-size:], recent["r"]),
        "rows": rows[-2 * size:],
        "invalid": [r for r in invalid if len(rows) < 2 * size or
                    r["end"] > rows[-2 * size]["start"]],
        "core": core, "matrix": cells, "news": articles,
    }
