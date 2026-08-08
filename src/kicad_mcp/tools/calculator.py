"""
kicad_calculator router — pure-math PCB calculators (no KiCad instance needed).

These tools implement the same calculations as KiCad's built-in PCB Calculator,
running instantly with zero dependencies on a running KiCad.

Operations: track_width, via_size, rf_attenuator, transmission_line, regulator,
electrical_spacing, color_code, e_series, board_class.
"""

from __future__ import annotations

import math
from typing import Literal

from ..framework import error, ok, router

# ---------------------------------------------------------------------------
# IPC-2221 Track Width Calculator
# ---------------------------------------------------------------------------

# IPC-2221 constants
# Area = (I / (k * dT^b))^(1/c)
# For external layers: k=0.048, b=0.44, c=0.725
# For internal layers: k=0.024, b=0.44, c=0.725


def _calc_track_width(current: float, temp_rise: float, layer: str,
                      copper_thickness_um: float = 35) -> dict:
    """Calculate track width from current and temperature rise (IPC-2221)."""
    k = 0.048 if layer == "external" else 0.024
    b = 0.44
    c = 0.725

    if temp_rise <= 0:
        return {"error": "Temperature rise must be positive"}

    # Cross-sectional area in mil^2
    area_mils2 = (current / (k * (temp_rise**b))) ** (1 / c)

    # Convert to width: area = width * thickness.
    copper_thickness_mils = copper_thickness_um / 25.4  # um -> mils
    copper_thickness_oz = copper_thickness_um / 35.0

    width_mils = area_mils2 / copper_thickness_mils
    width_mm = width_mils * 0.0254
    width_mil = width_mils

    # Also calculate resistance
    # R = rho * L / A, rho_Cu = 1.7e-8 ohm*m
    area_mm2 = area_mils2 * 0.00064516  # mil^2 to mm^2
    area_m2 = area_mm2 * 1e-6

    return {
        "cross_section_area_mils2": round(area_mils2, 2),
        "cross_section_area_mm2": round(area_mm2, 6),
        "track_width_mils": round(width_mil, 2),
        "track_width_mm": round(width_mm, 4),
        "copper_thickness_oz": round(copper_thickness_oz, 2),
        "copper_thickness_um": copper_thickness_um,
        "resistance_per_meter_ohm": round(1.7e-8 / area_m2, 6) if area_m2 > 0 else None,
    }


def _calc_track_current(width_mm: float, temp_rise: float, layer: str, copper_thickness_um: float = 35) -> dict:
    """Calculate current capacity from track width (IPC-2221, inverse of track_width)."""
    if temp_rise <= 0:
        return {"error": "Temperature rise must be positive"}
    if width_mm <= 0:
        return {"error": "Track width must be positive"}

    k = 0.048 if layer == "external" else 0.024
    b = 0.44
    c = 0.725

    width_mils = width_mm / 0.0254
    thickness_mils = copper_thickness_um / 25.4
    area_mils2 = width_mils * thickness_mils

    current = k * (temp_rise**b) * (area_mils2**c)

    return {
        "max_current_a": round(current, 3),
        "track_width_mm": width_mm,
        "copper_thickness_um": copper_thickness_um,
        "copper_thickness_oz": round(copper_thickness_um / 35.0, 2),
        "temp_rise_c": temp_rise,
        "layer": layer,
        "cross_section_area_mils2": round(area_mils2, 2),
        "cross_section_area_mm2": round(area_mils2 * 0.00064516, 6),
    }


# ---------------------------------------------------------------------------
# Via Size Calculator
# ---------------------------------------------------------------------------


