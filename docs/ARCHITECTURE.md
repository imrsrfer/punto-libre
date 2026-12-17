# Arquitectura, API y verificaciones

## Vista general

Punto Libre es una aplicación web local con tres capas y sin dependencias de ejecución más allá de la biblioteca estándar de Python.

```text
Navegador (HTML/CSS/JS, sin compilación)
                │  JSON por 127.0.0.1
                ▼
ThreadingHTTPServer  →  Application  →  POSService
                                          │
                    ┌─────────────────────┼────────────────────┐
                    ▼                     ▼                    ▼
              SQLite + WAL         payments.py            fiscal.py
                                   rieles y gateway      borrador PAC
```

| Ruta | Responsabilidad |
| --- | --- |
| `app.py`, `puntolibre/cli.py` | `serve`, `demo`, `init-db`, `backup`, `fiscal-check` |
| `puntolibre/db.py` | esquema v5, migraciones desde v1/v2/v3/v4, transacciones y respaldo SQLite |
| `puntolibre/payments.py` | rieles panameños, gateway de captura manual, verificación HMAC de IPN Yappy |
| `puntolibre/fiscal.py` | preparación DGI/PAC, ITBMS, reparto de descuentos, borrador JSON |
| `puntolibre/migration.py` | CSV, importes localizados, alias de columnas y exportación |
| `puntolibre/service.py` | reglas de productos, existencias, ventas, reportes y ajustes |
| `puntolibre/server.py` | rutas, JSON, archivos estáticos, validaciones de Host/Origin y cabeceras |
| `web/index.html`, `styles.css`, `app.js` | interfaz española adaptable; impresión de 80 mm |
| `tests/test_service.py`, `test_server.py`, `test_panama.py`, `test_credit.py`, `test_cash.py` | 66 pruebas unitarias y HTTP |
| `tests/dom_smoke.mjs` | prueba opcional de la interfaz real en jsdom |

## Modelo de datos v3

Todo el dinero se guarda en **centavos enteros**; las cantidades son enteras.

```text
categories 1 ──< products 1 ──< inventory_movements
                        │
                        └──< sale_items >── sales
settings (clave/valor)
```

- `products.sku` es único sin distinguir mayúsculas. El producto incluye `tax_code` (`00` exento, `01` ITBMS 7%, `02` 10%, `03` 15%), `tax_assumed` (clasificación pendiente de revisión), precio, costo, mínimo y estado activo.
- `products.stock` es el saldo actual; `inventory_movements` explica cada cambio (`initial`, `sale`, `sale_void`, `restock`, `adjustment`, `loss`, `return`, `other`, `import`).
- `sales` conserva totales, forma de pago, referencia, estado y cancelación. `sale_items` congela SKU, nombre, precio, costo, código de ITBMS y `tax_assumed` al momento de la venta. Un producto importado por CSV sin columna ITBMS también queda pendiente de revisión.
- Para compatibilidad con bases 0.1, la columna histórica `sales.payment_method` mantiene la clase de liquidación (`cash`, `card`, `transfer`). El riel real se guarda en `payment_rail`: `yappy`, `clave`, `card`, `ach`, `transfer`, `cash`, `credit` o `mixed` cuando hay varios rieles. La API expone en `payment_method` el riel efectivo. Una base v1/v2/v3 se migra con `ALTER TABLE` idempotente sin borrar ventas; las filas de pago históricas se copian a `sale_payments` y los productos antiguos se marcan con `tax_assumed=1`.
- `sale_payments` desglosa cada ticket en uno o varios rieles (`cash`, `card`, `clave`, `yappy`, `ach`, `transfer`, `credit`) con el importe aplicado, el efectivo recibido y la referencia de cada cobro. La misma referencia no puede repetirse, sin distinguir mayúsculas, dentro de Yappy, Clave, ACH o transferencia, ni entre ventas y abonos; una comprobación dentro de la transacción devuelve conflicto 409. Los códigos de aprobación de tarjeta quedan fuera de esa unicidad porque un adquirente podría reutilizarlos.
- `customers`, `credit_payments` y `customer_account_movements` implementan cuentas por cobrar. El saldo solo cambia con ventas a crédito, abonos y reversos por cancelación; el límite se valida dentro de la misma transacción que crea la venta. Una venta mixta puede combinar efectivo, rieles electrónicos y crédito.
- La base usa `foreign_keys=ON`, WAL y tiempo de espera de bloqueo. Cada petición abre su propia conexión; las escrituras usan `BEGIN IMMEDIATE`.

