from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.input import InputModel


class StockChange(InputModel):
    cantidad: int = Field(ge=1, le=100)


class StockReservation(BaseModel):
    """Datos del producto en el momento exacto de la reserva.

    Order Service copia estos valores en el pedido, de modo que el precio
    cobrado es el que tenía el producto cuando se descontó el stock.
    """

    product_id: UUID
    sku: str
    nombre: str
    precio_venta: Decimal
    stock_restante: int
