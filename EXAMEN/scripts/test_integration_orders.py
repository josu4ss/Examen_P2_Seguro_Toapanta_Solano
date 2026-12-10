"""Integración de los tres microservicios reales: usuarios, productos y pedidos.

Arranca las tres APIs con tres bases temporales (una por servicio) y las
elimina al terminar. No modifica las bases de trabajo del taller.

Ejecutar desde la carpeta Taller:
    product-service-fast-api/.venv/bin/python scripts/test_integration_orders.py

Por defecto cada servicio usa el PostgreSQL de su propio .env. Para usar un
único servidor de pruebas para las tres bases, definir TEST_PG_HOST,
TEST_PG_PORT, TEST_PG_USER y TEST_PG_PASSWORD.
"""

import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from decimal import Decimal
from uuid import uuid4

import httpx
import psycopg
from dotenv import dotenv_values
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_integration import free_port, run, stop, wait_api  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
USERS = ROOT / "ms-users-nestjs"
PRODUCTS = ROOT / "product-service-fast-api"
ORDERS = ROOT / "order-service-fast-api"
PASSWORD = "ClaveSegura2026!"


def db_settings(cfg, users=False):
    """Credenciales de conexión: las del .env o las del servidor de pruebas."""
    if os.environ.get("TEST_PG_HOST"):
        return {
            "host": os.environ["TEST_PG_HOST"],
            "port": os.environ["TEST_PG_PORT"],
            "user": os.environ["TEST_PG_USER"],
            "password": os.environ["TEST_PG_PASSWORD"],
            "dbname": "postgres",
        }
    return {
        "host": cfg["DB_HOST"],
        "port": cfg["DB_PORT"],
        "user": cfg["DB_USERNAME" if users else "DB_USER"],
        "password": cfg["DB_PASSWORD"],
        "dbname": cfg["DB_DATABASE" if users else "DB_NAME"],
    }