## Ventas, existencias y cancelaciones

- Una venta se completa o se rechaza por completo. En una sola transacción se valida cada línea, se captura el pago, se asigna el folio `V-000001`, se insertan venta y detalles, se descuenta existencia y se agregan movimientos. Cualquier error revierte todo.
- El gateway de pago (`PaymentCaptureGateway`) se invoca antes de insertar. `ManualPaymentGateway` registra cobros ya confirmados en efectivo, terminal, app del banco o banca en línea; no simula una API bancaria.
- `allow_negative_stock` solo afecta ventas. Los ajustes manuales siempre rechazan un saldo negativo.
- El ajuste manual usa `target_stock` absoluto y calcula el delta dentro de la transacción, de modo que una pestaña con un saldo viejo no corrompe el conteo. `delta` sigue aceptado por compatibilidad.
- Una cancelación es una transacción: marca `voided` con fecha y motivo, repone cada pieza y agrega un movimiento `sale_void`. Una segunda cancelación falla antes de tocar existencias. Las canceladas quedan fuera de ingresos y ganancia.

## Pagos panameños

Rieles disponibles: `cash`, `yappy`, `clave`, `card`, `ach`, `transfer`. En la interfaz se muestran como Efectivo, Yappy, Clave, Tarjeta, ACH Directo y Transferencia.

1. El cajero elige el riel.
2. Si no es efectivo, muestra la etiqueta y el texto de ayuda correspondientes y exige una referencia de 1 a 80 caracteres imprimibles.
3. El servicio valida, rechaza referencias ya usadas para el mismo riel cuando corresponde y guarda la referencia junto con la venta; el ticket, historial y reportes la muestran.
4. `fiscal-draft` y `fiscal-readiness` permiten preparar la facturación usando esos datos.

El código incluye `verify_yappy_ipn_hash`, que implementa la regla publicada por Banco General para el hash del aviso IPN del Botón de Pago. Es una utilidad para un futuro endpoint público; la aplicación local no recibe conexiones de Internet ni marca pagos como confirmados a partir de una notificación entrante. Para una integración viva se debe implementar un gateway que verifique en el banco la transacción y su monto antes de capturarla. El hook actual se ejecuta dentro de la transacción SQLite y solo es adecuado para captura manual o verificación idempotente sin efectos de red; una API que inicia o captura fondos necesita primero una intención pendiente con clave de idempotencia, captura fuera de SQLite y finalización/conciliación posterior. Ver [PANAMA.md](PANAMA.md).

## Preparación DGI/PAC

`fiscal_readiness(settings)` devuelve una lista de requisitos: RUC y DV, tipo de contribuyente, razón social, dirección, teléfono, correo, sucursal, punto de facturación, código y nombres de ubicación DGI, ambiente, proveedor y endpoint del PAC, confirmación de que la clasificación de ITBMS fue revisada por el negocio/contador y confirmación de certificado/credenciales configurados fuera de la aplicación. No valida el RUC contra la DGI ni verifica un certificado.

`build_fiscal_draft(sale, settings)` produce `puntolibre.panama-dgi-draft/v1`:

