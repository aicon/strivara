"""Unit tests for Strivara calorie and heart-rate zone verification logic."""

import pytest

import modules.activities.computation as computation


class TestMifflinBmr:
    def test_male_bmr_calculation(self):
        # 105.4 kg, 174 cm, 61 years, male
        # 10*105.4 + 6.25*174 - 5*61 + 5 = 1054 + 1087.5 - 305 + 5 = 1841.5
        bmr = computation.calculate_mifflin_bmr(
            weight_kg=105.4,
            height_cm=174.0,
            age_years=61,
            is_female=False,
        )
        assert round(bmr, 1) == 1841.5

    def test_female_bmr_calculation(self):
        # 70 kg, 165 cm, 35 years, female
        # 10*70 + 6.25*165 - 5*35 - 161 = 700 + 1031.25 - 175 - 161 = 1395.25
        bmr = computation.calculate_mifflin_bmr(
            weight_kg=70.0,
            height_cm=165.0,
            age_years=35,
            is_female=True,
        )
        assert round(bmr, 2) == 1395.25

    def test_age_and_weight_clamping(self):
        # Age below 15 clamped to 15, age above 85 clamped to 85
        bmr_young = computation.calculate_mifflin_bmr(70.0, 170.0, 10, is_female=False)
        bmr_15 = computation.calculate_mifflin_bmr(70.0, 170.0, 15, is_female=False)
        assert bmr_young == bmr_15

        bmr_old = computation.calculate_mifflin_bmr(70.0, 170.0, 95, is_female=False)
        bmr_85 = computation.calculate_mifflin_bmr(70.0, 170.0, 85, is_female=False)
        assert bmr_old == bmr_85


class TestEstimateGrossCalories:
    def test_balatonakali_walk_gross_estimate(self):
        """Balatonakali test walk: 3.98 km, 72:55 moving, 15m elevation, 105 bpm, 105.4 kg, 174 cm, 61y."""
        kcal = computation.estimate_gross_calories(
            activity_type=11,  # Walk
            distance_m=3980.0,
            moving_seconds=72 * 60 + 55,
            elevation_gain_m=15.0,
            weight_kg=105.4,
            age_years=61,
            height_cm=174.0,
            gender="male",
            avg_hr=105.0,
        )
        # Expected in the 400 - 450 kcal range (around 410 kcal)
        assert 400.0 <= kcal <= 450.0

    def test_running_gross_estimate(self):
        """10 km run in 60 min, 70 kg."""
        kcal = computation.estimate_gross_calories(
            activity_type=1,  # Run
            distance_m=10000.0,
            moving_seconds=3600.0,
            elevation_gain_m=0.0,
            weight_kg=70.0,
            age_years=30,
            height_cm=175.0,
        )
        # ACSM vo2 = 0.2 * (10000/60) + 3.5 = 36.83 ml/kg/min -> 773.5 kcal
        assert 750.0 <= kcal <= 800.0

    def test_cycling_with_power(self):
        """1 hour cycling at 200W avg power."""
        kcal = computation.estimate_gross_calories(
            activity_type=4,  # Ride
            distance_m=30000.0,
            moving_seconds=3600.0,
            weight_kg=75.0,
            age_years=30,
            height_cm=175.0,
            avg_power=200.0,
        )
        # 200W * 3600s / 1000 = 720 kJ mechanical work + ~70 kcal BMR = ~790 kcal
        assert 750.0 <= kcal <= 850.0

    def test_age_boundary_consistency(self):
        """1 hour walk at 4 km/h should remain realistic across ages 15, 35, 61, 85."""
        for age in [15, 35, 61, 85]:
            kcal = computation.estimate_gross_calories(
                activity_type=11,
                distance_m=4000.0,
                moving_seconds=3600.0,
                weight_kg=75.0,
                age_years=age,
                height_cm=175.0,
                avg_hr=105.0,
            )
            assert 200.0 <= kcal <= 350.0


