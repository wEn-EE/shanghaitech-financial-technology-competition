"""Deterministic call budgets, breaker probes and finite admission queues."""
from collections import deque


def attempts(deadline, durations):
    now, ends = 0, []
    for i, duration in enumerate(durations):
        if i:
            now += 2 ** (i - 1)
        if now >= deadline:
            break
        budget = min(3, deadline - now)
        now += min(duration, budget)
        ends.append(now)
        if duration <= budget:
            return ends, "reply"
    return ends, "unconfirmed"


def breaker():
    reopen, failures, trace = None, 0, []
    for t in range(10):
        if reopen is not None and t < reopen:
            trace.append("hold")
            continue
        probe = reopen is not None
        ok = t >= 6
        trace.append(("probe-" if probe else "") + ("ok" if ok else "fail"))
        if ok:
            failures, reopen = 0, None
        else:
            failures += 1
            if probe or failures >= 2:
                reopen = t + 3
    return trace


def admission(isolate, wait_cap=1):
    # Work blocked at the source remains there until admission succeeds.
    jobs = [(0, "bulk", i, 4) for i in range(3)]
    jobs += [(t, "live", t, 1) for t in range(1, 5)]
    lanes = {"bulk": 1, "live": 1} if isolate else {"shared": 2}
    upstream = {k: deque() for k in lanes}
    waiting = {k: deque() for k in lanes}
    running = {k: [] for k in lanes}
    lag, held, t, done = [], 0, 0, 0
    while done < len(jobs):
        for arrival, kind, key, duration in jobs:
            if arrival == t:
                upstream[kind if isolate else "shared"].append((arrival, kind, key, duration))
        for lane, slots in lanes.items():
            remaining = []
            for end, job in running[lane]:
                if end == t:
                    done += 1
                    if job[1] == "live":
                        lag.append(end - job[0])
                else:
                    remaining.append((end, job))
            running[lane] = remaining
            while len(running[lane]) < slots and (waiting[lane] or upstream[lane]):
                job = (waiting[lane] or upstream[lane]).popleft()
                running[lane].append((t + job[3], job))
            while upstream[lane] and len(waiting[lane]) < wait_cap:
                waiting[lane].append(upstream[lane].popleft())
            held += len(upstream[lane])
        t += 1
    return lag, held, t - 1


if __name__ == "__main__":
    for deadline in (10, 8, 7):
        print("deadline", deadline, attempts(deadline, [5, 5, 1]))
    print("breaker", breaker())
    for isolated in (False, True):
        print("isolated", isolated, admission(isolated))
    print("shared with two waiting places", admission(False, wait_cap=2))
