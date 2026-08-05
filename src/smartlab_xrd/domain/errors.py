class DomainError(Exception):
    """Base error for deterministic domain failures."""


class SafetyViolation(DomainError):
    """A requested operation violates a safety rule."""


class StaleActionError(SafetyViolation):
    """The action was planned against an observation that is no longer current."""


class UnknownStateError(DomainError):
    """The state machine cannot make a safe transition."""
