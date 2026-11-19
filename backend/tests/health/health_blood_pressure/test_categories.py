"""Blood pressure age bands."""

from modules.health.health_blood_pressure.categories import bands_for_age, category_for


def test_a_missing_birthdate_uses_the_under_40_band():
    assert category_for(125, 82, None) == "elevated"
    assert category_for(118, 76, None) == "normal"
    assert bands_for_age(None)["high_systolic"] == 130


def test_high_wins_over_a_low_diastolic():
    assert category_for(135, 55, 30) == "high"


def test_the_middle_band_starts_at_40():
    assert category_for(125, 82, 45) == "normal"
    assert category_for(135, 88, 45) == "elevated"
    assert category_for(125, 82, 39) == "elevated"
