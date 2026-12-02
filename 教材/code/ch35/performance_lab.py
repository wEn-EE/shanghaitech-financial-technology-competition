"""Deterministic queue experiment. All times are synthetic milliseconds."""
import argparse
import heapq
import json
import math
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ch34"))
from schedule_lab import simulate, source_rows


def percentile(values, probability):
    if not values or not 0 < probability <= 1:
        raise ValueError("nonempty values and 0 < probability <= 1 required")
    return sorted(values)[math.ceil(len(values) * probability) - 1]


def replay(events, workers, service_ms):
    """FIFO per owner. Return every input with its own start and finish."""
    if workers < 1 or service_ms <= 0:
        raise ValueError("positive workers and service time required")
    ready = [0] * workers
    output = []
    previous = -1
    for sequence, arrival, symbol in events:
        if arrival < previous or arrival < 0:
            raise ValueError("arrivals must be nonnegative and ordered")
        previous = arrival
        owner = ("EQ_DEMO", "BOND_DEMO", "GOLD_DEMO", "FX_DEMO").index(symbol) % workers
        start = max(arrival, ready[owner])
        finish = start + service_ms
        ready[owner] = finish
        output.append((sequence, arrival, symbol, owner, start, finish))
    assert [(r[0], r[1], r[2]) for r in output] == events
    return output


def report(output, horizon):
    delays = [r[5] - r[1] for r in output]
    waiting = [r[4] - r[1] for r in output]
    ends = []
    peak = 0
    for row in output:
        while ends and ends[0] <= row[1]:
            heapq.heappop(ends)
        heapq.heappush(ends, row[5])
        peak = max(peak, len(ends))
    completed = sum(r[5] <= horizon for r in output)
    finish = max(r[5] for r in output)
    return {
        "count": len(output),
        "mean_ms": sum(delays) / len(delays),
        "p95_ms": percentile(delays, .95),
        "p99_ms": percentile(delays, .99),
        "max_wait_ms": max(waiting),
        "unfinished_at_horizon": len(output) - completed,
        "peak_in_system": peak,
        "drain_ms": max(0, finish - horizon),
        "completed_per_second": completed * 1000 / horizon,
        "full_run_per_second": len(output) * 1000 / finish,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    args = parser.parse_args()
    rows = source_rows(args.log)
    for label, quantum, limit in [("shared", 12, 2), ("reserved", 12, 1), ("sliced", 3, 2)]:
        delays, _, _, _ = simulate(rows, quantum, limit)
        print(json.dumps({"upstream": label, "delays_seconds": delays,
                          "p95_seconds": percentile(delays, .95)}))
    # Seven of each ten arrivals belong to EQ; input horizon is 1000 ms.
    pattern = ["EQ_DEMO"] * 7 + ["BOND_DEMO", "GOLD_DEMO", "FX_DEMO"]
    events = [(i, i, pattern[i % 10]) for i in range(1000)]
    print("synthetic_input", dict(Counter(e[2] for e in events)))
    for label, workers, service in [("one_worker", 1, 2),
                                     ("four_workers", 4, 2),
                                     ("faster_service", 4, 1)]:
        output = replay(events, workers, service)
        print(label, json.dumps(report(output, 1000), sort_keys=True))
    example = replay([(0, 0, "EQ_DEMO"), (1, 1, "EQ_DEMO"),
                      (2, 2, "EQ_DEMO"), (3, 3, "EQ_DEMO")], 1, 2)
    assert [r[5] - r[1] for r in example] == [2, 3, 4, 5]
    assert percentile([3, 3, 3, 10, 14], .95) == 14
    assert replay([], 1, 2) == []


if __name__ == "__main__":
    main()
