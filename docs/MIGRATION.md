# Migración desde Eleventa / AbarrotesPDV

Esta guía es para trasladar **datos propios del negocio** a Punto Libre. No explica cómo eludir protecciones ni cómo acceder a datos ajenos. Punto Libre no abre archivos Firebird ni ejecutables del sistema anterior: recibe un CSV revisado.

## 1. Antes de tocar nada

1. Trabaja primero con una copia. Cierra la caja anterior al terminar el día y sigue el procedimiento de respaldo del proveedor. Guarda el respaldo original en dos lugares; no lo subas a este repositorio.
2. Confirma con el proveedor o tu asesor qué método oficial de exportación tienes disponible: reporte a Excel/CSV, exportador incluido o una consulta a una copia restaurada de la base. No ejecutes comandos desconocidos contra la base en producción.
3. Instala Punto Libre en una carpeta de prueba y crea una base nueva. No mezcles el piloto con ventas reales hasta validarlo.
4. Revisa tus obligaciones fiscales y de conservación de información. La versión 0.2.0 **no emite Facturas Electrónicas de la DGI ni sustituye la contabilidad**; el borrador JSON para PAC no es un comprobante fiscal. Si necesitas facturar, mantén un sistema autorizado para esas funciones.

## 2. Exportar productos

El formato más sencillo es un archivo con estas columnas:

```csv
sku,nombre,categoria,itbms,precio,costo,existencia,minimo
7500000000011,Arroz súper 1 kg,Abarrotes,00,28.50,22.00,24,6
7500000000028,Frijol negro 1 kg,Abarrotes,00,32.00,24.50,18,5
```

Reglas prácticas:

- **SKU/código:** debe ser único por producto. Si tienes códigos duplicados o vacíos, corrígelos en la exportación antes de importar. Los códigos repetidos en el mismo archivo se tratan como actualizaciones del primero en el orden de lectura; revísalos para no perder una variante.
- **Precio y costo:** deben ser balboas/dólares por unidad, no centavos. El precio de venta es el precio final que paga el cliente y se asume con ITBMS incluido; el borrador fiscal separa base e impuesto. Punto Libre los presenta y guarda con dos decimales. Si la fuente exporta campos numéricos internos, verifica en varias filas si están en centavos o en balboas antes de continuar.
- **ITBMS:** usa `00` exento, `01` 7%, `02` 10% u `03` 15% (o `0%`, `7%`, `10%`, `15%`). Si se omite en un producto nuevo queda `01`, que puede ser incorrecto para productos exentos. Confirma cada clasificación con tu contador o asesor fiscal; Punto Libre no determina la tasa legal.
- **Existencia:** es la cantidad física que quieres fijar en Punto Libre al momento de la carga. Si la fuente usa otra unidad o decimales (por ejemplo kilos), redondea o divide los productos a granel antes de importar; esta versión solo maneja piezas enteras.
- **Categoría:** si no existe, se crea. Si está vacía, el producto queda sin categoría. Si el archivo de origen trae un ID en vez del nombre, sustitúyelo por el nombre.
- **Stock mínimo:** es tu umbral de aviso, no una cantidad a comprar. Si no lo conoces, usa un valor conservador y ajústalo después.
- No incluyas columnas de datos personales que no necesitas. Los clientes, proveedores, empleados, cuentas por cobrar, facturas y el historial de ventas no se migran con este importador.

El importador reconoce alias como `codigo`, `descripcion`, `departamento`, `pventa`, `pcosto`, `dinventario` y `dinvminimo`. Son ayudas de compatibilidad de columnas; **no son una garantía de que un archivo de exportación arbitrario del proveedor tenga esos nombres o unidades**. Revisa siempre una muestra.

También puedes exportar desde Punto Libre con **Inventario → Exportar CSV**. Esa exportación usa los encabezados canónicos, incluye archivados y añade `activo`; sirve como plantilla y respaldo de tu inventario nuevo. La importación no cambia el estado activo/archivado.

## 3. Flujo recomendado

1. **Exporta** tus productos desde el sistema anterior a un archivo aparte. No sobrescribas el original.
2. **Limpia en una hoja de cálculo:** elimina duplicados, verifica encoding UTF-8, revisa importes, existencias y categorías. Guarda como CSV delimitado por comas. Evita celdas de fórmula en columnas de datos; el importador no evalúa fórmulas, las rechaza si no son importes enteros.
3. **Prueba con 10–20 productos representativos.** En Punto Libre elige **Inventario → Importar CSV**. Si hay errores, la aplicación muestra la línea y el motivo y no importa ninguna fila.
4. **Verifica** en Inventario: cuenta total, nombres con acentos, precios, costos, existencias, mínimos y códigos de ITBMS. Prueba una venta en efectivo y una en Yappy en una base de pruebas; cancela una y confirma que la existencia vuelve y que Reportes excluye la cancelada.
5. **Genera un respaldo** desde Ajustes y guarda una copia fuera del equipo.
6. **Piloto controlado:** si es posible, usa Punto Libre en paralelo en una caja de prueba durante unos días, sin duplicar ventas reales. No conectes dos sistemas a la misma base ni intentes sincronizarlos.
7. **Salida a producción:** define una hora de corte, exporta nuevamente las existencias reales, carga en la base definitiva, desactiva la caja anterior y conserva sus respaldos conforme a tus obligaciones. La base predeterminada nueva está en `data\puntolibre.db`; no copies `PDVDATA.FDB` dentro del proyecto.

## 4. Qué no se migra en esta versión

- historial de ventas y tickets anteriores;
- Facturas Electrónicas de la DGI, CUFE, autorizaciones, certificados y folios fiscales;
- clientes, crédito, abonos, proveedores, compras y cuentas por pagar;
- usuarios, contraseñas, permisos, cajas y turnos;
- báscula, impresoras configuradas, promociones y monedero electrónico;
- logos, plantillas de ticket, reportes u otros recursos del proveedor.

Conserva el sistema anterior en modo de solo consulta si necesitas esos históricos. No importes datos personales que Punto Libre no necesita.

## 5. Si algo no cuadra

No sigas cobrando en producción. Restaura el respaldo de prueba o crea una base nueva. Para diagnosticar sin compartir datos reales, reproduce el problema con productos inventados en `.runtime\demo.db` y comparte solo el mensaje de error o una captura sin información del negocio.
