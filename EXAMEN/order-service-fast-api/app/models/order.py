"""Modelo de order_db.

Las restricciones CHECK son la última línea de defensa: aunque un dato
inválido superara las validaciones del backend, la base lo rechaza.

user_id y product_id son referencias lógicas a user_db y product_db. No son
claves foráneas físicas porque cada microservicio tiene su propia base.
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base

ORDER_STATES = ("PENDIENTE", "PAGADO", "ENVIADO", "ENTREGADO", "CANCELADO")
_STATES_SQL = ", ".join(f"'{state}'" for state in ORDER_STATES)

MONEY = Numeric(12, 2)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint(f"estado IN ({_STATES_SQL})", name="chk_order_estado"),
        CheckConstraint("subtotal >= 0", name="chk_order_subtotal"),
        CheckConstraint("impuesto >= 0", name="chk_order_impuesto"),
        CheckConstraint("total = subtotal + impuesto", name="chk_order_total"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_order_idempotency"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    numero_pedido: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    user_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    estado: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDIENTE")
    subtotal: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    impuesto: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    total: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    direccion_envio: Mapped[str] = mapped_column(String(255), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    fecha_creacion: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    fecha_actualizacion: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order", lazy="selectin", order_by="OrderItem.nombre_producto"
    )
    history: Mapped[list["OrderStatusHistory"]] = relationship(
        back_populates="order", order_by="OrderStatusHistory.fecha_cambio"
    )

    # Control de concurrencia optimista: dos actualizaciones simultáneas
    # sobre la misma versión no pueden sobrescribirse entre sí.
    __mapper_args__ = {"version_id_col": version}


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("precio_unitario >= 0", name="chk_item_precio"),
        CheckConstraint("cantidad > 0 AND cantidad <= 100", name="chk_item_cantidad"),
        CheckConstraint("subtotal = precio_unitario * cantidad", name="chk_item_subtotal"),
        UniqueConstraint("order_id", "product_id", name="uq_item_product"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    product_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    sku: Mapped[str] = mapped_column(String(50), nullable=False)
    nombre_producto: Mapped[str] = mapped_column(String(150), nullable=False)
    precio_unitario: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    cantidad: Mapped[int] = mapped_column(Integer, nullable=False)
    subtotal: Mapped[Decimal] = mapped_column(MONEY, nullable=False)

    order: Mapped[Order] = relationship(back_populates="items")


class OrderStatusHistory(Base):
    """Auditoría de estados. Solo admite inserciones (ver init_db)."""

    __tablename__ = "order_status_history"
    __table_args__ = (
        CheckConstraint(f"estado_nuevo IN ({_STATES_SQL})", name="chk_history_estado"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    estado_anterior: Mapped[str | None] = mapped_column(String(20), nullable=True)
    estado_nuevo: Mapped[str] = mapped_column(String(20), nullable=False)
    cambiado_por: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    fecha_cambio: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    order: Mapped[Order] = relationship(back_populates="history")
