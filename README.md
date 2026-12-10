# SecureShop · Desarrollo de Software Seguro

Repositorio académico del NRC 36900. El taller integra Usuarios con NestJS, Productos con FastAPI y Órdenes con FastAPI. Cada servicio administra su propia base PostgreSQL.

## Integrantes y aportes

- **Josue Vital Solano Sánchez** ([@josu4ss](https://github.com/josu4ss)). Incorporó los servicios de Usuarios y Productos, sus datos de demostración y sus Dockerfiles. También incorporó la actualización de `cross-spawn` y la activación opcional de Swagger en Usuarios.
- **Alexander Jhosue Toapanta Jama** ([@AlexanderToapanta](https://github.com/AlexanderToapanta)). Incorporó el servicio de Órdenes con permisos mínimos y su seed de demostración, la configuración de Docker Compose y la matriz STRIDE con las pruebas de integración y sus evidencias.

## Evaluación conjunta de Órdenes

- [Guía de configuración, arranque y pruebas del taller](EXAMEN/README.md)
- [Servicio de Órdenes y operaciones autorizadas](EXAMEN/order-service-fast-api/README.md)
- [Matriz STRIDE de Órdenes con CWE, controles y pruebas](EXAMEN/STRIDE/Ordenes_STRIDE.md)

La evaluación usa [Órdenes en FastAPI](EXAMEN/order-service-fast-api). El código de partida y el historial del taller están disponibles en [el repositorio original, commit `53bcab2`](https://github.com/AlexanderToapanta/SW_Seguro_36900_Santi_Solano_Toapanta/tree/53bcab2cfbbd672f2875c10a7d37ea2890257c57/Parcial1/Taller).

## Levantar los tres servicios con Docker Compose

Desde la raíz, copia `.env.example` a `.env` con `cp .env.example .env` o con `Copy-Item .env.example .env` en PowerShell. Los valores incluidos son de demostración local. Usa claves propias si compartes el entorno.

```sh
docker compose up -d --build --wait
```

Compose levanta una base PostgreSQL para cada servicio y publica las tres API en `127.0.0.1`. Usuarios aplica sus migraciones en `users-init`. `orders-init` prepara el esquema con la cuenta propietaria y concede al rol `orders_app` las lecturas e inserciones que requiere la API. Solo permite actualizar el estado, la versión y la marca de actualización de una orden. La API de Órdenes arranca con el rol limitado.

En una base vacía, carga los datos en este orden:

```sh
docker compose exec -T users node dist/database/seed.js
docker compose exec -T products python -m app.db.seed
docker compose --profile demo run --rm orders-seed
```

El último comando autentica a `mgomez` y `lcastro`, busca los SKU de demostración en Productos y crea dos órdenes por la API. Volver a ejecutarlo conserva las órdenes y el stock mediante claves de idempotencia. Ejecuta los seeds de Usuarios y Productos solo cuando quieras cargar o restablecer sus datos de demostración.

| Servicio | Swagger | Salud |
| --- | --- | --- |
| Usuarios | [3001/docs](http://127.0.0.1:3001/docs) | `GET /api/v1/health` |
| Productos | [8000/docs](http://127.0.0.1:8000/docs) | `GET /health` |
| Órdenes | [8001/docs](http://127.0.0.1:8001/docs) | `GET /health` |

Para habilitar Swagger de Usuarios, configura `USERS_ENABLE_SWAGGER=true` en `.env` y ejecuta `docker compose up -d --build --no-deps users` desde la raíz. La API de Usuarios se publica en localhost en esta configuración.

Inicia sesión en Usuarios con `mgomez` y la clave de demostración `ClaveSegura2026!`. Con el token Bearer, `GET /api/v1/products/` devuelve el catálogo y `GET /api/v1/orders/` lista las órdenes de ese cliente. Mira la [guía del taller](EXAMEN/README.md#pedidos) para la solicitud de creación y los estados esperados.

## Verificar el entorno

Con los seeds cargados y Python 3 disponible en el equipo:

```sh
python EXAMEN/scripts/smoke_compose.py
docker compose exec -T orders python -m app.db.check_permissions
```

La prueba comprueba autenticación, órdenes de ejemplo, creación de una orden nueva, acceso del propietario, reintentos, precios, historial y devolución del stock al cancelar. Acepta `--users-port`, `--products-port` y `--orders-port` si cambiaste los puertos en `.env`. `docker compose down` detiene el entorno y conserva los volúmenes.
