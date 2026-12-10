# Matriz STRIDE del microservicio de Órdenes

## Alcance

Se analiza la implementación FastAPI en [`order-service-fast-api`](../order-service-fast-api/README.md). El alcance incluye la creación de órdenes, el listado paginado, la consulta de una orden y su historial, el cambio de estado y la persistencia en PostgreSQL.

- **Actores.** Un cliente autenticado crea órdenes, consulta las propias y puede cancelar las que siguen pendientes. Un administrador consulta órdenes y ejecuta las transiciones autorizadas. El rol de operador carece de permisos sobre Órdenes.
- **Activos.** La identidad y los roles del solicitante, las órdenes y sus ítems, los precios y las reservas de stock, el historial de estados, los registros de auditoría y la credencial interna de Productos.
- **Cliente a Órdenes.** Las rutas de negocio reciben un JWT, identificadores, parámetros y cuerpos de solicitud. La identidad y los roles se revalidan con Usuarios antes de usar datos de negocio. La consulta de salud es pública y devuelve el estado del servicio.
- **Órdenes a Usuarios y Productos.** Órdenes valida el contrato devuelto por Usuarios. Para reservar o liberar stock llama a Productos con una credencial interna y propaga el identificador de solicitud. Valida el precio y la identidad del producto en la respuesta de reserva. Usuarios y Productos administran sus propias bases.
- **Órdenes a PostgreSQL.** El servicio persiste la cabecera, los ítems y el primer evento del historial dentro de una transacción local. La compensación del stock se solicita a Productos por separado cuando falla el registro.

## Matriz

Cada fila describe un escenario evaluado y el resultado esperado de su comprobación.

