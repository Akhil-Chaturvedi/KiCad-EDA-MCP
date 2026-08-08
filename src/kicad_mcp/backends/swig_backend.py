"""
SWIG Backend — runs pcbnew operations via KiCad's bundled Python subprocess.

Since pcbnew is a compiled C++ module that only works with KiCad's own Python,
we run scripts as subprocesses using KiCad's bundled interpreter.

Deprecated — SWIG bindings removed in KiCad 11.
"""

from __future__ import annotations

import glob
import json
import logging
import os
import platform
import re
import subprocess
import tempfile
from typing import Any, Dict, Optional

from .. import config

logger = logging.getLogger(__name__)

# Known-safe stderr patterns from KiCad that can be filtered out
_SAFE_STDERR_PATTERNS = [
    re.compile(r"assert.*IsOk.*wxApp", re.IGNORECASE),
    re.compile(r"Gtk-WARNING"),
    re.compile(r"^\s*$"),
]


def _get_kicad_python() -> Optional[str]:
    """Find KiCad's bundled Python interpreter."""
    if config.KICAD_PYTHON_PATH and os.path.isfile(config.KICAD_PYTHON_PATH):
        return config.KICAD_PYTHON_PATH

    for path in config.KICAD_PYTHON_CANDIDATES:
        if os.path.isfile(path):
            return path

    # Try to derive from CLI path
    from ..connection.cli_manager import find_kicad_cli

    cli_path = find_kicad_cli()
    if cli_path:
        bin_dir = os.path.dirname(cli_path)
        candidates = [
            os.path.join(bin_dir, "python.exe"),
            os.path.join(bin_dir, "python3"),
        ]
        for c in candidates:
            if os.path.isfile(c):
                return c

    return None


def _extract_last_json_object(stdout: str) -> Optional[Dict[str, Any]]:
    """Find the last balanced {...} block in stdout and parse it as JSON."""
    last_parsed: Optional[Dict[str, Any]] = None
    i = 0
    n = len(stdout)
    while i < n:
        if stdout[i] != "{":
            i += 1
            continue
        depth = 1
        in_string = False
        j = i + 1
        while j < n and depth > 0:
            c = stdout[j]
            if in_string:
                if c == "\\":
                    j += 2
                    continue
                if c == '"':
                    in_string = False
            else:
                if c == '"':
                    in_string = True
                elif c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
            j += 1
        if depth == 0:
            try:
                last_parsed = json.loads(stdout[i:j])
            except json.JSONDecodeError:
                pass
            i = j
        else:
            i += 1
    return last_parsed


def run_pcbnew_script(script: str, timeout: float = 120.0, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Run a Python script using KiCad's Python with pcbnew available.

    The script MUST print a single JSON object to stdout as its final output.

    Args:
        script: Python source code to execute.
        timeout: Maximum execution time in seconds.
        params: Optional dict passed as JSON file (sys.argv[1]).

    Returns:
        Parsed JSON dict from the script's stdout.

    Raises:
        RuntimeError: If KiCad Python is not found or the script fails.
    """
    kicad_python = _get_kicad_python()
    if not kicad_python:
        raise RuntimeError(
            "KiCad Python interpreter not found. Ensure KiCad is installed "
            "or set KICAD_PYTHON_PATH environment variable."
        )

    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(script)
        script_path = f.name

    params_path = None
    if params is not None:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as pf:
            json.dump(params, pf)
            params_path = pf.name

    try:
        cmd = [kicad_python, script_path]
        if params_path:
            cmd.append(params_path)

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)

        if result.returncode != 0:
            raise RuntimeError(f"pcbnew script failed (exit {result.returncode}): {result.stderr[:2000]}")

        parsed = _extract_last_json_object(result.stdout)
        if parsed is None:
            raise RuntimeError(f"pcbnew script produced no valid JSON: {result.stdout[:2000]}")

        return parsed

    except subprocess.TimeoutExpired:
        raise RuntimeError(f"pcbnew script timed out after {timeout}s")
    finally:
        os.unlink(script_path)
        if params_path:
            try:
                os.unlink(params_path)
            except OSError:
                pass
