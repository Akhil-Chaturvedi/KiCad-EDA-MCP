"""
CLI Backend — executes kicad-cli commands for headless operations.

This is the workhorse for KiCad 10: all exports, DRC, ERC, imports, and
upgrades go through here since they don't require a running KiCad GUI.

Each method builds the appropriate kicad-cli command, runs it as a subprocess,
and returns a structured result dict.
"""

from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path
from typing import Any, Optional

from .. import config
from ..connection.cli_manager import get_kicad_cli_path, is_kicad_cli_available
from ..utils.validation import validate_file_path, validate_output_dir

logger = logging.getLogger(__name__)


class CLIBackend:
    """Executes kicad-cli commands."""

    def __init__(self) -> None:
        self._cli_path: Optional[str] = None

    @property
    def cli_path(self) -> str:
        """Get the cached CLI path, detecting if needed."""
        if self._cli_path is None:
            self._cli_path = get_kicad_cli_path(required=True)
        return self._cli_path

    def _run(self, args: list[str], timeout: float | None = None) -> dict[str, Any]:
        """
        Run a kicad-cli command and return a structured result.

        Returns:
            {ok, returncode, stdout, stderr, command}
        """
        cmd = [self.cli_path] + args
        logger.debug("Running: %s", " ".join(cmd))
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout or config.TIMEOUTS["kicad_cli_export"],
            )
            return {
                "ok": result.returncode == 0,
                "returncode": result.returncode,
                "stdout": result.stdout,
                "stderr": result.stderr,
                "command": " ".join(cmd),
            }
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "returncode": -1,
                "stdout": "",
                "stderr": f"Command timed out after {timeout}s",
                "command": " ".join(cmd),
            }
        except FileNotFoundError:
            return {
                "ok": False,
                "returncode": -1,
                "stdout": "",
                "stderr": f"kicad-cli not found at {self.cli_path}",
                "command": " ".join(cmd),
            }
        except Exception as e:
            return {
                "ok": False,
                "returncode": -1,
                "stdout": "",
                "stderr": f"Unexpected error running kicad-cli: {e}",
                "command": " ".join(cmd),
            }

    # ------------------------------------------------------------------
    # Version
    # ------------------------------------------------------------------

    def version(self, fmt: str = "version") -> dict[str, Any]:
        """Get KiCad version information."""
        result = self._run(["version", "--format", fmt], timeout=config.TIMEOUTS["kicad_cli_version_check"])
        if result["ok"]:
            return {"ok": True, "version": result["stdout"].strip(), "raw": result}
        return result

    # ------------------------------------------------------------------
    # PCB DRC
    # ------------------------------------------------------------------

    def pcb_drc(
        self,
        input_file: str,
        output_file: str | None = None,
        units: str = "mm",
        severity_all: bool = False,
        severity_error: bool = False,
        severity_warning: bool = False,
        severity_exclusions: bool = False,
        exit_code_violations: bool = False,
        refill_zones: bool = False,
        save_board: bool = False,
        schematic_parity: bool = False,
        all_track_errors: bool = False,
        fmt: str = "json",
    ) -> dict[str, Any]:
        """Run Design Rule Check on a PCB."""
        err = validate_file_path(input_file, must_exist=True, extensions=[".kicad_pcb"])
        if err:
            return err

        args = ["pcb", "drc", "--format", fmt, "--units", units]
        if output_file:
            args += ["--output", output_file]
        if severity_all:
            args.append("--severity-all")
        if severity_error:
            args.append("--severity-error")
        if severity_warning:
            args.append("--severity-warning")
        if severity_exclusions:
            args.append("--severity-exclusions")
        if exit_code_violations:
            args.append("--exit-code-violations")
        if refill_zones:
            args.append("--refill-zones")
        if save_board:
            args.append("--save-board")
        if schematic_parity:
            args.append("--schematic-parity")
        if all_track_errors:
            args.append("--all-track-errors")
        args.append(input_file)

        result = self._run(args, timeout=config.TIMEOUTS["kicad_cli_drc"])

        # Parse JSON report if available
        report = None
        if output_file and Path(output_file).exists():
            try:
                report = json.loads(Path(output_file).read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                report = Path(output_file).read_text(encoding="utf-8")

        rc = result["returncode"]
        ran_ok = rc == 0 or (exit_code_violations and rc == 5)
        # Detect violations from the report itself (exit code alone is unreliable
        # without --exit-code-violations, which defaults off).
        report_violations = 0
        if isinstance(report, dict):
            report_violations = len(report.get("violations", []))
        violations_found = (rc == 5 and exit_code_violations) or report_violations > 0
        return {
            "ok": ran_ok,
            "violations_found": violations_found,
            "violation_count": report_violations,
            "report": report,
            "stdout": result["stdout"],
            "stderr": result["stderr"],
            "returncode": result["returncode"],
        }

    # ------------------------------------------------------------------
    # Schematic ERC
    # ------------------------------------------------------------------

    def sch_erc(
        self,
        input_file: str,
        output_file: str | None = None,
        units: str = "mm",
        severity_all: bool = False,
        severity_error: bool = False,
        severity_warning: bool = False,
        severity_exclusions: bool = False,
        exit_code_violations: bool = False,
        fmt: str = "json",
    ) -> dict[str, Any]:
        """Run Electrical Rules Check on a schematic."""
        err = validate_file_path(input_file, must_exist=True, extensions=[".kicad_sch"])
        if err:
            return err

        args = ["sch", "erc", "--format", fmt, "--units", units]
        if output_file:
            args += ["--output", output_file]
        if severity_all:
            args.append("--severity-all")
        if severity_error:
            args.append("--severity-error")
        if severity_warning:
            args.append("--severity-warning")
        if severity_exclusions:
            args.append("--severity-exclusions")
        if exit_code_violations:
            args.append("--exit-code-violations")
        args.append(input_file)

        result = self._run(args, timeout=config.TIMEOUTS["kicad_cli_erc"])

        report = None
        if output_file and Path(output_file).exists():
            try:
                report = json.loads(Path(output_file).read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                report = Path(output_file).read_text(encoding="utf-8")

        rc = result["returncode"]
        ran_ok = rc == 0 or (exit_code_violations and rc == 5)
        report_violations = 0
        if isinstance(report, dict):
            report_violations = len(report.get("violations", []))
        violations_found = (rc == 5 and exit_code_violations) or report_violations > 0
        return {
            "ok": ran_ok,
            "violations_found": violations_found,
            "violation_count": report_violations,
            "report": report,
            "stdout": result["stdout"],
            "stderr": result["stderr"],
            "returncode": result["returncode"],
        }

    # ------------------------------------------------------------------
    # PCB Exports
    # ------------------------------------------------------------------

    def _pcb_export(
        self,
        format_name: str,
        input_file: str,
        output: str,
        extra_args: list[str] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Generic PCB export helper."""
        err = validate_file_path(input_file, must_exist=True, extensions=[".kicad_pcb"])
        if err:
            return err
        err = validate_output_dir(str(Path(output).parent))
        if err:
            return err

        args = ["pcb", "export", format_name, "--output", output]
        if extra_args:
            args += extra_args
        args.append(input_file)

        result = self._run(args, timeout=timeout or config.TIMEOUTS["kicad_cli_export"])
        result["output_file"] = output
        return result

    def pcb_export_gerbers(
        self,
        input_file: str,
        output_dir: str,
        layers: str | list[str] | None = None,
        exclude_refdes: bool = False,
        exclude_value: bool = False,
        include_border_title: bool = True,
        no_x2: bool = False,
        subtract_soldermask: bool = False,
    ) -> dict[str, Any]:
        """Export Gerber files from a PCB."""
        extra: list[str] = []
        if layers:
            layer_str = layers if isinstance(layers, str) else ",".join(layers)
            extra += ["--layers", layer_str]
        if exclude_refdes:
            extra.append("--exclude-refdes")
        if exclude_value:
            extra.append("--exclude-value")
        if include_border_title:
            extra.append("--include-border-title")
        if no_x2:
            extra.append("--no-x2")
        if subtract_soldermask:
            extra.append("--subtract-soldermask")
        return self._pcb_export("gerbers", input_file, output_dir, extra)

    def pcb_export_pdf(
        self,
        input_file: str,
        output_dir: str,
        layers: str | list[str] | None = None,
        mirror: bool = False,
        black_and_white: bool = False,
        theme: str | None = None,
        negative: bool = False,
        include_border_title: bool = True,
    ) -> dict[str, Any]:
        """Export PDF from a PCB."""
        extra: list[str] = []
        if layers:
            layer_str = layers if isinstance(layers, str) else ",".join(layers)
            extra += ["--layers", layer_str]
        if mirror:
            extra.append("--mirror")
        if black_and_white:
            extra.append("--black-and-white")
        if theme:
            extra += ["--theme", theme]
        if negative:
            extra.append("--negative")
        if include_border_title:
            extra.append("--include-border-title")
        return self._pcb_export("pdf", input_file, output_dir, extra)

    def pcb_export_svg(
        self,
        input_file: str,
        output_dir: str,
        layers: str | list[str] | None = None,
        black_and_white: bool = False,
        theme: str | None = None,
        mirror: bool = False,
    ) -> dict[str, Any]:
        """Export SVG from a PCB."""
        extra: list[str] = []
        if layers:
            layer_str = layers if isinstance(layers, str) else ",".join(layers)
            extra += ["--layers", layer_str]
        if black_and_white:
            extra.append("--black-and-white")
        if theme:
            extra += ["--theme", theme]
        if mirror:
            extra.append("--mirror")
        return self._pcb_export("svg", input_file, output_dir, extra)

    def pcb_export_png(
        self,
        input_file: str,
        output_dir: str,
        layers: str | list[str] | None = None,
        black_and_white: bool = False,
        theme: str | None = None,
        dpi: int | None = None,
    ) -> dict[str, Any]:
        """Export PNG from a PCB."""
        extra: list[str] = []
        if layers:
            layer_str = layers if isinstance(layers, str) else ",".join(layers)
            extra += ["--layers", layer_str]
        if black_and_white:
            extra.append("--black-and-white")
        if theme:
            extra += ["--theme", theme]
        if dpi:
            extra += ["--dpi", str(dpi)]
        return self._pcb_export("png", input_file, output_dir, extra)

    def pcb_export_drill(
        self,
        input_file: str,
        output_dir: str,
        format: str = "excellon",
        generate_map: bool = True,
        map_format: str = "pdf",
        excellon_units: str = "mm",
    ) -> dict[str, Any]:
        """Export drill files from a PCB."""
        # kicad-cli accepts: pdf, gerberx2, ps, dxf, svg. "gerber" is invalid;
        # normalize it (and any unknown value) to a safe default.
        _VALID = {"pdf", "gerberx2", "ps", "dxf", "svg"}
        mf = (map_format or "pdf").strip().lower()
        if mf == "gerber":
            mf = "gerberx2"
        if mf not in _VALID:
            mf = "pdf"
        extra = [
            "--format", format,
            "--excellon-units", excellon_units,
        ]
        if generate_map:
            extra += ["--generate-map", "--map-format", mf]
        return self._pcb_export("drill", input_file, output_dir, extra)

    def pcb_export_position(
        self,
        input_file: str,
        output_file: str,
        side: str = "both",
        format: str = "ascii",
        units: str = "mm",
        smd_only: bool = False,
        exclude_dnp: bool = False,
    ) -> dict[str, Any]:
        """Export pick-and-place position file."""
        extra = ["--side", side, "--format", format, "--units", units]
        if smd_only:
            extra.append("--smd-only")
        if exclude_dnp:
            extra.append("--exclude-dnp")
        return self._pcb_export("pos", input_file, output_file, extra)

    def pcb_export_step(
        self,
        input_file: str,
        output_file: str,
        force: bool = True,
        board_only: bool = False,
        no_dnp: bool = False,
    ) -> dict[str, Any]:
        """Export STEP 3D model from a PCB."""
        extra: list[str] = []
        if force:
            extra.append("--force")
        if board_only:
            extra.append("--board-only")
        if no_dnp:
            extra.append("--no-dnp")
        return self._pcb_export("step", input_file, output_file, extra)

    def pcb_export_stats(
        self,
        input_file: str,
        output_file: str,
        fmt: str = "json",
        units: str = "mm",
    ) -> dict[str, Any]:
        """Export board statistics."""
        extra = ["--format", fmt, "--units", units]
        result = self._pcb_export("stats", input_file, output_file, extra)
        # Parse stats JSON
        if result["ok"] and Path(output_file).exists():
            try:
                result["stats"] = json.loads(Path(output_file).read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                pass
        return result

    def pcb_export_ipc2581(self, input_file: str, output_file: str, compress: bool = False) -> dict[str, Any]:
        """Export IPC-2581 format."""
        extra = []
        if compress:
            extra.append("--compress")
        return self._pcb_export("ipc2581", input_file, output_file, extra)

    def pcb_export_odb(self, input_file: str, output_file: str) -> dict[str, Any]:
        """Export ODB++ format."""
        return self._pcb_export("odb", input_file, output_file)

    def pcb_render(
        self,
        input_file: str,
        output_file: str,
        width: int = 1024,
        height: int = 768,
        side: str = "top",
        quality: str = "high",
    ) -> dict[str, Any]:
        """Render a 3D raytraced image of the PCB."""
        extra = ["--width", str(width), "--height", str(height), "--side", side, "--quality", quality]
        return self._pcb_export("render", input_file, output_file, extra)

    # ------------------------------------------------------------------
    # Schematic Exports
    # ------------------------------------------------------------------

    def _sch_export(
        self,
        format_name: str,
        input_file: str,
        output: str,
        extra_args: list[str] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Generic schematic export helper."""
        err = validate_file_path(input_file, must_exist=True, extensions=[".kicad_sch"])
        if err:
            return err
        err = validate_output_dir(str(Path(output).parent))
        if err:
            return err

        args = ["sch", "export", format_name, "--output", output]
        if extra_args:
            args += extra_args
        args.append(input_file)

        result = self._run(args, timeout=timeout or config.TIMEOUTS["kicad_cli_export"])
        result["output_file"] = output
        return result

    def sch_export_pdf(
        self,
        input_file: str,
        output_file: str,
        black_and_white: bool = False,
        theme: str | None = None,
        pages: str | None = None,
    ) -> dict[str, Any]:
        """Export schematic to PDF."""
        extra: list[str] = []
        if black_and_white:
            extra.append("--black-and-white")
        if theme:
            extra += ["--theme", theme]
        if pages:
            extra += ["--pages", pages]
        return self._sch_export("pdf", input_file, output_file, extra)

    def sch_export_bom(
        self,
        input_file: str,
        output_file: str,
        fields: str | None = None,
        group_by: str | None = None,
        labels: str | None = None,
        exclude_dnp: bool = False,
        field_delimiter: str = ",",
    ) -> dict[str, Any]:
        """Export Bill of Materials from schematic."""
        extra: list[str] = ["--field-delimiter", field_delimiter]
        if fields:
            extra += ["--fields", fields]
        if group_by:
            extra += ["--group-by", group_by]
        if labels:
            extra += ["--labels", labels]
        if exclude_dnp:
            extra.append("--exclude-dnp")
        return self._sch_export("bom", input_file, output_file, extra)

    def sch_export_netlist(
        self,
        input_file: str,
        output_file: str,
        fmt: str = "kicadsexpr",
    ) -> dict[str, Any]:
        """Export netlist from schematic. Formats: kicadsexpr, kicadxml, cadstar, orcadpcb2, spice, spicemodel, pads, allegro."""
        extra = ["--format", fmt]
        return self._sch_export("netlist", input_file, output_file, extra)

    def sch_export_svg(
        self,
        input_file: str,
        output_dir: str,
        black_and_white: bool = False,
        theme: str | None = None,
        pages: str | None = None,
    ) -> dict[str, Any]:
        """Export schematic to SVG."""
        extra: list[str] = []
        if black_and_white:
            extra.append("--black-and-white")
        if theme:
            extra += ["--theme", theme]
        if pages:
            extra += ["--pages", pages]
        return self._sch_export("svg", input_file, output_dir, extra)

    # ------------------------------------------------------------------
    # Other CLI commands
    # ------------------------------------------------------------------

    def pcb_import(self, input_file: str, output_file: str, fmt: str = "auto") -> dict[str, Any]:
        """Import a non-KiCad PCB file."""
        args = ["pcb", "import", "--output", output_file, "--format", fmt, input_file]
        return self._run(args, timeout=config.TIMEOUTS["kicad_cli_import"])

    def pcb_upgrade(self, input_file: str, force: bool = False) -> dict[str, Any]:
        """Upgrade a PCB file to the current format."""
        args = ["pcb", "upgrade"]
        if force:
            args.append("--force")
        args.append(input_file)
        return self._run(args, timeout=config.TIMEOUTS["kicad_cli_upgrade"])

    def sch_upgrade(self, input_file: str, force: bool = False) -> dict[str, Any]:
        """Upgrade a schematic file to the current format."""
        args = ["sch", "upgrade"]
        if force:
            args.append("--force")
        args.append(input_file)
        return self._run(args, timeout=config.TIMEOUTS["kicad_cli_upgrade"])

    def fp_export_svg(
        self,
        input_file_or_dir: str,
        output_dir: str,
        layers: str | None = None,
        black_and_white: bool = False,
    ) -> dict[str, Any]:
        """Export footprint(s) to SVG."""
        args = ["fp", "export", "svg", "--output", output_dir]
        if layers:
            args += ["--layers", layers]
        if black_and_white:
            args.append("--black-and-white")
        args.append(input_file_or_dir)
        return self._run(args, timeout=config.TIMEOUTS["kicad_cli_export"])

    def sym_export_svg(
        self,
        input_file: str,
        output_dir: str,
        symbol: str | None = None,
        black_and_white: bool = False,
    ) -> dict[str, Any]:
        """Export symbol(s) to SVG."""
        args = ["sym", "export", "svg", "--output", output_dir]
        if symbol:
            args += ["--symbol", symbol]
        if black_and_white:
            args.append("--black-and-white")
        args.append(input_file)
        return self._run(args, timeout=config.TIMEOUTS["kicad_cli_export"])

    def gerber_convert_png(
        self,
        input_file: str,
        output_file: str,
        dpi: int = 600,
    ) -> dict[str, Any]:
        """Convert a Gerber file to PNG."""
        args = ["gerber", "convert", "png", "--output", output_file, "--dpi", str(dpi), input_file]
        return self._run(args, timeout=config.TIMEOUTS["kicad_cli_export"])

    def gerber_diff(self, file1: str, file2: str, output_file: str | None = None) -> dict[str, Any]:
        """Generate a visual diff between two Gerber files."""
        args = ["gerber", "diff"]
        if output_file:
            args += ["--output", output_file]
        args += [file1, file2]
        return self._run(args, timeout=config.TIMEOUTS["kicad_cli_export"])

    def gerber_info(self, input_file: str, fmt: str = "json", units: str = "mm") -> dict[str, Any]:
        """Get information about a Gerber file."""
        args = ["gerber", "info", "--format", fmt, "--units", units, input_file]
        return self._run(args, timeout=config.TIMEOUTS["kicad_cli_export"])

    def jobset_run(self, input_file: str, output: str | None = None, stop_on_error: bool = False) -> dict[str, Any]:
        """Run a jobset."""
        args = ["jobset", "run"]
        if output:
            args += ["--output", output]
        if stop_on_error:
            args.append("--stop-on-error")
        args.append(input_file)
        return self._run(args, timeout=config.TIMEOUTS["kicad_cli_export"])


# ---------------------------------------------------------------------------
# Global instance
# ---------------------------------------------------------------------------

_cli_backend: Optional[CLIBackend] = None


def get_cli_backend() -> CLIBackend:
    """Get the global CLI backend instance."""
    global _cli_backend
    if _cli_backend is None:
        _cli_backend = CLIBackend()
    return _cli_backend
