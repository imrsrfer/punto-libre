# Contribuir a Punto Libre

Gracias por ayudar. El proyecto busca ser pequeño, auditable y fácil de ejecutar en una tienda sin instalar servicios adicionales.

## Reglas de procedencia

1. Las contribuciones deben ser trabajo original o material con una licencia compatible con MIT, indicando su origen.
2. Los módulos, recursos o marcas de Eleventa, AbarrotesPDV, Bambu Code u otro proveedor solo se aceptan si quien contribuye documenta autorización suficiente para ese uso. Deben conservar sus avisos, identificar su licencia y no presentarse como cubiertos automáticamente por MIT.
3. No agregues mecanismos para eludir licencias, protecciones ni restricciones de otros programas.
4. Al enviar una contribución original aceptas que se publique bajo la [licencia MIT](LICENSE). El material de terceros conserva los términos que le correspondan.

## Desarrollo

Requisitos: Python 3.11+ y, para revisar el JavaScript, Node.js 20+.

```powershell
python app.py demo --db .runtime\dev.db
python app.py serve --db .runtime\dev.db
```

Antes de abrir un pull request:

```powershell
python -m compileall -q puntolibre tests app.py
node --check web\app.js
python -m unittest discover -s tests -v
```

Las pruebas usan directorios temporales dentro de `.test-work\` (ignorados por Git) para que SQLite funcione también en entornos con restricciones de archivos. No necesitas instalar `pytest`.

## Cambios de comportamiento

- Agrega o ajusta pruebas para reglas de venta, inventario, dinero o CSV.
- Todo importe se guarda en centavos enteros; no uses `float` para dinero.
- Una venta, su detalle, los movimientos y la existencia se confirman en una sola transacción. No dividas esa operación en varias escrituras independientes.
- Las cancelaciones reponen existencia una sola vez y excluyen la venta de los reportes de ingresos.
- El stock se cambia con ajustes auditados, no con un `UPDATE` oculto desde la edición del producto.
- Cualquier texto que venga del usuario debe insertarse con `textContent` o nodos DOM.
- Mantén la aplicación sin dependencias de ejecución ni llamadas de red salientes.

## Interfaz

La interfaz está en español y usa los IDs de `web/index.html`, los estilos de `web/styles.css` y la lógica de `web/app.js`. Si cambias un ID, actualiza todos sus usos. Verifica al menos una vista de escritorio y una de móvil en un navegador real cuando el cambio sea visual.

## Commits y pull requests

Usa mensajes claros y enfócate en un cambio por PR. Describe el problema, la solución, cómo lo probaste y cualquier función que no cubras. No incluyas datos reales en pruebas, capturas o archivos de ejemplo.