def _calc_via_resistance(diameter_mm: float, length_mm: float, plating_thickness_um: float = 25) -> dict:
    """Calculate via electrical resistance and thermal properties."""
    d = diameter_mm / 1000  # to meters
    t = plating_thickness_um / 1e6  # to meters
    l = length_mm / 1000  # to meters

    # Cross-sectional area of copper barrel
    r_outer = d / 2
    r_inner = r_outer - t
    if r_inner <= 0:
        return {"error": "Plating thickness exceeds via radius"}
    area = math.pi * (r_outer**2 - r_inner**2)

    # Resistance: R = rho * L / A
    rho = 1.7e-8  # copper resistivity ohm*m
    resistance = rho * l / area

    # Thermal resistance (approximate): Rth = 1 / (k * pi * d * L) for copper barrel
    k_cu = 400  # W/(m*K) thermal conductivity of copper
    # Simplified thermal resistance
    r_thermal = 1 / (k_cu * math.pi * d * l) if (d * l) > 0 else None

    # Current capacity (very rough estimate using IPC-2221 equivalent)
    # Treat via barrel as a trace of equivalent cross-section
    area_mils2 = area * 1e6 / 0.00064516  # m^2 to mil^2
    k_ipc = 0.048
    b_ipc = 0.44
    c_ipc = 0.725
    temp_rise_10c = k_ipc * (10**b_ipc) * (area_mils2**c_ipc)

    return {
        "via_diameter_mm": diameter_mm,
        "via_length_mm": length_mm,
        "plating_thickness_um": plating_thickness_um,
        "copper_area_mm2": round(area * 1e6, 6),
        "resistance_ohm": round(resistance, 6),
        "resistance_mohm": round(resistance * 1000, 4),
        "thermal_resistance_c_per_w": round(r_thermal, 2) if r_thermal else None,
        "est_current_10c_rise_a": round(temp_rise_10c, 2),
    }


# ---------------------------------------------------------------------------
# RF Attenuator Calculator
# ---------------------------------------------------------------------------


def _calc_rf_attenuator(attenuator_type: str, attenuation_db: float, impedance: float = 50) -> dict:
    """Calculate resistor values for RF attenuators."""
    if attenuation_db <= 0:
        return {"error": "Attenuation must be positive"}

    L = 10 ** (attenuation_db / 20)  # voltage ratio
    K = 10 ** (attenuation_db / 10)  # power ratio
    Z = impedance

    if attenuator_type == "pi":
        # PI attenuator
        R1 = Z * (L + 1) / (L - 1)
        R2 = Z * (L - 1) / 2
        return {
            "type": "PI",
            "R_shunt_in_ohm": round(R1, 2),
            "R_series_ohm": round(R2, 2),
            "R_shunt_out_ohm": round(R1, 2),
            "attenuation_db": attenuation_db,
            "impedance_ohm": impedance,
        }
    elif attenuator_type == "tee":
        # Tee attenuator
        R1 = Z * (L - 1) / (L + 1)
        R2 = Z * 2 * L / (L**2 - 1)
        return {
            "type": "Tee",
            "R_series_in_ohm": round(R1, 2),
            "R_shunt_ohm": round(R2, 2),
            "R_series_out_ohm": round(R1, 2),
            "attenuation_db": attenuation_db,
            "impedance_ohm": impedance,
        }
    elif attenuator_type == "bridged_tee":
        R1 = Z * (L - 1) / (L + 1)
        R2 = Z * (L + 1) / (L - 1)
        return {
            "type": "Bridged Tee",
            "R_series_ohm": round(Z, 2),
            "R_shunt_ohm": round(R1, 2),
            "R_bridge_ohm": round(R2, 2),
            "attenuation_db": attenuation_db,
            "impedance_ohm": impedance,
        }
    elif attenuator_type == "resistive_splitter":
        R = Z / 3
        return {
            "type": "Resistive Splitter",
            "R_each_ohm": round(R, 2),
            "attenuation_db": round(20 * math.log10(2), 2),  # ~6.02 dB
            "impedance_ohm": impedance,
        }
    return {"error": f"Unknown attenuator type: {attenuator_type}"}


# ---------------------------------------------------------------------------
# Transmission Line Calculator
# ---------------------------------------------------------------------------


