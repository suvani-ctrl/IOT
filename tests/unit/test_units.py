"""Pure unit tests for unit normalization (`app/units.py`).

No server, no database, no network — runs in milliseconds.
"""

import pytest

from app.units import convert_unit, normalize_unit


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw_value", "raw_unit", "expected_value", "expected_unit"),
    [
        (230, "V", 230.0, "V"),
        (1.0, "kV", 1000.0, "V"),
        (0.24, "kv", 240.0, "V"),
        (500, "mV", 0.5, "V"),
        (20, "C", 20.0, "C"),
        (68, "F", 20.0, "C"),
        (32, "f", 0.0, "C"),
        (212, "F", 100.0, "C"),
        (273.15, "K", 0.0, "C"),
        (1500, "mA", 1.5, "A"),
        (2.5, "kW", 2500.0, "W"),
    ],
)
def test_normalize_unit_conversions(raw_value, raw_unit, expected_value, expected_unit):
    value, unit = normalize_unit(raw_value, raw_unit)
    assert value == pytest.approx(expected_value)
    assert unit == expected_unit


@pytest.mark.unit
def test_convert_unit_bidirectional_roundtrip():
    assert convert_unit(1000.0, "V", "kV") == 1.0
    assert convert_unit(1.0, "kV", "V") == 1000.0
    assert convert_unit(20.0, "C", "F") == 68.0
    assert convert_unit(68.0, "F", "C") == 20.0


@pytest.mark.unit
def test_normalize_unit_rejects_unknown_or_empty_unit():
    with pytest.raises(ValueError, match="Unsupported unit"):
        normalize_unit(10, "PSI")

    with pytest.raises(ValueError, match="non-empty"):
        normalize_unit(10, "   ")


@pytest.mark.unit
def test_convert_unit_rejects_incompatible_families():
    with pytest.raises(ValueError, match="Incompatible units"):
        convert_unit(10, "V", "C")
