# Punto Libre

Un punto de venta pequeño, local y de código abierto para abarrotes y tiendas de barrio. La terminal, el navegador y la base de datos viven en la misma computadora: no hay cuentas, nube, telemetría ni servicios de pago externos.

> **Por qué existe este proyecto.** La instalación `C:\Program Files (x86)\AbarrotesPDV` es **Eleventa® Punto de Venta MonoCaja**, software propietario de BAMBU CODE, S.A.P.I. de C.V. Su licencia reserva la propiedad y prohíbe la redistribución y la ingeniería inversa. Por eso este repositorio **no convierte ese programa en código abierto ni contiene su código, binarios, diseños, logotipos o bases de datos**. Es una implementación independiente y original bajo licencia MIT. Consulta [Hallazgos y límites](docs/FINDINGS.md).

## Estado

Esta es una versión **0.1.0**, una base funcional para una sola caja y un solo negocio. Sirve para cobrar y llevar inventario, pero todavía no es un reemplazo completo de un sistema comercial para cumplir obligaciones fiscales mexicanas. La lista de brechas está más abajo y es deliberadamente explícita.

## Lo que ya hace

- **Caja:** búsqueda por nombre o código de barras/SKU, lector de código que termina con Enter, tarjetas de producto, carrito con cantidades, descuento por ticket, cobro en efectivo, tarjeta o transferencia, cálculo de cambio y ticket imprimible de 80 mm.
- **Inventario:** alta y edición de productos y categorías, existencia inicial, stock mínimo, alertas de stock bajo, archivado sin perder historial y ajustes manuales con motivo y nota.
- **Auditoría de existencias:** cada venta, cancelación, carga inicial, importación y ajuste genera un movimiento. La existencia no se puede cambiar desde la edición normal del producto.
- **Historial:** ventas por periodo y estado, detalle con precios y costos congelados al momento de la venta, cancelación con reposición de inventario y protección contra doble cancelación.
- **Reportes:** ventas completadas, tickets, ticket promedio, descuentos, ganancia bruta estimada, reparto por forma de pago y productos más vendidos.
- **Importación/exportación CSV:** carga masiva y actualización por SKU con validación atómica; exportación compatible con Excel.
- **Ajustes y respaldo:** datos del negocio para el ticket, política de stock negativo solo para ventas y respaldo consistente mediante la API de respaldo de SQLite.
- **Interfaz adaptable:** escritorio y móvil, sin recursos remotos ni fuentes externas.

## Lo que todavía no hace

No implementa facturación electrónica CFDI, timbrado con un PAC, cancelación fiscal, contabilidad, corte de caja por turnos, usuarios y permisos, clientes con crédito, proveedores y órdenes de compra, devoluciones parciales, venta a granel con báscula, múltiples cajas o sucursales, impresión de etiquetas, lector serial, terminal de pago ni respaldo en la nube. **La ganancia bruta es una estimación administrativa y no un reporte fiscal.**

Para una operación real conviene mantener el sistema anterior mientras se valida un piloto, o contratar/adaptar las funciones faltantes antes de retirarlo. No se debe dejar de cumplir una obligación fiscal por usar esta versión.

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
```

La suite actual tiene 38 pruebas: reglas de negocio, importación CSV, consistencia del respaldo y recorridos HTTP reales con protecciones de origen, métodos y rutas estáticas. Consulta [Arquitectura y pruebas](docs/ARCHITECTURE.md).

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
sku,nombre,categoria,precio,costo,existencia,minimo
7500000000011,Arroz súper 1 kg,Abarrotes,28.50,22.00,24,6
```

El importador reconoce alias habituales en español e inglés: `codigo`, `descripcion`, `departamento`, `pventa`, `pcosto`, `dinventario`, `dinvminimo`, entre otros. **La política es atómica:** si una fila tiene un error, no se escribe ninguna. Los SKU existentes se actualizan en el orden del archivo; si cambia la existencia, la diferencia queda como movimiento `import`. El mínimo ausente conserva el valor actual en productos existentes y usa el ajuste predeterminado en productos nuevos. Una categoría vacía en una columna presente quita la categoría; si la columna no viene en el archivo, se conserva. La existencia y el mínimo deben ser enteros: `1,000` se acepta como mil, pero `1,5` se rechaza.

La exportación incluye productos archivados y una columna `activo`; la importación no usa esa columna para desarchivar ni para cambiar el estado. Esta herramienta **no lee bases Firebird ni archivos del programa anterior**. Para el traslado, consulta [Migración desde Eleventa](docs/MIGRATION.md).

## Datos, respaldo y seguridad

- La base es un solo archivo SQLite con WAL. Los datos predeterminados están en `data\puntolibre.db`; los respaldos manuales se guardan en `backups\` junto a la base.
- **No hay inicio de sesión ni separación de cajeros.** El servidor está diseñado para una sola estación de confianza y rechaza nombres de host que no sean de loopback. No lo publiques detrás de un proxy, en LAN o en Internet.
- Las peticiones que modifican datos se rechazan si un navegador declara un origen externo o `Sec-Fetch-Site: cross-site`. Las respuestas llevan CSP estricta, `nosniff`, `no-referrer` y bloqueo de iframes.
- Haz respaldos con **Ajustes → Crear respaldo ahora** o con `python app.py backup --db RUTA`. Copia los respaldos a otro medio; un respaldo en el mismo disco no protege contra una falla del disco.
- La aplicación no envía datos a ningún servidor. No incluye analítica, actualizador automático ni integración con servicios de pago o facturación.

Lee [SECURITY.md](SECURITY.md) antes de exponer datos de un negocio real.

## Licencia y marcas

El código original de este repositorio se publica bajo la [licencia MIT](LICENSE). Es un proyecto independiente y no está afiliado, patrocinado ni respaldado por BAMBU CODE. **Eleventa®** y las demás marcas de terceros pertenecen a sus titulares; se mencionan solo para explicar el origen de la motivación y el alcance de la migración.

No contribuyas con código, recursos, textos, formatos de ticket, plantillas, bases de datos ni otros materiales copiados de una instalación propietaria. Consulta [CONTRIBUTING.md](CONTRIBUTING.md).

## Documentación

- [Hallazgos de licencia y procedencia](docs/FINDINGS.md): por qué no se relicenció el programa instalado.
- [Migración desde Eleventa](docs/MIGRATION.md): cómo exportar y revisar productos sin tocar la base original.
- [Arquitectura, API y pruebas](docs/ARCHITECTURE.md): cómo está armado y qué se verificó.
- [Borrador de solicitud al proveedor](docs/VENDOR-SOURCE-REQUEST.md): carta en español para pedir una liberación autorizada si el objetivo real es abrir el producto original.
