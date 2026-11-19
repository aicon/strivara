"""Age-banded blood pressure categories.

The cutoffs follow the bands OmroLog uses so a reading looks the same in both
apps. A missing birthdate uses the under-40 band.
"""

from datetime import date


def age_years(birthdate: date | None, on: date) -> int | None:
    """Return the age in full years on ``on``, or None when the birthdate is missing.

    Args:
        birthdate: The person's date of birth.
        on: The calendar date to measure from.

    Returns:
        Completed years, or None.
    """
    if birthdate is None:
        return None
    return on.year - birthdate.year - ((on.month, on.day) < (birthdate.month, birthdate.day))


def bands_for_age(age: int | None) -> dict[str, int]:
    """Return the low, elevated and high cutoffs for an age.

    Args:
        age: Completed years, or None for the under-40 band.

    Returns:
        Systolic and diastolic edges named ``low_*``, ``elevated_*`` and ``high_*``.
    """
    if age is None or age < 40:
        return {
            "low_systolic": 90,
            "elevated_systolic": 120,
            "high_systolic": 130,
            "low_diastolic": 60,
            "elevated_diastolic": 80,
            "high_diastolic": 85,
        }
    if age < 60:
        return {
            "low_systolic": 90,
            "elevated_systolic": 130,
            "high_systolic": 140,
            "low_diastolic": 60,
            "elevated_diastolic": 85,
            "high_diastolic": 90,
        }
    return {
        "low_systolic": 95,
        "elevated_systolic": 140,
        "high_systolic": 150,
        "low_diastolic": 65,
        "elevated_diastolic": 90,
        "high_diastolic": 95,
    }


def category_for(systolic: int, diastolic: int, age: int | None) -> str:
    """Classify one reading.

    High wins over low, and low wins over elevated, matching OmroLog: either
    number reaching the stricter edge is enough.

    Args:
        systolic: Systolic pressure in mmHg.
        diastolic: Diastolic pressure in mmHg.
        age: Completed years, or None for the under-40 band.

    Returns:
        ``high``, ``low``, ``elevated`` or ``normal``.
    """
    bands = bands_for_age(age)
    if systolic >= bands["high_systolic"] or diastolic >= bands["high_diastolic"]:
        return "high"
    if systolic < bands["low_systolic"] or diastolic < bands["low_diastolic"]:
        return "low"
    if systolic >= bands["elevated_systolic"] or diastolic >= bands["elevated_diastolic"]:
        return "elevated"
    return "normal"
