"""Replay the feature and alert ledgers on the chapter 39 teaching clock."""
from collections import Counter
from fractions import Fraction
from prometheus_client import CollectorRegistry, Histogram

# pos, window, version, feature publication second
PUB = [(0, 1, 1, 190), (1, 1, 2, 193), (2, 2, 1, 248),
       (3, 1, 3, 86410), (4, 2, 2, 86410)]
# pos, first visible second in alert history
SEEN = {0: 190, 1: 193, 2: 248, 3: 86420, 4: 86425}


def inspect_at(now, pub=PUB, seen=SEEN, limit=10):
    """Evaluate only publications and receipts visible by now."""
    if limit < 0:
        raise ValueError("negative deadline")
    due, missed, waiting, delays = [], [], [], []
    positions = set()
    for pos, _, _, start in pub:
        if start > now:
            continue
        if pos in positions:
            raise ValueError(f"duplicate publication position {pos}")
        positions.add(pos)
        end = seen.get(pos)
        done = end is not None and end <= now
        if done:
            if end < start:
                raise ValueError(f"clock order at {pos}")
            delays.append(end - start)
        else:
            waiting.append(pos)
        if start + limit <= now:
            due.append(pos)
            if not done or end - start > limit:
                missed.append(pos)
    return due, missed, waiting, delays


def buckets(delays):
    registry = CollectorRegistry()
    hist = Histogram("delivery_seconds", "Publication to first visibility",
                     buckets=(5, 10, 15), registry=registry)
    for delay in delays:
        hist.observe(delay)
    return {s.labels["le"]: int(s.value) for m in registry.collect()
            for s in m.samples if s.name == "delivery_seconds_bucket"}


def tv(x, y):
    a, b = Counter(x), Counter(y)
    n, m = sum(a.values()), sum(b.values())
    if not n or not m:
        raise ValueError("empty cohort")
    return sum(abs(Fraction(a[k], n) - Fraction(b[k], m))
               for k in a.keys() | b.keys()) / 2


def decompose(base, current):
    """Each group maps to (number reviewed, number with the outcome of interest)."""
    if not base or base.keys() != current.keys():
        raise ValueError("both periods need the same populated groups")

    def rates(groups):
        if any(n <= 0 or not 0 <= positives <= n for n, positives in groups.values()):
            raise ValueError("invalid counts")
        total = sum(n for n, _ in groups.values())
        return {k: (Fraction(n, total), Fraction(positives, n))
                for k, (n, positives) in groups.items()}

    before, after = rates(base), rates(current)
    mix = within = Fraction(0)
    for k in before:
        p0, r0 = before[k]
        p1, r1 = after[k]
        mix += (p1 - p0) * r0
        within += p1 * (r1 - r0)
    return mix, within


def error_counts(groups, positive_groups):
    """A fixed classifier flags every window in positive_groups."""
    return {k: (n, n - positives if k in positive_groups else positives)
            for k, (n, positives) in groups.items()}


if __name__ == "__main__":
    for t in (86419, 86420, 86422, 86425):
        due, missed, waiting, delays = inspect_at(t)
        print(t, "due", len(due), "missed", missed, "waiting", waiting,
              "buckets", buckets(delays))
    print("revision TV", tv(["clear", "active"], ["active", "active"]))
    baseline = {"low": (8, 2), "high": (4, 3)}
    recent = {"low": (4, 1), "high": (8, 4)}
    mix, within = decompose(baseline, recent)
    print("mix", mix, "within", within, "total", mix + within)
    old_errors = error_counts(baseline, {"high"})
    new_errors = error_counts(recent, {"high"})
    mix, within = decompose(old_errors, new_errors)
    print("error mix", mix, "within", within, "total", mix + within)
