"""
KiCad CLI detection and execution manager.

Provides a single source of truth for locating kicad-cli across platforms
with caching and configuration support.
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
import time
from typing import Optional

from .. import config

logger = logging.getLogger(__name__)


class KiCadCLIError(Exception):
    """Raised when KiCad CLI operations fail."""

    pass


class KiCadCLIManager:
    """
    Manages KiCad CLI detection and validation across platforms.

    Provides caching and fallback mechanisms for reliable CLI access.
    """

    def __init__(self) -> None:
        self._cached_cli_path: Optional[str] = None
        self._cache_validated: bool = False
        self._system: str = platform.system()

    def find_kicad_cli(self, force_refresh: bool = False) -> Optional[str]:
        """
        Find the KiCad CLI executable path.

        Args:
            force_refresh: Force re-detection even if cached.

        Returns:
            Path to kicad-cli executable or None if not found.
        """
        if self._cached_cli_path and not force_refresh and self._cache_validated:
            return self._cached_cli_path

        cli_path = self._detect_cli_path()

        if cli_path:
            if self._validate_cli_path(cli_path):
                self._cached_cli_path = cli_path
                self._cache_validated = True
                logger.info("Found KiCad CLI at: %s", cli_path)
                return cli_path
            logger.warning("Found KiCad CLI at %s but validation failed", cli_path)

        self._cached_cli_path = None
        self._cache_validated = False
        logger.warning("KiCad CLI not found on this system")
        return None

    def get_cli_path(self, required: bool = True) -> Optional[str]:
        """Get KiCad CLI path, raising exception if not found and required."""
        cli_path = self.find_kicad_cli()
        if cli_path is None and required:
            raise KiCadCLIError(
                "KiCad CLI not found. Please install KiCad or set KICAD_CLI_PATH environment variable."
            )
        return cli_path

    def is_available(self) -> bool:
        """Check if KiCad CLI is available."""
        return self.find_kicad_cli() is not None

    def get_version(self) -> Optional[str]:
        """Get KiCad CLI version string."""
        cli_path = self.find_kicad_cli()
        if not cli_path:
            return None
        try:
            result = subprocess.run(
                [cli_path, "version"],
                capture_output=True,
                text=True,
                timeout=config.TIMEOUTS["kicad_cli_version_check"],
            )
            if result.returncode == 0:
                return result.stdout.strip()
        except (subprocess.SubprocessError, OSError) as e:
            logger.warning("Failed to get KiCad CLI version: %s", e)
        return None

    def _detect_cli_path(self) -> Optional[str]:
        """Detect KiCad CLI path using platform-specific strategies."""
        # 1. Check environment variable
        env_path = config.KICAD_CLI_PATH
        if env_path and os.path.isfile(env_path):
            logger.info("Using KiCad CLI from environment: %s", env_path)
            return env_path

        # 2. Try system PATH
        cli_name = "kicad-cli.exe" if self._system == "Windows" else "kicad-cli"
        system_path = shutil.which(cli_name)
        if system_path:
            logger.info("Found KiCad CLI in system PATH: %s", system_path)
            return system_path

        # 3. Try platform-specific common locations
        for path in config.KICAD_CLI_CANDIDATES:
            if os.path.isfile(path):
                logger.info("Found KiCad CLI at common location: %s", path)
                return path

        return None

    def _validate_cli_path(self, cli_path: str) -> bool:
        """
        Validate that a CLI path is working.

        The --version probe is retried a few times with backoff to handle
        cold-start transient failures on busy CI runners.
        """
        attempts = max(1, config.CLI_VALIDATE_ATTEMPTS)
        for attempt in range(attempts):
            try:
                result = subprocess.run(
                    [cli_path, "version"],
                    capture_output=True,
                    text=True,
                    timeout=config.TIMEOUTS["kicad_cli_version_check"],
                )
                if result.returncode == 0:
                    return True
                logger.debug(
                    "KiCad CLI validation attempt %d/%d for %s exited %s",
                    attempt + 1, attempts, cli_path, result.returncode,
                )
            except (subprocess.SubprocessError, OSError) as e:
                logger.debug(
                    "KiCad CLI validation attempt %d/%d for %s failed: %s",
                    attempt + 1, attempts, cli_path, e,
                )
            if attempt < attempts - 1:
                time.sleep(config.CLI_VALIDATE_BACKOFF)
        return False


# ---------------------------------------------------------------------------
# Global instance + convenience functions
# ---------------------------------------------------------------------------

_cli_manager: Optional[KiCadCLIManager] = None


def get_cli_manager() -> KiCadCLIManager:
    """Get the global KiCad CLI manager instance."""
    global _cli_manager
    if _cli_manager is None:
        _cli_manager = KiCadCLIManager()
    return _cli_manager


def find_kicad_cli(force_refresh: bool = False) -> Optional[str]:
    """Convenience function to find KiCad CLI path."""
    return get_cli_manager().find_kicad_cli(force_refresh)


def get_kicad_cli_path(required: bool = True) -> Optional[str]:
    """Convenience function to get KiCad CLI path."""
    return get_cli_manager().get_cli_path(required)


def is_kicad_cli_available() -> bool:
    """Convenience function to check if KiCad CLI is available."""
    return get_cli_manager().is_available()


def get_kicad_version() -> Optional[str]:
    """Convenience function to get KiCad CLI version."""
    return get_cli_manager().get_version()
