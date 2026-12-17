# Procedencia de la instalación original

**Evaluación inicial:** 2026-12-17 · **Instalación observada:** `C:\Program Files (x86)\AbarrotesPDV`

## Actualización de alcance

El operador de este proyecto informó posteriormente que conversó con el proveedor y que la intención es **adaptar los módulos de Eleventa al mercado panameño**, no competir con el producto original. También indicó que no debía seguirse tratando la licencia como un bloqueo.

Esta nota registra esa declaración del operador; el agente no recibió ni verificó un contrato o autorización escrita. Punto Libre sigue siendo, por ahora, una implementación independiente y original publicada bajo MIT. No contiene código, binarios, imágenes, plantillas, logotipos ni bases de datos extraídos del proveedor. Si se integran módulos autorizados, deben conservar sus avisos y los términos que el proveedor exija; la licencia MIT no se aplica automáticamente a material de terceros.

## Qué es el programa instalado

La aplicación instalada es **Eleventa® Punto de Venta MonoCaja**, un producto comercial firmado por **BAMBU CODE, S.A.P.I. de C.V.** Los datos observados en la copia local fueron:

| Dato | Observación |
| --- | --- |
| Archivo | `C:\Program Files (x86)\AbarrotesPDV\Abarrotes.exe` |
| Tamaño | 51,703,568 bytes |
| Producto / descripción | `eleventa® punto de venta MonoCaja` |
| Empresa | `BAMBU CODE S.A.P.I. DE C.V.` |
| Versión | `5.50.5.25` |
| Tipo | PE de 32 bits para Windows, subsistema GUI |
| SHA-256 | `8DF79FC858226056615445A612705E3F565DE6BEC8EAD132E127DBF7480EAE22` |
| Firma Authenticode | `Valid` según `Get-AuthenticodeSignature`; firmante `BAMBU CODE S A P I DE CV` |
| Instalación | 385 archivos, aproximadamente 149 MB, con ejecutables, bibliotecas, imágenes, reportes y plantillas |

El directorio contiene componentes de ejecución como `fbclient.dll`, `PDVDATA.FDB` y archivos de configuración del negocio. No se encontró un árbol de código fuente de la aplicación en el inventario de tipos de archivo. La base de datos original no se consultó ni se copió al proyecto nuevo.

## Licencia original observada

El texto instalado `C:\Program Files (x86)\AbarrotesPDV\licencia.txt` contiene términos que reservan la propiedad intelectual a BAMBU CODE y restringen la redistribución y la ingeniería inversa. Esas cláusulas se documentaron al inicio del proyecto y fueron la razón por la que no se decompiló el binario en la primera entrega.

La conversación posterior con el proveedor puede cambiar el alcance autorizado de la adaptación. Para cualquier trabajo que vaya más allá de una implementación independiente, lo prudente es conservar por escrito el alcance de esa autorización: qué módulos se pueden usar, si se pueden modificar y distribuir, bajo qué licencia y con qué avisos de marca.

## Estado de REA

Se cargó la habilidad `reverse-engineer-anything` y se comprobaron sus herramientas. No había servidor MCP de REA conectado ni CLI `rea` instalado. Un intento inicial de adquirir la CLI con `npx` quedó detenido durante la extracción y se eliminó su caché parcial; no llegó a ejecutarse un análisis REA.

Por tanto, **no hay Evidence IDs de REA, pseudocódigo ni código reconstruido del proveedor**. Las funciones de Punto Libre son propias y se basan en flujos generales de punto de venta y en documentación pública de Panamá.

Si el proveedor entregó un proyecto fuente o módulos autorizados, el siguiente paso es incorporarlos en un espacio separado, registrar su procedencia y su licencia, y ejecutar las pruebas de integración correspondientes. Ese trabajo no se ha hecho todavía.

## Qué contiene este repositorio

Incluido:

- código Python, HTML, CSS y JavaScript escrito para este proyecto;
- licencia MIT para ese código original, reglas de contribución y pruebas;
- pagos panameños con captura de referencia, perfil fiscal, borrador JSON para un adaptador PAC y configuración de ITBMS;
- documentación de migración y fuentes oficiales de Panamá.

No incluido:

- ejecutables, DLL, instaladores o bases de datos de Eleventa;
- imágenes, logotipos, íconos, reportes, formatos de ticket o ayuda del proveedor;
- código decompilado, claves, mecanismos para eludir protecciones o binarios parcheados;
- datos personales o comerciales del sistema original.