| ID | Categoría STRIDE | Activo u operación | Escenario e impacto | CWE y justificación | Control | Evidencia de implementación | Prueba y resultado esperado |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S-01 | Suplantación | Crear órdenes | Una solicitud sin identidad verificada podría registrar una compra bajo una identidad no confirmada. | [CWE-306](https://cwe.mitre.org/data/definitions/306.html). Crear una orden es una función crítica que requiere autenticación. | Exigir un token Bearer y validar la identidad en Usuarios. | [Dependencia de identidad](../order-service-fast-api/app/security/dependencies.py#L27). | [`test_missing_token_leaves_database_unchanged`](../order-service-fast-api/tests/test_orders.py#L114). HTTP 401, sin cambio en órdenes, ítems, historial ni stock. |
| S-02 | Suplantación | Sesión de cliente | Una credencial de una sesión cerrada podría seguir identificando al cliente y permitir nuevas órdenes. | [CWE-294](https://cwe.mitre.org/data/definitions/294.html). El escenario depende de reutilizar una credencial que fue aceptada anteriormente. | Consultar Usuarios en cada solicitud protegida y comprobar la versión de sesión del token. | [Cliente de Usuarios](../order-service-fast-api/app/clients/user_service.py#L15) y [validación de la versión](../ms-users-nestjs/src/auth/strategies/jwt.strategy/jwt.strategy.ts#L73). | [Prueba integrada](../scripts/smoke_compose.py). Tras cerrar la sesión de prueba, Usuarios y Órdenes devuelven HTTP 401 a consultas con la misma credencial. |
| S-03 | Suplantación | Reserva interna de stock | Un solicitante sin credencial de servicio podría actuar como Órdenes y alterar la disponibilidad del catálogo. | [CWE-306](https://cwe.mitre.org/data/definitions/306.html). La operación interna es crítica y necesita autenticar al servicio llamante, con independencia de la sesión de un usuario. | Autenticar las llamadas con la credencial de servicio y rechazar solicitudes que solo presenten un JWT de usuario. | [Verificación en Productos](../product-service-fast-api/app/security/internal.py) y [cliente de Productos](../order-service-fast-api/app/clients/product_service.py#L36). | [Prueba integrada](../scripts/smoke_compose.py). HTTP 401 sin cambio de stock. |
| T-01 | Manipulación | Precio, importe e identidad de la orden | Confiar en importes o identidades declarados por el cliente permitiría guardar una compra con un importe o propietario incorrecto. | [CWE-602](https://cwe.mitre.org/data/definitions/602.html). El servidor debe aplicar las reglas aunque el cliente tenga su propia validación. | Obtener el usuario de la autenticación, restringir el esquema y calcular los importes decimales con el precio de Productos. | [Esquema de entrada](../order-service-fast-api/app/schemas/order.py#L13) y [creación de la orden](../order-service-fast-api/app/api/v1/endpoints/orders.py#L131). | [Pruebas de totales y campos de entrada](../order-service-fast-api/tests/test_orders.py#L122). La orden válida usa los valores calculados. Los campos extras reciben HTTP 422 sin persistir datos. |
| T-02 | Manipulación | Cantidad de un ítem | Una cantidad fuera de rango podría distorsionar el subtotal o el inventario. | [CWE-1284](https://cwe.mitre.org/data/definitions/1284.html). La cantidad explícita de cada ítem necesita límites semánticos. | Validar el rango de 1 a 100 en la API y en la base, así como la presencia de ítems. | [Validación de entrada](../order-service-fast-api/app/schemas/order.py#L24) y [restricciones de ítems](../order-service-fast-api/app/models/order.py#L75). | [`test_invalid_quantities_and_items`](../order-service-fast-api/tests/test_orders.py#L143). HTTP 422 y tablas de órdenes sin cambios. |
| T-03 | Manipulación | Consistencia de importes persistidos | Una escritura con campos monetarios incompatibles podría dejar una orden que no cuadra con su subtotal y su impuesto. | [CWE-1288](https://cwe.mitre.org/data/definitions/1288.html). Validar cada importe por separado no garantiza la relación entre esos campos. | Exigir en PostgreSQL la igualdad entre el total y la suma del subtotal y el impuesto. | [Restricción `chk_order_total`](../order-service-fast-api/app/models/order.py#L41). | [`test_database_checks_reject_inconsistent_totals`](../order-service-fast-api/tests/test_orders.py#L284). PostgreSQL señala la restricción exacta y no aumenta el número de registros. |
| R-01 | Repudio | Creación e historial | Sin actor registrado para el primer evento, un cliente podría negar la creación y el equipo perdería evidencia para resolver la disputa. | [CWE-778](https://cwe.mitre.org/data/definitions/778.html). Omitir el actor de un evento de negocio impide atribuirlo. | Insertar el primer evento con la identidad verificada en la misma transacción de la orden. | [Creación del historial](../order-service-fast-api/app/crud/order.py#L47). | [`test_admin_transitions_and_history`](../order-service-fast-api/tests/test_orders.py#L251). El primer evento registra al cliente y el último al administrador que hizo el cambio. |
| R-02 | Repudio | Correlación de solicitudes | Eventos de una transacción distribuida sin correlación dificultarían reconstruir qué solicitud originó cada operación. | [CWE-778](https://cwe.mitre.org/data/definitions/778.html). El identificador es necesario para vincular eventos de componentes distintos. | Validar o generar `X-Request-Id`, propagarlo a dependencias y registrarlo con el evento de auditoría. | [Middleware](../order-service-fast-api/app/main.py#L59), [cliente de Usuarios](../order-service-fast-api/app/clients/user_service.py#L25), [cliente de Productos](../order-service-fast-api/app/clients/product_service.py#L36) y [auditoría de creación](../order-service-fast-api/app/api/v1/endpoints/orders.py#L186). | [Prueba integrada](../scripts/smoke_compose.py) con [observador del laboratorio](../scripts/stride_trace_observer.py). La respuesta y auditoría de Órdenes, la consulta de identidad a Usuarios y la reserva en Productos conservan el mismo identificador. |
| R-03 | Repudio | Historial persistido | Si una aplicación pudiera modificar o eliminar eventos existentes, se perdería evidencia de las transiciones. | [CWE-732](https://cwe.mitre.org/data/definitions/732.html). Permitir operaciones de modificación sobre un recurso de auditoría excede lo requerido para registrar eventos. | Impedir la modificación y el borrado de eventos mediante un trigger. | [Trigger del historial](../order-service-fast-api/app/db/init_db.py#L27). | [`test_database_blocks_tampering_with_evidence`](../order-service-fast-api/tests/test_orders.py#L272). PostgreSQL rechaza la modificación y el borrado del historial de la orden de prueba. |
| I-01 | Divulgación | Datos de órdenes ajenas | Un cliente podría leer información de otra cuenta consultando el identificador de una orden. | [CWE-639](https://cwe.mitre.org/data/definitions/639.html). El identificador selecciona el recurso y exige autorización para esa orden concreta. | Verificar el propietario en detalle e historial y filtrar el listado por el usuario autenticado. | [Autorización por orden](../order-service-fast-api/app/api/v1/endpoints/orders.py#L72) y [filtro del listado](../order-service-fast-api/app/api/v1/endpoints/orders.py#L197). | [`test_other_clients_orders_are_hidden`](../order-service-fast-api/tests/test_orders.py#L204). HTTP 404 para otra cuenta y ausencia del pedido en su listado. El administrador autorizado sí lo consulta. |
| I-02 | Divulgación | Existencia de una orden | Diferentes respuestas para una orden ajena y para una inexistente revelarían cuáles identificadores existen. | [CWE-204](https://cwe.mitre.org/data/definitions/204.html). La diferencia observable en la respuesta constituye la divulgación. | Responder con el mismo error público de recurso no encontrado en ambos casos. | [Respuesta de recurso no encontrado](../order-service-fast-api/app/api/v1/endpoints/orders.py#L57) y [verificación del propietario](../order-service-fast-api/app/api/v1/endpoints/orders.py#L72). | [`test_other_clients_orders_are_hidden`](../order-service-fast-api/tests/test_orders.py#L204). Ambos casos devuelven HTTP 404 con el mismo cuerpo de error. |
| I-03 | Divulgación | Errores de Productos | Reenviar una respuesta de error de una dependencia podría revelar detalles internos al consumidor de Órdenes. | [CWE-209](https://cwe.mitre.org/data/definitions/209.html). El texto de diagnóstico podría contener metadatos o datos sensibles. | Traducir los errores de la dependencia en mensajes controlados. | [Mapeo de errores](../order-service-fast-api/app/clients/product_service.py#L55). | [Prueba de mapeo de estados y filtrado de diagnósticos](../order-service-fast-api/tests/test_product_client.py). HTTP 503 cuando Productos devuelve 500, sin copiar el diagnóstico remoto al cuerpo público. |
| D-01 | Denegación de servicio | Creación repetida | Una frecuencia excesiva de altas por cuenta podría consumir inventario y capacidad de procesamiento. | [CWE-799](https://cwe.mitre.org/data/definitions/799.html). La operación costosa requiere un límite de frecuencia por actor. | Aplicar una ventana de límite de creaciones por usuario, por instancia de aplicación. | [Limitador](../order-service-fast-api/app/security/rate_limit.py) y [aplicación al crear](../order-service-fast-api/app/api/v1/endpoints/orders.py#L112). | [`test_rate_limit_per_user`](../order-service-fast-api/tests/test_orders.py#L185). La cuenta que agota su cupo recibe HTTP 429 mientras otra cuenta puede crear. |
| D-02 | Denegación de servicio | Tamaño de entrada | Un cuerpo con longitud declarada superior al máximo podría consumir recursos antes de que se apliquen las reglas de los ítems. | [CWE-770](https://cwe.mitre.org/data/definitions/770.html). El tamaño aceptado debe limitar el presupuesto de recursos para procesar la entrada. | Revisar la longitud declarada en el middleware. La cobertura de esta fila se limita a solicitudes con `Content-Length`. | [Límite del middleware](../order-service-fast-api/app/main.py#L68). | [`test_large_body_rejected`](../order-service-fast-api/tests/test_orders.py#L194). HTTP 413 cuando la longitud declarada supera el máximo. |
| D-03 | Denegación de servicio | Espera por Productos | Una dependencia que no responde podría mantener solicitudes pendientes y agotar la capacidad del servicio. | [CWE-770](https://cwe.mitre.org/data/definitions/770.html). Sin un límite temporal, las solicitudes pendientes retienen conexiones y otros recursos locales. | Configurar tiempos de espera y traducir fallos de red a indisponibilidad controlada. | [Inicialización del cliente HTTP](../order-service-fast-api/app/main.py#L33) y [manejo de fallos](../order-service-fast-api/app/clients/product_service.py#L39). | [Prueba unitaria de fallos de red](../order-service-fast-api/tests/test_product_client.py) y [prueba integrada con Productos detenido](../scripts/smoke_compose.py). HTTP 503 sin registrar una orden. |
| E-01 | Elevación de privilegios | Permiso de creación | Una cuenta autenticada sin el rol requerido podría ejercer una función reservada al cliente. | [CWE-862](https://cwe.mitre.org/data/definitions/862.html). Verificar identidad por sí sola no concede autorización para crear órdenes. | Exigir el rol `CLIENTE` en la ruta de creación. | [Ruta de creación protegida](../order-service-fast-api/app/api/v1/endpoints/orders.py#L89). | [`test_roles_for_creation`](../order-service-fast-api/tests/test_orders.py#L226). Cuentas con solo `ADMIN` u `OPERADOR` reciben HTTP 403 y las tablas no cambian. |
| E-02 | Elevación de privilegios | Revocación de un rol | Un usuario podría ejercer permisos retirados si Órdenes confiara en autorizaciones antiguas durante toda la sesión. | [CWE-863](https://cwe.mitre.org/data/definitions/863.html). La decisión sería incorrecta si se evaluara con roles que ya dejaron de estar vigentes. | Validar la identidad y los roles actuales con Usuarios en cada solicitud protegida. | [Dependencia de roles](../order-service-fast-api/app/security/dependencies.py#L44). | [Prueba integrada](../scripts/smoke_compose.py). Con el mismo token, consultar Órdenes devuelve HTTP 403 al retirar el rol y HTTP 200 al reasignarlo. |
| E-03 | Elevación de privilegios | Cuenta PostgreSQL de Órdenes | Una conexión con permisos para administrar el esquema podría alterar las protecciones de la base fuera de las operaciones de negocio. | [CWE-250](https://cwe.mitre.org/data/definitions/250.html). Ejecutar el proceso de negocio con permisos de inicialización concede privilegios que no necesita. | Preparar el esquema con `orders_owner` y ejecutar la API con `orders_app`, con lecturas, inserciones y actualización limitada a las columnas necesarias para las transiciones. | [Concesión de permisos](../order-service-fast-api/app/db/init_db.py) y [separación de cuentas en Compose](../../compose.yaml). | [Verificador de permisos](../order-service-fast-api/app/db/check_permissions.py) y [prueba integrada](../scripts/smoke_compose.py). La API crea y consulta órdenes, y PostgreSQL rechaza cambios de esquema con SQLSTATE 42501. |

## Ejecución y evidencia

La [guía del taller](../README.md) documenta cómo preparar las bases y las variables de entorno. Desde `EXAMEN/order-service-fast-api`, con el entorno de Python activado, se ejecuta el conjunto de Órdenes:

```shell
python scripts/test_local.py
```

La [integración de los tres servicios](../scripts/test_integration_orders.py) usa la preparación documentada en el taller y crea bases de prueba temporales. La prueba `test_creation_rolls_back_when_history_insert_fails` comprueba la reversión de una orden y sus ítems después de iniciada la escritura, así como la recuperación del stock en el cliente simulado. Ejecutar las pruebas antes de integrar cambios y registrar el comando, la versión revisada y el resultado con la entrega.

### Resultado de la suite local

El 10 de diciembre de 2026 se ejecutó `python scripts/test_local.py` con PostgreSQL 16.15 y las dependencias de `requirements.txt`, sobre el código de evaluación basado en `53bcab2`. Pasaron las **24 pruebas** de la suite local, que usa una base PostgreSQL temporal y dependencias HTTP simuladas.

- Creación válida con respuesta HTTP 201 y totales calculados con el precio de Productos.
- Rechazos HTTP 401, 403 y 422 con comprobación del número de órdenes, ítems e historiales.
- Rechazo por la restricción PostgreSQL `chk_order_total` y comprobación del estado de las tablas.
- Reversión al fallar la inserción del historial después de la escritura de la orden y sus ítems. El stock simulado se restableció y el reintento con la misma clave creó la orden.

### Resultado de la integración con Docker Compose

El 10 de diciembre de 2026 se levantó un proyecto de prueba aislado con las tres API y sus tres bases en PostgreSQL 16. Las tareas de migración de Usuarios e inicialización de Órdenes terminaron correctamente. Las tres API pasaron sus comprobaciones de salud.

- Se cargaron los seeds de Usuarios, Productos y Órdenes desde bases vacías. La segunda ejecución del seed de Órdenes devolvió los mismos dos identificadores y conservó el stock.
- [La prueba integrada](../scripts/smoke_compose.py) pasó con las tres API reales. Comprobó autenticación, precio y total calculados, consulta de la orden propia, rechazo de la consulta ajena, idempotencia, devolución del stock al cancelar e historial.
- [La comprobación de permisos](../order-service-fast-api/app/db/check_permissions.py) pasó con `orders_app`. Se verificó la actualización limitada a tres columnas de la orden, la ausencia de permisos de escritura sobre ítems e historial salvo las inserciones, y el rechazo de una modificación del esquema.
- Las 24 pruebas de Órdenes volvieron a pasar con la imagen de Docker y una base de prueba temporal, incluida la reversión al fallar una escritura.

### Evidencia adicional de STRIDE

En un proyecto Docker aislado con datos de demostración y la imagen reconstruida de Usuarios, pasaron estas comprobaciones el 10 de diciembre de 2026.

| Control | Resultado observado |
| --- | --- |
| S-02 | Órdenes aceptó la consulta de la orden propia antes del cierre de sesión. Usuarios respondió HTTP 204 al cerrar la sesión. Ambas API devolvieron HTTP 401 al consultar con la misma credencial. |
| S-03 | Productos devolvió HTTP 401 ante una solicitud de reserva que solo llevaba credencial de usuario. El stock se mantuvo. |
| R-02 | El identificador `stride-2e88e7bf51e9a4dc` coincidió en la respuesta HTTP 201 y en la auditoría de Órdenes. El observador registró la consulta real a Usuarios, que devolvió HTTP 200 y confirmó el encabezado, y el envío de la reserva a Productos, que devolvió HTTP 200. |
| D-03 | Con la conexión directa y el contenedor de Productos detenido, Órdenes devolvió HTTP 503 y su listado se mantuvo igual. Productos volvió al estado saludable al reiniciarse. |
| E-02 | La misma credencial pasó de HTTP 200 a HTTP 403 en Órdenes al retirar el rol de cliente y volvió a HTTP 200 al restaurarlo. |

#### Repetir con Docker Compose

Desde la raíz, ejecuta en PowerShell lo siguiente. El [Compose de STRIDE](../scripts/compose.stride.yaml) añade un observador HTTP de laboratorio que registra únicamente la operación, el estado, el identificador validado y si la dependencia devolvió el mismo identificador.

```powershell
$project = 'secureshop-stride-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$base = @('compose', '-p', $project, '--env-file', '.env.example', '-f', 'compose.yaml')
$observed = $base + @('-f', 'EXAMEN/scripts/compose.stride.yaml')
$env:USERS_HTTP_PORT = '13001'
$env:PRODUCTS_HTTP_PORT = '18000'
$env:ORDERS_HTTP_PORT = '18001'
$ports = @('--users-port', '13001', '--products-port', '18000', '--orders-port', '18001')
$trace = 'stride-' + [guid]::NewGuid().ToString('N')

docker @base build
docker @observed up -d --wait
docker @observed exec -T users node dist/database/seed.js
docker @observed exec -T products python -m app.db.seed
docker @observed --profile demo run --rm --no-deps orders-seed
python EXAMEN/scripts/smoke_compose.py @ports --trace-id $trace
docker @observed logs --no-color orders stride-observer | Select-String -SimpleMatch "request_id=$trace"
```

La traza debe contener `users-auth-me` con HTTP 200, `products-reserve-stock` con HTTP 200 y el evento `Pedido creado` con el mismo identificador de solicitud. Repite la verificación de indisponibilidad con la conexión directa de Órdenes:

```powershell
docker @base up -d --no-build --no-deps --wait orders
docker @base stop products
try {
    python EXAMEN/scripts/smoke_compose.py @ports --products-unavailable
} finally {
    docker @base start --wait products
}
docker @observed exec -T orders python -m app.db.check_permissions
docker @observed down --volumes
```
