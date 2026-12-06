# SPDX-License-Identifier: GPL-3.0-only
"""Excel Engineering CONVERT unit-conversion worksheet function (Phase 5, Worker 5D)."""

import math
from typing import NamedTuple

from .coercion import scalar_text, to_number
from .errors import FormulaError
from .registry import register_function

_ENG_CATEGORY = "Engineering"

# Exact physical / international defining constants
_LBM_G = 453.59237                  # International avoirdupois pound in grams
_G0 = 9.80665                       # Standard gravity in m/s^2
_INCH_M = 0.0254                    # International inch in meters
_FOOT_M = 0.3048                    # International foot in meters (12 * 0.0254)
_YARD_M = 0.9144                    # International yard in meters (3 * 0.3048)
_MILE_M = 1609.344                  # International statute mile in meters (5280 * 0.3048)
_SURVEY_FOOT_M = 1200.0 / 3937.0    # U.S. survey foot in meters
_LY_M = 9460730472580800.0          # IAU light-year (299792458 * 365.25 * 86400)
_AU_M = 149597870700.0              # IAU astronomical unit in meters
_PARSEC_M = (648000.0 / math.pi) * _AU_M
_LBF_N = (_LBM_G / 1000.0) * _G0    # Pound-force in Newtons
_US_GAL_M3 = 231.0 * (_INCH_M ** 3) # U.S. liquid gallon in m^3 (0.003785411784)
_UK_GAL_M3 = 0.00454609             # Imperial gallon in m^3 (4.54609 L)


class _UnitDef(NamedTuple):
    group: str
    factor: float          # Multiplier to group canonical base unit (ignored for temperature)
    si_power: int = 0      # 0 = no SI prefixes; 1 = linear; 2 = squared; 3 = cubed
    binary: bool = False   # True for IEC binary prefixes (Yi..ki)
    temp_kind: str = ""    # Canonical scale for temperature ("C", "F", "K", "Rank", "Reau")


# All 21 Excel SI decimal prefixes (case-sensitive).
# Note: both "da" and Excel's legacy 1-char "e" represent deka (10^1).
_SI_PREFIXES_2: dict[str, float] = {
    "da": 1e1,
}

_SI_PREFIXES_1: dict[str, float] = {
    "Y": 1e24,
    "Z": 1e21,
    "E": 1e18,
    "P": 1e15,
    "T": 1e12,
    "G": 1e9,
    "M": 1e6,
    "k": 1e3,
    "h": 1e2,
    "e": 1e1,
    "d": 1e-1,
    "c": 1e-2,
    "m": 1e-3,
    "u": 1e-6,
    "n": 1e-9,
    "p": 1e-12,
    "f": 1e-15,
    "a": 1e-18,
    "z": 1e-21,
    "y": 1e-24,
}

# All 8 Excel IEC binary prefixes (case-sensitive; bit/byte only).
_BINARY_PREFIXES: dict[str, float] = {
    "Yi": float(1 << 80),
    "Zi": float(1 << 70),
    "Ei": float(1 << 60),
    "Pi": float(1 << 50),
    "Ti": float(1 << 40),
    "Gi": float(1 << 30),
    "Mi": float(1 << 20),
    "ki": float(1 << 10),
}

