# Punto Libre

Un punto de venta pequeño, local y de código abierto para abarrotes y tiendas de barrio, ahora **preparado para Panamá**. La terminal, el navegador y la base de datos viven en la misma computadora: no hay cuentas, nube, telemetría ni cobros automáticos a terceros.

> **Origen y alcance.** La referencia funcional actual es **Eleventa® Punto de Venta MonoCaja v5.50.5.25** (`C:\Program Files (x86)\AbarrotesPDV`), de BAMBU CODE, S.A.P.I. de C.V. La base comercial real del negocio sigue en la instalación anterior v2.12. Este repositorio es una implementación independiente y original bajo licencia MIT: **no contiene código, binarios, diseños, logotipos ni bases de datos del proveedor**. El [mapa de paridad v5](docs/PARIDAD-V5.md) usa el esquema y la configuración observados para priorizar los módulos faltantes. Si se incorporan módulos autorizados del proveedor, deben conservar sus avisos y contar con autorización escrita. Consulta [Procedencia](docs/FINDINGS.md).

## Estado

Esta es la versión **0.4.0**, una base funcional para una sola caja y un solo negocio en Panamá. Agrega **turnos de caja con apertura, ingresos/egresos, arqueo y cierre**, además de cuentas de clientes, crédito, pagos mixtos, inventario y reportes. **Todavía no es un reemplazo completo de Eleventa v5**: el [mapa de paridad](docs/PARIDAD-V5.md) enumera qué módulos están cubiertos y cuáles siguen pendientes.

La facturación electrónica DGI queda **fuera de este proyecto**: el operador ya utiliza un programa autorizado aparte para esa obligación. La interfaz de borrador DGI de versiones anteriores quedó retirada de la pantalla; las rutas heredadas permanecen dormidas por compatibilidad de API y no son parte del flujo de venta.

## Lo que ya hace

- **Caja:** búsqueda por nombre o código de barras/SKU, lector de código que termina con Enter, tarjetas de producto, carrito con cantidades, descuento por ticket, cálculo de cambio y ticket imprimible de 80 mm.
- **Pagos panameños:** efectivo, **Yappy**, **Clave**, tarjeta, **ACH Directo**, transferencia y **crédito del cliente**. Los cobros electrónicos se confirman en la app, terminal o banca del banco y se registra una referencia obligatoria; el reporte separa cada riel y no permite reutilizar la misma referencia en Yappy, Clave, ACH o transferencia.
- **Pagos mixtos:** un mismo ticket puede repartirse entre efectivo, rieles electrónicos y crédito. Se guarda el importe aplicado de cada forma de pago, la referencia de cada cobro electrónico, el efectivo recibido, el cambio y el cargo exacto a la cuenta del cliente.
- **Clientes y cuentas por cobrar:** alta/edición/archivo de clientes con código, teléfono, dirección y límite de crédito; búsqueda; saldo pendiente y crédito disponible; venta a crédito bloqueada si no hay cupo; abonos en efectivo o por riel electrónico; y estado de cuenta con movimientos de cargo, abono y reverso por cancelación.
- **Turnos y arqueo de caja:** apertura con fondo inicial; cada venta en efectivo, abono en efectivo y cancelación queda asociada al turno abierto; ingresos y egresos manuales con motivo; efectivo esperado calculado; cierre con efectivo contado, diferencia y nota; e historial de turnos. La caja puede seguir vendiendo sin turno, pero esos movimientos quedan sin asignar hasta abrir uno.
- **Inventario con ITBMS:** alta y edición de productos y categorías, código de tratamiento de ITBMS (exento, 7%, 10% o 15%), existencia inicial, stock mínimo, alertas de stock bajo, archivado sin perder historial y ajustes manuales con motivo y nota.
- **Auditoría de existencias:** cada venta, cancelación, carga inicial, importación y ajuste genera un movimiento. La existencia no se puede cambiar desde la edición normal del producto.
- **Historial:** ventas por periodo y estado, detalle con precios y costos congelados al momento de la venta, cancelación con reposición de inventario y protección contra doble cancelación.
- **Reportes:** ventas completadas, tickets, ticket promedio, descuentos, ganancia bruta estimada, reparto por forma de pago y productos más vendidos.
- **Importación/exportación CSV:** carga masiva y actualización por SKU con validación atómica; exportación compatible con Excel.
- **Ajustes y respaldo:** datos del negocio para el ticket, clasificación de ITBMS por producto, política de stock negativo solo para ventas y respaldo consistente mediante la API de respaldo de SQLite.
- **Base de datos actualizable:** la versión 0.4.0 migra automáticamente bases 0.1–0.3 sin perder ventas. Crea las cuentas de clientes, abonos, movimientos de cuenta y turnos; normaliza el desglose de pagos de ventas históricas; y conserva la clasificación de ITBMS por revisar de los productos migrados.
- **Interfaz adaptable:** escritorio y móvil, sin recursos remotos ni fuentes externas.

