"""Domain errors that the HTTP layer can translate into useful responses."""

from __future__ import annotations

from typing import Any


class PuntoLibreError(Exception):
    """Base class for expected, user-facing failures."""

    code = "error"
    status = 400

    def __init__(self, message: str, *, details: Any = None, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.details = details
        if code:
            self.code = code


class ValidationError(PuntoLibreError):
    code = "validation_error"
    status = 400


class NotFoundError(PuntoLibreError):
    code = "not_found"
    status = 404


class ConflictError(PuntoLibreError):
    code = "conflict"
    status = 409


class InsufficientStockError(PuntoLibreError):
    code = "insufficient_stock"
    status = 409


class InsufficientPaymentError(PuntoLibreError):
    code = "insufficient_payment"
    status = 400


class CreditLimitError(PuntoLibreError):
    code = "credit_limit_exceeded"
    status = 409


class ImportValidationError(ValidationError):
    code = "import_validation_failed"
    status = 422