# Full Excel CONVERT unit table across all 13 measurement groups (case-sensitive).
_UNITS: dict[str, _UnitDef] = {
    # 1. Weight and mass (base: g)
    "g": _UnitDef("mass", 1.0, si_power=1),
    "sg": _UnitDef("mass", _LBM_G * _G0 / _FOOT_M),
    "lbm": _UnitDef("mass", _LBM_G),
    "u": _UnitDef("mass", 1.66053886e-24, si_power=1),
    "ozm": _UnitDef("mass", _LBM_G / 16.0),
    "grain": _UnitDef("mass", _LBM_G / 7000.0),
    "cwt": _UnitDef("mass", 100.0 * _LBM_G),
    "shweight": _UnitDef("mass", 100.0 * _LBM_G),
    "uk_cwt": _UnitDef("mass", 112.0 * _LBM_G),
    "lcwt": _UnitDef("mass", 112.0 * _LBM_G),
    "hweight": _UnitDef("mass", 112.0 * _LBM_G),
    "stone": _UnitDef("mass", 14.0 * _LBM_G),
    "ton": _UnitDef("mass", 2000.0 * _LBM_G),
    "uk_ton": _UnitDef("mass", 2240.0 * _LBM_G),
    "LTON": _UnitDef("mass", 2240.0 * _LBM_G),
    "brton": _UnitDef("mass", 2240.0 * _LBM_G),

    # 2. Distance (base: m)
    "m": _UnitDef("distance", 1.0, si_power=1),
    "mi": _UnitDef("distance", _MILE_M),
    "Nmi": _UnitDef("distance", 1852.0),
    "in": _UnitDef("distance", _INCH_M),
    "ft": _UnitDef("distance", _FOOT_M),
    "yd": _UnitDef("distance", _YARD_M),
    "ang": _UnitDef("distance", 1e-10, si_power=1),
    "ell": _UnitDef("distance", 45.0 * _INCH_M),
    "ly": _UnitDef("distance", _LY_M, si_power=1),
    "parsec": _UnitDef("distance", _PARSEC_M, si_power=1),
    "pc": _UnitDef("distance", _PARSEC_M, si_power=1),
    "Picapt": _UnitDef("distance", _INCH_M / 72.0),
    "Pica": _UnitDef("distance", _INCH_M / 72.0),
    "pica": _UnitDef("distance", _INCH_M / 6.0),
    "survey_mi": _UnitDef("distance", 5280.0 * _SURVEY_FOOT_M),

    # 3. Time (base: sec)
    "sec": _UnitDef("time", 1.0, si_power=1),
    "s": _UnitDef("time", 1.0, si_power=1),
    "mn": _UnitDef("time", 60.0),
    "min": _UnitDef("time", 60.0),
    "hr": _UnitDef("time", 3600.0),
    "day": _UnitDef("time", 86400.0),
    "d": _UnitDef("time", 86400.0),
    "yr": _UnitDef("time", 365.25 * 86400.0),

    # 4. Pressure (base: Pa)
    "Pa": _UnitDef("pressure", 1.0, si_power=1),
    "p": _UnitDef("pressure", 1.0, si_power=1),
    "atm": _UnitDef("pressure", 101325.0, si_power=1),
    "at": _UnitDef("pressure", 101325.0, si_power=1),
    "mmHg": _UnitDef("pressure", 101325.0 / 760.0),
    "Torr": _UnitDef("pressure", 101325.0 / 760.0, si_power=1),
    "PSI": _UnitDef("pressure", _LBF_N / (_INCH_M ** 2)),

    # 5. Force (base: N)
    "N": _UnitDef("force", 1.0, si_power=1),
    "dyn": _UnitDef("force", 1e-5, si_power=1),
    "dy": _UnitDef("force", 1e-5, si_power=1),
    "lbf": _UnitDef("force", _LBF_N),
    "pond": _UnitDef("force", 0.001 * _G0, si_power=1),

    # 6. Energy (base: J)
    "J": _UnitDef("energy", 1.0, si_power=1),
    "e": _UnitDef("energy", 1e-7, si_power=1),
    "c": _UnitDef("energy", 4.184, si_power=1),
    "cal": _UnitDef("energy", 4.1868, si_power=1),
    "eV": _UnitDef("energy", 1.602176634e-19, si_power=1),
    "ev": _UnitDef("energy", 1.602176634e-19, si_power=1),
    "HPh": _UnitDef("energy", 550.0 * _LBF_N * _FOOT_M * 3600.0),
    "hh": _UnitDef("energy", 550.0 * _LBF_N * _FOOT_M * 3600.0),
    "Wh": _UnitDef("energy", 3600.0, si_power=1),
    "wh": _UnitDef("energy", 3600.0, si_power=1),
    "flb": _UnitDef("energy", _LBF_N * _FOOT_M),
    "BTU": _UnitDef("energy", 4.1868 * _LBM_G * 5.0 / 9.0),
    "btu": _UnitDef("energy", 4.1868 * _LBM_G * 5.0 / 9.0),

    # 7. Power (base: W)
    "W": _UnitDef("power", 1.0, si_power=1),
    "w": _UnitDef("power", 1.0, si_power=1),
    "HP": _UnitDef("power", 550.0 * _LBF_N * _FOOT_M),
    "h": _UnitDef("power", 550.0 * _LBF_N * _FOOT_M),
    "PS": _UnitDef("power", 75.0 * _G0),

    # 8. Magnetism (base: T)
    "T": _UnitDef("magnetism", 1.0, si_power=1),
    "ga": _UnitDef("magnetism", 1e-4, si_power=1),

    # 9. Temperature (affine via Kelvin)
    "C": _UnitDef("temperature", 1.0, temp_kind="C"),
    "cel": _UnitDef("temperature", 1.0, temp_kind="C"),
    "F": _UnitDef("temperature", 1.0, temp_kind="F"),
    "fah": _UnitDef("temperature", 1.0, temp_kind="F"),
    "K": _UnitDef("temperature", 1.0, si_power=1, temp_kind="K"),
    "kel": _UnitDef("temperature", 1.0, si_power=1, temp_kind="K"),
    "Rank": _UnitDef("temperature", 1.0, temp_kind="Rank"),
    "Reau": _UnitDef("temperature", 1.0, temp_kind="Reau"),

    # 10. Volume / liquid measure (base: m3)
    "m3": _UnitDef("volume", 1.0, si_power=3),
    "l": _UnitDef("volume", 1e-3, si_power=1),
    "L": _UnitDef("volume", 1e-3, si_power=1),
    "lt": _UnitDef("volume", 1e-3, si_power=1),
    "in3": _UnitDef("volume", _INCH_M ** 3),
    "ft3": _UnitDef("volume", _FOOT_M ** 3),
    "yd3": _UnitDef("volume", _YARD_M ** 3),
    "mi3": _UnitDef("volume", _MILE_M ** 3),
    "Nmi3": _UnitDef("volume", 1852.0 ** 3),
    "ang3": _UnitDef("volume", 1e-30, si_power=3),
    "ly3": _UnitDef("volume", _LY_M ** 3, si_power=3),
    "Picapt3": _UnitDef("volume", (_INCH_M / 72.0) ** 3),
    "Pica3": _UnitDef("volume", (_INCH_M / 72.0) ** 3),
    "gal": _UnitDef("volume", _US_GAL_M3),
    "qt": _UnitDef("volume", _US_GAL_M3 / 4.0),
    "pt": _UnitDef("volume", _US_GAL_M3 / 8.0),
    "us_pt": _UnitDef("volume", _US_GAL_M3 / 8.0),
    "cup": _UnitDef("volume", _US_GAL_M3 / 16.0),
    "oz": _UnitDef("volume", _US_GAL_M3 / 128.0),
    "tbs": _UnitDef("volume", _US_GAL_M3 / 256.0),
    "tsp": _UnitDef("volume", _US_GAL_M3 / 768.0),
    "tspm": _UnitDef("volume", 5e-6),
    "barrel": _UnitDef("volume", 42.0 * _US_GAL_M3),
    "bushel": _UnitDef("volume", 2150.42 * (_INCH_M ** 3)),
    "uk_gal": _UnitDef("volume", _UK_GAL_M3),
    "uk_qt": _UnitDef("volume", _UK_GAL_M3 / 4.0),
    "uk_pt": _UnitDef("volume", _UK_GAL_M3 / 8.0),
    "GRT": _UnitDef("volume", 100.0 * (_FOOT_M ** 3)),
    "regton": _UnitDef("volume", 100.0 * (_FOOT_M ** 3)),
    "MTON": _UnitDef("volume", 40.0 * (_FOOT_M ** 3)),

    # 11. Area (base: m2)
    "m2": _UnitDef("area", 1.0, si_power=2),
    "ar": _UnitDef("area", 100.0, si_power=1),
    "ha": _UnitDef("area", 10000.0),
    "in2": _UnitDef("area", _INCH_M ** 2),
    "ft2": _UnitDef("area", _FOOT_M ** 2),
    "yd2": _UnitDef("area", _YARD_M ** 2),
    "mi2": _UnitDef("area", _MILE_M ** 2),
    "Nmi2": _UnitDef("area", 1852.0 ** 2),
    "ang2": _UnitDef("area", 1e-20, si_power=2),
    "ly2": _UnitDef("area", _LY_M ** 2, si_power=2),
    "Picapt2": _UnitDef("area", (_INCH_M / 72.0) ** 2),
    "Pica2": _UnitDef("area", (_INCH_M / 72.0) ** 2),
    "uk_acre": _UnitDef("area", 43560.0 * (_FOOT_M ** 2)),
    "us_acre": _UnitDef("area", 43560.0 * (_SURVEY_FOOT_M ** 2)),
    "Morgen": _UnitDef("area", 2500.0),

    # 12. Information (base: bit)
    "bit": _UnitDef("information", 1.0, si_power=1, binary=True),
    "byte": _UnitDef("information", 8.0, si_power=1, binary=True),

    # 13. Speed (base: m/s)
    "m/s": _UnitDef("speed", 1.0, si_power=1),
    "m/sec": _UnitDef("speed", 1.0, si_power=1),
    "m/h": _UnitDef("speed", 1.0 / 3600.0, si_power=1),
    "m/hr": _UnitDef("speed", 1.0 / 3600.0, si_power=1),
    "mph": _UnitDef("speed", _MILE_M / 3600.0),
    "kn": _UnitDef("speed", 1852.0 / 3600.0),
    "admkn": _UnitDef("speed", 6080.0 * _FOOT_M / 3600.0),
}


