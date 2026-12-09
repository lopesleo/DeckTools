"""Tests for backend/download_progress.py.

Run from the repository root:  python -m unittest discover -s tests
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import download_progress as dp  # noqa: E402


class ErrorCodeTests(unittest.TestCase):
    def test_roundtrip(self):
        encoded = dp.error_code("depot_failed", 1245621)
        self.assertEqual(encoded, "dl_error:depot_failed:1245621")
        self.assertEqual(dp.parse_error(encoded), ("depot_failed", "1245621"))

    def test_detail_may_contain_colons_and_is_flattened(self):
        encoded = dp.error_code("game_download", "HTTP: 500\nboom")
        self.assertEqual(dp.parse_error(encoded), ("game_download", "HTTP: 500 boom"))

    def test_free_form_errors_are_not_codes(self):
        self.assertIsNone(dp.parse_error("Not available on any API"))
        self.assertIsNone(dp.parse_error("dl_error::x"))
        self.assertIsNone(dp.parse_error(None))


class ProgressTests(unittest.TestCase):
    def test_weights_by_size_with_average_fallback(self):
        depots = [{"depot": 1}, {"depot": 2}, {"depot": 3}]
        self.assertEqual(dp.depot_weights(depots, {1: 300, 2: 100}), [300.0, 100.0, 200.0])
        self.assertEqual(dp.depot_weights(depots, {}), [1.0, 1.0, 1.0])

    def test_overall_percent(self):
        weights = [300.0, 100.0]
        self.assertEqual(dp.overall_percent(weights, 0, 50), 37.5)
        self.assertEqual(dp.overall_percent(weights, 1, 0), 75.0)
        self.assertEqual(dp.overall_percent(weights, 1, 100), 100.0)
        self.assertEqual(dp.overall_percent(weights, 1, 250), 100.0)
        self.assertEqual(dp.overall_percent(weights, 5, 10), 0.0)
        self.assertEqual(dp.overall_percent([], 0, 10), 0.0)

    def test_monotonic(self):
        bar = dp.MonotonicPercent()
        self.assertEqual(bar.update(40), 40)
        self.assertEqual(bar.update(5), 40, "a retry restarting at 0% must not move the bar back")
        self.assertEqual(bar.update(60), 60)
        self.assertEqual(bar.update(130), 100)


class LogPruneTests(unittest.TestCase):
    def test_keeps_newest(self):
        names = [f"download_{i}.log" for i in range(5)] + ["other.txt"]
        self.assertEqual(dp.logs_to_prune(names, 3), ["download_0.log", "download_1.log"])
        self.assertEqual(dp.logs_to_prune(names, 10), [])


if __name__ == "__main__":
    unittest.main()
