"""Command-line entry points."""

from __future__ import annotations

import argparse
import json
import logging
import webbrowser
from pathlib import Path

from .db import Database
from .server import make_server
from .service import POSService

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = PROJECT_ROOT / "data" / "puntolibre.db"
DEFAULT_WEB = PROJECT_ROOT / "web"


def _service(path: str) -> POSService:
    return POSService(Database(path))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="punto-libre",
        description="Punto Libre: punto de venta local y de código abierto.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="Inicia la aplicación web local.")
    serve.add_argument("--db", default=str(DEFAULT_DB), help="Ruta de la base SQLite.")
    serve.add_argument("--port", type=int, default=8765, help="Puerto local (predeterminado 8765).")
    serve.add_argument("--open", action="store_true", help="Abre el navegador al iniciar.")
    init = sub.add_parser("init-db", help="Crea o actualiza el esquema de la base.")
    init.add_argument("--db", default=str(DEFAULT_DB))
    demo = sub.add_parser("demo", help="Carga productos de ejemplo si la base está vacía.")
    demo.add_argument("--db", default=str(DEFAULT_DB))
    backup = sub.add_parser("backup", help="Crea una copia de seguridad consistente.")
    backup.add_argument("--db", default=str(DEFAULT_DB))
    backup.add_argument("--out", help="Archivo de salida (opcional).")
    fiscal = sub.add_parser(
        "fiscal-check", help="Revisa la configuración fiscal de Panamá para un adaptador PAC."
    )
    fiscal.add_argument("--db", default=str(DEFAULT_DB))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    service = _service(args.db)
    if args.command == "init-db":
        print(f"Base lista: {Path(args.db).expanduser().resolve()}")
        return 0
    if args.command == "demo":
        result = service.seed_demo()
        print(result["message"])
        return 0
    if args.command == "backup":
        print(service.backup(args.out))
        return 0
    if args.command == "fiscal-check":
        print(json.dumps(service.get_fiscal_readiness(), ensure_ascii=False, indent=2))
        return 0
    if args.command == "serve":
        server = make_server(service, DEFAULT_WEB, port=args.port)
        url = f"http://127.0.0.1:{server.server_address[1]}"
        print(f"Punto Libre está disponible en {url}")
        print("Los datos se guardan localmente. Presiona Ctrl+C para detener.")
        logging.getLogger("puntolibre").info("Base: %s", service.db.path)
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever(poll_interval=0.25)
        except KeyboardInterrupt:
            print("\nCerrando Punto Libre…")
        finally:
            server.server_close()
        return 0
    return 2
