# Seguridad

## Modelo de amenaza

Punto Libre es una aplicación **local, para una sola estación de confianza**. Escucha en `127.0.0.1` y no implementa autenticación, autorización por roles, cifrado de la base ni aprobación de peticiones entre cuentas del mismo sistema operativo. Cualquier proceso o persona que pueda usar el navegador o el sistema de archivos de esa cuenta puede operar la caja y leer la base.

No se debe:

- cambiar el host a `0.0.0.0`, usar un proxy inverso, reenviar el puerto o abrirlo en el cortafuegos;
- ejecutar la aplicación en una cuenta compartida o en un servidor multiusuario;
- confiar en ella como único control de acceso al dinero o al inventario.

Las protecciones incluidas son defensa en profundidad para el navegador local:

- comprobación de `Host` limitada a `127.0.0.1`, `localhost` o `[::1]`;
- rechazo de peticiones mutantes con `Sec-Fetch-Site: cross-site` u `Origin` externo;
- exigencia de `Content-Type: application/json` en las rutas de escritura, lo que evita formularios simples entre sitios;
- límite de 12 MiB por petición HTTP y 5 MiB para el contenido CSV ya decodificado (con hasta 20,000 filas); una petición demasiado grande recibe 413 y el servidor drena una cantidad acotada para no desalinear la conexión;
- CSP sin scripts inline ni orígenes externos, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY` y `Permissions-Policy` restrictiva;
- resolución de rutas estáticas dentro de `web/` y escape de argumentos SQL;
- interfaz que inserta datos del usuario con `textContent`/nodos DOM, no con HTML concatenado.

El servidor no usa TLS porque no sale de la interfaz de loopback. No agregues autenticación básica ni lo publiques como si fuera un servicio de Internet.

## Pagos y datos fiscales

Las referencias de confirmación de Yappy, Clave, ACH, tarjeta o transferencia se guardan en la base local y aparecen en tickets e historial. Trátalas como datos financieros del negocio. Punto Libre no almacena contraseñas bancarias, llaves privadas de Yappy ni credenciales del PAC. Si en el futuro se agrega un gateway vivo, sus secretos deben vivir en un almacén del sistema operativo o variables de entorno fuera del repositorio y de la base de datos; el endpoint público de notificaciones no debe reutilizar este servidor local sin autenticación.

El borrador fiscal contiene RUC, correo y datos de ventas. No lo publiques como ejemplo con datos reales. La lista de preparación DGI no valida identidades, certificados ni obligaciones fiscales; no sustituye la revisión humana ni la homologación con un PAC.

## Respaldos

La API de respaldo de SQLite produce una copia consistente. Los respaldos contienen toda la información del negocio, incluido el costo y el margen, y **no están cifrados**. Protégelos con los permisos de la cuenta de Windows y copia algunos a un medio separado. Verifica periódicamente que un respaldo se pueda abrir.

No incluyas archivos `.db`, `backups/`, `.runtime/`, `debug.nfo`, CSV de productos reales ni capturas con datos del negocio en reportes públicos, incidencias o repositorios.

## Dependencias y superficie

Para ejecutar la aplicación solo se necesita Python y su biblioteca estándar; la interfaz no carga JavaScript, CSS, fuentes ni imágenes de terceros. Las pruebas de navegador opcionales y las herramientas de desarrollo no son necesarias en producción. Aun así, mantén actualizado Python y el navegador.

## Reportar una vulnerabilidad

No publiques detalles explotables en una incidencia pública. Usa el canal privado de seguridad del repositorio de GitHub (si está disponible) o contacta al mantenedor por el mismo medio por el que obtuviste el proyecto. Incluye versión, pasos mínimos, impacto y una corrección sugerida si la tienes. Las funciones fuera del modelo de amenaza (por ejemplo, ausencia de autenticación cuando el servidor se expone a la red) se consideran uso indebido, no una vulnerabilidad sorpresa.