- cabecera con folio interno, fecha, ambiente, sucursal, punto de facturación y datos del emisor;
- receptor genérico `02` Consumidor final;
- cada línea con cantidad, código ITBMS, base antes de impuesto, ITBMS, total y SKU;
- descuento del ticket repartido por líneas con el método de mayor resto en centavos;
- base e ITBMS calculados desde el precio de venta con ITBMS incluido: `base = redondear(total / (1 + tasa))`, `ITBMS = total − base`;
- pago, referencia, datos del PAC y faltantes de preparación;
- `official_document: false`, `number: null`, `cufe: null` y un aviso explícito.

Si la venta contiene una línea con `tax_assumed=true`, el servicio rechaza el borrador con `tax_classification_review_required` en lugar de presentar el 7% migrado como un dato fiscal real. El cajero debe revisar el producto en Inventario (elegir su ITBMS y guardar) y registrar una venta nueva; un histórico migrado no se reescribe silenciosamente. En los productos nuevos revisados, el borrador se genera con normalidad.

**No es una Factura Electrónica oficial.** No genera el XML del esquema DGI, no produce CUFE, no firma con certificado, no asigna numeración fiscal, no llama servicios web y no implementa anulación, eventos, contingencia ni notas. Es la entrada estable para un adaptador PAC que hará esas tareas con los esquemas y credenciales que entregue el proveedor.

## API HTTP

Todos los cuerpos son JSON salvo la exportación CSV. Los importes van en centavos.

| Método y ruta | Uso |
| --- | --- |
| `GET /api/health`, `/api/bootstrap` | estado y carga inicial de ajustes/categorías |
| `GET/PUT /api/settings` | ajustes del negocio y perfil fiscal Panamá |
| `GET/POST /api/categories` | categorías |
| `GET/POST /api/products`, `GET/PUT /api/products/{id}` | productos, incluido `tax_code`, sin modificar existencia |
| `POST /api/products/{id}/stock` | ajuste absoluto `target_stock` o `delta`, con motivo/nota |
| `POST /api/products/import`, `GET /api/products/export.csv` | CSV atómico con columna `itbms` |
| `POST /api/sales`, `GET /api/sales`, `GET /api/sales/{id}` | venta, historial y detalle |
| `POST /api/sales/{id}/void` | cancelación con reposición |
| `GET /api/reports/summary` | ventas, ganancia estimada, pagos y productos |
| `GET /api/fiscal/readiness` | lista de verificación DGI/PAC |
| `GET /api/sales/{id}/fiscal-draft` | borrador JSON para adaptador PAC |
| `POST /api/backups` | respaldo consistente en `backups/` |

Errores esperados: 400 por entrada inválida, 403 por Host/Origin, 404 por recurso inexistente, 405 con `Allow`, 409 por conflicto de SKU/stock/venta ya cancelada, 413 por cuerpo grande, 422 con detalle de línea CSV y 500 genérico sin traza.

Los límites son 12 MiB para la petición HTTP y 5 MiB para el CSV decodificado, con hasta 20,000 filas. Las rutas estáticas se resuelven dentro de `web/`; solo se aceptan GET/HEAD. Las escrituras exigen JSON y rechazan `Sec-Fetch-Site: cross-site` u `Origin` externo. No se emite CORS. Los valores SQL están parametrizados. La interfaz crea nodos y usa `textContent`; no concatena nombres en HTML.

## CSV

Encabezados canónicos: `sku,nombre,categoria,itbms,precio,costo,existencia,minimo`. Obligatorios: SKU/código, nombre/descripción y precio. Se aceptan alias y `itbms` como `00/01/02/03`, `0%/7%/10%/15%` o `exento`. Montos usan `Decimal` y redondeo mitad arriba. Existencia y mínimo son enteros: `1,000` se acepta; `1,5` se rechaza. Cuentas con descuento, UTF-8/BOM, separadores coma/punto y coma/tab son probados.

Para un SKU existente se actualizan nombre, precio, costo, categoría e ITBMS si vienen; el mínimo y la existencia se actualizan solo si esas columnas están presentes. Una categoría presente pero vacía quita la categoría; una columna ausente conserva la anterior. Los SKU repetidos dentro del mismo archivo actualizan el mismo producto en orden con un libro de existencias consistente.

