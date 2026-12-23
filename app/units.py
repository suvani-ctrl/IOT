"""Procedural unit normalization helpers (no magic, easy to unit-test).

Why normalize BEFORE idempotency and range checks?
  1. Idempotency (E2E-03): Two retries of the same event might arrive as
     `1.0 kV` and `1000 V`. Normalizing first produces `1000.0 V` for both,
     so the retry is correctly treated as an idempotent duplicate instead
     of a false conflict!
  2. Range checks (E2E-07): Checking `voltage < 0` or `temp < -273.15 C`
     only makes sense once values share a single canonical unit.
"""

from __future__ import annotations

# Canonical unit for each recognized physical family (lowercase lookup -> display unit).
_CANONICAL_UNITS = {
    # Voltage -> V
    "v": "V",
    "mv": "V",
    "kv": "V",
    # Temperature -> C
    "c": "C",
    "f": "C",
    "k": "C",
    # Current -> A
    "a": "A",
    "ma": "A",
    "ka": "A",
    # Power -> W
    "w": "W",
    "kw": "W",
    "mw": "W",
}

# Round normalized floats to 6 decimal places to eliminate binary float noise
# (for example, (68 - 32) * 5/9 == 20.000000, not 19.999999999999996).
ROUND_DIGITS = 6


def normalize_unit(value: float, unit: str) -> tuple[float, str]:
    """Convert `(value, unit)` into the platform's canonical `(value, unit)`.

    Examples:
      normalize_unit(1.0, "kV")   -> (1000.0, "V")
      normalize_unit(500, "mV")   -> (0.5, "V")
      normalize_unit(68, "F")     -> (20.0, "C")
      normalize_unit(273.15, "K") -> (0.0, "C")

    Raises:
      ValueError: if `unit` is empty or not recognized.
    """
    if not isinstance(unit, str) or not unit.strip():
        raise ValueError("Unit must be a non-empty string.")

    key = unit.strip().lower()
    if key not in _CANONICAL_UNITS:
        raise ValueError(f"Unsupported unit: {unit!r}")

    canonical = _CANONICAL_UNITS[key]

    # Voltage family -> Volts (V)
    if key == "v":
        converted = float(value)
    elif key == "kv":
        converted = float(value) * 1000.0
    elif key == "mv":
        converted = float(value) / 1000.0

    # Temperature family -> Celsius (C)
    elif key == "c":
        converted = float(value)
    elif key == "f":
        converted = (float(value) - 32.0) * (5.0 / 9.0)
    elif key == "k":
        converted = float(value) - 273.15

    # Current family -> Amps (A)
    elif key == "a":
        converted = float(value)
    elif key == "ma":
        converted = float(value) / 1000.0
    elif key == "ka":
        converted = float(value) * 1000.0

    # Power family -> Watts (W)
    elif key == "w":
        converted = float(value)
    elif key == "kw":
        converted = float(value) * 1000.0
    elif key == "mw":
        converted = float(value) * 1_000_000.0
    else:
        raise ValueError(f"Unsupported unit: {unit!r}")

    return round(converted, ROUND_DIGITS), canonical


def convert_unit(value: float, from_unit: str, to_unit: str) -> float:
    """Convert `value` directly between two compatible units (e.g. V <-> kV, C <-> F)."""
    base_value, base_unit = normalize_unit(value, from_unit)
    target_key = to_unit.strip().lower()
    if target_key not in _CANONICAL_UNITS:
        raise ValueError(f"Unsupported target unit: {to_unit!r}")
    if _CANONICAL_UNITS[target_key] != base_unit:
        raise ValueError(f"Incompatible units: cannot convert {from_unit!r} to {to_unit!r}")

    if target_key in ("v", "c", "a", "w"):
        out = base_value
    elif target_key in ("kv", "ka", "kw"):
        out = base_value / 1000.0
    elif target_key in ("mv", "ma"):
        out = base_value * 1000.0
    elif target_key == "mw":
        out = base_value / 1_000_000.0
    elif target_key == "f":
        out = (base_value * 9.0 / 5.0) + 32.0
    elif target_key == "k":
        out = base_value + 273.15
    else:
        raise ValueError(f"Unsupported target unit: {to_unit!r}")

    return round(out, ROUND_DIGITS)


def supported_units() -> list[str]:
    """Return sorted list of supported unit symbols for docs/tests."""
    return ["A", "C", "F", "K", "V", "W", "kA", "kV", "kW", "mA", "mV", "MW"]
