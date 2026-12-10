"""Observador HTTP temporal del laboratorio de correlación STRIDE."""
import re
from uuid import UUID

import httpx
from fastapi import FastAPI, Request, Response


app = FastAPI()
TRACE_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")
FORWARD_HEADERS = ("Authorization", "Content-Type", "X-Request-Id", "X-Service-Token")


async def relay(request: Request, upstream: str, operation: str) -> Response:
    headers = {name: request.headers[name] for name in FORWARD_HEADERS if name in request.headers}
    async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
        response = await client.request(
            request.method, f"{upstream}{request.url.path}", content=await request.body(), headers=headers
        )

    request_id = headers.get("X-Request-Id", "")
    if TRACE_ID_PATTERN.fullmatch(request_id):
        echoed = response.headers.get("X-Request-Id") == request_id
        print(f"STRIDE operation={operation} status={response.status_code} request_id={request_id} upstream_echo={echoed}")

    return Response(
        response.content,
        status_code=response.status_code,
        headers={
            name: response.headers[name] for name in ("Content-Type", "X-Request-Id") if name in response.headers
        },
    )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1/auth/me")
async def verify_identity(request: Request) -> Response:
    return await relay(request, "http://users:3001", "users-auth-me")


@app.post("/api/v1/internal/products/{product_id}/reserve-stock")
async def reserve_stock(product_id: UUID, request: Request) -> Response:
    return await relay(request, "http://products:8000", "products-reserve-stock")


@app.post("/api/v1/internal/products/{product_id}/release-stock")
async def release_stock(product_id: UUID, request: Request) -> Response:
    return await relay(request, "http://products:8000", "products-release-stock")
