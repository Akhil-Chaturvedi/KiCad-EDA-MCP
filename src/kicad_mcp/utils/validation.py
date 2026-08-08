"""Input validation utilities."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def validate_file_path(path: str, must_exist: bool = False, extensions: list[str] | None = None) -> dict[str, Any] | None:
    """
    Validate a file path.

    Returns None if valid, or an error dict if invalid.
    """
    if not path or not isinstance(path, str):
        return {"ok": False, "error": f"Invalid path: {path!r}"}

    p = Path(path)

    if must_exist and not p.exists():
        return {"ok": False, "error": f"File not found: {path}"}

    if extensions:
        ext = p.suffix.lower()
        if ext not in [e.lower() for e in extensions]:
            return {
                "ok": False,
                "error": f"File must have one of extensions {extensions}, got '{ext}'",
            }

    return None


def validate_kicad_pcb(path: str) -> dict[str, Any] | None:
    """Validate a .kicad_pcb file path."""
    return validate_file_path(path, must_exist=True, extensions=[".kicad_pcb"])


def validate_kicad_sch(path: str) -> dict[str, Any] | None:
    """Validate a .kicad_sch file path."""
    return validate_file_path(path, must_exist=True, extensions=[".kicad_sch"])


def validate_kicad_pro(path: str) -> dict[str, Any] | None:
    """Validate a .kicad_pro file path."""
    return validate_file_path(path, must_exist=True, extensions=[".kicad_pro"])


def validate_output_dir(path: str, create: bool = True) -> dict[str, Any] | None:
    """Validate an output directory, optionally creating it."""
    if not path:
        return {"ok": False, "error": "Output directory path is empty"}

    p = Path(path)
    if create:
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return {"ok": False, "error": f"Cannot create output directory {path}: {e}"}
    elif not p.is_dir():
        return {"ok": False, "error": f"Output directory does not exist: {path}"}

    return None


def ensure_parent_dir(file_path: str) -> dict[str, Any] | None:
    """Ensure the parent directory of a file path exists."""
    p = Path(file_path).parent
    if str(p) and not p.exists():
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return {"ok": False, "error": f"Cannot create parent directory for {file_path}: {e}"}
    return None


def parse_layer_list(layers: str | list[str] | None) -> list[str] | None:
    """
    Parse a layer specification into a list of layer names.

    Accepts:
      - None (returns None = all layers)
      - A comma-separated string ("F.Cu,B.Cu")
      - A list of strings (["F.Cu", "B.Cu"])
    """
    if layers is None:
        return None
    if isinstance(layers, str):
        return [l.strip() for l in layers.split(",") if l.strip()]
    if isinstance(layers, list):
        return [str(l).strip() for l in layers if l]
    return None


def parse_pages(pages: str | list[str] | None) -> str | None:
    """Parse a page specification (e.g. '1,3,5' or '1-3')."""
    if pages is None:
        return None
    if isinstance(pages, list):
        return ",".join(str(p) for p in pages)
    return str(pages)
