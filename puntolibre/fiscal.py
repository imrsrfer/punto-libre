"""Panama DGI/PAC readiness and a provider-neutral fiscal data draft.

This module deliberately does not claim to issue an official electronic invoice.
DGI's Factura Electrónica is a signed XML submitted to a PAC. The draft here is
the clean boundary between Punto Libre's sale and a future PAC adapter.
"""

from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Any
from urllib.parse import urlsplit

from .payments import PAYMENT_LABELS

TAX_RATES_BPS = {"00": 0, "01": 700, "02": 1000, "03": 1500}
TAX_LABELS = {
    "00": "Exento 0%",
    "01": "ITBMS 7%",
    "02": "ITBMS 10%",
    "03": "ITBMS 15%",
}
TAX_ALIASES = {
    "00": "00",
    "0": "00",
    "0%": "00",
    "exento": "00",
    "01": "01",
    "7": "01",
    "7%": "01",
    "02": "02",
    "10": "02",
    "10%": "02",
    "03": "03",
    "15": "03",
    "15%": "03",
}
DGI_DRAFT_SCHEMA = "puntolibre.panama-dgi-draft/v1"
DGI_DRAFT_NOTICE = (
    "Borrador interno para un adaptador PAC. No es una Factura Electrónica, "
    "no está firmado y no fue enviado ni autorizado por la DGI."
)


def normalize_tax_code(value: object) -> str:
    """Return DGI's ITBMS code (00/01/02/03) or raise a useful ValueError."""

    normalized = str(value).strip().lower()
    code = TAX_ALIASES.get(normalized)
    if code is None:
        raise ValueError("El código de ITBMS debe ser 00, 01 (7%), 02 (10%) u 03 (15%).")
    return code


def format_cents(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100}.{cents % 100:02d}"


