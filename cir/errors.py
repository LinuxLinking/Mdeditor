"""Shared exceptions for CIR."""


class CIRException(Exception):
    """Base class for all CIR errors."""


class IntentValidationError(CIRException):
    """Raised when an Intent DSL document violates the schema."""


class ProbeNotAllowed(CIRException):
    """Raised when a probe tries to run outside the read-only allowlist."""


class ToolNotFound(CIRException):
    """Raised when a tool is invoked but not registered."""


class ActionNotAllowed(CIRException):
    """Raised when an action violates the intent's allowed_actions or a guard hook."""


class ConflictUnresolved(CIRException):
    """Raised when no candidate resolution can be executed and verified."""


class CheckpointNotFound(CIRException):
    """Raised on rollback to an unknown checkpoint."""
