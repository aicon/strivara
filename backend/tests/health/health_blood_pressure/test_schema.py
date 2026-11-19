from datetime import UTC, datetime

import modules.health.health_blood_pressure.schema as bp_schema


def test_whole_number_weight_is_accepted():
    """A JSON integer weight is a valid kilogram value."""
    reading = bp_schema.HealthBloodPressureCreate.model_validate(
        {
            "measured_at": datetime(2026, 11, 19, 12, 0, tzinfo=UTC).isoformat(),
            "systolic": 135,
            "diastolic": 87,
            "pulse": 72,
            "weight_kg": 75,
            "arrhythmia": False,
            "source": "omrolog",
            "external_id": "6f1c0a2e-1b2c-4d5e-8f90-aabbccddeeff",
        }
    )

    assert reading.weight_kg == 75.0
    assert reading.external_id == "6f1c0a2e-1b2c-4d5e-8f90-aabbccddeeff"
    assert reading.source == "omrolog"
