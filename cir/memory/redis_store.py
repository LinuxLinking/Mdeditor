"""TTL key/value store.

Default backend is in-process (sufficient for demo/tests); ``RedisTTLStore``
provides the production adapter with the same contract.
"""

from __future__ import annotations

import fnmatch
import json
import time
from typing import Any


class TTLStore:
    """Minimal Redis-like store with hash/list/string operations."""

    def __init__(self, clock: Any | None = None) -> None:
        self._clock = clock or time.time
        self._data: dict[str, Any] = {}
        self._expires: dict[str, float] = {}

    def _purge(self, key: str) -> None:
        deadline = self._expires.get(key)
        if deadline is not None and deadline <= self._clock():
            self._data.pop(key, None)
            self._expires.pop(key, None)

    def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        self._data[key] = value
        if ttl is None:
            self._expires.pop(key, None)
        else:
            self._expires[key] = self._clock() + ttl

    def get(self, key: str, default: Any = None) -> Any:
        self._purge(key)
        return self._data.get(key, default)

    def delete(self, key: str) -> int:
        existed = key in self._data
        self._data.pop(key, None)
        self._expires.pop(key, None)
        return 1 if existed else 0

    def exists(self, key: str) -> bool:
        self._purge(key)
        return key in self._data

    def keys(self, pattern: str = "*") -> list[str]:
        self._purge_all()
        return sorted(key for key in self._data if fnmatch.fnmatchcase(key, pattern))

    def hset(self, key: str, mapping: dict[str, Any]) -> None:
        current = self.get(key)
        if not isinstance(current, dict):
            current = {}
        current.update(mapping)
        self._data[key] = current

    def hgetall(self, key: str) -> dict[str, Any]:
        value = self.get(key)
        return dict(value) if isinstance(value, dict) else {}

    def rpush(self, key: str, value: Any) -> int:
        current = self.get(key)
        if not isinstance(current, list):
            current = []
        current.append(value)
        self._data[key] = current
        return len(current)

    def lrange(self, key: str, start: int = 0, end: int | None = None) -> list[Any]:
        value = self.get(key)
        if not isinstance(value, list):
            return []
        if end is None:
            return list(value[start:])
        return list(value[start : end + 1])

    def expire(self, key: str, ttl: int) -> bool:
        if key not in self._data:
            return False
        self._expires[key] = self._clock() + ttl
        return True

    def ttl(self, key: str) -> int:
        self._purge(key)
        if key not in self._data:
            return -2
        deadline = self._expires.get(key)
        if deadline is None:
            return -1
        return max(0, int(deadline - self._clock()))

    def _purge_all(self) -> None:
        for key in list(self._expires):
            self._purge(key)

    def size(self) -> int:
        self._purge_all()
        return len(self._data)

    def clear(self) -> None:
        self._data.clear()
        self._expires.clear()


class RedisTTLStore:
    """Production adapter. Requires the optional ``redis`` dependency."""

    def __init__(self, url: str) -> None:
        try:
            import redis
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError("RedisTTLStore requires the 'redis' package (pip install redis)") from exc
        self._client = redis.Redis.from_url(url, decode_responses=True)

    def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        self._client.set(key, json.dumps(value, ensure_ascii=False), ex=ttl)

    def get(self, key: str, default: Any = None) -> Any:
        raw = self._client.get(key)
        return default if raw is None else json.loads(raw)

    def delete(self, key: str) -> int:
        return int(self._client.delete(key))

    def exists(self, key: str) -> bool:
        return bool(self._client.exists(key))

    def keys(self, pattern: str = "*") -> list[str]:
        return sorted(self._client.keys(pattern))

    def hset(self, key: str, mapping: dict[str, Any]) -> None:
        self._client.hset(
            key,
            mapping={field: json.dumps(value, ensure_ascii=False) for field, value in mapping.items()},
        )

    def hgetall(self, key: str) -> dict[str, Any]:
        return {field: json.loads(value) for field, value in self._client.hgetall(key).items()}

    def rpush(self, key: str, value: Any) -> int:
        return int(self._client.rpush(key, json.dumps(value, ensure_ascii=False)))

    def lrange(self, key: str, start: int = 0, end: int | None = None) -> list[Any]:
        stop = -1 if end is None else end
        return [json.loads(value) for value in self._client.lrange(key, start, stop)]

    def expire(self, key: str, ttl: int) -> bool:
        return bool(self._client.expire(key, ttl))

    def ttl(self, key: str) -> int:
        return int(self._client.ttl(key))
