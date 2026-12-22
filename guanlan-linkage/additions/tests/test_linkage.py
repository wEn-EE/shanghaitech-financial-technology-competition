"""Real, cut-off replay checked against an independent NumPy implementation."""

import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

from services import catalog, linkage, linkage_index
from services.app import app, upstream


EXAMPLE = "2025-04-08T06:00:00"
DEFAULT = ("SPX.GI", "000300.SH")
PATH = "/api/context/linkage"


def oracle(clock, a, b, size):
    """Independent SQL inner join then vectorized processing of the entire available history."""
    with catalog.db("market") as con:
        fields = dict(con.execute("SELECT asset_id,field FROM asset"))
        rows = list(con.execute("""SELECT x.date,x.value,y.value FROM price x JOIN price y
            ON x.date=y.date WHERE x.asset_id=? AND y.asset_id=?
            AND x.available_at<=? AND y.available_at<=? AND x.date<=? ORDER BY x.date""",
            (a, b, clock, clock, clock[:10])))
    x, y = np.array([(r[1], r[2]) for r in rows], dtype=float).T
    with np.errstate(invalid="ignore", divide="ignore"):
        arr = np.column_stack([np.diff(v if fields[k] == "yield" else np.log(v)) * 100
                               for k, v in [(a, x), (b, y)]])
    arr = arr[np.isfinite(arr).all(axis=1)]
    return arr[-2 * size:]


class LinkageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.env = patch.dict("os.environ", {
            "OPS_DB": str(Path(cls.temp.name) / "operations.sqlite"),
            "SECRET_DIR": str(Path(cls.temp.name) / "secrets"),
        })
        cls.env.start()
        cls.client = TestClient(app)
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        cls.env.stop()
        cls.temp.cleanup()

    def test_login_routing_parameters_and_cached_access(self):
        self.assertEqual(upstream(PATH), "data-service")
        self.client.post("/api/guest").raise_for_status()
        for extra, status in [({}, 200), ({"a": "missing"}, 404), ({"b": "SPX.GI"}, 422),
                              ({"window": 45}, 422), ({"as_of": "2025-04-08"}, 422)]:
            response = self.client.get(PATH, params={"as_of": EXAMPLE, **extra})
            self.assertEqual(response.status_code, status)
        self.client.cookies.clear()
        self.assertEqual(self.client.get(PATH, params={"as_of": EXAMPLE}).status_code, 401)

    def test_utc_boundary_and_non_overlapping_periods(self):
        self.client.post("/api/guest").raise_for_status()
        before = self.client.get(PATH, params={"as_of": "2025-04-08T05:59:59Z"}).json()
        at = self.client.get(PATH, params={"as_of": "2025-04-08T14:00:00+08:00"}).json()
        self.assertEqual(at["as_of"], EXAMPLE)
        self.assertEqual(before["recent"]["end"], "2025-04-03")
        self.assertEqual(at["recent"]["end"], "2025-04-07")
        self.assertEqual(at["previous"]["end"], at["recent"]["start"])
        self.assertEqual(len(at["trend"]), 60)
        self.assertEqual(len(set(r["end"] for r in at["rows"])), 40)
        self.assertAlmostEqual(at["previous"]["r"], -0.4756271787624312)
        self.assertAlmostEqual(at["recent"]["r"], 0.7192973721916154)
        self.assertEqual(at["trend"][-1]["r"], at["recent"]["r"])
        self.assertEqual(at["sensitivity"]["omitted"]["start"], "2025-04-03")
        self.assertEqual(at["sensitivity"]["omitted"]["end"], "2025-04-07")
        self.assertAlmostEqual(at["sensitivity"]["without"], 0.4200128309854979)
        self.assertAlmostEqual(at["sensitivity"]["max"], 0.8127854100205504)

    def test_all_matrix_cells_against_full_inner_join(self):
        for size in [20, 60]:
            s = linkage.snapshot(EXAMPLE, *DEFAULT, size)
            self.assertEqual(len(s["matrix"]), 21)
            for cell in s["matrix"]:
                arr = oracle(EXAMPLE, cell["a"], cell["b"], size)
                self.assertAlmostEqual(cell["r"], np.corrcoef(arr[-size:].T)[0, 1], places=10)
                self.assertLessEqual(cell["end"], "2025-04-07")

    def test_non_core_and_cross_market_calendar(self):
        for a, b in [("BTCUSDT.BIN", "S0059749"), ("G1235664", "CL00.NYM")]:
            s = linkage.snapshot(EXAMPLE, a, b, 60)
            expected = oracle(EXAMPLE, a, b, 60)
            np.testing.assert_allclose([[r["x"], r["y"]] for r in s["rows"]], expected, atol=1e-10)
            self.assertAlmostEqual(s["previous"]["r"], np.corrcoef(expected[:60].T)[0, 1])
            values = [np.corrcoef(np.delete(expected[60:], k, axis=0).T)[0, 1] for k in range(60)]
            self.assertAlmostEqual(s["sensitivity"]["min"], min(values))
            self.assertAlmostEqual(s["sensitivity"]["max"], max(values))

    def test_negative_crude_is_not_bridged(self):
        clock = "2020-04-25T06:00:00"
        s = linkage.snapshot(clock, "CL00.NYM", "SPX.GI", 20)
        self.assertEqual(s["invalid"], [{"start": "2020-04-17", "end": "2020-04-20"},
                                        {"start": "2020-04-20", "end": "2020-04-21"}])
        self.assertTrue(all(not (r["start"] <= "2020-04-20" <= r["end"]) for r in s["rows"]))
        self.assertEqual(s["news"], [])
        expected = oracle(clock, "CL00.NYM", "SPX.GI", 20)
        self.assertAlmostEqual(s["recent"]["r"], np.corrcoef(expected[-20:].T)[0, 1])

    def test_earliest_period_and_constant_data(self):
        s = linkage.snapshot("2000-01-01T06:00:00", *DEFAULT, 20)
        self.assertIsNone(s["recent"]["r"])
        self.assertEqual(s["trend"], [])
        self.assertIsNone(s["sensitivity"])
        self.assertIsNone(linkage.pearson([{"x": 1, "y": i} for i in range(20)]))
        self.assertIsNone(linkage.change(None, 2, "close"))
        self.assertIsNone(linkage.change(0, 2, "close"))
        self.assertIsNone(linkage.change(math.nan, 2, "close"))
        self.assertAlmostEqual(linkage.change(-.3, -.1, "yield"), 20)

    def test_news_available_time_and_plain_text(self):
        during = linkage.snapshot("2025-04-07T12:14:19", *DEFAULT, 20)
        self.assertNotIn(456043, [n["id"] for n in during["news"]])
        s = linkage.snapshot(EXAMPLE, *DEFAULT, 20)
        self.assertIn(456043, [n["id"] for n in s["news"]])
        for n in s["news"]:
            self.assertLessEqual(max(n["published_at"], n["available_at"]), EXAMPLE)
            self.assertNotIn("<img", n["excerpt"])
            self.assertNotIn("<p>", n["excerpt"])
            self.assertTrue(n["terms"])

    def test_index_matches_direct_read(self):
        for clock, a, b in [(EXAMPLE, *DEFAULT), ("2025-04-10T06:00:00", "GC.CMX", "CL00.NYM"),
                            ("2026-05-01T06:00:00", "HSI.HI", "000905.SH")]:
            s = linkage.snapshot(clock, a, b, 20)
            with patch.object(linkage_index, "target", return_value=Path(self.temp.name)/"none.sqlite"):
                self.assertEqual(s["news"], linkage.snapshot(clock, a, b, 20)["news"])

    def test_late_release_and_swapped_pairs_match_direct_sql(self):
        self.client.post("/api/guest").raise_for_status()
        for clock, a, b in [("2025-04-07T12:14:19", "000300.SH", "SPX.GI"),
                            ("2025-04-07T12:14:20", "000300.SH", "SPX.GI"),
                            ("2020-04-25T06:00:00", "CL00.NYM", "SPX.GI"),
                            ("2026-05-01T06:00:00", "G0000891", "GC.CMX")]:
            s = self.client.get(PATH, params={"as_of": clock, "a": a, "b": b, "window": 60}).json()
            direct = linkage.snapshot(clock, a, b, 60)
            for name in ("recent","previous","sensitivity","invalid","news","rows","pair","as_of"):
                self.assertEqual(s[name], direct[name])
            np.testing.assert_allclose([c["r"] for c in s["matrix"]],
                                       [c["r"] for c in direct["matrix"]], atol=1e-10)

    def test_single_outlier_can_make_the_remaining_variance_zero(self):
        values = [{"x": float(i == 0), "y": i} for i in range(20)]
        self.assertEqual(linkage.sensitivity(values, linkage.pearson(values)), {"undefined": 1})


if __name__ == "__main__":
    unittest.main()
