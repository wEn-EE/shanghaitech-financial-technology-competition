"""Run with Anaconda Python from the chapter 44 directory."""
import unittest
from fractions import Fraction

from watch import PUB, SEEN, buckets, decompose, error_counts, inspect_at, tv
from trace_lab import context
from route import transitions, backlog


class ObservationTests(unittest.TestCase):
    def test_before_any_publication(self):
        self.assertEqual(inspect_at(189), ([], [], [], []))

    def test_at_publication(self):
        self.assertEqual(inspect_at(190), ([], [], [], [0]))

    def test_waiting_before_deadline(self):
        self.assertEqual(inspect_at(86419)[:3], ([0, 1, 2], [], [3, 4]))

    def test_deadline_inclusive(self):
        due, missed, waiting, delays = inspect_at(86420)
        self.assertEqual((len(due), missed, waiting, delays), (5, [4], [4], [0, 0, 0, 10]))

    def test_recovery_keeps_breach(self):
        self.assertEqual(inspect_at(86425)[1:3], ([4], []))

    def test_prefix(self):
        for now in (190, 193, 248, 86409, 86419, 86420, 86422, 86425):
            past = [row for row in PUB if row[-1] <= now]
            arrivals = {k: v for k, v in SEEN.items() if v <= now}
            self.assertEqual(inspect_at(now), inspect_at(now, past, arrivals))

    def test_missing_forever(self):
        self.assertEqual(inspect_at(90000, seen={0: 190, 1: 193, 2: 248})[1:3],
                         ([3, 4], [3, 4]))

    def test_longer_deadline(self):
        self.assertEqual(inspect_at(86425, limit=15)[1:3], ([], []))

    def test_reversed_clock(self):
        with self.assertRaises(ValueError):
            inspect_at(86425, seen={**SEEN, 4: 86409})

    def test_duplicate_publication(self):
        with self.assertRaises(ValueError):
            inspect_at(86420, pub=PUB + [PUB[-1]])
        self.assertEqual(inspect_at(86409, pub=PUB + [PUB[-1]]), inspect_at(86409))

    def test_deadline(self):
        with self.assertRaises(ValueError):
            inspect_at(86425, limit=-1)
        self.assertEqual(inspect_at(86425, limit=0)[1], [3, 4])

    def test_histogram(self):
        self.assertEqual(buckets(inspect_at(86425)[3]),
                         {"5.0": 3, "10.0": 4, "15.0": 5, "+Inf": 5})

    def test_tv(self):
        self.assertEqual(tv("CA", "AA"), Fraction(1, 2))
        self.assertEqual(tv("AC", "CCAA"), 0)
        self.assertEqual(tv("C", "AA"), 1)
        with self.assertRaises(ValueError):
            tv([], ["active"])

    def test_alert_recovery(self):
        inputs = [(t, backlog(t)) for t in range(86419, 86426)]
        self.assertEqual(list(transitions(inputs)),
                         [(86422, "delivery", "open"), (86425, "delivery", "recovered")])
        self.assertEqual(list(transitions(inputs, hold=5)), [])

    def test_cancellation(self):
        base = {"low": (8, 2), "high": (4, 3)}
        recent = {"low": (4, 1), "high": (8, 4)}
        self.assertEqual(decompose(base, recent), (Fraction(1, 6), Fraction(-1, 6)))
        self.assertEqual(decompose(base, base), (0, 0))

    def test_constant_prevalence_changed_error(self):
        base = {"low": (8, 2), "high": (4, 3)}
        recent = {"low": (4, 1), "high": (8, 4)}
        old = error_counts(base, {"high"})
        new = error_counts(recent, {"high"})
        self.assertEqual(old, {"low": (8, 2), "high": (4, 1)})
        self.assertEqual(new, {"low": (4, 1), "high": (8, 4)})
        self.assertEqual(decompose(old, new), (0, Fraction(1, 6)))

    def test_decomposition_matches_change(self):
        base = {"a": (2, 1), "b": (3, 0)}
        for n in range(1, 6):
            for x in range(n + 1):
                recent = {"b": (4, 2), "a": (n, x)}
                mix, within = decompose(base, recent)
                self.assertEqual(mix + within, Fraction(x + 2, n + 4) - Fraction(1, 5))

    def test_unsupported_groups(self):
        for a, b in [({}, {}), ({"a": (1, 1)}, {"b": (1, 1)}),
                     ({"a": (0, 0)}, {"a": (1, 0)}),
                     ({"a": (2, 1)}, {"a": (2, 3)})]:
            with self.assertRaises(ValueError):
                decompose(a, b)

    def test_missing_while_open(self):
        seq = [(0, True), (1, True), (2, True), (3, None), (4, None),
               (5, True), (6, False)]
        self.assertEqual(list(transitions(seq)),
                         [(2, "delivery", "open"), (3, "monitor", "missing"),
                          (5, "monitor", "reporting"), (6, "delivery", "recovered")])

    def test_missing_before_open(self):
        self.assertEqual(list(transitions([(0, True), (1, None), (2, True), (3, False)])),
                         [(1, "monitor", "missing"), (2, "monitor", "reporting")])

    def test_monotone_checks(self):
        with self.assertRaises(ValueError):
            list(transitions([(2, False), (2, True)]))

    def test_silent_gap(self):
        with self.assertRaises(ValueError):
            list(transitions([(0, True), (2, True)]))
        self.assertEqual(list(transitions([(0, True), (1, None), (2, True)])),
                         [(1, "monitor", "missing"), (2, "monitor", "reporting")])

    def test_trace_context(self):
        trace, parent = "a" * 32, "b" * 16
        self.assertEqual(context(f"00-{trace}-{parent}-01"), (trace, parent))
        for invalid in ("", "broken", f"00-{trace.upper()}-{parent}-01",
                        f"00-{'0'*32}-{parent}-01", f"00-{trace}-{'0'*16}-01"):
            new, sender = context(invalid)
            self.assertIsNone(sender)
            self.assertTrue(int(new, 16))


if __name__ == "__main__":
    unittest.main()
