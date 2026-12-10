"""Comprueba los tres servicios de Compose después de cargar los seeds."""
import argparse
import json
import os
import re
from decimal import Decimal
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


def call(method, url, *, status=200, token=None, body=None, key=None, request_id=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if key:
        headers["Idempotency-Key"] = key
    if request_id:
        headers["X-Request-Id"] = request_id
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=12) as response:
            code, payload, response_headers = response.status, response.read(), response.headers
    except HTTPError as error:
        with error:
            code, payload, response_headers = error.code, error.read(), error.headers
    if code != status:
        raise AssertionError(f"{method} {url}: esperado {status}, recibido {code}: {payload[:300]!r}")
    if request_id:
        assert response_headers.get("X-Request-Id") == request_id
    return json.loads(payload) if payload else None


def login(users, username, password):
    return call("POST", f"{users}/auth/login", body={"identifier": username, "password": password})


def check_products_outage(users, order_url, password):
    token = login(users, "mgomez", password)["accessToken"]
    before = call("GET", order_url, token=token)
    product_id = before[0]["items"][0]["product_id"]
    body = {"items": [{"product_id": product_id, "cantidad": 1}], "direccion_envio": "Prueba integrada, Quito"}
    call("POST", order_url, status=503, token=token, body=body, key=f"stride-outage-{uuid4().hex}")
    assert call("GET", order_url, token=token) == before
    print("D-03 OK: Productos no disponible, HTTP 503 y órdenes sin cambios.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users-port", type=int, default=3001)
    parser.add_argument("--products-port", type=int, default=8000)
    parser.add_argument("--orders-port", type=int, default=8001)
    parser.add_argument("--trace-id", help="X-Request-Id para correlacionar una creación de demo")
    parser.add_argument("--products-unavailable", action="store_true",
                        help="Comprueba el rechazo de una creación cuando Productos está detenido")
    args = parser.parse_args()
    if args.trace_id is not None and not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", args.trace_id):
        parser.error("--trace-id debe contener de 1 a 64 letras, números, puntos, guiones o guiones bajos")
    users = f"http://127.0.0.1:{args.users_port}"
    products = f"http://127.0.0.1:{args.products_port}"
    orders = f"http://127.0.0.1:{args.orders_port}"
    password = os.getenv("DEMO_ORDER_PASSWORD", "ClaveSegura2026!")
    if args.products_unavailable:
        check_products_outage(f"{users}/api/v1", f"{orders}/api/v1/orders/", password)
        return

    assert call("GET", f"{users}/api/v1/health")["status"] == "ok"
    for service in (products, orders):
        assert call("GET", f"{service}/health")["status"] == "ok"
    users += "/api/v1"
    products += "/api/v1"
    orders += "/api/v1"
    maria = login(users, "mgomez", password)
    luis = login(users, "lcastro", password)
    admin_token = login(users, "jperez", password)["accessToken"]
    maria_token = maria["accessToken"]
    luis_token = luis["accessToken"]
    assert call("GET", f"{users}/auth/me", token=maria_token)["userId"] == maria["user"]["id"]

    catalog = call("GET", f"{products}/products/?limit=100", token=maria_token)
    product = next(row for row in catalog if row["sku"] == "PROD-001")
    detail_url = f"{products}/products/{product['id']}"
    order_url = f"{orders}/orders/"
    for customer, sku in ((maria, "PROD-001"), (luis, "PROD-002")):
        visible = call("GET", f"{order_url}?limit=100", token=customer["accessToken"])
        demo = [order for order in visible if order["direccion_envio"] == "Dirección de demostración, Quito"]
        assert len(demo) == 1 and demo[0]["user_id"] == customer["user"]["id"]
        assert demo[0]["items"][0]["sku"] == sku

    initial_stock = call("GET", detail_url, token=maria_token)["stock"]
    internal = f"{products}/internal/products/{product['id']}/reserve-stock"
    call("POST", internal, status=401, token=maria_token, body={"cantidad": 1})
    assert call("GET", detail_url, token=maria_token)["stock"] == initial_stock
    print("S-03 OK: credencial de usuario rechazada en reserva interna y stock sin cambios.")

    key = f"smoke-{uuid4().hex}"
    request_id = args.trace_id or f"stride-{uuid4().hex}"
    body = {"items": [{"product_id": product["id"], "cantidad": 1}], "direccion_envio": "Prueba integrada, Quito"}
    call("POST", order_url, status=401, body=body, key=key)
    created = call("POST", order_url, status=201, token=maria_token, body=body, key=key, request_id=request_id)
    created_url = f"{order_url}{created['id']}"
    try:
        assert created["user_id"] == maria["user"]["id"]
        price = Decimal(created["items"][0]["precio_unitario"])
        assert price == Decimal(product["precio_venta"]) == Decimal(created["subtotal"])
        assert Decimal(created["total"]) == price + Decimal(created["impuesto"])
        assert call("GET", detail_url, token=maria_token)["stock"] == initial_stock - 1
        retried = call("POST", order_url, token=maria_token, body=body, key=key)
        assert retried["id"] == created["id"]
        assert call("GET", detail_url, token=maria_token)["stock"] == initial_stock - 1
        assert call("GET", created_url, token=maria_token)["id"] == created["id"]
        call("GET", created_url, status=404, token=luis_token)
    finally:
        cancelled = call("PATCH", f"{created_url}/status", token=maria_token, body={"estado": "CANCELADO"})

    assert cancelled["estado"] == "CANCELADO"
    assert call("GET", detail_url, token=maria_token)["stock"] == initial_stock
    history = call("GET", f"{created_url}/history", token=maria_token)
    assert [entry["estado_nuevo"] for entry in history] == ["PENDIENTE", "CANCELADO"]
    print(f"R-02 HTTP 201: Órdenes conservó X-Request-Id={request_id}.")

    roles = call("GET", f"{users}/roles", token=admin_token)["data"]
    client_role = next(role["id"] for role in roles if role["rol"] == "CLIENTE")
    assignment = {"userId": luis["user"]["id"], "roleId": client_role}
    call("DELETE", f"{users}/user-roles/{assignment['userId']}/{client_role}", status=204, token=admin_token)
    try:
        call("GET", order_url, status=403, token=luis_token)
    finally:
        call("POST", f"{users}/user-roles", status=201, token=admin_token, body=assignment)
    call("GET", order_url, token=luis_token)
    print("E-02 OK: mismo token, HTTP 403 al retirar el rol y HTTP 200 al restaurarlo.")

    call("POST", f"{users}/auth/logout", status=204, token=maria_token)
    call("GET", f"{users}/auth/me", status=401, token=maria_token)
    call("GET", created_url, status=401, token=maria_token)
    print("S-02 OK: la sesión cerrada devuelve HTTP 401 en Usuarios y Órdenes.")

    print("OK: salud de las tres APIs, autenticación, seeds, precio, stock, reintento, permisos e historial.")


if __name__ == "__main__":
    main()
