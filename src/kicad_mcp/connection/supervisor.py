"""
Supervisor — background health monitoring and idle-TTL cleanup for KiCad instances.

Periodically checks if the auto-launched KiCad is still alive and whether it has
been idle beyond the configured TTL. Idle instances are shut down to free resources.

"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

from .. import config
from .instance_manager import KiCadInstanceManager

logger = logging.getLogger(__name__)


class KiCadSupervisor:
    """Supervises KiCad instances with health monitoring and idle timeout."""

    def __init__(
        self,
        instance_manager: KiCadInstanceManager,
        health_check_interval: float = 60.0,
        idle_ttl: float = 1800.0,
    ) -> None:
        self.instance_manager = instance_manager
        self.health_check_interval = health_check_interval
        self.idle_ttl = idle_ttl
        self._task: Optional[asyncio.Task] = None
        self._running = False

    async def start(self) -> None:
        """Start the supervisor background task."""
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run())
        logger.info(
            "Started KiCad supervisor (interval=%.0fs, idle_ttl=%.0fs)",
            self.health_check_interval,
            self.idle_ttl,
        )

    async def stop(self) -> None:
        """Stop the supervisor."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run(self) -> None:
        """Main supervisor loop."""
        while self._running:
            try:
                await self._health_check()
                await asyncio.sleep(self.health_check_interval)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.debug("Supervisor check error: %s", e)
                await asyncio.sleep(self.health_check_interval)

    async def _health_check(self) -> None:
        """Check health of the tracked instance and clean up stale/idle ones."""
        instance = self.instance_manager.get_instance()
        if instance is None:
            return

        # Check if process is alive
        if not instance.is_alive():
            logger.warning("KiCad instance PID %d is no longer alive", instance.pid)
            await self.instance_manager.shutdown()
            return

        # Check idle timeout (only for auto-launched instances)
        if instance.auto_launched and self.idle_ttl > 0:
            idle_time = time.time() - instance.last_active
            if idle_time > self.idle_ttl:
                logger.info(
                    "KiCad instance PID %d idle for %.0fs (TTL=%.0fs) — shutting down",
                    instance.pid,
                    idle_time,
                    self.idle_ttl,
                )
                await self.instance_manager.shutdown()


# ---------------------------------------------------------------------------
# Global instance
# ---------------------------------------------------------------------------

_supervisor: Optional[KiCadSupervisor] = None


def get_supervisor(instance_manager: KiCadInstanceManager | None = None) -> KiCadSupervisor:
    """Get or create the global supervisor instance."""
    global _supervisor
    if _supervisor is None:
        from .instance_manager import get_instance_manager

        mgr = instance_manager or get_instance_manager()
        _supervisor = KiCadSupervisor(
            instance_manager=mgr,
            health_check_interval=config.SUPERVISOR_INTERVAL,
            idle_ttl=config.KICAD_IDLE_TTL,
        )
    return _supervisor
