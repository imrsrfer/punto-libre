# Panamá: pagos y preparación DGI

Esta guía separa tres cosas que es fácil confundir:

1. **lo que ya funciona localmente** para cobrar y registrar un pago panameño;
2. **lo que se necesita para conectar una API viva** de un banco, adquirente o PAC;
3. **lo que Punto Libre todavía no puede hacer**, en particular emitir una Factura Electrónica válida.

La documentación se consultó el **17 de diciembre de 2026**. Los proveedores pueden cambiar endpoints, requisitos o esquemas; confirma siempre con el contrato y el manual vigente que te entreguen.

## Resumen de estado

| Función | Estado en 0.2.1 | Qué falta para producción |
| --- | --- | --- |
| Efectivo | Funcional | — |
| Yappy | Funcional como **registro de pago confirmado fuera** con referencia obligatoria | Contrato Yappy en Caja o Botón de Pago con credenciales; gateway que verifique la transacción antes de capturar; callback público si aplica |
| Clave | Funcional como **registro de pago con terminal/adquirente** y referencia | Contrato con banco adquirente/Telered o proveedor; API de autorización/conciliación |
| ACH Directo | Funcional como registro con referencia | Integración con tu banco/agregador y conciliación |
| Tarjeta / transferencia | Funcional como registro manual | Terminal integrada o adquirente |
| Perfil fiscal DGI | Formulario y lista de verificación | Revisión de datos reales y contrato PAC |
| Borrador fiscal por venta | JSON interno descargable para adaptador | XML oficial, CUFE, firma y envío al PAC |
| Factura Electrónica DGI | **No implementada** | Adaptador PAC homologado |

## Yappy

### Qué publica Banco General

La documentación oficial del **Botón de Pago Yappy** describe:

- dos ambientes: producción `https://apipagosbg.bgeneral.cloud` y pruebas `https://api-comecom-uat.yappycloud.com`;
- credenciales de comercio creadas en Yappy Comercial (ID de comercio y clave secreta);
- una primera llamada `POST payments/validate/merchant` para obtener el token de sesión;
- una llamada `POST payments/payment-wc` para crear la orden con `merchantId`, `orderId`, `domain`, `paymentDate`, `aliasYappy`, `ipnUrl`, `discount`, `taxes`, `subtotal` y `total`;
- un frente web `btn-yappy` servido desde el CDN de Yappy y eventos JavaScript;
- un **IPN por GET** a la URL pública configurada, con `orderId`, `status`, `domain`, `hash` y, en el ejemplo .NET, `confirmationNumber`;
- estados de orden `E` Ejecutado, `R` Rechazado, `C` Cancelado y `X` Expirado;
- validación del hash: se decodifica en base64 la clave secreta, se toma la parte anterior al primer punto como clave HMAC-SHA256 y se firma `orderId + status + domain`; se compara en tiempo constante con el hash recibido.

