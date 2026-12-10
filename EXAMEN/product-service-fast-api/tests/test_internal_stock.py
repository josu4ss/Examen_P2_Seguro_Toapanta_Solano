import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.schemas.auth import AuthenticatedUser
from app.security.dependencies import get_current_user


class InternalStockTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)
        cls.client.__enter__()
        cls.token = {"X-Service-Token": settings.INTERNAL_SERVICE_TOKEN}

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        cls.client.__exit__(None, None, None)

    def setUp(self):
        app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
            userId=uuid4(), username="admin", email="admin@example.com", roles=["ADMIN"]
        )

    def product(self, stock=5, estado=True):
        data = dict(sku="I" + uuid4().hex, nombre="Producto interno", precio_venta="9.90",
                    stock=stock, stock_minimo=0, estado=estado)
        r = self.client.post("/api/v1/products/", json=data)
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def stock_of(self, pid):
        return self.client.get(f"/api/v1/products/{pid}").json()["stock"]

    def reserve(self, pid, cantidad, headers=None):
        return self.client.post(f"/api/v1/internal/products/{pid}/reserve-stock",
                                json={"cantidad": cantidad}, headers=headers if headers is not None else self.token)

    def test_requires_service_token(self):
        pid = self.product()["id"]
        self.assertEqual(self.reserve(pid, 1, headers={}).status_code, 401)
        self.assertEqual(self.reserve(pid, 1, headers={"X-Service-Token": "x" * 40}).status_code, 401)
        # El JWT de un usuario (incluso ADMIN) no sirve para los endpoints internos.
        self.assertEqual(self.reserve(pid, 1, headers={"Authorization": "Bearer abc"}).status_code, 401)
        self.assertEqual(self.stock_of(pid), 5)

    def test_hidden_from_swagger(self):
        paths = self.client.get("/openapi.json").json()["paths"]
        self.assertFalse([p for p in paths if "internal" in p])

    def test_reserve_and_release(self):
        p = self.product(stock=5)
        r = self.reserve(p["id"], 3)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["stock_restante"], 2)
        self.assertEqual(r.json()["precio_venta"], "9.90")
        self.assertEqual(self.reserve(p["id"], 3).status_code, 409)
        self.assertEqual(self.stock_of(p["id"]), 2)
        r = self.client.post(f"/api/v1/internal/products/{p['id']}/release-stock",
                             json={"cantidad": 3}, headers=self.token)
        self.assertEqual(r.status_code, 204)
        self.assertEqual(self.stock_of(p["id"]), 5)

    def test_unavailable_products(self):
        self.assertEqual(self.reserve(uuid4(), 1).status_code, 404)
        inactive = self.product(estado=False)
        self.assertEqual(self.reserve(inactive["id"], 1).status_code, 404)
        deleted = self.product()
        self.client.delete(f"/api/v1/products/{deleted['id']}")
        self.assertEqual(self.reserve(deleted["id"], 1).status_code, 404)

    def test_quantity_validation(self):
        pid = self.product()["id"]
        for cantidad in [0, -1, 101, "1; DROP TABLE products"]:
            with self.subTest(cantidad=cantidad):
                self.assertEqual(self.reserve(pid, cantidad).status_code, 422)
        r = self.client.post(f"/api/v1/internal/products/{pid}/reserve-stock",
                             json={"cantidad": 1, "precio_venta": "0.01"}, headers=self.token)
        self.assertEqual(r.status_code, 422)

    def test_concurrent_reservations_never_oversell(self):
        pid = self.product(stock=5)["id"]
        with ThreadPoolExecutor(max_workers=10) as pool:
            codes = list(pool.map(lambda _: self.reserve(pid, 1).status_code, range(10)))
        self.assertEqual(codes.count(200), 5)
        self.assertEqual(codes.count(409), 5)
        self.assertEqual(self.stock_of(pid), 0)


if __name__ == "__main__":
    unittest.main()
