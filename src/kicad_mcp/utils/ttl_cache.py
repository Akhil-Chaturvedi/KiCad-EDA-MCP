"""
TTL cache decorator — time-based caching for expensive queries.

Prevents redundant computation when the same query is called multiple times
within a short window (e.g., during a design review where the agent makes
several queries in rapid succession).

Usage::

    from .ttl_cache import ttl_cache

    @ttl_cache(ttl_seconds=2)
    async def get_board_info():
        ...
"""

from __future__ import annotations

import functools
import time
from typing import Any, Callable


def ttl_cache(ttl_seconds: float = 2.0) -> Callable:
    """Decorator that caches function results for ``ttl_seconds``.

    Cache key is based on the function name and arguments.
    Works with both sync and async functions.

    Args:
        ttl_seconds: How long to cache results. Default 2 seconds.
    """

    def decorator(fn: Callable) -> Callable:
        _cache: dict[str, tuple[float, Any]] = {}

        def _make_key(args: tuple, kwargs: dict) -> str:
            """Build a cache key from arguments."""
            try:
                return f"{fn.__name__}:{args}:{sorted(kwargs.items())}"
            except TypeError:
                # Unhashable args — skip caching
                return ""

        if functools.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                key = _make_key(args, kwargs)
                if not key:
                    return await fn(*args, **kwargs)
                now = time.time()
                if key in _cache:
                    cached_time, cached_val = _cache[key]
                    if now - cached_time < ttl_seconds:
                        return cached_val
                result = await fn(*args, **kwargs)
                _cache[key] = (now, result)
                return result

            async_wrapper.cache_clear = _cache.clear  # type: ignore[attr-defined]
            return async_wrapper

        @functools.wraps(fn)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            key = _make_key(args, kwargs)
            if not key:
                return fn(*args, **kwargs)
            now = time.time()
            if key in _cache:
                cached_time, cached_val = _cache[key]
                if now - cached_time < ttl_seconds:
                    return cached_val
            result = fn(*args, **kwargs)
            _cache[key] = (now, result)
            return result

        sync_wrapper.cache_clear = _cache.clear  # type: ignore[attr-defined]
        return sync_wrapper

    return decorator