def _calc_microstrip(width_mm: float, height_mm: float, thickness_um: float = 35, er: float = 4.5) -> dict:
    """Calculate microstrip impedance (Hammerstad-Jensen / IPC-2141)."""
    w = width_mm
    h = height_mm
    t = thickness_um / 1000  # to mm

    # Normalize
    u = w / h
    # Effective width correction for finite thickness
    if u < 1.0 / (2 * math.pi):
        delta_w = (t / math.pi) * (1 + math.log(2 * h / t))
    else:
        delta_w = (t / math.pi) * (1 + math.log(4 * math.pi * w / t))
    u_corr = (w + delta_w) / h if (w + delta_w) > 0 else u

    # Effective dielectric constant (Hammerstad-Jensen)
    if u_corr < 1:
        ee = (er + 1) / 2 + (er - 1) / 2 * (
            1 / math.sqrt(1 + 12 * u_corr) + 0.04 * (1 - u_corr) ** 2
        )
    else:
        ee = (er + 1) / 2 + (er - 1) / 2 / math.sqrt(1 + 12 * u_corr)

    # Characteristic impedance (IPC-2141 simplified)
    if u_corr < 1:
        z0 = 60 / math.sqrt(ee) * math.log(8 / u_corr + u_corr / 4)
    else:
        z0 = 377 / (math.sqrt(ee) * (u_corr + 1.393 + 0.667 * math.log(u_corr + 1.444)))

    return {
        "type": "Microstrip",
        "impedance_ohm": round(z0, 2),
        "effective_er": round(ee, 3),
        "width_mm": width_mm,
        "height_mm": height_mm,
        "thickness_um": thickness_um,
        "substrate_er": er,
    }


def _calc_stripline(width_mm: float, height_mm: float, er: float = 4.5) -> dict:
    """Calculate stripline impedance."""
    w = width_mm
    h = height_mm
    b = h  # total dielectric thickness between ground planes
    u = w / (b - 0)  # simplified

    # IPC-2141 stripline
    if w < 0.35 * b:
        z0 = 60 / math.sqrt(er) * math.log(4 * b / (math.pi * (0.5 * w + 0.7 * 0.035)))
    else:
        z0 = 94.15 / math.sqrt(er) / (w / b + 1.393 + 0.667 * math.log(w / b + 1.444))

    return {
        "type": "Stripline",
        "impedance_ohm": round(z0, 2),
        "effective_er": round(er, 3),
        "width_mm": width_mm,
        "height_mm": height_mm,
        "substrate_er": er,
    }


def _calc_coaxial(inner_diameter_mm: float, outer_diameter_mm: float, er: float = 2.1) -> dict:
    """Calculate coaxial cable impedance."""
    D = outer_diameter_mm
    d = inner_diameter_mm
    if d <= 0 or D <= d:
        return {"error": "Outer diameter must be greater than inner diameter"}

    z0 = 138 / math.sqrt(er) * math.log10(D / d)

    return {
        "type": "Coaxial",
        "impedance_ohm": round(z0, 2),
        "effective_er": round(er, 3),
        "inner_diameter_mm": inner_diameter_mm,
        "outer_diameter_mm": outer_diameter_mm,
        "dielectric_er": er,
    }


# ---------------------------------------------------------------------------
# Voltage Regulator Calculator
# ---------------------------------------------------------------------------


def _calc_regulator(vref: float, r1: float | None = None, r2: float | None = None, vout: float | None = None,
                    iadj: float = 0) -> dict:
    """Calculate voltage regulator resistor values."""
    if vout is not None and r2 is not None and r1 is None:
        # Calculate R1 from Vout and R2
        if iadj > 0:
            # 3-terminal type: Vout = Vref * (1 + R1/R2) + Iadj * R1
            r1 = (vout - vref) / (vref / r2 + iadj)
        else:
            # Standard: Vout = Vref * (1 + R1/R2)
            r1 = (vout / vref - 1) * r2
        return {"mode": "calculate_r1", "R1_ohm": round(r1, 2), "R2_ohm": r2, "Vout": vout, "Vref": vref}
    elif vout is not None and r1 is not None and r2 is None:
        # Calculate R2 from Vout and R1
        r2 = r1 / (vout / vref - 1)
        return {"mode": "calculate_r2", "R1_ohm": r1, "R2_ohm": round(r2, 2), "Vout": vout, "Vref": vref}
    elif r1 is not None and r2 is not None and vout is None:
        # Calculate Vout from R1 and R2
        vout = vref * (1 + r1 / r2) + iadj * r1
        return {"mode": "calculate_vout", "R1_ohm": r1, "R2_ohm": r2, "Vout": round(vout, 4), "Vref": vref}
    return {"error": "Provide two of: r1, r2, vout (with vref)"}


