"""Local HTTP server: JSON API plus the dependency-free single-page UI."""

from __future__ import annotations

import json
import logging
import mimetypes
import re
import sqlite3
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .errors import PuntoLibreError, ValidationError
from .service import POSService

LOGGER = logging.getLogger("puntolibre")
MAX_BODY_BYTES = 12 * 1024 * 1024
MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_DRAIN_BYTES = 32 * 1024 * 1024
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".png": "image/png",
}
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; font-src 'self'; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


class PayloadTooLarge(PuntoLibreError):
    code = "payload_too_large"
    status = 413


class Forbidden(PuntoLibreError):
    code = "forbidden"
    status = 403


class MethodNotAllowed(PuntoLibreError):
    code = "method_not_allowed"
    status = 405


@dataclass
class Response:
    status: int
    body: bytes
    content_type: str = "application/json; charset=utf-8"
    headers: dict[str, str] = field(default_factory=dict)


def json_response(status: int, payload: Any, **headers: str) -> Response:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return Response(status, raw, "application/json; charset=utf-8", headers)


def error_response(error: PuntoLibreError) -> Response:
    payload: dict[str, Any] = {"error": {"code": error.code, "message": error.message}}
    if error.details is not None:
        payload["error"]["details"] = error.details
    headers: dict[str, str] = {}
    if (
        isinstance(error, MethodNotAllowed)
        and isinstance(error.details, dict)
        and isinstance(error.details.get("allow"), list)
    ):
        headers["Allow"] = ", ".join(error.details["allow"])
    return json_response(error.status, payload, **headers)


