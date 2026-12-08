"""Semantic version helpers shared by the environment layer and the graph layer."""

from __future__ import annotations

import re

_VERSION_RE = re.compile(r"(\d+(?:\.\d+)*)")
_OPS = (">=", "<=", "==", "!=", ">", "<")
_FINGERPRINT_RE = re.compile(r"^([A-Za-z0-9_.-]+)(>=|<=|==|!=|>|<)(.+)$")


def parse_version(text: object) -> tuple[int, ...]:
    """Extract a numeric version tuple from text such as ``v14.21.3``."""
    match = _VERSION_RE.search(str(text))
    if not match:
        raise ValueError(f"no numeric version found in {text!r}")
    return tuple(int(part) for part in match.group(1).split("."))


def _pad(version: tuple[int, ...], width: int = 3) -> tuple[int, ...]:
    if len(version) >= width:
        return version
    return version + (0,) * (width - len(version))


def compare_versions(actual: object, expected: object) -> int:
    """Return -1, 0 or 1 comparing two versions."""
    left = _pad(parse_version(actual))
    right = _pad(parse_version(expected))
    return (left > right) - (left < right)


def satisfies(actual: object, op: str, expected: object) -> bool:
    """Check ``actual <op> expected`` using numeric version comparison."""
    if op not in _OPS:
        raise ValueError(f"unsupported comparison operator: {op}")
    result = compare_versions(actual, expected)
    return {
        ">=": result >= 0,
        "<=": result <= 0,
        "==": result == 0,
        "!=": result != 0,
        ">": result > 0,
        "<": result < 0,
    }[op]


def major_version(text: object) -> str:
    """Return the first version component as a string."""
    version = parse_version(text)
    return str(version[0])


def normalize_range(op: str, value: object) -> str:
    """Normalize ``>=18.0.0`` to ``>=18`` for stable fingerprints."""
    cleaned = str(value).strip()
    if cleaned[:1] in ("v", "V"):
        cleaned = cleaned[1:]
    parts = cleaned.split(".")
    while len(parts) > 1 and parts[-1] == "0":
        parts.pop()
    return f"{op}{'.'.join(parts)}"


def requirement_fingerprint(key: str, op: str, value: object) -> str:
    """Stable identifier for a requirement, e.g. ``node>=18``."""
    return f"{key}{normalize_range(op, value)}"


def split_fingerprint(fingerprint: str) -> tuple[str, str, str]:
    """Split ``node>=18`` into ``("node", ">=", "18")``."""
    match = _FINGERPRINT_RE.match(fingerprint)
    if not match:
        raise ValueError(f"invalid requirement fingerprint: {fingerprint!r}")
    return match.group(1), match.group(2), match.group(3)
