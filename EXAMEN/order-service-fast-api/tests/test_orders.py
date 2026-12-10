import unittest
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.clients.product_service import ProductSnapshot
from app.db.session import engine
from app.main import app
from app.models.order import OrderStatusHistory
from app.schemas.auth import AuthenticatedUser
from app.security.dependencies import get_current_user
from app.security.rate_limit import SlidingWindowLimiter


class FakeProductService:
    """Simula Product Service: stock en memoria y registro de llamadas."""

    def __init__(self):
        self.products = {}
        self.released = []

    def add(self, precio="10.00", stock=10):
        pid = uuid4()
        self.products[pid] = {"precio": Decimal(precio), "stock": stock}
        return pid

    async def reserve_stock(self, product_id, cantidad, request_id):
        product = self.products.get(product_id)
        if product is None:
            raise HTTPException(status_code=422, detail="no disponible")
        if product["stock"] < cantidad:
            raise HTTPException(status_code=409, detail="Stock insuficiente")
        product["stock"] -= cantidad
        return ProductSnapshot(
            product_id=product_id,
            sku="SKU-" + product_id.hex[:6],
            nombre="Producto " + product_id.hex[:6],
            precio_venta=product["precio"],
            stock_restante=product["stock"],
        )

    async def release_stock(self, product_id, cantidad, request_id):
        self.released.append((product_id, cantidad))
        self.products[product_id]["stock"] += cantidad
        return True


class OrdersTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        cls.client.__exit__(None, None, None)

    def setUp(self):
        self.products = FakeProductService()
        app.state.product_service = self.products
        app.state.order_limiter = SlidingWindowLimiter(1000)
        self.alice = uuid4()
        self.bob = uuid4()
        self.as_user(self.alice, "CLIENTE")

    def as_user(self, user_id, *roles):
        app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
            userId=user_id, username="test", email="test@example.com", roles=list(roles)
        )

    def order_table_counts(self):
        with engine.connect() as conn:
            return conn.execute(text("""
                SELECT (SELECT count(*) FROM orders),
                       (SELECT count(*) FROM order_items),
                       (SELECT count(*) FROM order_status_history)
            """)).one()

    def create(self, items, key=None, expected=201, **extra):
        body = {"items": items, "direccion_envio": "Av. Siempre Viva 742", **extra}
        counts_before = self.order_table_counts() if expected >= 400 else None
        r = self.client.post(
            "/api/v1/orders/", json=body, headers={"Idempotency-Key": key or uuid4().hex}
        )
        self.assertEqual(r.status_code, expected, r.text)
        if counts_before is not None:
            self.assertEqual(self.order_table_counts(), counts_before)
        return r.json()

    # ---------- Básicos ----------

    def test_health_and_request_id(self):
        r = self.client.get("/health", headers={"X-Request-Id": "abc-123"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["X-Request-Id"], "abc-123")
        r = self.client.get("/health", headers={"X-Request-Id": "x; DROP TABLE orders"})
        self.assertNotEqual(r.headers["X-Request-Id"], "x; DROP TABLE orders")

    def test_swagger_requires_bearer_on_business_routes(self):
        spec = self.client.get("/openapi.json").json()
        for path, operations in spec["paths"].items():
            if path == "/health":
                continue
            for operation in operations.values():
                self.assertIn({"BearerAuth": []}, operation["security"])

    def test_missing_token_leaves_database_unchanged(self):
        del app.dependency_overrides[get_current_user]
        pid = self.products.add()
        self.create([{"product_id": str(pid), "cantidad": 1}], expected=401)
        self.assertEqual(self.products.products[pid]["stock"], 10)

    # ---------- Tampering ----------

    def test_totals_are_computed_on_server(self):
        p1 = self.products.add("12.50", 10)
        p2 = self.products.add("3.99", 10)
        order = self.create([{"product_id": str(p1), "cantidad": 2}, {"product_id": str(p2), "cantidad": 3}])
        self.assertEqual(order["user_id"], str(self.alice))
        self.assertEqual(order["estado"], "PENDIENTE")
        self.assertEqual(Decimal(order["subtotal"]), Decimal("36.97"))
        self.assertEqual(Decimal(order["impuesto"]), Decimal("5.55"))
        self.assertEqual(Decimal(order["total"]), Decimal("42.52"))
        self.assertTrue(order["numero_pedido"].startswith("PED-"))
        self.assertEqual(self.products.products[p1]["stock"], 8)

    def test_client_cannot_send_prices_totals_or_user(self):
        pid = self.products.add()
        item = {"product_id": str(pid), "cantidad": 1}
        for extra in [{"total": "0.01"}, {"user_id": str(self.bob)}, {"estado": "PAGADO"}]:
            with self.subTest(extra=extra):
                self.create([item], expected=422, **extra)
        self.create([{**item, "precio_unitario": "0.01"}], expected=422)
        self.assertEqual(self.products.products[pid]["stock"], 10)

    def test_invalid_quantities_and_items(self):
        pid = str(self.products.add())
        for items in [
            [],
            [{"product_id": pid, "cantidad": 0}],
            [{"product_id": pid, "cantidad": -3}],
            [{"product_id": pid, "cantidad": 101}],
            [{"product_id": pid, "cantidad": 1}, {"product_id": pid, "cantidad": 2}],
            [{"product_id": "no-es-uuid", "cantidad": 1}],
        ]:
            with self.subTest(items=items):
                self.create(items, expected=422)

    def test_idempotency_key_is_required_and_validated(self):
        pid = str(self.products.add())
        body = {"items": [{"product_id": pid, "cantidad": 1}], "direccion_envio": "Calle 123 y Av"}
        self.assertEqual(self.client.post("/api/v1/orders/", json=body).status_code, 422)
        r = self.client.post("/api/v1/orders/", json=body, headers={"Idempotency-Key": "x'; DROP--"})
        self.assertEqual(r.status_code, 422)

    # ---------- DoS / consistencia ----------

    def test_idempotent_retry_returns_same_order(self):
        pid = self.products.add(stock=10)
        key = uuid4().hex
        first = self.create([{"product_id": str(pid), "cantidad": 2}], key=key)
        second = self.create([{"product_id": str(pid), "cantidad": 2}], key=key, expected=200)
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(self.products.products[pid]["stock"], 8)

    def test_insufficient_stock_releases_previous_reservations(self):
        ok = self.products.add(stock=5)
        short = self.products.add(stock=1)
        self.create(
            [{"product_id": str(ok), "cantidad": 2}, {"product_id": str(short), "cantidad": 3}], expected=409
        )
        self.assertEqual(self.products.products[ok]["stock"], 5)
        self.assertEqual(self.products.released, [(ok, 2)])

    def test_unknown_product_rejected(self):
        self.create([{"product_id": str(uuid4()), "cantidad": 1}], expected=422)

    def test_rate_limit_per_user(self):
        app.state.order_limiter = SlidingWindowLimiter(2)
        pid = str(self.products.add(stock=50))
        self.create([{"product_id": pid, "cantidad": 1}])
        self.create([{"product_id": pid, "cantidad": 1}])
        self.create([{"product_id": pid, "cantidad": 1}], expected=429)
        self.as_user(self.bob, "CLIENTE")
        self.create([{"product_id": pid, "cantidad": 1}])

    def test_large_body_rejected(self):
        r = self.client.post(
            "/api/v1/orders/",
            content=b"{" + b" " * 20000 + b"}",
            headers={"Content-Type": "application/json", "Idempotency-Key": uuid4().hex},
        )
        self.assertEqual(r.status_code, 413)

    # ---------- Information disclosure ----------

    def test_other_clients_orders_are_hidden(self):
        pid = str(self.products.add())
        order = self.create([{"product_id": pid, "cantidad": 1}])
        url = "/api/v1/orders/" + order["id"]

        self.as_user(self.bob, "CLIENTE")
        other_order = self.client.get(url)
        missing_order = self.client.get("/api/v1/orders/" + str(uuid4()))
        self.assertEqual(other_order.status_code, 404)
        self.assertEqual(missing_order.status_code, 404)
        self.assertEqual(other_order.json(), missing_order.json())
        self.assertEqual(self.client.get(url + "/history").status_code, 404)
        listed = self.client.get("/api/v1/orders/", params={"user_id": str(self.alice)}).json()
        self.assertNotIn(order["id"], [o["id"] for o in listed])

        self.as_user(uuid4(), "ADMIN")
        self.assertEqual(self.client.get(url).status_code, 200)
        listed = self.client.get("/api/v1/orders/", params={"user_id": str(self.alice)}).json()
        self.assertEqual([o["id"] for o in listed], [order["id"]])

    # ---------- Elevation of privilege ----------

    def test_roles_for_creation(self):
        pid = str(self.products.add())
        for roles in [("ADMIN",), ("OPERADOR",)]:
            with self.subTest(roles=roles):
                self.as_user(uuid4(), *roles)
                self.create([{"product_id": pid, "cantidad": 1}], expected=403)
        self.as_user(uuid4(), "OPERADOR")
        self.assertEqual(self.client.get("/api/v1/orders/").status_code, 403)

    def test_client_can_only_cancel_pending_orders(self):
        pid = self.products.add(stock=10)
        order = self.create([{"product_id": str(pid), "cantidad": 4}])
        url = f"/api/v1/orders/{order['id']}/status"

        self.assertEqual(self.client.patch(url, json={"estado": "PAGADO"}).status_code, 403)
        self.as_user(self.bob, "CLIENTE")
        self.assertEqual(self.client.patch(url, json={"estado": "CANCELADO"}).status_code, 404)

        self.as_user(self.alice, "CLIENTE")
        r = self.client.patch(url, json={"estado": "CANCELADO"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["estado"], "CANCELADO")
        self.assertEqual(self.products.products[pid]["stock"], 10)
        self.assertEqual(self.client.patch(url, json={"estado": "CANCELADO"}).status_code, 403)

    def test_admin_transitions_and_history(self):
        pid = str(self.products.add())
        order = self.create([{"product_id": pid, "cantidad": 1}])
        url = f"/api/v1/orders/{order['id']}"
        admin = uuid4()
        self.as_user(admin, "ADMIN")

        self.assertEqual(self.client.patch(url + "/status", json={"estado": "ENTREGADO"}).status_code, 409)
        for estado in ["PAGADO", "ENVIADO", "ENTREGADO"]:
            r = self.client.patch(url + "/status", json={"estado": estado})
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.client.patch(url + "/status", json={"estado": "CANCELADO"}).status_code, 409)
        self.assertEqual(self.client.patch(url + "/status", json={"estado": "INVENTADO"}).status_code, 422)

        history = self.client.get(url + "/history").json()
        self.assertEqual([h["estado_nuevo"] for h in history], ["PENDIENTE", "PAGADO", "ENVIADO", "ENTREGADO"])
        self.assertEqual(history[0]["cambiado_por"], str(self.alice))
        self.assertEqual(history[-1]["cambiado_por"], str(admin))

    # ---------- Repudiation / integridad en BD ----------

    def test_database_blocks_tampering_with_evidence(self):
        pid = str(self.products.add())
        order = self.create([{"product_id": pid, "cantidad": 1}])
        for sql in [
            "UPDATE order_status_history SET estado_nuevo = 'PAGADO' WHERE order_id = :id",
            "DELETE FROM order_status_history WHERE order_id = :id",
            "UPDATE order_items SET precio_unitario = 0, subtotal = 0 WHERE order_id = :id",
            "DELETE FROM orders WHERE id = :id",
        ]:
            with self.subTest(sql=sql), self.assertRaises(Exception), engine.begin() as conn:
                conn.execute(text(sql), {"id": order["id"]})

    def test_database_checks_reject_inconsistent_totals(self):
        counts_before = self.order_table_counts()
        with self.assertRaises(IntegrityError) as error, engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO orders (id, numero_pedido, user_id, estado, subtotal, impuesto, total,"
                    " direccion_envio, idempotency_key, request_id, version)"
                    " VALUES (:id, 'PED-X', :u, 'PENDIENTE', 100, 15, 0.01, 'x', 'k', 'r', 1)"
                ),
                {"id": str(uuid4()), "u": str(uuid4())},
            )
        self.assertEqual(error.exception.orig.diag.constraint_name, "chk_order_total")
        self.assertEqual(self.order_table_counts(), counts_before)

    def test_creation_rolls_back_when_history_insert_fails(self):
        pid = self.products.add(stock=4)
        items = [{"product_id": str(pid), "cantidad": 2}]
        key = uuid4().hex

        def history_with_invalid_state(**fields):
            fields["estado_nuevo"] = "INVALIDO"
            return OrderStatusHistory(**fields)

        # El historial se construye después del flush de la orden y sus ítems.
        # Su CHECK falla en PostgreSQL al confirmar y obliga a revertir el flush.
        with patch("app.crud.order.OrderStatusHistory", side_effect=history_with_invalid_state) as history:
            self.create(items, key=key, expected=409)
        history.assert_called_once()
        self.assertEqual(self.products.products[pid]["stock"], 4)
        self.assertEqual(self.products.released, [(pid, 2)])

        self.create(items, key=key)
        self.assertEqual(self.products.products[pid]["stock"], 2)


if __name__ == "__main__":
    unittest.main()