def allocate_discount_cents(
    subtotal_cents: int, discount_cents: int, line_totals_cents: list[int]
) -> list[int]:
    """Allocate a ticket discount across lines by largest remainder, in cents."""

    if discount_cents == 0 or subtotal_cents == 0:
        return [0] * len(line_totals_cents)
    if discount_cents < 0 or discount_cents > subtotal_cents or sum(line_totals_cents) != subtotal_cents:
        raise ValueError("El descuento no se puede repartir sobre esas líneas.")
    allocations = [discount_cents * total // subtotal_cents for total in line_totals_cents]
    remainder = discount_cents - sum(allocations)
    order = sorted(
        range(len(line_totals_cents)),
        key=lambda index: discount_cents * line_totals_cents[index] % subtotal_cents,
        reverse=True,
    )
    for index in order[:remainder]:
        allocations[index] += 1
    return allocations


def split_tax_inclusive(total_cents: int, tax_code: str) -> tuple[int, int]:
    """Split a tax-inclusive peso amount into taxable base and ITBMS cents.

    DGI's technical sheet works with a pre-tax price and ITBMS. Punto Libre's
    shelf prices are tax-inclusive, so the draft backs out the base using the
    official rate codes 00=0%, 01=7%, 02=10%, 03=15% before storing cents.
    """

    if tax_code not in TAX_RATES_BPS:
        raise ValueError("Código de ITBMS desconocido.")
    rate_bps = TAX_RATES_BPS[tax_code]
    if rate_bps == 0:
        return total_cents, 0
    denominator = 10_000 + rate_bps
    base_cents = (total_cents * 10_000 + denominator // 2) // denominator
    return base_cents, total_cents - base_cents


def _check(checks: list[dict[str, Any]], key: str, label: str, ok: bool, detail: str) -> None:
    checks.append({"id": key, "label": label, "ok": bool(ok), "detail": detail})


def fiscal_readiness(settings: dict[str, Any]) -> dict[str, Any]:
    """Return an honest checklist for configuring a PAC adapter in Panama."""

    checks: list[dict[str, Any]] = []
    ruc = str(settings.get("store_tax_id") or "").strip()
    dv = str(settings.get("ruc_dv") or "").strip()
    taxpayer_type = str(settings.get("taxpayer_type") or "")
    legal_name = str(settings.get("legal_name") or settings.get("store_name") or "").strip()
    address = str(settings.get("store_address") or "").strip()
    phone = str(settings.get("store_phone") or "").strip()
    email = str(settings.get("fiscal_email") or "").strip()
    branch = str(settings.get("dgi_branch_code") or "").strip()
    point = str(settings.get("dgi_billing_point") or "").strip()
    location = str(settings.get("dgi_location_code") or "").strip()
    province = str(settings.get("dgi_province") or "").strip()
    district = str(settings.get("dgi_district") or "").strip()
    corregimiento = str(settings.get("dgi_corregimiento") or "").strip()
    environment = str(settings.get("dgi_environment") or "")
    pac_provider = str(settings.get("dgi_pac_provider") or "").strip()
    pac_endpoint = str(settings.get("dgi_pac_endpoint") or "").strip()
    certificate_ready = bool(settings.get("dgi_certificate_ready"))
    tax_reviewed = bool(settings.get("tax_classification_reviewed"))
    try:
        parsed_endpoint = urlsplit(pac_endpoint) if pac_endpoint else None
    except ValueError:
        parsed_endpoint = None

    _check(checks, "ruc", "RUC del emisor", bool(re.fullmatch(r"[A-Za-z0-9-]{5,20}", ruc)),
           "Captura el RUC registrado ante la DGI (sin DV).")
    _check(checks, "ruc_dv", "Dígito verificador del RUC", bool(re.fullmatch(r"[A-Za-z0-9]{1,2}", dv)),
           "Captura el DV del RUC; no lo calcules a mano sin revisar el algoritmo de la DGI.")
    _check(checks, "taxpayer_type", "Tipo de contribuyente", taxpayer_type in {"1", "2"},
           "Selecciona persona natural (1) o jurídica (2).")
    _check(checks, "legal_name", "Razón social", bool(legal_name),
           "Nombre legal del emisor que aparecerá en la factura.")
    _check(checks, "address", "Dirección fiscal", bool(address),
           "Dirección de la sucursal emisora (calle, edificio, local).")
    _check(checks, "phone", "Teléfono fiscal", 7 <= sum(ch.isdigit() for ch in phone) <= 16,
           "Teléfono de contacto de la sucursal emisora.")
    _check(checks, "fiscal_email", "Correo fiscal", bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)),
           "Correo del emisor para notificaciones del PAC.")
    _check(checks, "branch_code", "Código de sucursal", bool(re.fullmatch(r"[A-Za-z0-9]{4}", branch)),
           "Cuatro posiciones: 0000 es casa matriz.")
    _check(checks, "billing_point", "Punto de facturación", bool(re.fullmatch(r"\d{3}", point)) and point != "000",
           "Tres dígitos; identifica la caja o punto de facturación.")
    _check(checks, "dgi_location_code", "Código de ubicación DGI", bool(re.fullmatch(r"\d{8}", location)),
           "Código de ocho dígitos de provincia, distrito y corregimiento del catálogo DGI.")
    _check(checks, "dgi_province", "Provincia", bool(province), "Nombre de la provincia según el catálogo DGI.")
    _check(checks, "dgi_district", "Distrito", bool(district), "Nombre del distrito según el catálogo DGI.")
    _check(checks, "dgi_corregimiento", "Corregimiento", bool(corregimiento),
           "Nombre del corregimiento según el catálogo DGI.")
    _check(checks, "environment", "Ambiente DGI", environment in {"test", "production"},
           "Pruebas u homologación primero; producción cuando el PAC lo indique.")
    _check(checks, "pac_provider", "Proveedor PAC", bool(pac_provider),
           "Nombre del PAC contratado; Punto Libre no incluye credenciales ni contrato.")
    _check(checks, "pac_endpoint", "Endpoint del PAC",
           parsed_endpoint is not None and parsed_endpoint.scheme in {"http", "https"} and bool(parsed_endpoint.netloc),
           "URL del servicio de recepción del PAC (normalmente HTTPS y autenticación mutua).")
    _check(checks, "tax_classification_reviewed", "Clasificación de ITBMS revisada",
           tax_reviewed, "Confirma que el negocio o su contador revisó los códigos de ITBMS de todos los productos, incluidos los migrados.")
    _check(checks, "certificate_ready", "Certificado y credenciales del PAC",
           certificate_ready, "Marca esta casilla solo cuando el certificado digital y las credenciales estén configurados fuera de Punto Libre.")
    missing = [check["id"] for check in checks if not check["ok"]]
    return {
        "ready": not missing,
        "checks": checks,
        "missing": missing,
        "notice": (
            "Esta lista prepara el borrador para un adaptador PAC. No valida el RUC, "
            "el certificado, la numeración fiscal ni la autorización de la DGI."
        ),
    }


