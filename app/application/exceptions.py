class IdempotencyConflictError(Exception):
    pass


class IdempotencyClaimConflictError(Exception):
    """Raised when another transaction already claimed the same idempotency scope."""


class ServiceUnavailableError(Exception):
    pass
