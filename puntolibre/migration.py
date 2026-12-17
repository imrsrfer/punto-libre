"""Parsing and validation helpers for CSV product import/export."""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from .errors import ImportValidationError
from .fiscal import normalize_tax_code

MAX_IMPORT_ROWS = 20_000

HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "sku": ("sku", "codigo", "clave", "barcode", "codigo_barras", "codigo_de_barras"),
    "name": ("nombre", "descripcion", "producto", "name"),
    "category": ("categoria", "departamento", "depto", "category"),
    "price": ("precio", "pventa", "precio_venta", "price"),
    "cost": ("costo", "pcosto", "costo_compra", "cost"),
    "stock": ("existencia", "stock", "inventario", "dinventario", "cantidad"),
    "min_stock": ("minimo", "min_stock", "dinvminimo", "stock_minimo", "min"),
    "tax_code": ("itbms", "codigo_itbms", "tasa_itbms", "tax_code", "impuesto"),
}


def normalize_header(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.strip().lower())
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "_", value).strip("_")


def parse_money_to_cents(value: object, field: str) -> int:
    """Parse a localized USD/PAB amount without binary floating-point errors."""

    text = str(value).strip().replace("\u00a0", " ").replace(" ", "")
    text = re.sub(r"(?i)MXN|USD|PAB|B/\.|\$", "", text).strip()
    if not text:
        raise ValueError(f"{field} es obligatorio")
    if not re.fullmatch(r"[+-]?[0-9.,]+", text):
        raise ValueError(f"{field} no es un importe válido")
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        parts = text.split(",")
        if len(parts) == 2 and 0 < len(parts[1]) <= 2:
            text = text.replace(",", ".")
        elif all(len(part) == 3 for part in parts[1:]) and len(parts[0]) >= 1:
            text = "".join(parts)
        else:
            raise ValueError(f"{field} no es un importe válido")
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"{field} no es un importe válido") from exc
    if not amount.is_finite():
        raise ValueError(f"{field} no es un importe válido")
    try:
        cents = int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, OverflowError) as exc:
        raise ValueError(f"{field} está fuera del rango permitido") from exc
    if cents < 0 or cents > 10**13:
        raise ValueError(f"{field} está fuera del rango permitido")
    return cents


def parse_integer(value: object, field: str, *, allow_negative: bool = False) -> int:
    text = str(value).strip()
    if re.fullmatch(r"[+-]?[0-9]+", text):
        pass
    elif re.fullmatch(r"[+-]?[0-9]{1,3}(?:,[0-9]{3})+", text):
        text = text.replace(",", "")
    else:
        raise ValueError(f"{field} debe ser un número entero")
    number = int(text)
    if not allow_negative and number < 0:
        raise ValueError(f"{field} no puede ser negativo")
    if abs(number) > 10**9:
        raise ValueError(f"{field} está fuera del rango permitido")
    return number


@dataclass(frozen=True)
class ImportRow:
    line: int
    sku: str
    name: str
    category: str | None
    price_cents: int
    cost_cents: int
    stock: int | None
    min_stock: int | None
    tax_code: str | None


