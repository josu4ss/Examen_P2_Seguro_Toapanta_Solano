"""Carga órdenes de demostración por las mismas API que usa un cliente."""
import os

import httpx

DEMO_ORDERS = (
    ("mgomez", "PROD-001", 2, "seed-orden-mgomez-prod001-v1"),
    ("lcastro", "PROD-002", 1, "seed-orden-lcastro-prod002-v1"),
)
PAGE_SIZE = 100


def find_product(client: httpx.Client, url: str, sku: str, headers: dict[str, str]) -> str:
    page = 1
    while True:
        response = client.get(
            f"{url}/api/v1/products/",
            params={"page": page, "limit": PAGE_SIZE},
            headers=headers,
        )
        response.raise_for_status()
        products = response.json()
        for product in products:
            if product["sku"] == sku:
                return product["id"]
        if len(products) < PAGE_SIZE:
            raise ValueError(f"No se encontró el SKU de demostración {sku}. Ejecuta primero el seed de Productos.")
        page += 1


def seed_orders() -> None:
    users_url = os.environ["USER_SERVICE_URL"].rstrip("/")
    products_url = os.environ["PRODUCT_SERVICE_URL"].rstrip("/")
    orders_url = os.environ["ORDER_SERVICE_URL"].rstrip("/")
    password = os.environ["DEMO_ORDER_PASSWORD"]

    with httpx.Client(timeout=30, trust_env=False) as client:
        for username, sku, quantity, key in DEMO_ORDERS:
            login = client.post(
                f"{users_url}/api/v1/auth/login",
                json={"identifier": username, "password": password},
            )
            if login.status_code == 401:
                raise ValueError(f"No se pudo autenticar a {username}. Comprueba el seed de Usuarios y su clave demo.")
            login.raise_for_status()
            headers = {"Authorization": f"Bearer {login.json()['accessToken']}"}
            product_id = find_product(client, products_url, sku, headers)
            response = client.post(
                f"{orders_url}/api/v1/orders/",
                headers={**headers, "Idempotency-Key": key},
                json={
                    "items": [{"product_id": product_id, "cantidad": quantity}],
                    "direccion_envio": "Dirección de demostración, Quito",
                },
            )
            response.raise_for_status()
            result = "creada" if response.status_code == 201 else "ya existente"
            print(f"Orden demo {result} para {username}: {response.json()['id']}")


if __name__ == "__main__":
    try:
        seed_orders()
    except (httpx.HTTPError, ValueError) as error:
        raise SystemExit(str(error)) from None
