# Microservicio de pedidos — SecureShop

FastAPI, SQLAlchemy y PostgreSQL para los pedidos de SecureShop. Tiene su propia base (`order_db`) y no accede a las bases de usuarios ni de productos:

- **Identidad y roles:** consulta `GET /api/v1/auth/me` en User Service en cada petición protegida, igual que Product Service.
- **Precio y stock:** reserva y devuelve stock mediante los endpoints internos de Product Service, autenticándose con `INTERNAL_SERVICE_TOKEN`.

La guía de arranque completa de los tres servicios está en el [README del taller](../README.md).

## Arranque local

Para levantar los tres servicios con el rol de base de datos limitado y cargar las órdenes de demostración, usa el [Compose de la raíz](../../README.md#levantar-los-tres-servicios-con-docker-compose).

Para el arranque independiente, prepara `.env` y el entorno virtual. Una vez que PostgreSQL esté disponible, inicializa la base con la cuenta propietaria:

```bash
# Terminal para PostgreSQL (localhost:5434)
docker compose -f docker-compose.order-db.yml up order-postgres
```

```bash
# Otra terminal para FastAPI
.venv/bin/python -m app.db.init_db
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload
```

Usuarios debe estar disponible en `http://127.0.0.1:3001` y productos en `http://127.0.0.1:8000`. Swagger de pedidos: http://127.0.0.1:8001/docs.

## Endpoints

| Método y ruta | Roles | Descripción |
|---|---|---|
| `POST /api/v1/orders/` | CLIENTE | Crea un pedido. Requiere la cabecera `Idempotency-Key`. |
| `GET /api/v1/orders/` | ADMIN, CLIENTE | Lista pedidos paginados. El cliente solo ve los suyos; ADMIN puede filtrar por `user_id`. |
| `GET /api/v1/orders/{id}` | ADMIN, CLIENTE | Detalle del pedido. Un pedido ajeno responde 404. |
| `GET /api/v1/orders/{id}/history` | ADMIN, CLIENTE | Historial de estados con el usuario que hizo cada cambio. |
| `PATCH /api/v1/orders/{id}/status` | ADMIN, CLIENTE | ADMIN sigue el flujo PENDIENTE → PAGADO → ENVIADO → ENTREGADO, o cancela. El cliente solo cancela sus pedidos pendientes. |
| `GET /health` | Público | Disponibilidad del servicio. |

## Controles de seguridad (STRIDE)

| Categoría | Control implementado |
|---|---|
| Spoofing | Identidad validada por User Service en cada petición; llamadas a productos autenticadas con token de servicio. |
| Tampering | `user_id` tomado del token; precios y totales calculados en el servidor; campos extra rechazados; restricciones `CHECK` en la base (total = subtotal + impuesto, cantidad entre 1 y 100). |
| Repudiation | Historial de estados en `order_status_history` y logs de auditoría con `X-Request-Id`. La base bloquea con triggers cualquier UPDATE o DELETE del historial y de las líneas, y el borrado de pedidos. |
| Information Disclosure | Un pedido ajeno responde igual que uno inexistente (404); el listado del cliente siempre se filtra por su usuario. |
| Denial of Service | Clave de idempotencia, límite de pedidos por usuario y minuto, cuerpo máximo de 16 KB, paginación con máximo 100 y tiempos de espera de 3 s hacia otros servicios. |
| Elevation of Privilege | Roles vigentes consultados en cada petición; transiciones de estado validadas por rol. |

El stock se reserva antes de registrar el pedido. Si algo falla después, el stock reservado se devuelve (compensación). Si productos no responde, el pedido no se registra y se devuelve 503.

## Pruebas

```bash
.venv/bin/python scripts/test_local.py
.venv/bin/python ../scripts/test_integration_orders.py
```

La primera usa una base temporal y simula Product Service. La segunda arranca los tres servicios reales con bases temporales. Ambas eliminan sus bases al terminar.
