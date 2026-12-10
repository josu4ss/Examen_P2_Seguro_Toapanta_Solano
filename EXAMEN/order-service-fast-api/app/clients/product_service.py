"""Cliente de los endpoints internos de stock de Product Service.

Order Service nunca se conecta a product_db: toda la información del
producto se obtiene por HTTP, autenticándose con el token de servicio.
Las respuestas se validan antes de usarlas y cualquier fallo se trata
como "no disponible" (503) para no registrar pedidos con datos dudosos.
"""

import logging
from decimal import Decimal
from uuid import UUID

import httpx
from fastapi import HTTPException, status
from pydantic import BaseModel, Field, ValidationError

from app.core.config import settings

logger = logging.getLogger("order-service.product-client")


class ProductSnapshot(BaseModel):
    product_id: UUID
    sku: str = Field(min_length=1, max_length=50)
    nombre: str = Field(min_length=1, max_length=150)
    precio_venta: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    stock_restante: int = Field(ge=0)


class ProductServiceClient:

    def __init__(self, client: httpx.AsyncClient, service_token: str):
        self._client = client
        self._service_token = service_token

    def _headers(self, request_id: str) -> dict[str, str]:
        return {"X-Service-Token": self._service_token, "X-Request-Id": request_id}

    async def _post(self, path: str, cantidad: int, request_id: str) -> httpx.Response:
        try:
            return await self._client.post(
                path, json={"cantidad": cantidad}, headers=self._headers(request_id)
            )
        except httpx.TimeoutException:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="El servicio de productos no respondió a tiempo",
            )
        except httpx.RequestError:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="El servicio de productos no está disponible",
            )

    async def reserve_stock(self, product_id: UUID, cantidad: int, request_id: str) -> ProductSnapshot:
        response = await self._post(
            f"{settings.API_V1_STR}/internal/products/{product_id}/reserve-stock", cantidad, request_id
        )

        if response.status_code == 404:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"El producto {product_id} no existe o no está disponible",
            )
        if response.status_code == 409:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Stock insuficiente para el producto {product_id}",
            )
        if response.status_code in (401, 403):
            # Error de configuración entre servicios: no se expone el detalle.
            logger.error("Product Service rechazó el token de servicio (request_id=%s)", request_id)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Error de comunicación con el servicio de productos",
            )
        if response.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Servicio de productos temporalmente no disponible",
            )

        try:
            snapshot = ProductSnapshot.model_validate(response.json())
        except (ValueError, ValidationError):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Respuesta inválida del servicio de productos",
            )
        if snapshot.product_id != product_id:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Respuesta inválida del servicio de productos",
            )
        return snapshot

    async def release_stock(self, product_id: UUID, cantidad: int, request_id: str) -> bool:
        """Devuelve stock. No lanza excepciones: registra el fallo y devuelve False."""
        try:
            response = await self._post(
                f"{settings.API_V1_STR}/internal/products/{product_id}/release-stock", cantidad, request_id
            )
        except HTTPException:
            response = None

        if response is None or response.status_code != 204:
            logger.error(
                "No se pudo devolver stock: producto=%s cantidad=%s request_id=%s",
                product_id,
                cantidad,
                request_id,
            )
            return False
        return True
