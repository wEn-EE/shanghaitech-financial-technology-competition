"""Validate a sealed teaching release before its API becomes reachable."""
from pathlib import Path
import sys

from snapshot import install, report

# Independent observations from the chapter 39 after-commit trace.
ROWS = [(0, 190, 0), (1, 193, 0), (2, 248, 1),
        (3, 86420, 1), (4, 86425, 0)]
TIMES = (189, 190, 86419, 86420, 86422, 86424, 86425)


def check(folder):
    for at in TIMES:
        expected = [row for row in ROWS if row[1] <= at]
        actual = report(folder, at)["rows"]
        if actual != expected:
            raise ValueError(f"history differs at {at}: {actual!r}")


def admit(seed, state):
    install(seed, state)
    check(state / "current")


if __name__ == "__main__":
    admit(Path(sys.argv[1]), Path(sys.argv[2]))
