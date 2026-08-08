"""
Freerouting runner — clone-on-demand JAR management + CLI execution.

Manages the Freerouting autorouter as an external Java process:
  1. Clone-on-demand: Downloads the JAR from GitHub releases on first use
  2. Java detection: Checks for java on PATH
  3. CLI execution: Runs Freerouting with proper flags
  4. Progress reporting: Streams stdout for real-time feedback

Critical flags (from research into competing projects):
  -de <dsn>     Design input (Specctra DSN file)
  -do <ses>     Design output (Specctra SES file)
  -mt 1         Single-thread (multi-thread causes DRC violations, freerouting#191)
  -mp <N>       Max passes (internal rip-up-and-reroute iterations)
  --gui.enabled=false  Headless mode + suppress analytics phone-home

"""

from __future__ import annotations

import logging
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

#: Freerouting JAR download URL (pinned to v1.9.0 for Java 17 compatibility)
#: v2.x requires Java 21+; v1.9.0 works with Java 17
FREEROUTING_JAR_URL = (
    "https://github.com/freerouting/freerouting/releases/download/"
    "v1.9.0/freerouting-1.9.0.jar"
)

#: Cache directory for Freerouting JAR
CACHE_DIR = Path.home() / ".cache" / "kicad-eda-mcp"

#: Default timeout for Freerouting execution (seconds)
DEFAULT_TIMEOUT = 300

#: Default max passes for Freerouting internal routing
DEFAULT_MAX_PASSES = 16


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------


@dataclass
class FreeroutingResult:
    """Result of a Freerouting execution."""

    success: bool
    ses_path: Path | None
    mode: str  # "jar" or "docker"
    log: str
    error: str | None = None
    unrouted_nets: list[str] | None = None
    time_seconds: float = 0.0


# ---------------------------------------------------------------------------
# JAR management — clone-on-demand
# ---------------------------------------------------------------------------

_jar_cache: Path | None = None
_jar_check_done: bool = False


def _get_jar_path() -> Path:
    """Get the expected JAR path in the cache directory."""
    return CACHE_DIR / "freerouting.jar"


def ensure_freerouting_jar() -> Path | None:
    """Ensure the Freerouting JAR is available (clone-on-demand).

    Checks if the JAR exists in the cache. If not, downloads it from
    GitHub releases. Returns the path to the JAR, or None if download fails.

    The download is ~20MB and happens once. Subsequent calls return instantly
    from cache.
    """
    global _jar_cache, _jar_check_done

    if _jar_check_done:
        return _jar_cache

    jar_path = _get_jar_path()

    # Check if JAR already exists
    if jar_path.exists() and jar_path.stat().st_size > 1000000:  # >1MB = real JAR
        _jar_cache = jar_path
        _jar_check_done = True
        logger.info("Freerouting JAR found at %s", jar_path)
        return jar_path

    # Check common system locations
    system_paths = [
        Path.home() / "freerouting.jar",
        Path.home() / "Downloads" / "freerouting.jar",
        Path("C:/Program Files/freerouting/freerouting.jar"),
        Path("/usr/share/freerouting/freerouting.jar"),
        Path("/opt/freerouting.jar"),
    ]
    for p in system_paths:
        if p.exists() and p.stat().st_size > 1000000:
            _jar_cache = p
            _jar_check_done = True
            logger.info("Freerouting JAR found at system path %s", p)
            return p

    # Check FREEROUTING_JAR environment variable
    import os

    env_jar = os.environ.get("FREEROUTING_JAR") or os.environ.get("KICAD_MCP_FREEROUTING_JAR")
    if env_jar:
        env_path = Path(env_jar)
        if env_path.exists() and env_path.stat().st_size > 1000000:
            _jar_cache = env_path
            _jar_check_done = True
            logger.info("Freerouting JAR found via env var at %s", env_path)
            return env_path

    # Download from GitHub releases
    logger.info("Downloading Freerouting JAR from %s ...", FREEROUTING_JAR_URL)
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(FREEROUTING_JAR_URL, str(jar_path))
        if jar_path.exists() and jar_path.stat().st_size > 1000000:
            _jar_cache = jar_path
            _jar_check_done = True
            logger.info(
                "Freerouting JAR downloaded successfully (%.1f MB)",
                jar_path.stat().st_size / 1e6,
            )
            return jar_path
        else:
            logger.error("Downloaded JAR is too small — may be corrupted")
            return None
    except Exception as e:
        logger.error("Failed to download Freerouting JAR: %s", e)
        return None


