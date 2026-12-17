"""Panama payment rails and the boundary for future verified payment APIs."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
from dataclasses import dataclass
from typing import Protocol

from .errors import ValidationError

PAYMENT_METHODS = ("cash", "card", "clave", "yappy", "ach", "transfer")
PAYMENT_ORDER = ("cash", "yappy", "clave", "card", "ach", "transfer")
PAYMENT_LABELS = {
    "cash": "Efectivo",
    "card": "Tarjeta",
    "clave": "Clave",
    "yappy": "Yappy",
    "ach": "ACH Directo",
    "transfer": "Transferencia",
}

# The legacy sales.payment_method CHECK only knows these three settlement classes.
# The effective rail is stored in payment_rail (for example yappy or clave).
LEGACY_PAYMENT_CLASS = {
    "cash": "cash",
    "card": "card",
    "clave": "card",
    "yappy": "transfer",
    "ach": "transfer",
    "transfer": "transfer",
}


@dataclass(frozen=True)
class PaymentCapture:
    method: str
    reference: str


class PaymentCaptureGateway(Protocol):
    """Authorizes a payment that is already confirmed at the edge.

    A future API-backed gateway (for example a Banco General Yappy en Caja
    integration) must verify the provider transaction before returning. It must
    never mark an unconfirmed intent as captured.
    """

    def capture(
        self, *, method: str, total_cents: int, reference: str | None
    ) -> PaymentCapture: ...


class ManualPaymentGateway:
    """Records cash and payments confirmed on an external terminal or wallet.

    This is intentionally not a fake API client. Yappy, Clave and ACH are
    confirmed at the bank's app/terminal today, and the cashier records the
    provider confirmation as an auditable reference.
    """

    def capture(
        self, *, method: str, total_cents: int, reference: str | None
    ) -> PaymentCapture:
        if method not in PAYMENT_METHODS:
            raise ValidationError("El método de pago no está soportado.")
        if reference is not None and not isinstance(reference, str):
            raise ValidationError("La referencia de pago debe ser texto.")
        normalized = (reference or "").strip()
        if method != "cash" and not normalized:
            raise ValidationError(
                f"Registra la referencia de confirmación de {PAYMENT_LABELS[method]}.",
                code="payment_reference_required",
            )
        if len(normalized) > 80:
            raise ValidationError("La referencia de pago no puede exceder 80 caracteres.")
        if any(ord(character) < 32 or ord(character) == 127 for character in normalized):
            raise ValidationError("La referencia de pago contiene caracteres no permitidos.")
        return PaymentCapture(method=method, reference=normalized)


def verify_yappy_ipn_hash(
    secret_key_base64: str,
    order_id: str,
    status: str,
    domain: str,
    received_hash: str,
) -> bool:
    """Verify a Yappy Botón de Pago IPN hash using Banco General's published rule.

    The configured secret is base64 text; after decoding, the part before the
    first dot is the HMAC-SHA256 key over ``orderId + status + domain``.
    This helper only verifies the signature. A future public IPN endpoint must
    still check the order id, amount, single-use state and allowed status.
    """

    if (
        not isinstance(secret_key_base64, str)
        or not isinstance(received_hash, str)
        or not received_hash
    ):
        return False
    try:
        decoded = base64.b64decode(secret_key_base64, validate=True).decode("utf-8")
        key_text = decoded.split(".", 1)[0]
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return False
    if not key_text:
        return False
    expected = hmac.new(
        key_text.encode("utf-8"),
        f"{order_id}{status}{domain}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, received_hash.lower())