def resolve_unit(code: str) -> tuple[_UnitDef, float]:
    """Resolve a case-sensitive Excel CONVERT unit string to (UnitDef, prefix_scale)."""
    direct = _UNITS.get(code)
    if direct is not None:
        return direct, 1.0
    if len(code) > 2:
        p2 = code[:2]
        rest2 = code[2:]
        bin_scale = _BINARY_PREFIXES.get(p2)
        if bin_scale is not None:
            base = _UNITS.get(rest2)
            if base is not None and base.binary:
                return base, bin_scale
        si2_scale = _SI_PREFIXES_2.get(p2)
        if si2_scale is not None:
            base = _UNITS.get(rest2)
            if base is not None and base.si_power > 0:
                return base, si2_scale ** base.si_power
    if len(code) > 1:
        p1 = code[0]
        rest1 = code[1:]
        si1_scale = _SI_PREFIXES_1.get(p1)
        if si1_scale is not None:
            base = _UNITS.get(rest1)
            if base is not None and base.si_power > 0:
                return base, si1_scale ** base.si_power
    raise FormulaError("#N/A", f"Unknown CONVERT unit: {code!r}")


def _convert_temperature(value: float, from_kind: str, from_scale: float, to_kind: str, to_scale: float) -> float:
    if from_kind == to_kind:
        if from_scale == to_scale:
            return value
        return value * (from_scale / to_scale)
    # Direct affine pairs without 273.15 round-trip cancellation
    if from_kind == "C" and to_kind == "F":
        return value * 1.8 + 32.0
    if from_kind == "F" and to_kind == "C":
        return (value - 32.0) * (5.0 / 9.0)
    if from_kind == "C" and to_kind == "Reau":
        return value * 0.8
    if from_kind == "Reau" and to_kind == "C":
        return value * 1.25
    if from_kind == "F" and to_kind == "Rank":
        return value + 459.67
    if from_kind == "Rank" and to_kind == "F":
        return value - 459.67
    if from_kind == "K" and to_kind == "Rank":
        return (value * from_scale) * 1.8
    if from_kind == "Rank" and to_kind == "K":
        return (value * (5.0 / 9.0)) / to_scale
    # General path through Kelvin
    if from_kind == "K":
        kelvin = value * from_scale
    elif from_kind == "C":
        kelvin = value + 273.15
    elif from_kind == "F":
        kelvin = (value - 32.0) * (5.0 / 9.0) + 273.15
    elif from_kind == "Rank":
        kelvin = value * (5.0 / 9.0)
    elif from_kind == "Reau":
        kelvin = value * 1.25 + 273.15
    else:
        raise FormulaError("#N/A", f"Unsupported temperature scale: {from_kind!r}")

    if to_kind == "K":
        return kelvin / to_scale
    if to_kind == "C":
        return kelvin - 273.15
    if to_kind == "F":
        return (kelvin - 273.15) * 1.8 + 32.0
    if to_kind == "Rank":
        return kelvin * 1.8
    if to_kind == "Reau":
        return (kelvin - 273.15) * 0.8
    raise FormulaError("#N/A", f"Unsupported temperature scale: {to_kind!r}")