Fuente: [Documentación para nueva integración del Botón de Pago Yappy](https://www.yappy.com.pa/comercial/desarrolladores/boton-de-pago-yappy-nueva-integracion/).

La página de [Yappy en Caja](https://www.yappy.com.pa/comercial/yappy-en-caja/) explica que existen APIs para integrar Yappy directamente en sistemas de caja: se muestra un QR en la pantalla, el cliente lo escanea y confirma, y la caja recibe la confirmación. Esa página indica que el servicio está disponible para clientes de Banco General y da el contacto `yappy@bgeneral.com`. El detalle de esas APIs no está publicado en la página consultada; hay que solicitarlo al banco durante el alta.

### Qué implementa Punto Libre

- Riel de pago `yappy` en caja, historial, ticket y reportes.
- Campo obligatorio para el número de confirmación o referencia de Yappy; se guarda en `sales.payment_reference`.
- Etiqueta y ayuda específicas en la interfaz.
- `puntolibre.payments.verify_yappy_ipn_hash`, con la regla HMAC publicada, y una prueba unitaria con un vector propio.
- Interfaz `PaymentCaptureGateway` para que un gateway verificado se conecte antes de grabar la venta.

Punto Libre **no** llama actualmente a las APIs de Yappy ni carga el botón desde el CDN. El Botón de Pago requiere un `ipnUrl` público y un `domain` autorizado, mientras la caja local escucha solo en `127.0.0.1`. La alternativa adecuada para una caja es **Yappy en Caja**, cuya documentación y credenciales debe entregar Banco General.

### Próxima integración recomendada

1. Solicitar a Banco General el alta de Yappy en Caja y el manual de API. Confirmar si se puede iniciar el cobro desde un backend local, cuáles son los endpoints de creación/consulta, autenticación, expiración y conciliación.
2. Implementar un `YappyCajaGateway` que:
   - cree una intención de pago con el monto exacto en centavos/balboas;
   - muestre el QR o enlace oficial sin salir de la caja;
   - consulte el estado en el banco hasta `aprobado`, `rechazado` o `expirado`;
   - solo entonces devuelva `PaymentCapture` y permita crear la venta;
   - guarde número de autorización, monto, fecha y respuesta cruda sin secretos;
   - haga la conciliación idempotente para no capturar dos veces la misma orden.
3. Probar en el ambiente de pruebas con pagos aprobados, rechazados, expirados, reintentos y doble notificación.
4. Mantener la captura manual como opción de contingencia, claramente identificada como referencia ingresada por el cajero.

El hash IPN es solo una parte: un endpoint público también debe verificar que la orden exista, que el monto y la moneda coincidan, que el estado sea el esperado, que el dominio sea el registrado y que el aviso no se haya procesado antes.

## Clave y tarjetas

**Clave** es la marca panameña de tarjetas de débito y prepago administrada por Telered. La página oficial de [e-Clave para comercios](https://www.telered.com.pa/en/sistemaclave/comercios/) indica que las empresas pueden ofrecer pagos, recargas y compras en aplicaciones móviles o sitios web mediante e-Clave; el servicio para comercios se canaliza a través de instituciones financieras participantes. No se encontró en las páginas oficiales consultadas un portal público de autoservicio con credenciales para que un comercio pequeño integre la aceptación directamente sin un adquirente.

En una tienda física, lo normal es que el cliente pague con su tarjeta Clave en la **terminal punto de venta** del banco adquirente; la terminal imprime un voucher con código de aprobación. Punto Libre modela eso como el riel `clave`:

- el cajero cobra en la terminal;
- escribe el código de autorización o referencia;
- la venta se registra y el reporte separa Clave de Tarjeta genérica.

Para una integración automática hay que hablar con el banco adquirente o con Telered y pedir el manual de autorización/conciliación. El adaptador debe recibir la confirmación del adquirente; no se debe marcar una venta como cobrada solo porque el cajero abrió la pantalla de pago.

Las tarjetas internacionales o de crédito distintas de Clave usan el riel `card` con la misma captura manual de referencia. A futuro se puede integrar una terminal o adquirente que cubra ambos rieles.

## ACH Directo y transferencias

ACH Directo es una transferencia bancaria local. No se encontró un API público y gratuito de aceptación para comercios que Punto Libre pueda usar sin estar afiliado a un banco o agregador. Por ello el riel `ach` registra una operación ya confirmada en banca en línea con su número de referencia; `transfer` sirve para transferencias generales. La integración futura debe hacerse con el banco o agregador contratado y comprobar el abono antes de capturar.

## DGI y Factura Electrónica

### Modelo oficial resumido

La **Ficha Técnica de la Factura Electrónica para Proveedores de Autorización Calificados, versión 1.00, abril de 2025** de la [Dirección General de Ingresos](https://dgi.mef.gob.pa/_7facturaelectronica/source/F-T%C3%A9cnica%20de%20Factura%20Electr%C3%B3nica%20para%20los%20Proveedores%20de%20Autorizaci%C3%B3n%20Calificados%20V1.00-Abril2025.pdf) describe el Sistema de Factura Electrónica de Panamá:

- un **Proveedor de Autorización Calificado (PAC)** recibe y valida los documentos electrónicos;
- la Factura Electrónica es un documento XML firmado digitalmente; no es un PDF ni un JSON;
- el modelo contempla autorización de uso previa o posterior, operación normal y contingencia, eventos, anulación y notas de crédito/débito;
- los servicios web contribuyente–PAC incluyen `feRecepFE` (recepción individual), `feRecepLoteFE`, `feResultLoteFE`, `feConsFE`, `feConsRucDV`, `feRecepEvento` y otros descritos en los capítulos 5 y 11;
- el emisor se identifica con RUC, dígito verificador, razón social, sucursal, punto de facturación, dirección, ubicación y contacto;
- el receptor puede ser consumidor final (`02`) sin RUC;
- el ITBMS usa códigos de tasa `00` 0% exento, `01` 7%, `02` 10% y `03` 15%;
- el documento oficial requiere numeración fiscal, código de seguridad y **CUFE**, entre muchos otros campos, y la guía dedica capítulos completos al formato XML, validaciones, firma, QR/CAFE y servicios web;
- los servicios usan estándares de servicios web y certificados digitales; el PAC aplica validaciones de estructura, firma, certificado y reglas de negocio.

La ficha oficial es la referencia normativa; esta guía no reproduce todas sus reglas ni sustituye al PAC.

### Qué hace Punto Libre

- Permite capturar el perfil del emisor y del PAC en **Ajustes → Perfil fiscal DGI**.
- Comprueba que los campos tengan forma razonable y muestra faltantes.
- Cada producto tiene código de ITBMS y cada línea de venta conserva una copia del código usado.
- Los productos importados por CSV sin columna ITBMS y los productos/históricos migrados desde versiones anteriores quedan marcados como **ITBMS por revisar**. El borrador PAC se bloquea para esas ventas hasta que el producto se revise y se registre una venta nueva; no se presenta el valor por defecto como una clasificación legal.
- La lista de preparación exige marcar la confirmación de que el negocio o su contador revisó la clasificación de ITBMS de todos los productos.
- El borrador fiscal:
  - reparte el descuento del ticket entre las líneas en centavos;
  - calcula base e ITBMS desde el precio de venta con impuesto incluido;
  - cuadra `base + ITBMS = total`;
  - incluye datos de emisor, sucursal, punto de facturación, ambiente, PAC, pago y referencia;
  - se marca explícitamente `official_document: false`, con número y CUFE nulos.
- Se puede consultar con `GET /api/sales/{id}/fiscal-draft`, ver desde el diálogo de venta como **Ver borrador DGI**, descargar como JSON o ejecutar `python app.py fiscal-check --db RUTA`.

### Lo que no hace todavía

- No genera el XML de negocio conforme a los XSD oficiales.
- No genera CUFE ni dígito verificador.
- No firma XMLDSig con un certificado `.p12`/`.pfx`.
- No configura TLS mutuo ni credenciales del PAC.
- No llama a `feRecepFE` ni a la DGI.
- No asigna número fiscal ni punto de facturación real.
- No gestiona autorización previa/posterior, eventos, anulación, notas, contingencia, CAFE/QR ni acuses.
- No almacena una respuesta de autorización del PAC ni un estado fiscal por venta.

El borrador sirve para revisar y construir el adaptador. **No debe imprimirse como factura ni enviarse a un cliente como comprobante fiscal.**

### Ruta de integración con un PAC

1. Elegir un PAC autorizado y firmar el contrato. Solicitar el paquete de schemas vigente, manual de integración, endpoints de pruebas y producción, política de certificados y credenciales, catálogos y reglas de numeración.
2. Definir con el contador la clasificación de ITBMS de cada producto y si los precios de Punto Libre son finales con impuesto incluido. El borrador usa esa hipótesis; una factura oficial debe reflejar exactamente la base y el impuesto que exija el PAC.
3. Implementar un adaptador que consuma el borrador y genere el XML oficial con los elementos y namespaces exigidos. No reutilizar el JSON como si fuera XML.
4. Calcular CUFE y dígito verificador según el capítulo 6 de la ficha y la versión del schema pactada con el PAC.
5. Firmar el XML con el certificado del emisor y transmitir por el servicio de recepción del PAC con autenticación mutua cuando corresponda.
6. Guardar el XML firmado, la respuesta completa, el número de autorización, CUFE, fecha y estado en una tabla fiscal separada. No marcar como autorizada una venta hasta recibir la respuesta válida.
7. Implementar contingencia, reintentos idempotentes, eventos de anulación, notas de crédito/débito y consulta de documentos antes de habilitar producción.
8. Hacer un piloto en homologación con el PAC y obtener su visto bueno. Solo entonces activar `dgi_environment=production`.

Contacto y portal de la DGI: [Factura Electrónica](https://dgi.mef.gob.pa/_7facturaelectronica/). El PAC asignado por el contribuyente es el canal operativo para la recepción de documentos.

## Referencias de pago y gateway vivo

- Las referencias de Yappy, Clave, ACH y transferencia no se pueden repetir dentro de su mismo riel, sin distinguir mayúsculas. La base y el servicio lo comprueban y responden conflicto si se intenta usar una confirmación para dos ventas. Los códigos de aprobación de tarjeta no se fuerzan únicos porque un adquirente podría reutilizarlos.
- `ManualPaymentGateway` no tiene efectos externos. El hook `PaymentCaptureGateway.capture()` se ejecuta dentro de la transacción SQLite y **no es el lugar adecuado para una llamada de red que capture fondos**. Un gateway vivo debe crear primero una intención pendiente con clave de idempotencia, obtener la confirmación fuera de SQLite, verificar monto/moneda/estado y solo entonces finalizar la venta; si falla la base, debe reconciliar o compensar sin volver a cobrar. Esta cola de intenciones todavía no está implementada.

## Fuentes consultadas

1. [Yappy — Documentación para nueva integración del Botón de Pago](https://www.yappy.com.pa/comercial/desarrolladores/boton-de-pago-yappy-nueva-integracion/) (página oficial, consultada el 17/12/2026).
2. [Yappy en Caja](https://www.yappy.com.pa/comercial/yappy-en-caja/) (página oficial, consultada el 17/12/2026).
3. [Telered — e-Clave para comercios](https://www.telered.com.pa/en/sistemaclave/comercios/) (página oficial de la red Clave, consultada el 17/12/2026).
4. [DGI — Ficha Técnica de la Factura Electrónica para los Proveedores de Autorización Calificados v1.00, abril 2025](https://dgi.mef.gob.pa/_7facturaelectronica/source/F-T%C3%A9cnica%20de%20Factura%20Electr%C3%B3nica%20para%20los%20Proveedores%20de%20Autorizaci%C3%B3n%20Calificados%20V1.00-Abril2025.pdf).

Las páginas externas son fuentes informativas; cualquier endpoint, tarifa o requisito contractual debe confirmarse por el canal oficial con las credenciales de tu comercio.
