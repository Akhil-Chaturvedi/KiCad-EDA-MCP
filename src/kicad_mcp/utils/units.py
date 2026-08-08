"""Unit conversion utilities — mm / mil / nanometers."""

from __future__ import annotations

# KiCad IPC API uses nanometers (int64) for all physical distances.
# 1 mm = 1,000,000 nm
# 1 mil = 25,400 nm
# 1 inch = 25.4 mm = 25,400,000 nm

NM_PER_MM: int = 1_000_000
NM_PER_MIL: int = 25_400
NM_PER_INCH: int = 25_400_000


def mm_to_nm(mm: float) -> int:
    """Convert millimeters to nanometers (KiCad internal unit)."""
    return int(round(mm * NM_PER_MM))


def nm_to_mm(nm: int | float) -> float:
    """Convert nanometers to millimeters."""
    return nm / NM_PER_MM


def mil_to_nm(mil: float) -> int:
    """Convert mils (thousandths of an inch) to nanometers."""
    return int(round(mil * NM_PER_MIL))


def nm_to_mil(nm: int | float) -> float:
    """Convert nanometers to mils."""
    return nm / NM_PER_MIL


def inch_to_mm(inch: float) -> float:
    """Convert inches to millimeters."""
    return inch * 25.4


def mm_to_inch(mm: float) -> float:
    """Convert millimeters to inches."""
    return mm / 25.4


def to_nm(value: float, unit: str = "mm") -> int:
    """
    Convert a value in the given unit to nanometers.

    Args:
        value: The numeric value.
        unit: One of 'mm', 'mil', 'inch', 'nm'.

    Returns:
        Value in nanometers (integer).
    """
    unit = unit.lower().strip()
    if unit in ("mm", "millimeter", "millimetre"):
        return mm_to_nm(value)
    if unit in ("mil", "mils", "thou"):
        return mil_to_nm(value)
    if unit in ("inch", "in", "inches"):
        return int(round(value * NM_PER_INCH))
    if unit in ("nm", "nanometer", "nanometre"):
        return int(round(value))
    raise ValueError(f"Unknown unit: {unit!r}. Use 'mm', 'mil', 'inch', or 'nm'.")


def from_nm(value: int | float, unit: str = "mm") -> float:
    """
    Convert nanometers to the given unit.

    Args:
        value: Value in nanometers.
        unit: Target unit ('mm', 'mil', 'inch', 'nm').

    Returns:
        Value in the target unit (float).
    """
    unit = unit.lower().strip()
    if unit in ("mm", "millimeter", "millimetre"):
        return nm_to_mm(value)
    if unit in ("mil", "mils", "thou"):
        return nm_to_mil(value)
    if unit in ("inch", "in", "inches"):
        return value / NM_PER_INCH
    if unit in ("nm", "nanometer", "nanometre"):
        return float(value)
    raise ValueError(f"Unknown unit: {unit!r}. Use 'mm', 'mil', 'inch', or 'nm'.")


def format_distance(nm: int | float, unit: str = "mm", precision: int = 3) -> str:
    """Format a nanometer distance as a human-readable string."""
    val = from_nm(nm, unit)
    return f"{val:.{precision}f} {unit}"
