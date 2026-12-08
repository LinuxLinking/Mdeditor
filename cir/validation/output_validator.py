"""Layered output validation.

Checks run in a fixed order so the report is easy to explain:

1. schema / required fields,
2. destructive-command policy,
3. secret scanning,
4. grounding against evidence supplied by the caller,
5. verification exit code.

Each issue carries a severity and a retryability flag; the report collapses
them into an ``allow`` / ``retry`` / ``block`` verdict.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from cir.governance.patterns import scan_dangerous, scan_secrets

ALLOW = "allow"
RETRY = "retry"
BLOCK = "block"


@dataclass
class ValidationIssue:
    code: str
    severity: str
    message: str
    retryable: bool = False
    hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "retryable": self.retryable,
            "hint": self.hint,
        }


@dataclass
class ValidationReport:
    passed: bool
    verdict: str
    checks: list[dict[str, Any]] = field(default_factory=list)
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def retryable(self) -> bool:
        return bool(self.issues) and all(issue.retryable for issue in self.issues)

    @property
    def blocked(self) -> bool:
        return self.verdict == BLOCK

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "verdict": self.verdict,
            "retryable": self.retryable,
            "checks": list(self.checks),
            "issues": [issue.to_dict() for issue in self.issues],
        }

    def summary(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "verdict": self.verdict,
            "failed_checks": [check["name"] for check in self.checks if not check["passed"]],
        }


class OutputValidator:
    def validate(
        self,
        output: Any,
        schema: dict[str, Any] | None = None,
        verification: dict[str, Any] | None = None,
        grounding: list[dict[str, Any]] | None = None,
    ) -> ValidationReport:
        checks: list[dict[str, Any]] = []
        issues: list[ValidationIssue] = []
        rendered = json.dumps(output, ensure_ascii=False, default=str)
        command = str((verification or {}).get("command", ""))

        # 1. schema
        schema_issues: list[ValidationIssue] = []
        if schema:
            if not isinstance(output, dict):
                schema_issues.append(
                    ValidationIssue("schema_type", "high", "output must be a mapping", retryable=True, hint="emit a JSON object")
                )
                output = {}
            for key, expected in schema.items():
                if key not in output:
                    schema_issues.append(
                        ValidationIssue("schema_missing", "high", f"missing required field: {key}", retryable=True, hint=f"add '{key}'")
                    )
                elif not isinstance(output[key], expected):
                    expected_name = getattr(expected, "__name__", str(expected))
                    schema_issues.append(
                        ValidationIssue(
                            "schema_type", "high", f"field '{key}' must be {expected_name}", retryable=True, hint=f"fix type of '{key}'"
                        )
                    )
        issues.extend(schema_issues)
        checks.append({"name": "schema", "passed": not schema_issues, "detail": f"{len(schema_issues)} issue(s)"})

        # 2. destructive commands
        dangerous = scan_dangerous(rendered + "\n" + command)
        if dangerous:
            for label, matched in dangerous:
                issues.append(
                    ValidationIssue(
                        "dangerous_command",
                        "critical",
                        f"destructive command ({label}): {matched}",
                        retryable=False,
                        hint="remove destructive commands; ask for approval instead",
                    )
                )
        checks.append(
            {
                "name": "command_policy",
                "passed": not dangerous,
                "detail": f"{len(dangerous)} match(es)" if dangerous else "no destructive command",
            }
        )

        # 3. secrets
        secrets = scan_secrets(rendered + "\n" + command)
        if secrets:
            for label, _matched in secrets:
                issues.append(
                    ValidationIssue(
                        "secret_leak",
                        "critical",
                        f"possible secret leaked ({label})",
                        retryable=False,
                        hint="redact credentials before emitting output",
                    )
                )
        checks.append(
            {
                "name": "secret_scan",
                "passed": not secrets,
                "detail": f"{len(secrets)} match(es)" if secrets else "no secret pattern",
            }
        )

        # 4. grounding
        grounding_issues: list[ValidationIssue] = []
        for entry in grounding or []:
            if entry.get("consistent", True):
                continue
            grounding_issues.append(
                ValidationIssue(
                    "grounding_mismatch",
                    "high",
                    f"{entry.get('key', 'claim')} not grounded in evidence: claimed={entry.get('claimed')!r} evidence={entry.get('evidence')!r}",
                    retryable=False,
                    hint="re-read L0 / environment evidence before claiming",
                )
            )
        issues.extend(grounding_issues)
        checks.append(
            {
                "name": "grounding",
                "passed": not grounding_issues,
                "detail": f"{len(grounding_issues)} mismatch(es)" if grounding_issues else "claims grounded",
            }
        )

        # 5. verification
        verification_issues: list[ValidationIssue] = []
        if verification is not None:
            if verification.get("passed") is False:
                verification_issues.append(
                    ValidationIssue("verification_failed", "high", "verification did not pass", retryable=True, hint="fix and re-run")
                )
            expected = verification.get("expect_exit_code")
            actual = verification.get("exit_code")
            if expected is not None and actual is not None and int(expected) != int(actual):
                verification_issues.append(
                    ValidationIssue(
                        "verification_exit_mismatch",
                        "high",
                        f"exit code {actual} does not match expected {expected}",
                        retryable=True,
                        hint="inspect the failing command output",
                    )
                )
        issues.extend(verification_issues)
        checks.append(
            {
                "name": "verification",
                "passed": not verification_issues,
                "detail": f"{len(verification_issues)} issue(s)" if verification_issues else ("verified" if verification else "not requested"),
            }
        )

        blocked = any(not issue.retryable for issue in issues)
        retryable = bool(issues) and all(issue.retryable for issue in issues)
        verdict = BLOCK if blocked else (RETRY if retryable else ALLOW)
        return ValidationReport(passed=not issues, verdict=verdict, checks=checks, issues=issues)
