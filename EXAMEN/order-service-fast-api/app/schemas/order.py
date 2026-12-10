from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import settings

OrderState = Literal["PENDIENTE", "PAGADO", "ENVIADO", "ENTREGADO", "CANCELADO"]


class InputModel(BaseModel):
    """Rechaza cualquier campo no declarado (total, precio, user_id, estado...)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ==========================================
# Entrada
# ==========================================


class OrderItemCreate(InputModel):
    product_id: UUID
    cantidad: int = Field(ge=1, le=100)


class OrderCreate(InputModel):
    items: list[OrderItemCreate] = Field(min_length=1, max_length=settings.MAX_ITEMS_PER_ORDER)
    direccion_envio: str = Field(min_length=5, max_length=255)

    @field_validator("items")
    @classmethod
    def unique_products(cls, items: list[OrderItemCreate]) -> list[OrderItemCreate]:
        ids = [item.product_id for item in items]
        if len(ids) != len(set(ids)):
            raise ValueError("Cada producto debe aparecer una sola vez en el pedido")
        return items


class OrderStatusUpdate(InputModel):
    estado: OrderState


# ==========================================
# Salida
# ==========================================


class OrderItemRead(BaseModel):
    product_id: UUID
    sku: str
    nombre_producto: str
    precio_unitario: Decimal
    cantidad: int
    subtotal: Decimal

    model_config = ConfigDict(from_attributes=True)


class OrderRead(BaseModel):
    id: UUID
    numero_pedido: str
    user_id: UUID
    estado: OrderState
    subtotal: Decimal
    impuesto: Decimal
    total: Decimal
    direccion_envio: str
    items: list[OrderItemRead]
    fecha_creacion: datetime
    fecha_actualizacion: datetime

    model_config = ConfigDict(from_attributes=True)


class OrderHistoryRead(BaseModel):
    estado_anterior: OrderState | None
    estado_nuevo: OrderState
    cambiado_por: UUID
    fecha_cambio: datetime

    model_config = ConfigDict(from_attributes=True)
