import unittest

from core.water_balance_model import estimate_cycle_water_loss_mm, estimate_et0, estimate_etc, ml_to_mm, mm_to_ml


class WaterBalanceTests(unittest.TestCase):
    def test_estimate_et0_simple_with_complete_weather(self):
        weather = {"temp_ext": 25, "wind_kmph": 10, "uv_index": 5, "humidity_ext": 40}
        result = estimate_et0(weather, strategy="simple")

        self.assertEqual(result["et0_mm_day"], 3.75)
        self.assertEqual(result["strategy_used"], "simple")

    def test_estimate_et0_simple_with_missing_values_uses_defaults(self):
        result = estimate_et0({}, strategy="simple")

        self.assertEqual(result["et0_mm_day"], 1.0)
        self.assertEqual(result["strategy_used"], "simple")

    def test_estimate_et0_fao56_falls_back_when_inputs_missing(self):
        result = estimate_et0({"temp_ext": 28, "humidity_ext": 35}, strategy="fao56")

        self.assertEqual(result["strategy_used"], "simple_fallback")
        self.assertEqual(result["et0_mm_day"], 3.1)

    def test_estimate_et0_fao56_uses_backend_when_inputs_complete(self):
        weather = {
            "temp_min_c": 18,
            "temp_max_c": 30,
            "humidity_ext": 45,
            "wind_kmph": 11,
            "solar_radiation_mj": 21,
            "elevation_m": 120,
        }
        result = estimate_et0(weather, strategy="fao56")

        self.assertEqual(result["strategy_used"], "fao56")
        self.assertGreaterEqual(result["et0_mm_day"], 0.5)
        self.assertLessEqual(result["et0_mm_day"], 8.0)

    def test_estimate_etc_and_cycle_loss(self):
        self.assertEqual(estimate_etc(4.0, 1.15), 4.6)
        self.assertAlmostEqual(estimate_cycle_water_loss_mm(4.8, 3600), 0.2, places=4)

    def test_mm_ml_conversion_respects_zone_area(self):
        self.assertEqual(mm_to_ml(10, 0.05), 500.0)
        self.assertEqual(ml_to_mm(500, 0.05), 10.0)


if __name__ == "__main__":
    unittest.main()
