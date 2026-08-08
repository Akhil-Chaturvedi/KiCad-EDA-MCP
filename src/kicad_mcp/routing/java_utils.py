"""Java runtime detection and auto-download from Adoptium.

Adapted from the KiCad Freerouting plugin's ``java_utils.py``
(https://github.com/freerouting/freerouting, GPLv3).

The Freerouting API server requires Java 21+ (Freerouting v2.x).
This module detects the local Java version and, if insufficient,
downloads a JRE from the Adoptium API (https://api.adoptium.net).

Search order:
    1. System PATH (``shutil.which("java")``)
    2. Previously downloaded JRE in temp folder
    3. macOS Homebrew OpenJDK
    4. ``JAVA_HOME`` environment variable
    5. Auto-download from Adoptium (if enabled)
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

logger = logging.getLogger(__name__)

# Minimum Java major version for the Freerouting API server.
# Freerouting v2.x requires Java 21+.  v2.3.0 requires Java 25+.
JAVA_MIN_MAJOR_FOR_API = 21

# Folder where downloaded JREs are cached.
JRE_TEMP_FOLDER = Path(tempfile.gettempdir()) / "freerouting" / "jre"

# Adoptium API endpoint for fetching the latest JRE download URL.
ADOPTIUM_API_URL = (
    "https://api.adoptium.net/v3/assets/latest/{version}/hotspot"
    "?image_type=jre&os={os}&architecture={arch}"
)

# macOS Homebrew OpenJDK path.
MAC_HOMEBREW_JAVA_PATH = "/opt/homebrew/opt/openjdk/bin/java"


def detect_os_architecture() -> tuple[str, str]:
    """Return normalized (os_name, architecture) strings.

    Returns:
        (os_name, architecture) where os_name is "windows", "linux", or "mac"
        and architecture is "x64", "x86", or "aarch64".
    """
    os_name = platform.system().lower()
    architecture = platform.machine().lower()

    if architecture in ("amd64", "x86_64"):
        architecture = "x64"
    elif architecture == "i386":
        architecture = "x86"
    elif architecture in ("arm64", "aarch64"):
        architecture = "aarch64"

    if os_name == "darwin":
        os_name = "mac"

    return os_name, architecture


def get_java_major_version(java_path: str) -> int:
    """Get the major Java version from the given java executable.

    Returns:
        Major version number (e.g. 17, 21, 25).  Returns 0 on error.
    """
    try:
        result = subprocess.run(
            [java_path, "-version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        output = result.stderr or result.stdout
        match = re.search(r'version "(\d+)', output)
        if match:
            return int(match.group(1))
    except Exception:
        pass
    return 0


def find_java_for_api_server() -> str | None:
    """Find a Java 21+ executable for the Freerouting API server.

    Search order:
        1. System PATH
        2. Previously downloaded JRE in temp folder
        3. macOS Homebrew
        4. JAVA_HOME

    Returns:
        Path to java executable, or None if not found.
    """
    os_name, _ = detect_os_architecture()

    # 1. System PATH
    java_exe = shutil.which("java")
    if java_exe:
        major = get_java_major_version(java_exe)
        if major >= JAVA_MIN_MAJOR_FOR_API:
            logger.info(f"Found Java {major} in PATH: {java_exe}")
            return java_exe
        logger.info(f"Java {major} in PATH too old (need {JAVA_MIN_MAJOR_FOR_API}+)")

    # 2. Temp folder (previously downloaded)
    if JRE_TEMP_FOLDER.exists():
        for pattern in ("jdk-2*/bin/java", "jdk-2*/bin/java.exe"):
            for p in sorted(JRE_TEMP_FOLDER.glob(pattern), reverse=True):
                major = get_java_major_version(str(p))
                if major >= JAVA_MIN_MAJOR_FOR_API:
                    logger.info(f"Found cached JRE {major}: {p}")
                    return str(p)

    # 3. macOS Homebrew
    if os_name == "mac":
        hb = Path(MAC_HOMEBREW_JAVA_PATH)
        if hb.is_file():
            major = get_java_major_version(str(hb))
            if major >= JAVA_MIN_MAJOR_FOR_API:
                return str(hb)

    # 4. JAVA_HOME
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        exe = Path(java_home) / "bin" / "java"
        if os_name == "windows":
            exe = exe.with_suffix(".exe")
        if exe.is_file():
            major = get_java_major_version(str(exe))
            if major >= JAVA_MIN_MAJOR_FOR_API:
                return str(exe)

    return None


def download_jre(version: int = 21) -> str | None:
    """Download and extract a JRE from Adoptium.

    Args:
        version: Major Java version to download (default 21).

    Returns:
        Path to the java executable, or None on failure.
    """
    os_name, arch = detect_os_architecture()
    logger.info(f"Downloading JRE {version} for {os_name}/{arch}")

    # Query Adoptium API.
    url = ADOPTIUM_API_URL.format(version=version, os=os_name, arch=arch)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "KiCad-EDA-MCP/1.0"})
        with urllib.request.urlopen(req, timeout=30) as response:
            info = json.loads(response.read())[0]

        semver = info["version"]["semver"]
        download_url = info["binary"]["package"]["link"]
        logger.info(f"Latest JRE {version}: {semver} from {download_url}")
    except Exception as e:
        logger.error(f"Failed to query Adoptium API: {e}")
        return None

    # Check if already downloaded.
    expected_dir = JRE_TEMP_FOLDER / f"jdk-{semver}-jre"
    expected_exe = expected_dir / "bin" / ("java.exe" if os_name == "windows" else "java")
    if expected_exe.is_file():
        logger.info(f"JRE {semver} already cached at {expected_exe}")
        return str(expected_exe)

    # Download.
    JRE_TEMP_FOLDER.mkdir(parents=True, exist_ok=True)
    archive_path = JRE_TEMP_FOLDER / f"jre-{semver}.tar.gz"

    logger.info(f"Downloading {download_url}...")
    try:
        urllib.request.urlretrieve(download_url, str(archive_path))
        logger.info("Download complete.")
    except Exception as e:
        logger.error(f"Failed to download JRE: {e}")
        return None

    # Extract.
    logger.info("Extracting...")
    try:
        import tarfile

        with tarfile.open(archive_path, "r:gz") as tar:
            tar.extractall(path=str(JRE_TEMP_FOLDER))
        logger.info("Extraction complete.")
    except Exception as e:
        logger.error(f"Failed to extract JRE: {e}")
        return None
    finally:
        archive_path.unlink(missing_ok=True)

    # Verify.
    if expected_exe.is_file():
        logger.info(f"JRE installed at {expected_exe}")
        return str(expected_exe)

    # Try to find the extracted java executable.
    for pattern in ("jdk-2*/bin/java", "jdk-2*/bin/java.exe"):
        for p in sorted(JRE_TEMP_FOLDER.glob(pattern), reverse=True):
            major = get_java_major_version(str(p))
            if major >= version:
                return str(p)

    logger.error("JRE extraction succeeded but executable not found")
    return None


def ensure_java_for_api_server(auto_download: bool = False) -> str | None:
    """Ensure Java 21+ is available for the Freerouting API server.

    Args:
        auto_download: If True, download JRE from Adoptium if not found.

    Returns:
        Path to java executable, or None if not available.
    """
    # Try to find existing Java 21+.
    java_path = find_java_for_api_server()
    if java_path:
        return java_path

    # Auto-download if enabled.
    if auto_download:
        logger.info("Java 21+ not found locally. Downloading from Adoptium...")
        return download_jre(21)

    return None
