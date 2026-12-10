"""Endpoints internos de stock, usados únicamente por Order Service.

- No aparecen en Swagger (include_in_schema=False): no forman parte de la
  API pública y no deben quedar documentados para los clientes.
- No usan el JWT del cliente: exigen el token de servicio (X-Service-Token).
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.crud.product import is_product_available, release_stock, reserve_stock
from app.schemas.internal_stock import StockChange, StockReservation
from app.security.internal import require_service_token

router = APIRouter(
    prefix="/internal/products",
    tags=["Internal"],
    include_in_schema=False,
    dependencies=[Depends(require_service_token)],
)


@router.post("/{product_id}/reserve-stock", response_model=StockReservation)
def reserve_stock_endpoint(
    product_id: UUID,
    payload: StockChange,
    db: Session = Depends(get_db),
):
    row = reserve_stock(db, product_id, payload.cantidad)

    if row is None:
        if not is_product_available(db, product_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Producto no encontrado o inactivo",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Stock insuficiente",
        )

    return StockReservation(
        product_id=row.id,
        sku=row.sku,
        nombre=row.nombre,
        precio_venta=row.precio_venta,
        stock_restante=row.stock,
    )


@router.post(
    "/{product_id}/release-stock",
    status_code=status.HTTP_204_NO_CONTENT,
)
def release_stock_endpoint(
    product_id: UUID,
    payload: StockChange,
    db: Session = Depends(get_db),
):
    if not release_stock(db, product_id, payload.cantidad):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Producto no encontrado",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