## Lo que todavía no hace

No implementa todavía una conexión viva con Yappy, Clave, ACH ni terminales: los pagos se cobran y confirman fuera de Punto Libre y aquí se registra la referencia. No incluye facturación electrónica DGI ni PAC. Tampoco incluye todavía usuarios y permisos, proveedores y órdenes de compra, devoluciones parciales, apartados, promociones por cantidad, venta a granel con báscula, múltiples cajas o sucursales, impresión de etiquetas, lector serial ni respaldo en la nube. **La ganancia bruta es una estimación administrativa y no un reporte fiscal.**

Para una operación real conviene mantener el sistema anterior mientras se valida un piloto y completar la integración con tu PAC y adquirente. No se debe dejar de cumplir una obligación fiscal por usar esta versión.

## Inicio rápido

Requisitos: Python 3.11 o posterior (probado con Python 3.15) y un navegador moderno. No hay dependencias de Python ni de JavaScript para ejecutar la aplicación.

```powershell
git clone https://github.com/imrsrfer/punto-libre.git
cd punto-libre

# Opcional: 12 productos inventados para probar
python app.py demo --db .runtime\demo.db

# Inicia el servidor y abre el navegador
python app.py serve --db .runtime\demo.db --open
```

Sin `--db`, la base se crea en `data\puntolibre.db`. El servidor escucha únicamente en `127.0.0.1:8765`; usa `--port` si ese puerto está ocupado. Detén la aplicación con `Ctrl+C`.

También existe el lanzador de PowerShell:

```powershell
.\scripts\start.ps1 -Demo
.\scripts\start.ps1 -Port 8766
```

La primera vez que se abre una base vacía, ve a **Inventario → Nuevo producto**, importa un CSV o carga los datos de demostración con el comando de arriba. Los productos de demostración usan códigos ficticios.

## Pruebas

```powershell
python -m unittest discover -s tests -v
node --check web\app.js
python app.py fiscal-check --db .runtime\demo.db
```

La suite actual tiene 66 pruebas: reglas de negocio, importación CSV, consistencia del respaldo, recorridos HTTP reales con protecciones de origen, métodos y rutas estáticas, métodos de pago panameños, referencias duplicadas, entradas JSON inválidas, verificación del hash IPN documentado por Yappy, cálculo de ITBMS, migración de una base 0.1 y **clientes, límites de crédito, abonos, pagos mixtos, cancelaciones, turnos de caja y migración del desglose de pagos v3→v4**. Consulta [Arquitectura y pruebas](docs/ARCHITECTURE.md).

Opcionalmente, una prueba de humo de la interfaz ejecuta el HTML y el JavaScript reales en `jsdom` contra el servidor local (no evalúa diseño visual). Requiere Node.js y `npm install` una sola vez:

```powershell
# Terminal 1: base de demostración nueva y servidor
python app.py demo --db .runtime\dom-test.db
python app.py serve --db .runtime\dom-test.db --port 8878

# Terminal 2
npm install
npm run test:dom
```

La prueba de `jsdom` espera una base de demostración recién creada porque comprueba folios, existencias y totales concretos. `jsdom` es solo una dependencia de desarrollo; la aplicación en ejecución no usa Node.

## Importar productos

En **Inventario → Importar CSV** se acepta un archivo UTF-8 (con o sin BOM), separado por coma, punto y coma o tabulador, hasta 20,000 filas y 5 MB.

Columnas canónicas:

```csv
sku,nombre,categoria,itbms,precio,costo,existencia,minimo
7500000000011,Arroz súper 1 kg,Abarrotes,00,28.50,22.00,24,6
```