# ---------------------------------------------------------------------------
# Resistor Color Code
# ---------------------------------------------------------------------------

_COLOR_MAP = {
    "black": (0, None, 1),
    "brown": (1, 1, 10),
    "red": (2, 2, 100),
    "orange": (3, None, 1000),
    "yellow": (4, None, 10000),
    "green": (5, 0.5, 100000),
    "blue": (6, 0.25, 1000000),
    "violet": (7, 0.1, 10000000),
    "gray": (8, 0.05, 100000000),
    "white": (9, None, 1000000000),
    "gold": (None, 5, 0.1),
    "silver": (None, 10, 0.01),
}


def _color_code_to_value(bands: list[str]) -> dict:
    """Convert resistor color bands to value.

    Band schemes:
      3-band: [d1, d2, multiplier]
      4-band: [d1, d2, multiplier, tolerance]
      5-band: [d1, d2, d3, multiplier, tolerance]
    """
    if len(bands) < 3:
        return {"error": "Need at least 3 color bands"}
    for b in bands:
        if b.lower().strip() not in _COLOR_MAP:
            return {"error": f"Unknown color: {b}"}

    norm = [b.lower().strip() for b in bands]
    if len(norm) >= 4:
        sig_bands = norm[:-2]
        multiplier = _COLOR_MAP[norm[-2]][2]
        tolerance = _COLOR_MAP[norm[-1]][1]
    else:  # 3-band
        sig_bands = norm[:-1]
        multiplier = _COLOR_MAP[norm[-1]][2]
        tolerance = None

    significant = [_COLOR_MAP[b][0] for b in sig_bands]

    # Build value from significant digits
    val_str = "".join(str(d) for d in significant if d is not None)
    if not val_str:
        return {"error": "No significant digit bands provided"}
    value = int(val_str) * multiplier
    return {"resistance_ohm": value, "tolerance_pct": tolerance, "colors": bands}


# ---------------------------------------------------------------------------
# E-Series Calculator
# ---------------------------------------------------------------------------

_E_SERIES = {
    3: [1.0, 2.2, 4.7],
    6: [1.0, 1.5, 2.2, 3.3, 4.7, 6.8],
    12: [1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2],
    24: [1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0, 3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1],
    48: [1.00, 1.05, 1.10, 1.15, 1.21, 1.27, 1.33, 1.40, 1.47, 1.54, 1.62, 1.69, 1.78, 1.87, 1.96, 2.05, 2.15, 2.26, 2.37, 2.49, 2.61, 2.74, 2.87, 3.01, 3.16, 3.32, 3.48, 3.65, 3.83, 4.02, 4.22, 4.42, 4.64, 4.87, 5.11, 5.36, 5.62, 5.90, 6.19, 6.49, 6.81, 7.15, 7.50, 7.87, 8.25, 8.66, 9.09, 9.53],
}


def _find_e_series(target: float, series: int = 24) -> dict:
    """Find closest E-series standard value."""
    values = _E_SERIES.get(series)
    if not values:
        return {"error": f"Unknown E-series: E{series}. Use 3, 6, 12, 24, or 48."}
    if target <= 0:
        return {"error": "target_ohm must be positive"}

    # Find the decade
    import math as m
    decade = m.floor(m.log10(target)) if target > 0 else 0
    mantissa = target / (10**decade)

    # Find closest in series (search across decades)
    best = None
    best_err = float("inf")
    for dec in range(decade - 1, decade + 2):
        for v in values:
            candidate = v * (10**dec)
            err = abs(candidate - target) / target
            if err < best_err:
                best_err = err
                best = candidate

    return {
        "target_ohm": target,
        "closest_standard_ohm": round(best, 4),
        "error_pct": round(best_err * 100, 3),
        "series": f"E{series}",
    }