class Application:
    """Framework-free router used by the real server and integration tests."""

    def __init__(self, service: POSService, web_dir: str | Path):
        self.service = service
        self.web_dir = Path(web_dir).resolve()

    def dispatch(
        self, method: str, target: str, headers: dict[str, str], body: bytes
    ) -> Response:
        try:
            self._check_host(headers)
            split = urlsplit(target)
            query = parse_qs(split.query, keep_blank_values=True)
            if split.path.startswith("/api/"):
                if method in {"POST", "PUT", "PATCH", "DELETE"}:
                    self._check_csrf(headers)
                return self._api(method, split.path, query, headers, body)
            if method not in {"GET", "HEAD"}:
                raise MethodNotAllowed(
                    "Método no permitido para este recurso.",
                    details={"allow": ["GET", "HEAD"]},
                )
            return self._static(split.path)
        except PuntoLibreError as error:
            return error_response(error)
        except sqlite3.Error:
            LOGGER.exception("SQLite failure while handling %s %s", method, target)
            return json_response(
                500, {"error": {"code": "database_error", "message": "Error de base de datos."}}
            )
        except Exception:
            LOGGER.exception("Unexpected failure while handling %s %s", method, target)
            return json_response(
                500,
                {"error": {"code": "internal_error", "message": "Error interno del servidor."}},
            )

    @staticmethod
    def _check_host(headers: dict[str, str]) -> None:
        host = headers.get("host", "")
        if not re.fullmatch(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?", host, re.I):
            raise Forbidden("Este servidor solo acepta peticiones locales.")

    @staticmethod
    def _check_csrf(headers: dict[str, str]) -> None:
        if headers.get("sec-fetch-site", "").lower() == "cross-site":
            raise Forbidden("Petición entre sitios rechazada.")
        origin = headers.get("origin")
        if origin is not None:
            host = headers.get("host", "").lower()
            if origin.lower() not in {f"http://{host}", f"https://{host}"}:
                raise Forbidden("Origen de la petición no permitido.")
            if origin.lower().startswith("https://"):
                raise Forbidden("Origen de la petición no permitido.")

    def _static(self, path: str) -> Response:
        relative = unquote(path).lstrip("/")
        if not relative:
            relative = "index.html"
        if "\x00" in relative:
            raise ValidationError("Ruta inválida.")
        candidate = (self.web_dir / relative).resolve()
        try:
            candidate.relative_to(self.web_dir)
        except ValueError as exc:
            raise ValidationError("Ruta inválida.") from exc
        if not candidate.is_file():
            return Response(404, b"No encontrado", "text/plain; charset=utf-8")
        content_type = STATIC_TYPES.get(
            candidate.suffix.lower(),
            mimetypes.guess_type(candidate.name)[0] or "application/octet-stream",
        )
        data = candidate.read_bytes()
        cache = "no-cache" if candidate.name in {"index.html", "app.js", "styles.css"} else "public, max-age=3600"
        return Response(
            200,
            data,
            content_type,
            {"Cache-Control": cache},
        )

    @staticmethod
    def _json_body(headers: dict[str, str], body: bytes) -> Any:
        content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise ValidationError("Usa Content-Type: application/json.")
        if not body:
            raise ValidationError("El cuerpo JSON está vacío.")
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError("El cuerpo no es JSON válido.") from exc

    @staticmethod
    def _param(query: dict[str, list[str]], name: str, default: str | None = None) -> str | None:
        values = query.get(name)
        if not values:
            return default
        return values[0]

    def _int_query(
        self, query: dict[str, list[str]], name: str, default: int | None = None
    ) -> int | None:
        raw = self._param(query, name)
        if raw is None or raw == "":
            return default
        try:
            return int(raw)
        except ValueError as exc:
            raise ValidationError(f"{name} debe ser un entero.") from exc

    @staticmethod
    def _bool_query(query: dict[str, list[str]], name: str) -> bool:
        return (query.get(name, [""])[0]).lower() in {"1", "true", "yes", "on"}

    def _api(
        self,
        method: str,
        path: str,
        query: dict[str, list[str]],
        headers: dict[str, str],
        body: bytes,
    ) -> Response:
        if len(body) > MAX_BODY_BYTES:
            raise PayloadTooLarge("La petición excede el máximo permitido.")
        s = self.service

        if path == "/api/health" and method == "GET":
            return json_response(200, {"status": "ok", "version": "0.4.0"})

        if path == "/api/bootstrap" and method == "GET":
            return json_response(
                200, {"settings": s.get_settings(), "categories": s.list_categories()}
            )

        if path == "/api/settings":
            if method == "GET":
                return json_response(200, s.get_settings())
            if method == "PUT":
                return json_response(200, s.update_settings(self._json_body(headers, body)))

        if path == "/api/categories":
            if method == "GET":
                return json_response(200, {"categories": s.list_categories()})
            if method == "POST":
                return json_response(201, s.create_category(self._json_body(headers, body)))

        if path == "/api/products/export.csv" and method == "GET":
            return Response(
                200,
                s.export_products_csv().encode("utf-8"),
                "text/csv; charset=utf-8",
                {"Content-Disposition": 'attachment; filename="productos-punto-libre.csv"'},
            )

        if path == "/api/products/import" and method == "POST":
            payload = self._json_body(headers, body)
            if not isinstance(payload, dict) or not isinstance(payload.get("csv"), str):
                raise ValidationError("Envía el contenido del CSV en el campo csv.")
            if len(payload["csv"].encode("utf-8")) > MAX_IMPORT_BYTES:
                raise PayloadTooLarge("El archivo CSV excede el máximo de 5 MB.")
            return json_response(200, s.import_products_csv(payload["csv"]))

        if path == "/api/products":
            if method == "GET":
                return json_response(
                    200,
                    {
                        "products": s.list_products(
                            query=self._param(query, "q", "") or "",
                            category_id=self._int_query(query, "category_id"),
                            low_stock=self._bool_query(query, "low_stock"),
                            include_inactive=self._bool_query(query, "include_inactive"),
                        )
                    },
                )
            if method == "POST":
                return json_response(201, s.create_product(self._json_body(headers, body)))

        match = re.fullmatch(r"/api/products/(\d+)", path)
        if match:
            product_id = int(match.group(1))
            if method == "GET":
                return json_response(200, s.get_product(product_id))
            if method == "PUT":
                return json_response(
                    200, s.update_product(product_id, self._json_body(headers, body))
                )

        match = re.fullmatch(r"/api/products/(\d+)/stock", path)
        if match and method == "POST":
            return json_response(
                200,
                s.adjust_stock(int(match.group(1)), self._json_body(headers, body)),
            )

        if path == "/api/sales":
            if method == "GET":
                return json_response(
                    200,
                    {
                        "sales": s.list_sales(
                            from_date=self._param(query, "from"),
                            to_date=self._param(query, "to"),
                            status=self._param(query, "status"),
                        )
                    },
                )
            if method == "POST":
                return json_response(201, s.create_sale(self._json_body(headers, body)))

        if path == "/api/customers":
            if method == "GET":
                return json_response(
                    200,
                    {
                        "customers": s.list_customers(
                            query=self._param(query, "q", "") or "",
                            include_inactive=self._bool_query(query, "include_inactive"),
                        )
                    },
                )
            if method == "POST":
                return json_response(201, s.create_customer(self._json_body(headers, body)))

        match = re.fullmatch(r"/api/customers/(\d+)", path)
        if match:
            customer_id = int(match.group(1))
            if method == "GET":
                return json_response(200, s.get_customer(customer_id))
            if method == "PUT":
                return json_response(
                    200, s.update_customer(customer_id, self._json_body(headers, body))
                )

        match = re.fullmatch(r"/api/customers/(\d+)/account", path)
        if match and method == "GET":
            return json_response(200, s.get_customer_account(int(match.group(1))))

        match = re.fullmatch(r"/api/customers/(\d+)/payments", path)
        if match and method == "POST":
            return json_response(
                201,
                s.record_credit_payment(int(match.group(1)), self._json_body(headers, body)),
            )

        if path == "/api/shifts/current" and method == "GET":
            return json_response(200, {"shift": s.get_current_shift()})

        if path == "/api/shifts/open" and method == "POST":
            return json_response(201, s.open_shift(self._json_body(headers, body)))

        if path == "/api/shifts/close" and method == "POST":
            return json_response(200, s.close_shift(self._json_body(headers, body)))

        if path == "/api/shifts":
            if method == "GET":
                raw_limit = self._int_query(query, "limit")
                limit = raw_limit if raw_limit is not None else 50
                return json_response(200, {"shifts": s.list_shifts(limit=limit)})
            if method == "POST":
                return json_response(201, s.open_shift(self._json_body(headers, body)))

        match = re.fullmatch(r"/api/shifts/(\d+)", path)
        if match and method == "GET":
            return json_response(200, s.get_shift(int(match.group(1))))

        if path == "/api/cash-movements" and method == "POST":
            return json_response(201, s.record_cash_movement(self._json_body(headers, body)))

        match = re.fullmatch(r"/api/sales/(\d+)", path)
        if match and method == "GET":
            return json_response(200, s.get_sale(int(match.group(1))))

        match = re.fullmatch(r"/api/sales/(\d+)/fiscal-draft", path)
        if match and method == "GET":
            return json_response(200, s.fiscal_draft(int(match.group(1))))

        match = re.fullmatch(r"/api/sales/(\d+)/void", path)
        if match and method == "POST":
            return json_response(
                200, s.void_sale(int(match.group(1)), self._json_body(headers, body))
            )

        if path == "/api/reports/summary" and method == "GET":
            return json_response(
                200,
                s.summary(
                    from_date=self._param(query, "from"),
                    to_date=self._param(query, "to"),
                ),
            )

        if path == "/api/fiscal/readiness" and method == "GET":
            return json_response(200, s.get_fiscal_readiness())

        if path == "/api/backups" and method == "POST":
            self._json_body(headers, body)
            destination = s.backup()
            return json_response(201, {"filename": destination.name})

        allowed = self._allowed_methods(path)
        if allowed:
            raise MethodNotAllowed(
                "Método no permitido para este recurso.", details={"allow": allowed}
            )
        raise _route_not_found()

    @staticmethod
    def _allowed_methods(path: str) -> list[str] | None:
        exact: dict[str, list[str]] = {
            "/api/health": ["GET"],
            "/api/bootstrap": ["GET"],
            "/api/settings": ["GET", "PUT"],
            "/api/categories": ["GET", "POST"],
            "/api/products/export.csv": ["GET"],
            "/api/products/import": ["POST"],
            "/api/products": ["GET", "POST"],
            "/api/sales": ["GET", "POST"],
            "/api/customers": ["GET", "POST"],
            "/api/shifts": ["GET", "POST"],
            "/api/shifts/current": ["GET"],
            "/api/shifts/open": ["POST"],
            "/api/shifts/close": ["POST"],
            "/api/cash-movements": ["POST"],
            "/api/reports/summary": ["GET"],
            "/api/fiscal/readiness": ["GET"],
            "/api/backups": ["POST"],
        }
        if path in exact:
            return exact[path]
        if re.fullmatch(r"/api/products/\d+", path):
            return ["GET", "PUT"]
        if re.fullmatch(r"/api/products/\d+/stock", path):
            return ["POST"]
        if re.fullmatch(r"/api/customers/\d+", path):
            return ["GET", "PUT"]
        if re.fullmatch(r"/api/customers/\d+/account", path):
            return ["GET"]
        if re.fullmatch(r"/api/customers/\d+/payments", path):
            return ["POST"]
        if re.fullmatch(r"/api/shifts/\d+", path):
            return ["GET"]
        if re.fullmatch(r"/api/sales/\d+", path):
            return ["GET"]
        if re.fullmatch(r"/api/sales/\d+/fiscal-draft", path):
            return ["GET"]
        if re.fullmatch(r"/api/sales/\d+/void", path):
            return ["POST"]
        return None


def _route_not_found() -> PuntoLibreError:
    error = PuntoLibreError("Ruta no encontrada.", code="not_found")
    error.status = 404
    return error


class PuntoLibreHandler(BaseHTTPRequestHandler):
    server_version = "PuntoLibre/0.1"
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        self._handle()

    def do_HEAD(self) -> None:
        self._handle()

    def do_POST(self) -> None:
        self._handle()

    def do_PUT(self) -> None:
        self._handle()

    def do_PATCH(self) -> None:
        self._handle()

    def do_DELETE(self) -> None:
        self._handle()

    def _handle(self) -> None:
        app: Application = self.server.application  # type: ignore[attr-defined]
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = -1
        if length < 0:
            self.send_error(HTTPStatus.BAD_REQUEST, "Content-Length inválido")
            return
        if length > MAX_BODY_BYTES:
            response = error_response(PayloadTooLarge("La petición excede el máximo permitido."))
            # Drain a bounded amount so the client can read the 413 response instead
            # of seeing a connection reset. Very large uploads get Connection: close.
            remaining = min(length, MAX_DRAIN_BYTES)
            while remaining > 0:
                chunk = self.rfile.read(min(65_536, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
            if remaining or length > MAX_DRAIN_BYTES:
                self.close_connection = True
        else:
            body = self.rfile.read(length) if length else b""
            headers = {key.lower(): value for key, value in self.headers.items()}
            response = app.dispatch(self.command, self.path, headers, body)
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(response.body)))
        outgoing = {**SECURITY_HEADERS, **response.headers}
        if self.close_connection:
            outgoing["Connection"] = "close"
        for key, value in outgoing.items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD" and response.body:
            self.wfile.write(response.body)

    def log_message(self, format_string: str, *args: Any) -> None:
        LOGGER.info("%s - %s", self.address_string(), format_string % args)


class PuntoLibreHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], application: Application):
        self.application = application
        super().__init__(address, PuntoLibreHandler)


def make_server(
    service: POSService,
    web_dir: str | Path,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> PuntoLibreHTTPServer:
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("Punto Libre solo debe escucharse en 127.0.0.1 o localhost.")
    return PuntoLibreHTTPServer((host, port), Application(service, web_dir))
