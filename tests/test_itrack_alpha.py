import importlib.util
import os
import unittest

MODULE_PATH = os.path.join(os.path.dirname(__file__), "..", "Itrack alpha.py")

spec = importlib.util.spec_from_file_location("itrack_alpha", MODULE_PATH)
itrack_alpha = importlib.util.module_from_spec(spec)
spec.loader.exec_module(itrack_alpha)


class GetMarketPriceTests(unittest.TestCase):
    def test_known_model_is_case_insensitive(self):
        self.assertEqual(itrack_alpha.get_market_price("iPhone 13"), 38000)

    def test_unknown_model_returns_none(self):
        self.assertIsNone(itrack_alpha.get_market_price("iphone 7"))


class CalcMarginTests(unittest.TestCase):
    def test_profit_gives_positive_margin(self):
        self.assertAlmostEqual(itrack_alpha.calc_margin(price=30000, market_price=38000), 26.666666, places=5)

    def test_loss_gives_negative_margin(self):
        self.assertAlmostEqual(itrack_alpha.calc_margin(price=40000, market_price=38000), -5.0, places=5)


class BatteryOkTests(unittest.TestCase):
    def test_battery_meets_threshold(self):
        self.assertTrue(itrack_alpha.battery_ok({"bh": 85}, min_bh=80))

    def test_battery_below_threshold(self):
        self.assertFalse(itrack_alpha.battery_ok({"bh": 75}, min_bh=80))


class IsDealTests(unittest.TestCase):
    def test_unknown_model_is_never_a_deal(self):
        listing = {"model": "iphone 7", "price": 10000}
        self.assertFalse(itrack_alpha.is_deal(listing))

    def test_margin_above_threshold_is_a_deal(self):
        listing = {"model": "iphone 13", "price": 30000}
        self.assertTrue(itrack_alpha.is_deal(listing))

    def test_margin_below_threshold_is_not_a_deal(self):
        listing = {"model": "iphone 13", "price": 36000}
        self.assertFalse(itrack_alpha.is_deal(listing))


if __name__ == "__main__":
    unittest.main()