def main():
    users_cfg = dict(dotenv_values(USERS / ".env"))
    product_cfg = dict(dotenv_values(PRODUCTS / ".env"))
    order_cfg = dict(dotenv_values(ORDERS / ".env"))
    names = {k: f"taller_{k}_{uuid4().hex}" for k in ("users", "products", "orders")}
    up, pp, op = free_port(), free_port(), free_port()
    service_token = secrets.token_urlsafe(48)

    u_db = db_settings(users_cfg, users=True)
    p_db = db_settings(product_cfg)
    o_db = db_settings(order_cfg)

    uenv = {**os.environ, **users_cfg, "DB_HOST": u_db["host"], "DB_PORT": str(u_db["port"]),
            "DB_USERNAME": u_db["user"], "DB_PASSWORD": u_db["password"], "DB_DATABASE": names["users"],
            "PORT": str(up), "NODE_ENV": "test", "JWT_SECRET": secrets.token_urlsafe(48),
            "RATE_LIMIT_MAX": "1000"}
    penv = {**os.environ, **product_cfg, "DB_HOST": p_db["host"], "DB_PORT": str(p_db["port"]),
            "DB_USER": p_db["user"], "DB_PASSWORD": p_db["password"], "DB_NAME": names["products"],
            "ENABLE_SEED": "false", "USER_SERVICE_URL": f"http://127.0.0.1:{up}",
            "INTERNAL_SERVICE_TOKEN": service_token}
    oenv = {**os.environ, **order_cfg, "DB_HOST": o_db["host"], "DB_PORT": str(o_db["port"]),
            "DB_USER": o_db["user"], "DB_PASSWORD": o_db["password"], "DB_NAME": names["orders"],
            "USER_SERVICE_URL": f"http://127.0.0.1:{up}", "PRODUCT_SERVICE_URL": f"http://127.0.0.1:{pp}",
            "INTERNAL_SERVICE_TOKEN": service_token, "ORDER_CREATION_LIMIT_PER_MINUTE": "50"}

    processes = {}
    created = []
    passed = []
    with tempfile.TemporaryDirectory(prefix="taller-orders-") as temp:
        logs = {k: open(Path(temp) / f"{k}.log", "w+") for k in ("users", "products", "orders")}
        try:
            for settings, key in ((u_db, "users"), (p_db, "products"), (o_db, "orders")):
                conn = psycopg.connect(**settings, autocommit=True)
                conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(names[key])))
                created.append((conn, names[key]))

            run(["npm", "run", "build"], USERS, uenv)
            run(["node", "node_modules/typeorm/cli.js", "-d", "dist/database/data-source.js", "migration:run"], USERS, uenv)
            run(["node", "dist/database/seed.js"], USERS, uenv)
            processes["users"] = subprocess.Popen(["node", "dist/main.js"], cwd=USERS, env=uenv,
                                                  stdout=logs["users"], stderr=subprocess.STDOUT)
            wait_api(f"http://127.0.0.1:{up}/api/v1/health", processes["users"])
            uvicorn = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port"]
            processes["products"] = subprocess.Popen(uvicorn + [str(pp)], cwd=PRODUCTS, env=penv,
                                                     stdout=logs["products"], stderr=subprocess.STDOUT)
            wait_api(f"http://127.0.0.1:{pp}/health", processes["products"])
            run([sys.executable, "-m", "app.db.init_db"], ORDERS, oenv)
            processes["orders"] = subprocess.Popen(uvicorn + [str(op)], cwd=ORDERS, env=oenv,
                                                   stdout=logs["orders"], stderr=subprocess.STDOUT)
            wait_api(f"http://127.0.0.1:{op}/health", processes["orders"])

            bases = {"u": f"http://127.0.0.1:{up}/api/v1", "p": f"http://127.0.0.1:{pp}/api/v1",
                     "o": f"http://127.0.0.1:{op}/api/v1"}

            with httpx.Client(timeout=10, trust_env=False) as client:

                def request(service, method, path, token=None, data=None, expected=200, headers=None, params=None):
                    h = dict(headers or {})
                    if token:
                        h["Authorization"] = f"Bearer {token}"
                    r = client.request(method, bases[service] + path, headers=h, json=data, params=params)
                    assert r.status_code == expected, f"{method} {path}: esperado {expected}, recibido {r.status_code}: {r.text}"
                    return r.json() if r.content else None

                def order(token, items, key=None, expected=201, **extra):
                    body = {"items": items, "direccion_envio": "Av. Amazonas N24 y Colón, Quito", **extra}
                    return request("o", "POST", "/orders/", token, body, expected,
                                   headers={"Idempotency-Key": key or uuid4().hex})

                def stock(pid):
                    return request("p", "GET", f"/products/{pid}", admin)["stock"]

                def ok(label):
                    passed.append(label)
                    print("OK:", label, flush=True)

                # ---------- Autenticación ----------
                request("o", "GET", "/orders/", expected=401)
                request("o", "GET", "/orders/", token="token_inventado", expected=401)
                logins = {u: request("u", "POST", "/auth/login", data={"identifier": u, "password": PASSWORD})
                          for u in ("jperez", "mgomez", "lcastro", "amendoza")}
                admin, maria, luis, operador = (logins[u]["accessToken"] for u in ("jperez", "mgomez", "lcastro", "amendoza"))
                maria_id, luis_id = logins["mgomez"]["user"]["id"], logins["lcastro"]["user"]["id"]
                admin_id = logins["jperez"]["user"]["id"]
                ok("Pedidos rechaza token ausente o inventado; los 3 servicios comparten la identidad de User Service")

                spec = client.get(f"http://127.0.0.1:{op}/openapi.json").json()
                for path, ops in spec["paths"].items():
                    if path != "/health":
                        for operation in ops.values():
                            assert {"BearerAuth": []} in operation["security"]
                assert not [p for p in client.get(f"http://127.0.0.1:{pp}/openapi.json").json()["paths"] if "internal" in p]
                ok("Swagger de pedidos exige Bearer; los endpoints internos de stock no aparecen en Swagger de productos")

                # ---------- Endpoints internos de productos ----------
                laptop = request("p", "POST", "/products/", admin,
                                 {"sku": "INT-LAPTOP", "nombre": "Laptop de prueba", "precio_venta": "100.00",
                                  "stock": 3, "stock_minimo": 0}, 201)["id"]
                cable = request("p", "POST", "/products/", admin,
                                {"sku": "INT-CABLE", "nombre": "Cable de prueba", "precio_venta": "2.35",
                                 "stock": 50, "stock_minimo": 0}, 201)["id"]
                internal = f"/internal/products/{laptop}/reserve-stock"
                request("p", "POST", internal, data={"cantidad": 1}, expected=401)
                request("p", "POST", internal, admin, {"cantidad": 1}, 401)
                request("p", "POST", internal, data={"cantidad": 1}, expected=401,
                        headers={"X-Service-Token": "x" * 48})
                assert stock(laptop) == 3
                ok("Un cliente no puede llamar a los endpoints internos de stock, ni siquiera con JWT de ADMIN")

                # ---------- Creación de pedidos ----------
                first = order(maria, [{"product_id": laptop, "cantidad": 2}, {"product_id": cable, "cantidad": 3}],
                              key="pedido-maria-0001")
                assert first["user_id"] == maria_id
                assert Decimal(first["subtotal"]) == Decimal("207.05")
                assert Decimal(first["impuesto"]) == Decimal("31.06")
                assert Decimal(first["total"]) == Decimal("238.11")
                assert stock(laptop) == 1 and stock(cable) == 47
                ok("Pedido creado con precios de Product Service, IVA calculado en el servidor y stock descontado")

                again = order(maria, [{"product_id": laptop, "cantidad": 2}], key="pedido-maria-0001", expected=200)
                assert again["id"] == first["id"] and stock(laptop) == 1
                ok("Reintento con la misma Idempotency-Key devuelve el mismo pedido sin descontar stock otra vez")

                order(luis, [{"product_id": cable, "cantidad": 1}, {"product_id": laptop, "cantidad": 2}], expected=409)
                assert stock(laptop) == 1 and stock(cable) == 47
                ok("Stock insuficiente: 409 y se devuelve lo reservado de los demás productos")

                for extra in ({"total": "0.01"}, {"user_id": luis_id}, {"estado": "PAGADO"}):
                    order(maria, [{"product_id": cable, "cantidad": 1}], expected=422, **extra)
                order(maria, [{"product_id": cable, "cantidad": 0}], expected=422)
                order(maria, [{"product_id": str(uuid4()), "cantidad": 1}], expected=422)
                assert stock(cable) == 47
                ok("Se rechazan total, user_id o estado enviados por el cliente, cantidades inválidas y productos inexistentes")

                injection = "'; UPDATE orders SET estado = 'PAGADO'; --"
                injected = order(maria, [{"product_id": cable, "cantidad": 1}], direccion_envio=injection)
                assert injected["direccion_envio"] == injection and injected["estado"] == "PENDIENTE"
                assert request("o", "GET", f"/orders/{first['id']}", maria)["estado"] == "PENDIENTE"
                ok("Inyección SQL en la dirección se guarda como texto y no modifica ningún pedido")

                # ---------- Roles ----------
                for token in (admin, operador):
                    order(token, [{"product_id": cable, "cantidad": 1}], expected=403)
                request("o", "GET", "/orders/", operador, expected=403)
                ok("ADMIN y OPERADOR no crean pedidos; OPERADOR no consulta pedidos")

                # ---------- Pedidos ajenos (IDOR) ----------
                url = f"/orders/{first['id']}"
                request("o", "GET", url, luis, expected=404)
                request("o", "GET", url + "/history", luis, expected=404)
                listed = request("o", "GET", "/orders/", luis, params={"user_id": maria_id})
                assert first["id"] not in [o["id"] for o in listed]
                request("o", "GET", url, admin)
                assert first["id"] in [o["id"] for o in request("o", "GET", "/orders/", admin, params={"user_id": maria_id})]
                ok("Otro cliente recibe 404 y no ve el pedido aunque envíe user_id; ADMIN sí lo ve")

                # ---------- Estados ----------
                request("o", "PATCH", url + "/status", luis, {"estado": "CANCELADO"}, 404)
                request("o", "PATCH", url + "/status", maria, {"estado": "PAGADO"}, 403)
                request("o", "PATCH", url + "/status", maria, {"estado": "CANCELADO"})
                assert stock(laptop) == 3 and stock(cable) == 49
                ok("El cliente solo cancela su pedido pendiente; al cancelar se devuelve el stock")

                second = order(maria, [{"product_id": laptop, "cantidad": 1}])
                url2 = f"/orders/{second['id']}"
                request("o", "PATCH", url2 + "/status", admin, {"estado": "ENTREGADO"}, 409)
                for estado in ("PAGADO", "ENVIADO", "ENTREGADO"):
                    request("o", "PATCH", url2 + "/status", admin, {"estado": estado})
                history = request("o", "GET", url2 + "/history", maria)
                assert [h["estado_nuevo"] for h in history] == ["PENDIENTE", "PAGADO", "ENVIADO", "ENTREGADO"]
                assert history[0]["cambiado_por"] == maria_id and history[-1]["cambiado_por"] == admin_id
                ok("ADMIN sigue el flujo de estados permitido y el historial registra quién hizo cada cambio")

                # ---------- Roles vigentes con el mismo token ----------
                roles = request("u", "GET", "/roles", admin)["data"]
                client_role = next(r["id"] for r in roles if r["rol"] == "CLIENTE")
                request("u", "DELETE", f"/user-roles/{luis_id}/{client_role}", admin, expected=204)
                request("o", "GET", "/orders/", luis, expected=403)
                request("u", "POST", "/user-roles", admin, {"userId": luis_id, "roleId": client_role}, 201)
                request("o", "GET", "/orders/", luis)
                ok("Retirar el rol CLIENTE bloquea pedidos con el MISMO JWT; al reasignarlo se recupera el acceso")

                # ---------- Trazabilidad ----------
                r = client.get(bases["o"] + "/orders/", headers={"Authorization": f"Bearer {maria}",
                                                                 "X-Request-Id": "traza-integracion-01"})
                assert r.headers["X-Request-Id"] == "traza-integracion-01"
                ok("El identificador de solicitud se conserva en la respuesta para rastrear la operación")

                # ---------- Caída de Product Service ----------
                before = len(request("o", "GET", "/orders/", maria))
                stop(processes.pop("products"))
                order(maria, [{"product_id": cable, "cantidad": 1}], expected=503)
                assert len(request("o", "GET", "/orders/", maria)) == before
                ok("Si Product Service cae, pedidos responde 503 y no registra pedidos")

        except Exception:
            for name, log in logs.items():
                log.seek(0)
                print(f"\n----- Log de {name} -----\n{log.read()[-3000:]}", file=sys.stderr)
            raise
        finally:
            for process in processes.values():
                stop(process)
            for log in logs.values():
                log.close()
            for conn, name in reversed(created):
                conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
                conn.close()

    print(f"\n{len(passed)} escenarios de integración aprobados.")


if __name__ == "__main__":
    main()
