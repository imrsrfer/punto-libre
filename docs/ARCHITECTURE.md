# Architecture and verification

## Overview

Punto Libre is a local web application with three layers and no runtime dependencies beyond Python's standard library.

```text
Browser (HTML/CSS/JS, no build step)
                │  JSON over 127.0.0.1
                ▼
ThreadingHTTPServer  →  Application router  →  POSService
                                                  │
                                                  ▼
                                      SQLite file + WAL
```

| Path | Responsibility |
| --- | --- |
| `app.py`, `puntolibre/cli.py`, `puntolibre/__main__.py` | `serve`, `demo`, `init-db`, `backup` commands |
| `puntolibre/db.py` | schema creation, connections, explicit write transactions, SQLite online backup |
| `puntolibre/errors.py` | expected domain errors with stable `code` and HTTP status |
| `puntolibre/migration.py` | CSV parsing/validation, localized decimals, alias headers, export formatting |
| `puntolibre/service.py` | all business rules: products, stock ledger, sales, money, reports, settings |
| `puntolibre/server.py` | routing, JSON handling, static files, host/origin checks, security headers |
| `web/index.html` | semantic structure for five views and six dialogs |
| `web/styles.css` | responsive visual system, print receipt at 80 mm, no remote assets |
| `web/app.js` | local state, API calls, rendering with DOM nodes/textContent, browser events |
| `tests/test_service.py` | business, CSV, reporting, rounding and backup tests |
| `tests/test_server.py` | real threaded HTTP server tests against a workspace temp database |

## Data model

All money is stored as **integer cents**; quantities and stock are integers. There is no floating-point arithmetic in the persistence layer.

```text
categories 1 ──< products 1 ──< inventory_movements
                        │
                        └──< sale_items >── sales
settings (key/value)
```

- `products.sku` is unique with `NOCASE`; `name`, price, cost, minimum, category and active flag are mutable. Stock is not accepted by the product update path.
- `products.stock` is a cached current balance. `inventory_movements` is the append-only explanation for every change: `initial`, `sale`, `sale_void`, `restock`, `adjustment`, `loss`, `return`, `other`, or `import`.
- `sales` stores totals plus payment, received and change. `sale_items` snapshots SKU, name, unit price and unit cost so a later rename or price change cannot rewrite history.
- A sale is wholly completed or wholly rejected. In one `BEGIN IMMEDIATE` transaction the service validates every line, claims the next sale id/folio, inserts the sale and items, decrements stock and appends sale movements. Any exception rolls everything back.
- A void is one transaction: status becomes `voided`, with time and reason; each line adds stock back and writes one `sale_void` movement. A second void raises `sale_already_voided` before touching stock.
- `allow_negative_stock` affects only sales. Manual count adjustments always reject a result below zero. The public adjustment input is an absolute `target_stock`; its delta is computed inside the `BEGIN IMMEDIATE` transaction, so a stale cached count in another browser tab cannot turn a physical recount into the wrong final balance. The older `delta` input remains supported for API callers.
- The folio is `V-` plus a zero-padded sale id. Sales are never deleted, so ids and folios do not get reused.
- Reports count only `status = 'completed'` sales. Gross profit is the sum of `(unit price − unit cost) × quantity` minus ticket discount. This is a management estimate, not an accounting result. For top products, each ticket discount is allocated across its lines by largest remainder (integer cents), so their reported net revenue adds up exactly to net sales revenue. Average ticket is rounded half up with integer arithmetic.

SQLite runs with `foreign_keys=ON`, WAL journaling and a busy timeout. Every HTTP request opens its own connection, so threads never share a connection. Writes use a separate connection with `BEGIN IMMEDIATE`.

## HTTP API

All API payloads are JSON except the CSV export. Amounts are integer cents in requests and responses; the browser is responsible for converting the displayed pesos.

| Method and path | Purpose |
| --- | --- |
| `GET /api/health`, `GET /api/bootstrap` | liveness; settings + categories for initial render |
| `GET /api/settings`, `PUT /api/settings` | read/update allow-listed business and receipt settings |
| `GET /api/categories`, `POST /api/categories` | list with active counts; create category |
| `GET /api/products` | all active products by default; `include_inactive=1`, `low_stock=1`, `q`, `category_id` filters |
| `POST /api/products`, `GET /api/products/{id}`, `PUT /api/products/{id}` | create, read, update without stock |
| `POST /api/products/{id}/stock` | set an absolute `target_stock` (or legacy `delta`) with `reason` and optional `note`; writes one audited movement |
| `POST /api/products/import` | atomic CSV import from `{ "csv": "..." }` |
| `GET /api/products/export.csv` | UTF-8 BOM CSV with archived products |
| `POST /api/sales` | atomic sale with items, discount, payment method, cash received |
| `GET /api/sales` | newest 500 sales; optional `from`, `to`, `status` local-date filters |
| `GET /api/sales/{id}`, `POST /api/sales/{id}/void` | full snapshot; void with reason |
| `GET /api/reports/summary` | sales/ticket/profit totals, payment split, top products, voided count, low-stock count |
| `POST /api/backups` | consistent SQLite backup to the `backups/` sibling directory |

Errors have a stable envelope:

```json
{"error":{"code":"insufficient_stock","message":"Existencia insuficiente para: …","details":{"items":[]}}}
```

Expected statuses are 400 for invalid input, 403 for host/origin rejection, 404 for missing resources, 405 with an `Allow` header for a known route with an unsupported method, 409 for duplicate SKU, inactive product, insufficient stock or repeated void, 413 for an oversized request/CSV, 422 for CSV validation errors with line details, and a generic 500 without leaking stacks.