La columna `itbms` (alias `codigo_itbms`, `tasa_itbms`, `tax_code`, `impuesto`) acepta el código DGI `00` exento, `01` 7%, `02` 10% u `03` 15%, o sus formas legibles `0%`, `7%`, `10%`, `15%`. Si se omite en un producto nuevo, queda `01`; **debes revisar la clasificación fiscal de cada producto con tu contador**, porque el programa no determina la tasa legal aplicable. En productos existentes, omitir la columna conserva el código actual.

El importador reconoce alias habituales en español e inglés: `codigo`, `descripcion`, `departamento`, `pventa`, `pcosto`, `dinventario`, `dinvminimo`, entre otros. **La política es atómica:** si una fila tiene un error, no se escribe ninguna. Los SKU existentes se actualizan en el orden del archivo; si cambia la existencia, la diferencia queda como movimiento `import`. El mínimo ausente conserva el valor actual en productos existentes y usa el ajuste predeterminado en productos nuevos. Una categoría vacía en una columna presente quita la categoría; si la columna no viene en el archivo, se conserva. La existencia y el mínimo deben ser enteros: `1,000` se acepta como mil, pero `1,5` se rechaza.

La exportación incluye productos archivados y una columna `activo`; la importación no usa esa columna para desarchivar ni para cambiar el estado. Esta herramienta **no lee bases Firebird ni archivos del programa anterior**. Para el traslado, consulta [Migración desde Eleventa](docs/MIGRATION.md).

## Datos, respaldo y seguridad

- La base es un solo archivo SQLite con WAL. Los datos predeterminados están en `data\puntolibre.db`; los respaldos manuales se guardan en `backups\` junto a la base.
- **No hay inicio de sesión ni separación de cajeros.** El servidor está diseñado para una sola estación de confianza y rechaza nombres de host que no sean de loopback. No lo publiques detrás de un proxy, en LAN o en Internet.
- Las peticiones que modifican datos se rechazan si un navegador declara un origen externo o `Sec-Fetch-Site: cross-site`. Las respuestas llevan CSP estricta, `nosniff`, `no-referrer` y bloqueo de iframes.
- Haz respaldos con **Ajustes → Crear respaldo ahora** o con `python app.py backup --db RUTA`. Copia los respaldos a otro medio; un respaldo en el mismo disco no protege contra una falla del disco.
- La aplicación no envía datos a ningún servidor. No incluye analítica, actualizador automático ni llamadas a pasarelas de pago. Las referencias de pago y los abonos se guardan localmente.

Lee [SECURITY.md](SECURITY.md) antes de exponer datos de un negocio real.

## Licencia y marcas

El código original de este repositorio se publica bajo la [licencia MIT](LICENSE). Es un proyecto independiente y no está afiliado, patrocinado ni respaldado por BAMBU CODE. **Eleventa®** y las demás marcas de terceros pertenecen a sus titulares; se mencionan solo para explicar el origen y el alcance de la adaptación. Si en el futuro se incorporan módulos del proveedor con autorización escrita, deberán conservar sus avisos y quedar bajo los términos que el proveedor exija; la licencia MIT de este repositorio no cambia la titularidad de esos módulos.

No contribuyas con recursos o código de terceros sin derecho a hacerlo. Los módulos autorizados del proveedor deben documentar la autorización y conservar sus avisos. Consulta [CONTRIBUTING.md](CONTRIBUTING.md).

## Documentación

- [Hallazgos de procedencia](docs/FINDINGS.md): qué es la instalación original y cómo se mantiene separada del código MIT.
- [Mapa de paridad con Eleventa v5](docs/PARIDAD-V5.md): módulos observados en la referencia, qué cubre Punto Libre 0.4.0 y qué falta por fase.
- [Pagos en Panamá](docs/PANAMA.md): alcance real de Yappy, Clave y ACH, con fuentes y próximos pasos.
- [Migración desde Eleventa](docs/MIGRATION.md): cómo exportar y revisar productos sin tocar la base original.
- [Arquitectura, API y pruebas](docs/ARCHITECTURE.md): cómo está armado y qué se verificó.
- [Borrador de solicitud al proveedor](docs/VENDOR-SOURCE-REQUEST.md): carta en español para pedir una liberación autorizada si el objetivo real es abrir el producto original.