class TestVerifyAndResolveCalories:
    def test_category_1_trusted_garmin_device(self):
        """Dedicated sports device (Garmin) calories accepted as trusted."""
        res = computation.verify_and_resolve_calories(
            file_kcal=520,
            activity_type=11,
            distance_m=4000.0,
            moving_seconds=3600.0,
            tracker_manufacturer="Garmin",
        )
        assert res.status == "trusted"
        assert res.calories == 520
        assert res.raw_calories == 520

    def test_category_1_trusted_apple_device(self):
        """Apple Watch workout calories accepted as trusted."""
        res = computation.verify_and_resolve_calories(
            file_kcal=480,
            activity_type=1,
            distance_m=6000.0,
            moving_seconds=2400.0,
            tracker_manufacturer="Apple",
        )
        assert res.status == "trusted"
        assert res.calories == 480

    def test_category_1_power_meter_trusted(self):
        """Cycling activity with power meter accepted as trusted."""
        res = computation.verify_and_resolve_calories(
            file_kcal=650,
            activity_type=4,
            distance_m=25000.0,
            moving_seconds=3600.0,
            avg_power=180.0,
            has_power_sensor=True,
        )
        assert res.status == "trusted"
        assert res.calories == 650

    def test_category_1_physically_impossible_rate_falls_through(self):
        """Rate > 2500 kcal/hour from a 'trusted' device is rejected."""
        res = computation.verify_and_resolve_calories(
            file_kcal=5000,
            activity_type=11,
            distance_m=3000.0,
            moving_seconds=3600.0,
            tracker_manufacturer="Garmin",
        )
        assert res.status != "trusted"
        assert res.status == "recalculated"

    def test_category_2_missing_calories_generated(self):
        """Plain GPX with None calories gets auto-generated."""
        res = computation.verify_and_resolve_calories(
            file_kcal=None,
            activity_type=11,
            distance_m=3980.0,
            moving_seconds=4375.0,
            elevation_gain_m=15.0,
            weight_kg=105.4,
            age_years=61,
            height_cm=174.0,
            gender="male",
            avg_hr=105.0,
        )
        assert res.status == "generated"
        assert res.raw_calories is None
        assert 400 <= res.calories <= 450

    def test_category_3_google_fit_within_tolerance_accepted(self):
        """Google Fit 560 kcal for Balatonakali walk is within tolerance -> accepted."""
        res = computation.verify_and_resolve_calories(
            file_kcal=560,
            activity_type=11,
            distance_m=3980.0,
            moving_seconds=4375.0,
            elevation_gain_m=15.0,
            weight_kg=105.4,
            age_years=61,
            height_cm=174.0,
            gender="male",
            avg_hr=105.0,
            tracker_manufacturer="Google",
        )
        assert res.status == "accepted"
        assert res.calories == 560
        assert res.raw_calories == 560

    def test_category_3_duplicated_1028_kcal_recalculated(self):
        """Duplicated Health Connect 1028 kcal is outside tolerance -> recalculated to ~410 kcal."""
        res = computation.verify_and_resolve_calories(
            file_kcal=1028,
            activity_type=11,
            distance_m=3980.0,
            moving_seconds=4375.0,
            elevation_gain_m=15.0,
            weight_kg=105.4,
            age_years=61,
            height_cm=174.0,
            gender="male",
            avg_hr=105.0,
            tracker_manufacturer="Google",
        )
        assert res.status == "recalculated"
        assert res.raw_calories == 1028
        assert 400 <= res.calories <= 450

    def test_balatonakali_exact_parameters_recalculates_1028_to_400_450_and_never_zero(self):
        """Mandatory unit test with exact Balatonakali parameters:

        3.98 km, 4375 s moving time, 15 m elevation gain, 105.4 kg, 174 cm, 61y, male, file_kcal = 1028.
        Must overwrite 1028 to ~400-450 kcal and NEVER produce 0.
        """
        # With average heart rate (105 bpm from sensor)
        res_with_hr = computation.verify_and_resolve_calories(
            file_kcal=1028,
            activity_type=11,
            distance_m=3980.0,
            moving_seconds=4375.0,
            elevation_gain_m=15.0,
            weight_kg=105.4,
            age_years=61,
            height_cm=174.0,
            gender="male",
            avg_hr=105.0,
        )
        assert res_with_hr.status == "recalculated"
        assert res_with_hr.raw_calories == 1028
        assert 400 <= res_with_hr.calories <= 450
        assert res_with_hr.calories != 0

        # Even without HR sensor data, it must produce a valid estimate (~358 kcal) and never 0
        res_without_hr = computation.verify_and_resolve_calories(
            file_kcal=1028,
            activity_type=11,
            distance_m=3980.0,
            moving_seconds=4375.0,
            elevation_gain_m=15.0,
            weight_kg=105.4,
            age_years=61,
            height_cm=174.0,
            gender="male",
            avg_hr=None,
        )
        assert res_without_hr.status == "recalculated"
        assert res_without_hr.calories > 0
        assert 350 <= res_without_hr.calories <= 450
        assert res_without_hr.calories != 0

    def test_safety_guard_est_kcal_zero_or_negative_never_overwrites_positive_file_calories(self):
        """Safety guard: if server estimate is <= 0 or cannot be computed,

        never overwrite incoming positive calories with 0! It must accept/preserve the raw value.
        """
        # Case 1: moving_seconds is 0 -> estimate is 0
        res_zero_moving = computation.verify_and_resolve_calories(
            file_kcal=1028,
            activity_type=11,
            distance_m=3980.0,
            moving_seconds=0.0,
            elevation_gain_m=15.0,
            weight_kg=105.4,
            age_years=61,
        )
        assert res_zero_moving.calories == 1028
        assert res_zero_moving.status == "accepted"
        assert res_zero_moving.estimated_calories == 0
        assert res_zero_moving.calories != 0

        # Case 2: negative moving_seconds -> estimate is 0
        res_neg = computation.verify_and_resolve_calories(
            file_kcal=500,
            activity_type=1,
            distance_m=0.0,
            moving_seconds=-10.0,
        )
        assert res_neg.calories == 500
        assert res_neg.status == "accepted"
        assert res_neg.calories != 0

    def test_short_walk_underestimated_active_calories_recalculated_to_gross(self):
        """Today's walk (2.65 km, 45:22 moving, 111 bpm, 12 m elevation, 105.4 kg, 174 cm, 61y):

        Incoming net/70kg estimate of 159 kcal falls below the narrowed 0.65x lower bound
        (est_kcal ~279 kcal, lower bound ~181 kcal) and is automatically recalculated to ~279 kcal.
        """
        moving_sec = 45 * 60 + 22  # 2722 seconds
        res = computation.verify_and_resolve_calories(
            file_kcal=159,
            activity_type=11,  # Walk
            distance_m=2650.0,
            moving_seconds=moving_sec,
            elevation_gain_m=12.0,
            weight_kg=105.4,
            age_years=61,
            height_cm=174.0,
            gender="male",
            avg_hr=111.0,
        )
        assert res.status == "recalculated"
        assert res.raw_calories == 159
        assert 260 <= res.calories <= 300
        assert res.calories == 279