def build_fiscal_draft(
    sale: dict[str, Any], settings: dict[str, Any], generated_at: str
) -> dict[str, Any]:
    """Build a JSON integration draft from a completed Punto Libre sale."""

    if sale.get("status") == "voided":
        raise ValueError("Una venta cancelada no se puede preparar para facturación.")
    items = sale.get("items") or []
    line_totals = [int(item["line_total_cents"]) for item in items]
    subtotal = int(sale["subtotal_cents"])
    discount = int(sale["discount_cents"])
    allocations = allocate_discount_cents(subtotal, discount, line_totals)
    draft_items: list[dict[str, Any]] = []
    total_base = 0
    total_tax = 0
    for index, (item, allocated_discount) in enumerate(zip(items, allocations), start=1):
        tax_code = item.get("tax_code") or "01"
        net_inclusive = int(item["line_total_cents"]) - allocated_discount
        base_cents, tax_cents = split_tax_inclusive(net_inclusive, tax_code)
        total_base += base_cents
        total_tax += tax_cents
        quantity = int(item["quantity"])
        unit_base = (Decimal(base_cents) / Decimal(quantity * 100)).quantize(
            Decimal("0.000001"), rounding=ROUND_HALF_UP
        )
        draft_items.append(
            {
                "line": index,
                "product_id": item["product_id"],
                "sku": item["sku"],
                "name": item["name"],
                "quantity": quantity,
                "tax_code": tax_code,
                "tax_label": TAX_LABELS[tax_code],
                "unit_price_before_tax": f"{unit_base:.6f}",
                "net_before_tax_cents": base_cents,
                "itbms_cents": tax_cents,
                "total_cents": net_inclusive,
                "net_before_tax": format_cents(base_cents),
                "itbms": format_cents(tax_cents),
                "line_total": format_cents(net_inclusive),
                "allocated_discount_cents": allocated_discount,
            }
        )
    readiness = fiscal_readiness(settings)
    payment_method = sale["payment_method"]
    return {
        "schema": DGI_DRAFT_SCHEMA,
        "official_document": False,
        "notice": DGI_DRAFT_NOTICE,
        "generated_at": generated_at,
        "currency": settings.get("currency_code", "USD"),
        "sale": {
            "id": sale["id"],
            "folio": sale["folio"],
            "created_at": sale["created_at"],
            "status": sale["status"],
            "subtotal_cents": sale["subtotal_cents"],
            "discount_cents": sale["discount_cents"],
            "total_cents": sale["total_cents"],
        },
        "document": {
            "document_type_code": "01",
            "document_type_name": "Factura de Operación Interna",
            "operation_nature_code": "01",
            "operation_type_code": "1",
            "destination_code": "1",
            "environment": settings.get("dgi_environment", "test"),
            "branch_code": settings.get("dgi_branch_code", "0000"),
            "billing_point": settings.get("dgi_billing_point", "001"),
            "number": None,
            "cufe": None,
            "number_note": "El PAC/asignador fiscal debe asignar el número y CUFE conforme al esquema vigente.",
        },
        "issuer": {
            "taxpayer_type": settings.get("taxpayer_type", "2"),
            "ruc": settings.get("store_tax_id", ""),
            "dv": settings.get("ruc_dv", ""),
            "legal_name": settings.get("legal_name") or settings.get("store_name", ""),
            "trade_name": settings.get("store_name", ""),
            "branch_code": settings.get("dgi_branch_code", "0000"),
            "address": settings.get("store_address", ""),
            "location_code": settings.get("dgi_location_code", ""),
            "province": settings.get("dgi_province", ""),
            "district": settings.get("dgi_district", ""),
            "corregimiento": settings.get("dgi_corregimiento", ""),
            "phone": settings.get("store_phone", ""),
            "email": settings.get("fiscal_email", ""),
        },
        "receiver": {
            "type_code": "02",
            "name": "Consumidor final",
        },
        "items": draft_items,
        "totals": {
            "net_before_tax_cents": total_base,
            "itbms_cents": total_tax,
            "total_cents": sale["total_cents"],
            "net_before_tax": format_cents(total_base),
            "itbms": format_cents(total_tax),
            "total": format_cents(sale["total_cents"]),
        },
        "payment": {
            "method": payment_method,
            "label": PAYMENT_LABELS.get(payment_method, payment_method),
            "reference": sale.get("payment_reference", ""),
        },
        "pac": {
            "provider": settings.get("dgi_pac_provider", ""),
            "endpoint": settings.get("dgi_pac_endpoint", ""),
            "environment": settings.get("dgi_environment", "test"),
        },
        "adapter": {
            "ready": readiness["ready"],
            "missing": readiness["missing"],
            "notice": readiness["notice"],
        },
    }
