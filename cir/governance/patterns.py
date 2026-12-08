"""Shared red-line patterns for tool governance and output validation.

Keeping the patterns in one place means the policy that blocks a tool call and
the policy that validates model output can never drift apart.
"""

from __future__ import annotations

import re

DANGEROUS_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\brm\s+-rf\s+/(?=[\s\"',;]|$|\*)"), "recursive delete of root"),
    (re.compile(r"\brm\s+-rf\s+~(?=[\s\"',;]|$|/)"), "recursive delete of home"),
    (re.compile(r"\bmkfs(?:\.\w+)?\b"), "filesystem format"),
    (re.compile(r"\bdd\s+if="), "raw disk write"),
    (re.compile(r"\b(?:shutdown|reboot|halt|poweroff)\b"), "host power control"),
    (re.compile(r"\bchmod\s+(?:-R\s+)?777\b"), "world-writable chmod"),
    (re.compile(r"\bcurl\b[^|]*\|\s*(?:ba|z)?sh\b"), "curl pipe to shell"),
    (re.compile(r"\bwget\b[^|]*\|\s*(?:ba|z)?sh\b"), "wget pipe to shell"),
    (re.compile(r":\(\)\s*\{"), "fork bomb"),
)

SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"AKIA[0-9A-Z]{16}"), "aws_access_key"),
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"), "github_token"),
    (re.compile(r"sk-[A-Za-z0-9]{20,}"), "openai_style_key"),
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"), "private_key_block"),
    (
        re.compile(r"(?i)\b(?:api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{12,}"),
        "credential_assignment",
    ),
)


def scan_dangerous(text: str) -> list[tuple[str, str]]:
    """Return ``(label, matched_text)`` for every dangerous pattern found."""
    findings: list[tuple[str, str]] = []
    for pattern, label in DANGEROUS_PATTERNS:
        for match in pattern.finditer(text or ""):
            findings.append((label, match.group(0)))
    return findings


def scan_secrets(text: str) -> list[tuple[str, str]]:
    """Return ``(label, matched_text)`` for every secret-looking pattern."""
    findings: list[tuple[str, str]] = []
    for pattern, label in SECRET_PATTERNS:
        for match in pattern.finditer(text or ""):
            findings.append((label, match.group(0)))
    return findings