def check_java() -> str | None:
    """Check if Java is available on the system.

    Returns the path to the java executable, or None if not found.
    Freerouting requires Java 17+ (tested with Java 21).
    """
    java_path = shutil.which("java")
    if java_path is None:
        logger.warning("Java not found on PATH. Freerouting requires Java 17+.")
        return None

    # Check Java version
    try:
        result = subprocess.run(
            [java_path, "-version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        # Java prints version to stderr
        version_output = result.stderr or result.stdout
        logger.debug("Java version: %s", version_output.strip())

        # Check for Java 17+
        import re

        version_match = re.search(r'version "(\d+)', version_output)
        if version_match:
            major = int(version_match.group(1))
            if major < 17:
                logger.warning(
                    "Java %d detected — Freerouting requires Java 17+. "
                    "Found at %s",
                    major,
                    java_path,
                )
                # Still return the path — Freerouting might work on older Java
                return java_path

        return java_path
    except Exception as e:
        logger.warning("Failed to check Java version: %s", e)
        return java_path  # Return anyway — let Freerouting fail if incompatible


# ---------------------------------------------------------------------------
# Freerouting CLI execution
# ---------------------------------------------------------------------------


def build_freerouting_command(
    java_path: str,
    jar_path: str,
    dsn_path: str,
    ses_path: str,
    max_passes: int = DEFAULT_MAX_PASSES,
    *,
    # Routing parameters (from command_line_arguments.md)
    improvement_threshold: float | None = None,
    ignore_net_classes: list[str] | None = None,
    # Optimization strategies
    update_strategy: str | None = None,
    hybrid_ratio: str | None = None,
    item_selection: str | None = None,
    # DRC output
    drc_output_path: str | None = None,
    # Language
    language: str | None = None,
    # Router settings (from settings.md, as --router.* CLI flags)
    via_costs: int | None = None,
    plane_via_costs: int | None = None,
    start_ripup_costs: int | None = None,
    automatic_neckdown: bool | None = None,
    trace_pull_tight_accuracy: int | None = None,
    allowed_via_types: bool | None = None,
    preferred_direction_trace_cost: float | None = None,
    undesired_direction_trace_cost: float | None = None,
    # Layer-specific settings
    layers_routable: list[bool] | None = None,
    layers_preferred_direction_horizontal: list[bool] | None = None,
    # Fanout settings
    fanout_enabled: bool | None = None,
    fanout_max_passes: int | None = None,
) -> list[str]:
    """Build the Freerouting CLI command with ALL supported flags.

    Critical flags:
      -de <dsn>     : Design input
      -do <ses>     : Design output
      -mt 1         : Single-thread (prevents DRC violations, freerouting#191)
      -mp <N>       : Max routing passes
      --gui.enabled=false : Headless + suppress analytics phone-home

    Additional flags (from docs/command_line_arguments.md):
      -oit <pct>    : Optimizer improvement threshold (default 0.1%)
      -inc <list>   : Ignore net classes (e.g., GND,VCC)
      -us <strat>   : Update strategy (greedy/global/hybrid)
      -hr <m:n>     : Hybrid ratio (e.g., 1:1)
      -is <strat>   : Item selection (sequential/random/prioritized)
      -drc <path>   : DRC report JSON output
      -l <code>     : Language (en/de/zh)
      --router.*    : All router settings as CLI flags

        """
    cmd = [
        java_path,
        "-jar",
        jar_path,
        "-de",
        dsn_path,
        "-do",
        ses_path,
        "-mt",
        "1",  # Single-thread: multi-thread causes DRC violations
        "-mp",
        str(max_passes),
        "--gui.enabled=false",  # Headless + no analytics phone-home
    ]

    # --- Routing parameters ---
    if improvement_threshold is not None:
        cmd.extend(["-oit", str(improvement_threshold)])

    if ignore_net_classes:
        cmd.extend(["-inc", ",".join(ignore_net_classes)])

    # --- Optimization strategies ---
    if update_strategy:
        cmd.extend(["-us", update_strategy])

    if hybrid_ratio:
        cmd.extend(["-hr", hybrid_ratio])

    if item_selection:
        cmd.extend(["-is", item_selection])

    # --- DRC output ---
    if drc_output_path:
        cmd.extend(["-drc", drc_output_path])

    # --- Language ---
    if language:
        cmd.extend(["-l", language])

    # --- Router settings (--router.* CLI flags) ---
    if via_costs is not None:
        cmd.append(f"--router.via_costs={via_costs}")

    if plane_via_costs is not None:
        cmd.append(f"--router.plane_via_costs={plane_via_costs}")

    if start_ripup_costs is not None:
        cmd.append(f"--router.start_ripup_costs={start_ripup_costs}")

    if automatic_neckdown is not None:
        cmd.append(f"--router.automatic_neckdown={'true' if automatic_neckdown else 'false'}")

    if trace_pull_tight_accuracy is not None:
        cmd.append(f"--router.trace_pull_tight_accuracy={trace_pull_tight_accuracy}")

    if allowed_via_types is not None:
        cmd.append(f"--router.allowed_via_types={'true' if allowed_via_types else 'false'}")

    if preferred_direction_trace_cost is not None:
        cmd.append(f"--router.default_preferred_direction_trace_cost={preferred_direction_trace_cost}")

    if undesired_direction_trace_cost is not None:
        cmd.append(f"--router.default_undesired_direction_trace_cost={undesired_direction_trace_cost}")

    # --- Layer-specific settings (comma-separated per layer) ---
    if layers_routable is not None:
        cmd.append(f"--router.layers.routable={','.join(str(b).lower() for b in layers_routable)}")

    if layers_preferred_direction_horizontal is not None:
        cmd.append(
            f"--router.layers.preferred_direction_horizontal="
            f"{','.join(str(b).lower() for b in layers_preferred_direction_horizontal)}"
        )

    # --- Fanout settings ---
    if fanout_enabled is not None:
        cmd.append(f"--router.fanout.enabled={'true' if fanout_enabled else 'false'}")

    if fanout_max_passes is not None:
        cmd.append(f"--router.fanout.max_passes={fanout_max_passes}")

    return cmd


def run_freerouting(
    dsn_path: str | Path,
    ses_path: str | Path,
    max_passes: int = DEFAULT_MAX_PASSES,
    timeout: int = DEFAULT_TIMEOUT,
    *,
    # Routing parameters (from command_line_arguments.md)
    improvement_threshold: float | None = None,
    ignore_net_classes: list[str] | None = None,
    # Optimization strategies
    update_strategy: str | None = None,
    hybrid_ratio: str | None = None,
    item_selection: str | None = None,
    # DRC output
    drc_output_path: str | None = None,
    # Language
    language: str | None = None,
    # Router settings (from settings.md)
    via_costs: int | None = None,
    plane_via_costs: int | None = None,
    start_ripup_costs: int | None = None,
    automatic_neckdown: bool | None = None,
    trace_pull_tight_accuracy: int | None = None,
    allowed_via_types: bool | None = None,
    preferred_direction_trace_cost: float | None = None,
    undesired_direction_trace_cost: float | None = None,
    # Layer-specific settings
    layers_routable: list[bool] | None = None,
    layers_preferred_direction_horizontal: list[bool] | None = None,
    # Fanout settings
    fanout_enabled: bool | None = None,
    fanout_max_passes: int | None = None,
) -> FreeroutingResult:
    """Run Freerouting on a DSN file and produce a SES file.

    This is the main execution function. It:
      1. Ensures the Freerouting JAR is available (clone-on-demand)
      2. Checks for Java
      3. Executes Freerouting with streaming stdout
      4. Returns the result with log output

    Args:
        dsn_path: Path to the input Specctra DSN file.
        ses_path: Path where the output SES file will be written.
        max_passes: Maximum routing passes (default 16).
        timeout: Execution timeout in seconds (default 300).
        improvement_threshold: Optimizer improvement threshold percentage (-oit).
        ignore_net_classes: Net classes to skip during routing, e.g. ["GND", "VCC"] (-inc).
        update_strategy: Optimization strategy: "greedy", "global", or "hybrid" (-us).
        hybrid_ratio: Hybrid ratio "m:n", e.g. "1:1" (-hr, requires update_strategy="hybrid").
        item_selection: Item selection: "sequential", "random", or "prioritized" (-is).
        drc_output_path: Path for KiCad DRC JSON report output (-drc).
        language: UI language code: "en", "de", or "zh" (-l).
        via_costs: Via cost factor (--router.via_costs).
        plane_via_costs: Plane via cost factor (--router.plane_via_costs).
        start_ripup_costs: Ripup cost factor (--router.start_ripup_costs).
        automatic_neckdown: Enable automatic neckdown (--router.automatic_neckdown).
        trace_pull_tight_accuracy: Pull-tight accuracy integer (--router.trace_pull_tight_accuracy).
        allowed_via_types: Allow different via types (--router.allowed_via_types).
        preferred_direction_trace_cost: Preferred direction trace cost (--router.default_preferred_direction_trace_cost).
        undesired_direction_trace_cost: Undesired direction trace cost (--router.default_undesired_direction_trace_cost).
        layers_routable: Per-layer routable flags, e.g. [True, False] (--router.layers.routable).
        layers_preferred_direction_horizontal: Per-layer preferred direction, e.g. [True, False] (--router.layers.preferred_direction_horizontal).
        fanout_enabled: Enable SMD fanout pre-pass (--router.fanout.enabled).
        fanout_max_passes: Max fanout passes (--router.fanout.max_passes).

    Returns:
        FreeroutingResult with success status, log, and unrouted net info.
    """
    import time

    dsn = Path(dsn_path)
    ses = Path(ses_path)
    start_time = time.perf_counter()

    # Validate DSN exists
    if not dsn.exists():
        return FreeroutingResult(
            success=False,
            ses_path=None,
            mode="jar",
            log="",
            error=f"DSN file not found: {dsn}",
        )

    # Ensure JAR is available
    jar_path = ensure_freerouting_jar()
    if jar_path is None:
        return FreeroutingResult(
            success=False,
            ses_path=None,
            mode="jar",
            log="",
            error=(
                "Freerouting JAR not available. Attempted download from "
                f"{FREEROUTING_JAR_URL} but failed. "
                "Download manually and place at "
                f"{_get_jar_path()} or set FREEROUTING_JAR env var."
            ),
        )

    # Check Java
    java_path = check_java()
    if java_path is None:
        return FreeroutingResult(
            success=False,
            ses_path=None,
            mode="jar",
            log="",
            error=(
                "Java not found on PATH. Freerouting requires Java 17+. "
                "Install from https://adoptium.net/ or your system package manager."
            ),
        )

    # Build command with all CLI flags
    cmd = build_freerouting_command(
        java_path=str(java_path),
        jar_path=str(jar_path),
        dsn_path=str(dsn),
        ses_path=str(ses),
        max_passes=max_passes,
        improvement_threshold=improvement_threshold,
        ignore_net_classes=ignore_net_classes,
        update_strategy=update_strategy,
        hybrid_ratio=hybrid_ratio,
        item_selection=item_selection,
        drc_output_path=drc_output_path,
        language=language,
        via_costs=via_costs,
        plane_via_costs=plane_via_costs,
        start_ripup_costs=start_ripup_costs,
        automatic_neckdown=automatic_neckdown,
        trace_pull_tight_accuracy=trace_pull_tight_accuracy,
        allowed_via_types=allowed_via_types,
        preferred_direction_trace_cost=preferred_direction_trace_cost,
        undesired_direction_trace_cost=undesired_direction_trace_cost,
        layers_routable=layers_routable,
        layers_preferred_direction_horizontal=layers_preferred_direction_horizontal,
        fanout_enabled=fanout_enabled,
        fanout_max_passes=fanout_max_passes,
    )

    logger.info("Running Freerouting: %s", " ".join(cmd))

    # Execute with streaming stdout
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

        log_lines: list[str] = []
        assert proc.stdout is not None
        for line in proc.stdout:
            line_stripped = line.strip()
            if line_stripped:
                log_lines.append(line_stripped)
                logger.info("Freerouting: %s", line_stripped)

        proc.wait(timeout=timeout)
        elapsed = time.perf_counter() - start_time

        full_log = "\n".join(log_lines)

        if proc.returncode != 0:
            return FreeroutingResult(
                success=False,
                ses_path=ses if ses.exists() else None,
                mode="jar",
                log=full_log,
                error=f"Freerouting exited with code {proc.returncode}",
                time_seconds=elapsed,
            )

        # Check if SES was created
        if not ses.exists():
            return FreeroutingResult(
                success=False,
                ses_path=None,
                mode="jar",
                log=full_log,
                error="Freerouting completed but no SES file was produced",
                time_seconds=elapsed,
            )

        # Parse unrouted nets from log
        unrouted = _parse_unrouted_nets(full_log)

        logger.info(
            "Freerouting completed in %.1fs — %d unrouted nets",
            elapsed,
            len(unrouted),
        )

        return FreeroutingResult(
            success=True,
            ses_path=ses,
            mode="jar",
            log=full_log,
            unrouted_nets=unrouted,
            time_seconds=elapsed,
        )

    except subprocess.TimeoutExpired:
        proc.kill()
        elapsed = time.perf_counter() - start_time
        return FreeroutingResult(
            success=False,
            ses_path=ses if ses.exists() else None,
            mode="jar",
            log="\n".join(log_lines) if log_lines else "",
            error=f"Freerouting timed out after {timeout} seconds",
            time_seconds=elapsed,
        )
    except Exception as e:
        elapsed = time.perf_counter() - start_time
        return FreeroutingResult(
            success=False,
            ses_path=None,
            mode="jar",
            log="",
            error=f"Freerouting execution failed: {e}",
            time_seconds=elapsed,
        )


def _parse_unrouted_nets(log: str) -> list[str]:
    """Parse unrouted net names from Freerouting log output.

    Freerouting logs unrouted nets in various formats depending on version.
    We look for common patterns.
    """
    import re

    unrouted: list[str] = []

    # Pattern: "unrouted: NET_NAME" or "could not route NET_NAME"
    for match in re.finditer(r"(?:unrouted|could not route)[:\s]+[\"']?([^\"'\s,]+)", log, re.IGNORECASE):
        net = match.group(1).strip()
        if net and net not in unrouted:
            unrouted.append(net)

    return unrouted


# ---------------------------------------------------------------------------
# Docker fallback (future — for Linux server deployments)
# ---------------------------------------------------------------------------


def check_docker() -> str | None:
    """Check if Docker is available.

    Docker provides an alternative to local Java installation.
    Uses the official Freerouting Docker image.

    Note: Docker is primarily useful for Linux server deployments.
    On Windows, the local JAR approach is preferred (Docker Desktop is heavy).
    """
    docker_path = shutil.which("docker")
    if docker_path is None:
        return None

    # Verify Docker daemon is running
    try:
        result = subprocess.run(
            [docker_path, "info"],
            capture_output=True,
            timeout=10,
        )
        if result.returncode == 0:
            return docker_path
    except Exception:
        pass

    return None


def run_freerouting_docker(
    dsn_path: str | Path,
    ses_path: str | Path,
    max_passes: int = DEFAULT_MAX_PASSES,
    timeout: int = DEFAULT_TIMEOUT,
    docker_image: str = "ghcr.io/freerouting/freerouting:2.1.0",
) -> FreeroutingResult:
    """Run Freerouting in a Docker container (no local Java needed).

    Uses the official Freerouting Docker image from GitHub Container Registry.
    The DSN and SES files are mounted via volume.

    """
    import time

    dsn = Path(dsn_path).resolve()
    ses = Path(ses_path).resolve()
    start_time = time.perf_counter()

    docker_path = check_docker()
    if docker_path is None:
        return FreeroutingResult(
            success=False,
            ses_path=None,
            mode="docker",
            log="",
            error="Docker not available",
        )

    # Ensure output directory exists
    ses.parent.mkdir(parents=True, exist_ok=True)

    # Mount the common parent of DSN and SES
    mount_root = _common_parent(dsn, ses)
    dsn_rel = dsn.relative_to(mount_root)
    ses_rel = ses.relative_to(mount_root)

    cmd = [
        docker_path,
        "run",
        "--rm",
        "-v",
        f"{mount_root}:/work",
        docker_image,
        "-de",
        f"/work/{dsn_rel}",
        "-do",
        f"/work/{ses_rel}",
        "-mt",
        "1",
        "-mp",
        str(max_passes),
        "--gui.enabled=false",
    ]

    logger.info("Running Freerouting in Docker: %s", " ".join(cmd))

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        elapsed = time.perf_counter() - start_time

        full_log = (result.stdout or "") + "\n" + (result.stderr or "")

        if result.returncode != 0:
            return FreeroutingResult(
                success=False,
                ses_path=ses if ses.exists() else None,
                mode="docker",
                log=full_log,
                error=f"Docker Freerouting exited with code {result.returncode}",
                time_seconds=elapsed,
            )

        if not ses.exists():
            return FreeroutingResult(
                success=False,
                ses_path=None,
                mode="docker",
                log=full_log,
                error="Docker Freerouting completed but no SES file was produced",
                time_seconds=elapsed,
            )

        unrouted = _parse_unrouted_nets(full_log)

        return FreeroutingResult(
            success=True,
            ses_path=ses,
            mode="docker",
            log=full_log,
            unrouted_nets=unrouted,
            time_seconds=elapsed,
        )

    except subprocess.TimeoutExpired:
        elapsed = time.perf_counter() - start_time
        return FreeroutingResult(
            success=False,
            ses_path=None,
            mode="docker",
            log="",
            error=f"Docker Freerouting timed out after {timeout} seconds",
            time_seconds=elapsed,
        )
    except Exception as e:
        elapsed = time.perf_counter() - start_time
        return FreeroutingResult(
            success=False,
            ses_path=None,
            mode="docker",
            log="",
            error=f"Docker Freerouting failed: {e}",
            time_seconds=elapsed,
        )


def _common_parent(*paths: Path) -> Path:
    """Find the common parent directory of multiple paths."""
    parents = [p.parent for p in paths]
    common = Path(paths[0].anchor) if paths[0].anchor else Path()
    parts = parents[0].parts
    for i, part in enumerate(parts):
        if all(p.parts[i] == part if i < len(p.parts) else False for p in parents):
            common = common / part
        else:
            break
    return common or Path(".")


# ---------------------------------------------------------------------------
# Status check
# ---------------------------------------------------------------------------


def get_freerouting_status() -> dict[str, Any]:
    """Get the current Freerouting availability status.

    Returns a dict with:
      - jar_available: Whether the JAR is available
      - jar_path: Path to the JAR (or None)
      - java_available: Whether Java is available
      - java_path: Path to Java (or None)
      - docker_available: Whether Docker is available
      - ready: Whether Freerouting can run (JAR + Java, or Docker)
    """
    jar_path = ensure_freerouting_jar()
    java_path = check_java()
    docker_path = check_docker()

    ready = (jar_path is not None and java_path is not None) or docker_path is not None

    return {
        "jar_available": jar_path is not None,
        "jar_path": str(jar_path) if jar_path else None,
        "java_available": java_path is not None,
        "java_path": java_path,
        "docker_available": docker_path is not None,
        "docker_path": docker_path,
        "ready": ready,
        "mode": "jar" if (jar_path and java_path) else ("docker" if docker_path else "none"),
    }
