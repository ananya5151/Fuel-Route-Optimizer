"""Tiny cache helpers built on Django's cache framework."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

from django.core.cache import cache


def _key(prefix: str, payload: Any) -> str:
    blob = json.dumps(payload, sort_keys=True, default=str).encode()
    digest = hashlib.sha1(blob).hexdigest()[:16]
    return f"{prefix}:{digest}"


def memoize(prefix: str, ttl: int = 3600) -> Callable:
    """Decorator: cache a function's result by its arguments via Django cache."""

    def decorator(func: Callable) -> Callable:
        def wrapper(*args, **kwargs):
            key = _key(prefix, {"args": args, "kwargs": kwargs})
            hit = cache.get(key)
            if hit is not None:
                return hit
            result = func(*args, **kwargs)
            cache.set(key, result, ttl)
            return result

        wrapper.__wrapped__ = func  # type: ignore[attr-defined]
        return wrapper

    return decorator