## Verificación realizada

Ejecutado desde la carpeta del proyecto con Python 3.15.4 y Node 24.22.3:

```powershell
python -m compileall -q puntolibre tests app.py
node --check web\app.js
node --check tests\dom_smoke.mjs
python -m unittest discover -s tests -v
npm run test:dom
```

Resultado observado: **66 pruebas Python pasan**:

- productos, SKU duplicado, validación, archivo, existencia inicial y movimientos;
- entradas enum con tipos JSON no hashables devuelven validación y no un error 500;
- ITBMS por producto, alias y rechazo de códigos inválidos;
- venta en efectivo con descuento y cambio; tarjeta/transferencia con referencia; Yappy y Clave separados en reportes; referencias obligatorias y límites; rechazo de referencia duplicada por riel sin bloquear códigos de tarjeta; hash IPN Yappy según la regla publicada;
- carrito duplicado, stock insuficiente, pago insuficiente, producto archivado y descuento inválido con reversión completa;
- cancelación una sola vez, reposición y exclusión de reportes;
- privacidad de ventas, reportes por pago, ingreso neto por producto y redondeo mitad arriba;
- borrador fiscal con ITBMS mixto, descuento asignado por línea, totales que cuadran y aviso de no ser documento oficial; venta cancelada sin borrador;
- lista de preparación DGI con confirmación de revisión de ITBMS, endpoint inválido, CSV de ITBMS, migración v1→v3 sin perder ventas y bloqueo del borrador de históricos sin revisar;
- respaldo íntegro, semilla demo idempotente y búsqueda literal de `%`/`_`;
- servidor HTTP real con CSP, `nosniff`, bloqueo de traversal, Host/Origin/Sec-Fetch-Site, Content-Type, 405/Allow, 413 drenado, límite CSV separado, importación/exportación, respaldo y flujo producto→venta→cancelación.

Prueba de interfaz: `tests/dom_smoke.mjs` carga el HTML/JS reales desde un servidor demo en `jsdom` y completó con éxito: catálogo inicial; venta en efectivo con descuento/cambio; ticket e impresión simulada; historial y cancelación; **venta Yappy con referencia obligatoria y vista del borrador fiscal**; reportes; producto con carga HTML maliciosa mostrada como texto; ajuste de existencia; importación CSV con alias; guardado de ajustes; actualización de la preparación DGI incluida la confirmación de revisión de ITBMS; respaldo. `jsdom` no implementa `showModal()` ni `Blob.text()`, así que la prueba aporta equivalentes mínimos; no evalúa diseño CSS.

**No se completó una pasada de navegador real con capturas.** El Chrome headless no pudo iniciarse dentro del sandbox de shell (canales Windows/Mojo denegados) y el acceso CUA al navegador de escritorio expiró sin aprobación. Por eso no se afirma haber verificado visualmente breakpoints, impresión física, diálogos nativos ni accesibilidad con lector de pantalla. Antes de producción conviene abrir la aplicación en Chrome/Edge/Firefox real y revisar escritorio y móvil.

## Próximos pasos para producción

1. Contratar PAC y obtener XSD/versionado, endpoints de prueba, certificado, credenciales y manual de integración.
2. Implementar adaptador PAC: XML oficial, CUFE/DV, firma XMLDSig, recepción `feRecepFE`, persistencia de respuesta, contingencia, eventos y anulación.
3. Solicitar Yappy en Caja a Banco General o integrar un adquirente para e-Clave/ACH y reemplazar la captura manual por un gateway verificado.
4. Añadir usuarios/roles, proveedores, devoluciones parciales, promociones, apartados, báscula/venta a granel, múltiples cajas y auditoría de accesos.
5. Pruebas en navegador real, accesibilidad, empaquetado Windows firmado y revisión contable/fiscal independiente.