# ---------------------------------------------------------------------------
# Electrical Spacing (IPC-2221)
# ---------------------------------------------------------------------------

# Simplified IPC-2221 minimum clearance table (V = voltage, clearance in mm).
# Thresholds use `>=` semantics; BUG-30: the 1.25 mm band now starts at 151 V so
# that 150 V correctly maps to 0.6 mm (matching the documented "101-150V: 0.6mm"
# range). Redundant duplicate-value rows were removed for clarity.
_SPACING_TABLE = [
    (0, 0.05),    # 0-15V: 0.05mm
    (15, 0.1),    # 16-30V: 0.1mm
    (30, 0.1),    # 31-50V: 0.1mm
    (50, 0.6),    # 51-100V: 0.6mm
    (100, 0.6),   # 101-150V: 0.6mm
    (151, 1.25),  # 151-300V: 1.25mm (B1)
    (250, 2.5),   # 251-500V: 2.5mm
    (500, 12.5),  # >500V: interpolate
]


def _electrical_spacing(voltage: float) -> dict:
    """Get minimum electrical clearance for a voltage (IPC-2221, simplified)."""
    clearance = 0.05
    for threshold, val in _SPACING_TABLE:
        if voltage >= threshold:
            clearance = val
    if voltage > 500:
        # Interpolate beyond 500V: ~0.025 mm/V (BUG-30: comment previously said
        # 0.0025, a 10x typo vs the actual factor used below).
        clearance = 12.5 + (voltage - 500) * 0.025
    return {
        "voltage": voltage,
        "min_clearance_mm": round(clearance, 3),
        "min_clearance_mil": round(clearance / 0.0254, 1),
        "standard": "IPC-2221 (simplified)",
    }


# ---------------------------------------------------------------------------
# Board Classes (IPC-6011/6012)
# ---------------------------------------------------------------------------

_BOARD_CLASSES = {
    1: "General Electronic Products (consumer, cosmetic defects acceptable)",
    2: "Dedicated Service Electronic Products (communications, instruments, extended life)",
    3: "High Reliability Electronic Products (life support, flight control, continuous service critical)",
}


def _board_class_info(cls: int) -> dict:
    """Get IPC board class information."""
    return {
        "class": cls,
        "description": _BOARD_CLASSES.get(cls, "Unknown class"),
        "standard": "IPC-6011 / IPC-6012",
        "all_classes": _BOARD_CLASSES,
    }


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

OPERATIONS = {
    "track_width": "Calculate PCB track width from current and temperature rise (IPC-2221). Params: current_a, temp_rise_c, layer (external|internal), copper_thickness_um.",
    "track_current": "Calculate max current capacity from track width and temperature rise (IPC-2221, inverse of track_width). Params: width_mm, temp_rise_c, layer (external|internal), copper_thickness_um.",
    "via_size": "Calculate via electrical/thermal properties. Params: diameter_mm, length_mm, plating_thickness_um.",
    "rf_attenuator": "Calculate RF attenuator resistor values. Params: attenuator_type (pi|tee|bridged_tee|resistive_splitter), attenuation_db, impedance_ohm.",
    "transmission_line": "Calculate transmission line impedance. Params: line_type (microstrip|stripline|coaxial), width_mm, height_mm, substrate_er, etc.",
    "regulator": "Calculate voltage regulator resistor values. Params: vref, r1, r2, vout, iadj.",
    "electrical_spacing": "Get minimum clearance for a voltage (IPC-2221). Params: voltage.",
    "color_code": "Convert resistor color bands to value. Params: bands (list of color names).",
    "e_series": "Find closest E-series standard resistor value. Params: target_ohm, series (3|6|12|24|48).",
    "board_class": "Get IPC board class information. Params: class (1|2|3).",
}