def parse_products_csv(text: str, *, default_min_stock: int = 5) -> list[ImportRow]:
    """Parse common Spanish and English product column names into ImportRows.

    All errors are collected so the importer can report the exact CSV lines.
    """

    if not isinstance(text, str) or not text.strip():
        raise ImportValidationError(
            "El archivo CSV está vacío.", details=[{"line": 1, "message": "Archivo vacío"}]
        )
    text = text.lstrip("\ufeff")
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        headers = next(reader)
    except StopIteration as exc:
        raise ImportValidationError("El archivo CSV no tiene encabezados.") from exc
    normalized = [normalize_header(header) for header in headers]
    columns: dict[str, int] = {}
    for field, aliases in HEADER_ALIASES.items():
        for alias in aliases:
            if alias in normalized:
                columns[field] = normalized.index(alias)
                break
    missing = [field for field in ("sku", "name", "price") if field not in columns]
    if missing:
        labels = {"sku": "sku/codigo", "name": "nombre/descripcion", "price": "precio/pventa"}
        raise ImportValidationError(
            "Faltan columnas obligatorias: " + ", ".join(labels[field] for field in missing),
            details=[
                {
                    "line": 1,
                    "message": "Encabezado requerido: " + labels[field],
                }
                for field in missing
            ],
        )

    def cell(row: list[str], field: str) -> str | None:
        index = columns.get(field)
        if index is None or index >= len(row):
            return None
        return row[index].strip()

    errors: list[dict[str, object]] = []
    rows: list[ImportRow] = []
    line_number = 1
    while True:
        line_number += 1
        try:
            raw = next(reader)
        except StopIteration:
            break
        except csv.Error as exc:
            errors.append({"line": line_number, "message": f"Fila CSV inválida: {exc}"})
            break
        if not any(cell.strip() for cell in raw):
            continue
        if len(rows) >= MAX_IMPORT_ROWS:
            errors.append(
                {
                    "line": line_number,
                    "message": f"El archivo excede el máximo de {MAX_IMPORT_ROWS} filas.",
                }
            )
            break
        line_errors: list[str] = []
        sku = (cell(raw, "sku") or "").strip()
        name = (cell(raw, "name") or "").strip()
        if not sku:
            line_errors.append("El código/SKU es obligatorio")
        elif len(sku) > 80:
            line_errors.append("El código/SKU excede 80 caracteres")
        if not name:
            line_errors.append("El nombre es obligatorio")
        elif len(name) > 160:
            line_errors.append("El nombre excede 160 caracteres")
        category = cell(raw, "category")
        if category is not None and len(category) > 60:
            line_errors.append("La categoría excede 60 caracteres")
        price = None
        cost = 0
        stock = None
        minimum = None
        tax_code = None
        try:
            price = parse_money_to_cents(cell(raw, "price") or "", "precio")
        except ValueError as exc:
            line_errors.append(str(exc))
        cost_text = cell(raw, "cost")
        if cost_text:
            try:
                cost = parse_money_to_cents(cost_text, "costo")
            except ValueError as exc:
                line_errors.append(str(exc))
        stock_text = cell(raw, "stock")
        if stock_text:
            try:
                stock = parse_integer(stock_text, "existencia")
            except ValueError as exc:
                line_errors.append(str(exc))
        min_text = cell(raw, "min_stock")
        if min_text:
            try:
                minimum = parse_integer(min_text, "mínimo")
            except ValueError as exc:
                line_errors.append(str(exc))
        tax_text = cell(raw, "tax_code")
        if tax_text:
            try:
                tax_code = normalize_tax_code(tax_text)
            except ValueError as exc:
                line_errors.append(str(exc))
        if line_errors:
            errors.append({"line": line_number, "message": "; ".join(line_errors)})
            if len(errors) >= 50:
                break
            continue
        assert price is not None
        rows.append(
            ImportRow(
                line=line_number,
                sku=sku,
                name=name,
                category=category,
                price_cents=price,
                cost_cents=cost,
                stock=stock,
                min_stock=minimum,
                tax_code=tax_code,
            )
        )
    if errors:
        raise ImportValidationError(
            f"El CSV contiene {len(errors)} fila(s) con errores. No se importó nada.",
            details=errors,
        )
    if not rows:
        raise ImportValidationError(
            "El CSV no contiene filas de productos.",
            details=[{"line": 2, "message": "Sin productos para importar"}],
        )
    return rows


def products_to_csv(rows: list[dict[str, object]]) -> str:
    """Serialize product dictionaries to Excel-friendly UTF-8 CSV with a BOM."""

    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(
        [
            "sku",
            "nombre",
            "categoria",
            "itbms",
            "precio",
            "costo",
            "existencia",
            "minimo",
            "activo",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                row["sku"],
                row["name"],
                row.get("category_name") or "",
                row.get("tax_code") or "01",
                f"{int(row['price_cents']) / 100:.2f}",
                f"{int(row['cost_cents']) / 100:.2f}",
                row["stock"],
                row["min_stock"],
                1 if row["active"] else 0,
            ]
        )
    return "\ufeff" + output.getvalue()