@register_function(
    "CONVERT",
    min_args=3,
    max_args=3,
    signature="CONVERT(number, from_unit, to_unit)",
    summary="Convert a number from one measurement system to another across all 13 Excel unit categories.",
    rules=(
        "Converts number from from_unit to to_unit using case-sensitive Excel unit abbreviations "
        "across weight/mass, distance, time, pressure, force, energy, power, magnetism, temperature, "
        "volume, area, information, and speed, including SI decimal prefixes (Y..y, da/e) and IEC binary "
        "prefixes (Yi..ki) on bit/byte. Unknown or incompatible units return #N/A; Booleans or non-numeric "
        "values for number return #VALUE!; overflow returns #NUM!. Errors propagate."
    ),
    category=_ENG_CATEGORY,
    example=('=CONVERT(1,"lbm","g")', 453.59237),
)
def fn_convert(calc, args, sheet):
    raw_num = calc.scalar_value(args[0], sheet)
    if type(raw_num) is bool:
        raise FormulaError("#VALUE!", "CONVERT number argument cannot be Boolean")
    number = to_number(raw_num, allow_text=True)

    raw_from = calc.scalar_value(args[1], sheet)
    if type(raw_from) is bool:
        raise FormulaError("#N/A", "Unknown CONVERT unit")
    from_code = scalar_text(raw_from)
    calc.text_work(from_code)

    raw_to = calc.scalar_value(args[2], sheet)
    if type(raw_to) is bool:
        raise FormulaError("#N/A", "Unknown CONVERT unit")
    to_code = scalar_text(raw_to)
    calc.text_work(to_code)

    from_unit, from_scale = resolve_unit(from_code)
    to_unit, to_scale = resolve_unit(to_code)
    if from_unit.group != to_unit.group:
        raise FormulaError(
            "#N/A",
            f"Incompatible CONVERT unit groups: {from_code!r} ({from_unit.group}) to {to_code!r} ({to_unit.group})",
        )

    if from_unit.group == "temperature":
        result = _convert_temperature(number, from_unit.temp_kind, from_scale, to_unit.temp_kind, to_scale)
    elif from_unit.factor == to_unit.factor and from_scale == to_scale:
        result = number
    else:
        ratio_base = 1.0 if from_unit.factor == to_unit.factor else (from_unit.factor / to_unit.factor)
        ratio_scale = 1.0 if from_scale == to_scale else (from_scale / to_scale)
        result = number * ratio_base * ratio_scale

    if not math.isfinite(result):
        raise FormulaError("#NUM!", "CONVERT result exceeds the finite numeric range")
    return 0.0 if result == 0.0 else float(result)
