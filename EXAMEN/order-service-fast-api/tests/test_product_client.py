import unittest
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.clients.product_service import ProductServiceClient


def client_for(handler):
    http = httpx.AsyncClient(base_url="http://products", transport=httpx.MockTransport(handler))
    return http, ProductServiceClient(http, "t" * 40)


class ProductClientTests(unittest.IsolatedAsyncioTestCase):

    async def reserve_error(self, handler, expected):
        http, client = client_for(handler)
        async with http:
            with self.assertRaises(HTTPException) as error:
                await client.reserve_stock(uuid4(), 1, "req-1")
            self.assertEqual(error.exception.status_code, expected)
            return error.exception.detail

    async def test_sends_service_token_and_request_id(self):
        pid = uuid4()
        seen = {}

        def handler(request):
            seen.update(request.headers)
            return httpx.Response(
                200,
                json={"product_id": str(pid), "sku": "A1", "nombre": "A", "precio_venta": "5.00", "stock_restante": 3},
            )

        http, client = client_for(handler)
        async with http:
            snapshot = await client.reserve_stock(pid, 2, "req-9")
        self.assertEqual(seen["x-service-token"], "t" * 40)
        self.assertEqual(seen["x-request-id"], "req-9")
        self.assertEqual(snapshot.stock_restante, 3)

    async def test_status_mapping(self):
        upstream_detail = "diagnostico interno de productos"
        for remote, expected in [(404, 422), (409, 409), (401, 502), (403, 502), (500, 503), (429, 503)]:
            with self.subTest(remote=remote):
                detail = await self.reserve_error(
                    lambda _r, s=remote: httpx.Response(s, text=upstream_detail), expected
                )
                self.assertNotIn(upstream_detail, detail)

    async def test_invalid_contract_rejected(self):
        await self.reserve_error(lambda _r: httpx.Response(200, text="no json"), 502)
        await self.reserve_error(lambda _r: httpx.Response(200, json={"precio_venta": "-1"}), 502)
        # Responde datos de otro producto distinto al solicitado.
        other = {"product_id": str(uuid4()), "sku": "A", "nombre": "A", "precio_venta": "1.00", "stock_restante": 1}
        await self.reserve_error(lambda _r: httpx.Response(200, json=other), 502)

    async def test_network_failures_fail_closed(self):
        def timeout(_r):
            raise httpx.ReadTimeout("timeout")

        def refused(_r):
            raise httpx.ConnectError("refused")

        await self.reserve_error(timeout, 503)
        await self.reserve_error(refused, 503)

    async def test_release_never_raises(self):
        def refused(_r):
            raise httpx.ConnectError("refused")

        http, client = client_for(refused)
        async with http:
            self.assertFalse(await client.release_stock(uuid4(), 1, "req"))


if __name__ == "__main__":
    unittest.main()