## Input and output safety

- Static paths are unquoted, resolved under `web/`, and rejected if they escape that directory. Only GET/HEAD are accepted for static content.
- `Host` is limited to loopback names. Mutating API calls require JSON content type and are rejected for cross-site `Sec-Fetch-Site` or foreign `Origin`.
- No CORS headers are emitted, so a foreign browser origin cannot read replies.
- The HTTP request ceiling is 12 MiB to leave room for JSON escaping, while the decoded CSV itself is capped at 5 MiB and 20,000 rows. For an oversized body, the handler drains a bounded amount before returning the JSON 413; very large uploads also receive `Connection: close`, preventing HTTP/1.1 framing from being desynchronized.
- SQL values are always bound parameters. User-supplied `%` and `_` in searches are escaped so they match literally.
- CSV amounts use `Decimal` and round half up to cents. Validation collects row number and reason; import writes nothing unless every row passes.
- The UI builds nodes with `document.createElement`, assigns user strings to `textContent`, and never concatenates product/category names into HTML. The DOM smoke test uses an HTML payload as a product name to verify it is displayed as text.
- Receipt printing is local `window.print()` with a dedicated print-only DOM tree; it makes no network request.
- The only outbound behavior is none. The browser calls only its own loopback origin.

## CSV contract

Canonical headers: `sku,nombre,categoria,precio,costo,existencia,minimo`. Required: SKU (or code), name (or description), price. Accepted aliases are declared in `HEADER_ALIASES` in `puntolibre/migration.py`. BOM, CRLF, comma/semicolon/tab delimiters, quoted fields, `$`, `MXN`, and decimal comma for money are handled. Stock/minimum are integers: valid thousands grouping such as `1,000` is accepted, but `1,5` is rejected rather than silently read as 15. Malformed or out-of-range amounts and oversized CSV fields become row-level validation errors (422 through HTTP), not 500s.

For an existing SKU, name/price/cost/category are updated; a present but blank `categoria` clears the category, while an absent category column leaves it unchanged. Minimum is updated only if the column has a value; stock is set to the CSV value and the difference becomes an audited `import` movement. Duplicate SKUs inside one file update the same product in file order with a consistent ledger. Existing archived state is not changed by import. New rows use the configured default minimum when the column is absent.

## Verification performed

The following commands were run from the project directory with Python 3.15.4 and Node 24.22.3:

```powershell
python -m compileall -q puntolibre tests app.py
node --check web\app.js
python -m unittest discover -s tests -v
```

Observed result at delivery: **38 tests pass**, including:

- product creation, case-insensitive duplicate SKU, validation, archive/reactivate;
- initial stock movement and manual audit movements; negative-stock guard; absolute target stock resistant to stale cached counts; mixed target/delta rejection;
- cash sale with discount and change; card/transfer exact totals; duplicate-line merging;
- atomic rollback on insufficient stock, underpayment, archived product or invalid discount;
- negative sales setting; void restoring stock once and excluding revenue/profit from reports;
- history date/status filters; top product net revenue reconciliation after discount allocation; half-up average ticket rounding; payment totals;
- CSV aliases/BOM/semicolon/decimal comma for money, idempotent upsert, duplicate SKUs updating in file order, blank-category clearing versus absent-column preservation, rejected fractional integers, extreme amounts/oversized fields as validation errors, atomic errors with row numbers, export BOM/columns;
- settings round trip/validation; consistent backup copy; idempotent demo seed; wildcard literal search;
- a real HTTP server covering static assets, CSP/nosniff, traversal rejection, Host/Origin/Sec-Fetch-Site checks, content-type enforcement, 405/`Allow`, drained 413 bodies, separate CSV limit, error mapping, import/export, backup, low-stock filter and complete product→sale→void workflow.

The tests create short-lived databases under ignored `.test-work/` rather than the OS temp directory, because this Windows sandbox's Python-tempfile ACL prevented SQLite from creating WAL files; that is a test-environment detail, not an application workaround. The test directories are cleaned up afterwards.

An optional UI smoke test (`tests/dom_smoke.mjs`, `npm run test:dom` after `npm install`) loads the real HTML and JavaScript from a fresh demo server into `jsdom`. It exercised this sequence successfully at delivery: initial 12-product render; cash sale of two units with a $1.50 discount and change from $100; print DOM generation (stubbed print dialog); History detail and void; card sale; Reports revenue/profit/ticket/payment assertions; creation of a product whose name contains an `img onerror` payload with no script execution; manual stock adjustment; semicolon-delimited aliased CSV import; settings save; and backup creation. `jsdom` lacks native modal methods and `Blob.text()`, so the test supplies minimal equivalents; those shims are test-environment support, not part of the application.

Headless Chrome was also attempted, but could not start inside this shell sandbox (Windows named-pipe/Mojo access denied). Desktop CUA access to the running browser timed out without user approval and was not retried. Therefore **no real-browser rendering, CSS layout, responsive breakpoint or native modal accessibility test was completed**. The JavaScript syntax check, HTTP integration suite and DOM-level smoke run are the automated evidence; visual inspection in a real browser remains a sensible first step for the operator.

## Known limitations and next work

Priority extensions for a production grocery deployment would be: user roles and cashier sign-in; CFDI 4.0/PAC integration and immutable invoice records; cash shift open/close/counts; customer accounts and credit payments; suppliers, purchase receipts and weighted products; partial returns and refunds; multi-register access via a proper authenticated server; automated browser E2E tests and accessibility audit; packaged Windows launcher and code signing for the open-source application; and a documented, independently tested CSV exporter for the legacy system.
