import logging
import re
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.endpoints.orders import router as orders_router
from app.clients.product_service import ProductServiceClient
from app.core.config import settings
from app.db.session import engine
from app.security.rate_limit import SlidingWindowLimiter

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    print("🚀 Iniciando Order Service...")

    app.state.user_service_client = httpx.AsyncClient(
        base_url=settings.USER_SERVICE_URL.rstrip("/"),
        timeout=httpx.Timeout(settings.USER_SERVICE_TIMEOUT_SECONDS, connect=2.0),
        follow_redirects=False,
    )
    product_http = httpx.AsyncClient(
        base_url=settings.PRODUCT_SERVICE_URL.rstrip("/"),
        timeout=httpx.Timeout(settings.PRODUCT_SERVICE_TIMEOUT_SECONDS, connect=2.0),
        follow_redirects=False,
    )
    app.state.product_service = ProductServiceClient(product_http, settings.INTERNAL_SERVICE_TOKEN)
    app.state.order_limiter = SlidingWindowLimiter(settings.ORDER_CREATION_LIMIT_PER_MINUTE)

    print("✅ Order Service inicializado")
    try:
        yield
    finally:
        await app.state.user_service_client.aclose()
        await product_http.aclose()
        print("🛑 Order Service detenido")


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="Microservicio de gestión de pedidos de SecureShop",
    lifespan=lifespan,
)


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    # Identificador de solicitud: se acepta el recibido solo si tiene un
    # formato seguro; si no, se genera uno nuevo. Se propaga a los demás
    # servicios y a los logs para poder rastrear una operación completa.
    incoming = request.headers.get("X-Request-Id", "")
    request_id = incoming if REQUEST_ID_PATTERN.fullmatch(incoming) else str(uuid.uuid4())
    request.state.request_id = request_id

    # Rechaza cuerpos demasiado grandes antes de procesarlos.
    content_length = request.headers.get("Content-Length")
    if content_length is not None:
        if not content_length.isdigit() or int(content_length) > settings.MAX_BODY_BYTES:
            response = JSONResponse(
                status_code=413,
                content={"detail": "El cuerpo de la solicitud es demasiado grande"},
            )
            response.headers["X-Request-Id"] = request_id
            return response

    response = await call_next(request)
    response.headers["X-Request-Id"] = request_id
    return response


@app.get("/health", tags=["Health"])
def health():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1 FROM orders LIMIT 1"))
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Base de órdenes no disponible") from None
    return {"status": "ok", "service": settings.APP_NAME}


app.include_router(orders_router, prefix=settings.API_V1_STR)
