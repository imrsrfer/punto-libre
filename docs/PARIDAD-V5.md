# Paridad funcional con Eleventa v5

La referencia para esta hoja es la instalación **Eleventa® Punto de Venta MonoCaja v5.50.5.25** en `C:\Program Files (x86)\AbarrotesPDV`. El levantamiento se hizo sobre una copia de solo lectura de su base Firebird (esquema 218, 87 tablas de usuario) y de sus archivos de configuración y plantillas. No se copió código, interfaz ni datos del proveedor al repositorio.

Esta tabla sirve para priorizar el trabajo. **No significa que Punto Libre sea ya un reemplazo completo de v5.**

## Módulos y estado

| Módulo observado en v5 | Tablas/valores de referencia | Estado en Punto Libre 0.4.0 | Siguiente brecha |
|---|---|---|---|
| Productos y departamentos | `PRODUCTOS`, `DEPARTAMENTOS`, `MEDIDAS`, `PRODUCTOS_BASE`, `PRODUCTO_COMPONENTES` | Alta/edición/archivo, SKU, precio, costo, existencia, stock mínimo, categoría y clasificación ITBMS | Unidades de medida, productos compuestos, catálogo base y precios por mayoreo |
| Ventas de contado y ticket | `VENTATICKETS`, `VENTATICKETS_ARTICULOS`, `VENTATICKETS_IMPUESTOS`, `IMPUESTOS` | Carrito, descuento por ticket, ticket imprimible, folio, costo congelado, cancelación total con reposición | Promociones, descuentos por línea, redondeo, impuestos desglosados en ticket |
| Formas de pago | `VENTATICKETS`, `PAGOS_MIXTOS`, `COMISIONES_TARJETA`, configuración `tarjeta.*` | Efectivo, Yappy, Clave, tarjeta, ACH, transferencia y crédito; referencia obligatoria; pago mixto; reporte separado por riel | Comisión de tarjeta, propinas, pasarela en línea y cobro automático |
| Clientes y crédito | `CLIENTESV2`, `CLIENTESV2_CREDITO`, `CREDITOS_TRANSACCIONES`, `CREDITOS_ABONOS*`, `ABONOS*` | Alta/edición/archivo, código, límite, saldo, crédito disponible, venta a crédito, abono con riel, cancelación que revierte cargo y estado de cuenta | Apartados, crédito por artículo, etiquetas de cliente y facturación de clientes |
| Historial | `VENTATICKETS`, `VENTATICKETS_ARTICULOS`, `HISTORIAL_USUARIOS` | Filtros por fecha/estado, detalle, búsqueda de venta, cancelación auditada | Búsqueda por cliente/cajero, reimpresión masiva, bitácora de usuarios |
| Inventario | `HISTORIAL_INVENTARIO`, `INVENTARIO_AJUSTES`, `INVENTARIO_BALANCES`, `INVENTARIO_RECIBOS` | Movimientos por venta, cancelación, importación y ajuste; alertas de stock bajo; edición protegida de existencia | Recepciones de compra, ajustes masivos, costos por método y valuación |
| Compras y proveedores | `PROVEEDORES`, `PROVEEDORES_BASE`, `ORDENES_DE_COMPRA`, `ARTICULOS_DE_OC`, `LISTA_DE_COMPRA` | — | Proveedores, órdenes, recepción, costo de compra y cuentas por pagar |
| Devoluciones | `DEVOLUCIONES`, `DEVOLUCIONES_ARTICULOS` | Solo cancelación total de la venta | Devolución parcial por línea, nota de crédito, reposición selectiva y medio de reembolso |
| Caja y turnos | `CAJAS`, `TURNOS`, `OPERACIONES`, `MOVIMIENTOS`, `CORTE_*` | Apertura con fondo, ventas/abonos/cancelaciones en efectivo asociados al turno, ingresos/egresos manuales, efectivo esperado, cierre con contado/diferencia y historial | Varias cajas, desglose de billetes/monedas, impresión de corte y corte por rango Z/X formal |
| Usuarios y permisos | `USUARIOS`, `HISTORIAL_USUARIOS` | Un solo operador local de confianza, sin inicio de sesión | Usuarios, PIN, roles, permisos, cajero por operación |
| Promociones | `PROMOCIONES_POR_CANTIDAD` | — | Precios escalonados y promociones por cantidad |
| Apartados | `INVENTARIO_APARTADO`, `ABONOS*` | — | Apartado de artículos con anticipos y vencimiento |
| Reportes | `CORTE_*`, reportes y plantillas HTML/XLS | Ventas, tickets, promedio, descuentos, ganancia estimada, reparto por pago y productos destacados | Reportes por departamento/cliente/cajero, kardex, utilidad por fecha, exportación descargable y corte de turno |
| Respaldo | `RespaldoAutomatico.exe`, `respaldos` | Respaldo SQLite consistente a petición | Respaldo automático programado, restauración guiada y verificación |

## Funciones de v5 que se dejan fuera de esta adaptación

Estas funciones responden al mercado o a servicios que el operador no va a usar; no son prioridad para Panamá:

- Facturación electrónica mexicana/CFDI y sus tablas `FACTURACION_*`, `FACTURAS*` y `PRODUCTOS_CFDI`. **La facturación panameña DGI está fuera por decisión del operador**, que ya usa otro programa autorizado.
- Recargas, pago de servicios, comisiones de recargas y productos UDF de recarga (`RECARGAS*`, `VENTA_RECARGA`, `PAGO_SERVICIOS`).
- Pasarelas `MERCADOPAGO`, `PROSEPAGO`, cobro con terminal remoto y nube/sincronización (`SINCRONIZACION_*`, `nube.*`).
- Proveeduría/precio Presto, correo de órdenes de compra y correo de cortes (`presto.*`, `compras.*`, `corte.correos`).

## Orden sugerido para las próximas versiones

1. **Devoluciones parciales:** elegir artículos y cantidades, reponer inventario y registrar el reembolso.
2. **Proveedores y compras:** alta de proveedor, orden de compra, recepción que aumenta existencia y actualiza costo.
3. **Usuarios y permisos:** login local por PIN, cajero en ticket y acciones restringidas.
4. **Promociones y apartados.**
5. **Corte imprimible, denominaciones y reportes avanzados; respaldo automático.**

## Verificación de esta versión

- `python -m unittest discover -s tests -q`: **66 pruebas aprobadas**.
- `node --check web\app.js`: sintaxis correcta.
- Prueba DOM real en `jsdom` contra el servidor HTTP: 13 flujos, incluidos cliente nuevo, venta a crédito, abono, estado de cuenta, pago mixto efectivo + Yappy + crédito y ciclo completo de turno con arqueo y diferencia.
- Migración de ventas históricas v3→v4 probada; la base real de Mister Cow se migró al esquema v5 conservando productos, existencias, ventas y folios.

La verificación de interfaz se hizo con `jsdom`, no con captura visual en un navegador. La referencia v5 se inspeccionó en su base y archivos; no se certificó aquí su interfaz ni su licencia.