def _emit(res: dict) -> dict:
    """Wrap a calculator helper result in the standard ok/error envelope.

    The helper functions signal bad input by returning ``{"error": "..."}``.
    Previously the router did ``ok(helper(...))`` unconditionally, which buried the
    error inside ``data`` of a success response (``ok: true``). This surfaces such
    errors at the top level instead. (BUG-30: calculator error masking.)
    """
    if isinstance(res, dict) and "error" in res and not res.get("ok"):
        return error(str(res["error"]))
    return ok(res)


@router("kicad_calculator", "Pure-math PCB calculators (no KiCad instance needed).", OPERATIONS)
async def kicad_calculator(
    operation: str,
    current_a: float | None = None,
    temp_rise_c: float | None = None,
    layer: str = "external",
    copper_thickness_um: float = 35,
    diameter_mm: float | None = None,
    length_mm: float | None = None,
    plating_thickness_um: float = 25,
    attenuator_type: str = "pi",
    attenuation_db: float | None = None,
    impedance_ohm: float = 50,
    line_type: str = "microstrip",
    width_mm: float | None = None,
    height_mm: float | None = None,
    substrate_er: float = 4.5,
    inner_diameter_mm: float | None = None,
    outer_diameter_mm: float | None = None,
    vref: float | None = None,
    r1: float | None = None,
    r2: float | None = None,
    vout: float | None = None,
    iadj: float = 0,
    voltage: float | None = None,
    bands: list[str] | None = None,
    target_ohm: float | None = None,
    series: int = 24,
    cls: int | None = None,
) -> dict:
    """PCB calculator router — pure math, no KiCad needed."""
    if operation == "track_width":
        if current_a is not None and temp_rise_c is not None:
            return _emit(_calc_track_width(current_a, temp_rise_c, layer, copper_thickness_um))
        return error("track_width requires current_a and temp_rise_c")

    elif operation == "track_current":
        if width_mm is not None and temp_rise_c is not None:
            return _emit(_calc_track_current(width_mm, temp_rise_c, layer, copper_thickness_um))
        return error("track_current requires width_mm and temp_rise_c")

    elif operation == "via_size":
        if diameter_mm is not None and length_mm is not None:
            return _emit(_calc_via_resistance(diameter_mm, length_mm, plating_thickness_um))
        return error("via_size requires diameter_mm and length_mm")

    elif operation == "rf_attenuator":
        if attenuation_db is not None:
            return _emit(_calc_rf_attenuator(attenuator_type, attenuation_db, impedance_ohm))
        return error("rf_attenuator requires attenuation_db")

    elif operation == "transmission_line":
        if line_type == "microstrip" and width_mm is not None and height_mm is not None:
            return _emit(_calc_microstrip(width_mm, height_mm, int(copper_thickness_um), substrate_er))
        elif line_type == "stripline" and width_mm is not None and height_mm is not None:
            return _emit(_calc_stripline(width_mm, height_mm, substrate_er))
        elif line_type == "coaxial" and inner_diameter_mm is not None and outer_diameter_mm is not None:
            return _emit(_calc_coaxial(inner_diameter_mm, outer_diameter_mm, substrate_er))
        return error(f"transmission_line: provide required params for line_type='{line_type}'")

    elif operation == "regulator":
        if vref is not None:
            return _emit(_calc_regulator(vref, r1, r2, vout, iadj))
        return error("regulator requires vref plus two of: r1, r2, vout")

    elif operation == "electrical_spacing":
        if voltage is not None:
            return _emit(_electrical_spacing(voltage))
        return error("electrical_spacing requires voltage")

    elif operation == "color_code":
        if bands:
            return _emit(_color_code_to_value(bands))
        return error("color_code requires bands (list of color names)")

    elif operation == "e_series":
        if target_ohm is not None:
            return _emit(_find_e_series(target_ohm, series))
        return error("e_series requires target_ohm")

    elif operation == "board_class":
        if cls is not None:
            return ok(_board_class_info(cls))
        return ok({"all_classes": _BOARD_CLASSES, "standard": "IPC-6011/6012"})

    return error(
        f"Unknown operation: {operation!r}. Valid operations: {list(OPERATIONS.keys())}"
    )
