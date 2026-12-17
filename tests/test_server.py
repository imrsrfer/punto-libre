from __future__ import annotations

import http.client
import json
import shutil
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import puntolibre.server as server_module
from puntolibre.db import Database
from puntolibre.server import Application, make_server
from puntolibre.service import POSService

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class ServerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.workdir = PROJECT_ROOT / ".test-work" / uuid.uuid4().hex
        self.workdir.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.service = POSService(Database(self.workdir / "api.db"))
        self.server = make_server(self.service, PROJECT_ROOT / "web", "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.app = Application(self.service, PROJECT_ROOT / "web")

    def _stop_server(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=3)
        self.server.server_close()

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict | bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[http.client.HTTPResponse, bytes]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            sent_headers = {"Accept": "application/json"}
            if isinstance(body, dict):
                body = json.dumps(body).encode("utf-8")
                sent_headers["Content-Type"] = "application/json"
            if headers:
                sent_headers.update(headers)
            connection.request(method, path, body=body, headers=sent_headers)
            response = connection.getresponse()
            data = response.read()
            return response, data
        finally:
            connection.close()

    def json_request(self, method: str, path: str, body: dict | None = None, headers=None):
        response, raw = self.request(method, path, body=body, headers=headers)
        return response, json.loads(raw.decode("utf-8"))

    def test_health_static_and_security_headers(self) -> None:
        response, payload = self.json_request("GET", "/api/health")
        self.assertEqual(response.status, 200)
        self.assertEqual(payload, {"status": "ok", "version": "0.2.1"})
        self.assertIn("default-src 'self'", response.getheader("Content-Security-Policy"))
        self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
        response, raw = self.request("GET", "/")
        self.assertEqual(response.status, 200)
        self.assertIn("text/html", response.getheader("Content-Type"))
        self.assertIn("Punto Libre".encode("utf-8"), raw)
        self.assertNotIn(b"http://", raw.replace(b"http://www.w3.org", b""))
        for asset, expected_type in (("/app.js", "text/javascript"), ("/styles.css", "text/css")):
            response, raw = self.request("GET", asset)
            self.assertEqual(response.status, 200)
            self.assertIn(expected_type, response.getheader("Content-Type"))
            self.assertGreater(len(raw), 1000)

    def test_static_path_traversal_and_unknown_routes(self) -> None:
        response, raw = self.request("GET", "/%2e%2e/puntolibre/service.py")
        self.assertEqual(response.status, 400)
        self.assertEqual(json.loads(raw)["error"]["code"], "validation_error")
        response, payload = self.json_request("GET", "/api/no-existe")
        self.assertEqual(response.status, 404)
        self.assertEqual(payload["error"]["code"], "not_found")
        response, raw = self.request("GET", "/no-existe.html")
        self.assertEqual(response.status, 404)

    def test_known_routes_return_405_with_allow_header_for_wrong_methods(self) -> None:
        response, payload = self.json_request("DELETE", "/api/products")
        self.assertEqual(response.status, 405)
        self.assertEqual(response.getheader("Allow"), "GET, POST")
        self.assertEqual(payload["error"]["code"], "method_not_allowed")
        response, raw = self.request("HEAD", "/api/health")
        self.assertEqual(response.status, 405)
        self.assertEqual(response.getheader("Allow"), "GET")
        self.assertEqual(raw, b"")
        response, payload = self.json_request("POST", "/index.html", {})
        self.assertEqual(response.status, 405)
        self.assertEqual(response.getheader("Allow"), "GET, HEAD")
        self.assertEqual(payload["error"]["code"], "method_not_allowed")
        response, payload = self.json_request("PATCH", "/api/products/1")
        self.assertEqual(response.status, 405)
        self.assertIn("GET", response.getheader("Allow"))
        self.assertIn("PUT", response.getheader("Allow"))

    def test_oversized_requests_receive_json_413_and_import_has_its_own_limit(self) -> None:
        with patch.object(server_module, "MAX_BODY_BYTES", 1_000):
            response, raw = self.request(
                "POST",
                "/api/backups",
                body=b"x" * 1_200,
                headers={"Content-Type": "application/json"},
            )
        self.assertEqual(response.status, 413)
        self.assertEqual(json.loads(raw)["error"]["code"], "payload_too_large")
        # The real outer limit is deliberately larger than the CSV limit so JSON escaping
        # cannot reject a file that passed the UI's 5 MB check.
        self.assertGreaterEqual(server_module.MAX_BODY_BYTES, 12 * 1024 * 1024)
        self.assertEqual(server_module.MAX_IMPORT_BYTES, 5 * 1024 * 1024)
        with patch.object(server_module, "MAX_IMPORT_BYTES", 30):
            response, payload = self.json_request(
                "POST",
                "/api/products/import",
                {"csv": "sku,nombre,precio\nA1,Arroz,10.00\n"},
            )
        self.assertEqual(response.status, 413)
        self.assertEqual(payload["error"]["code"], "payload_too_large")
        self.assertEqual(self.service.list_products(), [])

    def test_host_origin_and_content_type_protections(self) -> None:
        response, payload = self.json_request("GET", "/api/health", headers={"Host": "evil.example"})
        self.assertEqual(response.status, 403)
        self.assertEqual(payload["error"]["code"], "forbidden")
        response, payload = self.json_request(
            "POST", "/api/categories", {"name": "X"}, headers={"Sec-Fetch-Site": "cross-site"}
        )
        self.assertEqual(response.status, 403)
        response, payload = self.json_request(
            "POST", "/api/categories", {"name": "X"}, headers={"Origin": "http://evil.example"}
        )
        self.assertEqual(response.status, 403)
        response, payload = self.json_request(
            "POST", "/api/categories", {"name": "X"}, headers={"Origin": f"http://127.0.0.1:{self.port}"}
        )
        self.assertEqual(response.status, 201)
        response, raw = self.request("POST", "/api/categories", body=b'{"name":"Y"}', headers={"Content-Type": "text/plain"})
        self.assertEqual(response.status, 400)
        self.assertEqual(json.loads(raw)["error"]["code"], "validation_error")
        response, raw = self.request("POST", "/api/categories", body=b"{oops", headers={"Content-Type": "application/json"})
        self.assertEqual(response.status, 400)
        self.assertEqual(json.loads(raw)["error"]["code"], "validation_error")

    def test_product_sale_report_http_workflow(self) -> None:
        response, category = self.json_request("POST", "/api/categories", {"name": "Abarrotes"})
        self.assertEqual(response.status, 201)
        response, product = self.json_request(
            "POST",
            "/api/products",
            {
                "sku": "A1",
                "name": "Arroz",
                "category_id": category["id"],
                "price_cents": 2850,
                "cost_cents": 2200,
                "stock": 5,
                "min_stock": 2,
            },
        )
        self.assertEqual(response.status, 201)
        self.assertEqual(product["stock"], 5)
        response, listing = self.json_request("GET", "/api/products?low_stock=0")
        self.assertEqual(response.status, 200)
        self.assertEqual(len(listing["products"]), 1)
        response, sale = self.json_request(
            "POST",
            "/api/sales",
            {
                "items": [{"product_id": product["id"], "quantity": 2}],
                "payment_method": "cash",
                "discount_cents": 200,
                "paid_cents": 6000,
            },
        )
        self.assertEqual(response.status, 201)
        self.assertEqual(sale["total_cents"], 5500)
        self.assertEqual(sale["change_cents"], 500)
        response, product = self.json_request("GET", f"/api/products/{product['id']}")
        self.assertEqual(product["stock"], 3)
        response, sales = self.json_request("GET", "/api/sales")
        self.assertEqual(len(sales["sales"]), 1)
        response, report = self.json_request("GET", "/api/reports/summary")
        self.assertEqual(response.status, 200)
        self.assertEqual(report["revenue_cents"], 5500)
        self.assertEqual(report["tickets"], 1)
        response, voided = self.json_request("POST", f"/api/sales/{sale['id']}/void", {"reason": "Prueba de cancelación"})
        self.assertEqual(response.status, 200)
        self.assertEqual(voided["status"], "voided")
        response, product = self.json_request("GET", f"/api/products/{product['id']}")
        self.assertEqual(product["stock"], 5)
        response, payload = self.json_request("POST", f"/api/sales/{sale['id']}/void", {"reason": "Otra vez"})
        self.assertEqual(response.status, 409)
        self.assertEqual(payload["error"]["code"], "sale_already_voided")

    def test_api_error_mapping_and_import(self) -> None:
        response, payload = self.json_request(
            "POST",
            "/api/products",
            {"sku": "X", "name": "X", "price_cents": 100, "stock": 0},
        )
        self.assertEqual(response.status, 201)
        response, payload = self.json_request(
            "POST", "/api/products", {"sku": "X", "name": "Duplicado", "price_cents": 100, "stock": 0}
        )
        self.assertEqual(response.status, 409)
        self.assertEqual(payload["error"]["code"], "conflict")
        response, payload = self.json_request("GET", "/api/products/9999")
        self.assertEqual(response.status, 404)
        response, payload = self.json_request(
            "POST", "/api/products/9999/stock", {"delta": 2, "reason": "restock"}
        )
        self.assertEqual(response.status, 404)
        response, payload = self.json_request("GET", "/api/products/99999")
        self.assertEqual(payload["error"]["code"], "not_found")
        response, payload = self.json_request(
            "POST", "/api/products/import", {"csv": "sku,nombre,precio,existencia\nY,Yogur,12.50,4\n"}
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(payload["inserted"], 1)
        response, payload = self.json_request(
            "POST", "/api/products/import", {"csv": "sku,nombre,precio\nZ,Mal,-1\n"}
        )
        self.assertEqual(response.status, 422)
        self.assertEqual(payload["error"]["code"], "import_validation_failed")
        self.assertIsInstance(payload["error"]["details"], list)

    def test_csv_export_and_backup_endpoints(self) -> None:
        self.json_request(
            "POST",
            "/api/products",
            {"sku": "X1", "name": "Producto", "price_cents": 1050, "stock": 2},
        )
        response, raw = self.request("GET", "/api/products/export.csv")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "text/csv; charset=utf-8")
        self.assertIn("attachment", response.getheader("Content-Disposition"))
        self.assertTrue(raw.startswith(b"\xef\xbb\xbfsku,nombre"))
        response, payload = self.json_request("POST", "/api/backups", {})
        self.assertEqual(response.status, 201)
        filename = payload["filename"]
        self.assertTrue(filename.startswith("puntolibre-"))
        self.assertTrue(filename.endswith(".db"))
        self.assertTrue((self.workdir / "backups" / filename).exists())

    def test_low_stock_filter_and_stock_adjustment(self) -> None:
        response, product = self.json_request(
            "POST",
            "/api/products",
            {"sku": "LOW", "name": "Escaso", "price_cents": 500, "stock": 2, "min_stock": 3},
        )
        self.assertTrue(product["low_stock"])
        response, listing = self.json_request("GET", "/api/products?low_stock=1")
        self.assertEqual(len(listing["products"]), 1)
        response, payload = self.json_request(
            "POST", f"/api/products/{product['id']}/stock", {"delta": 10, "reason": "restock"}
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(payload["stock"], 12)
        response, listing = self.json_request("GET", "/api/products?low_stock=1")
        self.assertEqual(listing["products"], [])
        response, payload = self.json_request(
            "POST", f"/api/products/{product['id']}/stock", {"delta": -99, "reason": "adjustment"}
        )
        self.assertEqual(response.status, 409)
        self.assertEqual(payload["error"]["code"], "insufficient_stock")


if __name__ == "__main__":
    unittest.main()
