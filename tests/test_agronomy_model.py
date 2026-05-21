import unittest

from core.agronomy_model import (
    compute_available_water_mm,
    compute_available_water_pct,
    compute_target_deficit_mm,
    compute_water_stress,
    get_plant_profile,
    get_soil_profile,
)


class AgronomyModelTests(unittest.TestCase):
    def test_available_water_pct_for_common_soils(self):
        _, sandy = get_soil_profile("sandy")
        _, loam = get_soil_profile("loam")
        _, clay = get_soil_profile("clay")

        self.assertEqual(compute_available_water_pct(6.5, sandy), 50.0)
        self.assertEqual(compute_available_water_pct(17.5, loam), 50.0)
        self.assertEqual(compute_available_water_pct(30.0, clay), 50.0)

    def test_stage_resolution_changes_crop_profile(self):
        plant, stage, initial = get_plant_profile("tomates", "initial")
        _, mid_stage, mid = get_plant_profile("tomates", "mid")

        self.assertEqual(plant, "tomates")
        self.assertEqual(stage, "initial")
        self.assertEqual(mid_stage, "mid")
        self.assertEqual(initial["crop_coefficient"], 0.6)
        self.assertEqual(mid["crop_coefficient"], 1.15)
        self.assertGreater(initial["stress_aw_pct"], mid["stress_aw_pct"])

    def test_available_water_mm_depends_on_root_depth(self):
        _, loam = get_soil_profile("loam")
        _, _, tomates = get_plant_profile("tomates", "mid")
        _, _, salade = get_plant_profile("salade", "mid")

        self.assertEqual(compute_available_water_mm(tomates, loam), 60.0)
        self.assertEqual(compute_available_water_mm(salade, loam), 30.0)

    def test_water_stress_classification(self):
        _, _, tomates = get_plant_profile("tomates", "mid")

        self.assertEqual(compute_water_stress(40, tomates), "high")
        self.assertEqual(compute_water_stress(55, tomates), "medium")
        self.assertEqual(compute_water_stress(70, tomates), "low")

    def test_target_deficit_mm_uses_stage_target_available_water(self):
        _, _, tomates_initial = get_plant_profile("tomates", "initial")
        _, _, tomates_mid = get_plant_profile("tomates", "mid")
        _, loam = get_soil_profile("loam")

        self.assertEqual(compute_target_deficit_mm(50, tomates_initial, loam), 18.0)
        self.assertEqual(compute_target_deficit_mm(50, tomates_mid, loam), 12.0)
        self.assertEqual(compute_target_deficit_mm(80, tomates_initial, loam), 0.0)


if __name__ == "__main__":
    unittest.main()
