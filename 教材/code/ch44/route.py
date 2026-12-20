"""Route changes of a delivery incident without sending external messages."""
from watch import inspect_at


def transitions(samples, hold=2):
    if hold < 0:
        raise ValueError("negative hold")
    since, last, active, blind = None, None, False, False
    for now, late in samples:
        if last is not None and now != last + 1:
            raise ValueError("supply one check per second, using None for missing data")
        last = now
        if late is None:
            since = None
            if not blind:
                yield now, "monitor", "missing"
            blind = True
            continue
        if blind:
            yield now, "monitor", "reporting"
            blind = False
        if late:
            if since is None:
                since = now
            if not active and now - since >= hold:
                yield now, "delivery", "open"
                active = True
        else:
            since = None
            if active:
                yield now, "delivery", "recovered"
                active = False


def backlog(now):
    _, missed, waiting, _ = inspect_at(now)
    return bool(set(missed) & set(waiting))


if __name__ == "__main__":
    times = range(86419, 86426)
    for missing in (set(), {86423, 86424}):
        print(list(transitions((t, None if t in missing else backlog(t))
                               for t in times)))
