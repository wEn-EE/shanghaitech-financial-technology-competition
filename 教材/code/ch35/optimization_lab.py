"""Synthetic timing models and a real local rolling-sum microbenchmark."""
import heapq
import json
import statistics
from collections import deque
from time import perf_counter_ns, process_time_ns

from performance_lab import percentile


def queue(arrivals, services, capacity=None):
    """Capacity counts both waiting and in-service items. No silent drops."""
    if len(arrivals) != len(services) or not arrivals:
        raise ValueError("equal nonempty inputs required")
    if capacity is not None and (not isinstance(capacity, int) or capacity < 1):
        raise ValueError("capacity must be a positive integer")
    ready = 0
    completions = []
    audit = []
    previous = -1
    for sequence, (arrival, service) in enumerate(zip(arrivals, services)):
        if arrival < previous or arrival < 0 or service <= 0:
            raise ValueError("ordered nonnegative arrivals and positive service required")
        previous = arrival
        while completions and completions[0] <= arrival:
            heapq.heappop(completions)
        if capacity is not None and len(completions) >= capacity:
            audit.append((sequence, arrival, "rejected", None, None))
            continue
        start = max(arrival, ready)
        ready = start + service
        heapq.heappush(completions, ready)
        audit.append((sequence, arrival, "accepted", start, ready))
    return audit


def batch(arrivals, size, timeout, fixed, per_item):
    """One partition, continuous batching, one FIFO sender, logical milliseconds."""
    if size < 1 or timeout < 0 or fixed < 0 or per_item <= 0:
        raise ValueError("invalid batch configuration")
    if any(a < 0 for a in arrivals) or arrivals != sorted(arrivals):
        raise ValueError("ordered nonnegative arrivals required")
    output = []
    position = 0
    ready = 0
    while position < len(arrivals):
        first = position
        deadline = arrivals[first] + timeout
        # Events arriving exactly at the timer boundary enter this batch.
        while (position < len(arrivals) and position - first < size
               and arrivals[position] <= deadline):
            position += 1
        full = position - first == size
        trigger = arrivals[position - 1] if full else deadline
        start = max(trigger, ready)
        ready = start + fixed + (position - first) * per_item
        for sequence in range(first, position):
            output.append((sequence, arrivals[sequence], trigger, start, ready))
    assert [r[0] for r in output] == list(range(len(arrivals)))
    return output


def scan_sums(values, width):
    window = deque()
    output = []
    for value in values:
        window.append(value)
        if len(window) > width:
            window.popleft()
        output.append(sum(window))
    return output


def incremental_sums(values, width):
    window = deque()
    output = []
    total = 0
    for value in values:
        window.append(value)
        total += value
        if len(window) > width:
            total -= window.popleft()
        output.append(total)
    return output


def benchmark():
    values = [(i * 37) % 201 - 100 for i in range(20000)]
    width = 256
    expected = scan_sums(values, width)
    assert incremental_sums(values, width) == expected
    measurements = {"scan": [], "incremental": []}
    functions = [("scan", scan_sums), ("incremental", incremental_sums)]
    for repeat in range(6):
        order = functions if repeat % 2 == 0 else functions[::-1]
        for name, function in order:
            wall_start, cpu_start = perf_counter_ns(), process_time_ns()
            for _ in range(20):
                result = function(values, width)
            cpu = process_time_ns() - cpu_start
            wall = perf_counter_ns() - wall_start
            assert result == expected
            measurements[name].append((wall / 20e6, cpu / 20e6))
    return {
        name: {
            "wall_ms_all": [round(w, 4) for w, _ in samples],
            "wall_ms_median": round(statistics.median(w for w, _ in samples), 4),
            "cpu_ms_median": round(statistics.median(c for _, c in samples), 4),
        }
        for name, samples in measurements.items()
    }


def main():
    arrivals = [3 * i for i in range(2000)]
    for label, service in [
        ("constant", [2] * 2000),
        ("variable", [101 if i % 100 == 0 else 1 for i in range(2000)]),
    ]:
        audit = queue(arrivals, service)
        delays = [r[4] - r[1] for r in audit]
        print(label, sum(service) / len(service), statistics.mean(delays),
              percentile(delays, .95), percentile(delays, .99))
    audit = queue(list(range(10)), [2] * 10, capacity=3)
    accepted = [r for r in audit if r[2] == "accepted"]
    print("bounded_audit", audit)
    assert len(accepted) == 7
    for size, timeout in [(1, 0), (4, 10), (20, 5)]:
        rows = batch(list(range(20)), size, timeout, 2, .1)
        delays = [r[4] - r[1] for r in rows]
        print("batch", size, timeout, round(statistics.mean(delays), 6),
              round(percentile(delays, .95), 6),
              round(max(r[3] - r[2] for r in rows), 6))
    print("local_benchmark", json.dumps(benchmark(), sort_keys=True))


if __name__ == "__main__":
    main()
