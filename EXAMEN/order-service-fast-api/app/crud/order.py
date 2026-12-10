"""Acceso a order_db. Todas las consultas usan el ORM (consultas parametrizadas)."""

import secrets
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.order import Order, OrderItem, OrderStatusHistory


def new_order_number() -> str:
    # Número legible para el cliente. No sirve para consultar pedidos:
    # las rutas usan el UUID y verifican al propietario.
    return "PED-" + secrets.token_hex(5).upper()


def get_by_idempotency(db: Session, user_id: UUID, key: str) -> Order | None:
    stmt = select(Order).where(Order.user_id == user_id, Order.idempotency_key == key)
    return db.scalar(stmt)


def create_order(
    db: Session,
    *,
    user_id: UUID,
    direccion_envio: str,
    lines: list[dict],
    subtotal: Decimal,
    impuesto: Decimal,
    total: Decimal,
    idempotency_key: str,
    request_id: str,
) -> Order:
    order = Order(
        numero_pedido=new_order_number(),
        user_id=user_id,
        estado="PENDIENTE",
        subtotal=subtotal,
        impuesto=impuesto,
        total=total,
        direccion_envio=direccion_envio,
        idempotency_key=idempotency_key,
        request_id=request_id,
    )
    order.items = [OrderItem(**line) for line in lines]
    db.add(order)
    db.flush()
    db.add(
        OrderStatusHistory(
            order_id=order.id,
            estado_anterior=None,
            estado_nuevo="PENDIENTE",
            cambiado_por=user_id,
            request_id=request_id,
        )
    )
    db.commit()
    db.refresh(order)
    return order


def get_order(db: Session, order_id: UUID, *, for_update: bool = False) -> Order | None:
    stmt = select(Order).where(Order.id == order_id)
    if for_update:
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def list_orders(
    db: Session,
    *,
    user_id: UUID | None,
    estado: str | None,
    skip: int,
    limit: int,
) -> list[Order]:
    stmt = select(Order)
    if user_id is not None:
        stmt = stmt.where(Order.user_id == user_id)
    if estado is not None:
        stmt = stmt.where(Order.estado == estado)
    stmt = stmt.order_by(Order.fecha_creacion.desc(), Order.id).offset(skip).limit(limit)
    return list(db.scalars(stmt).all())


def change_status(db: Session, order: Order, nuevo: str, actor_id: UUID, request_id: str) -> Order:
    anterior = order.estado
    order.estado = nuevo
    db.add(
        OrderStatusHistory(
            order_id=order.id,
            estado_anterior=anterior,
            estado_nuevo=nuevo,
            cambiado_por=actor_id,
            request_id=request_id,
        )
    )
    db.commit()
    db.refresh(order)
    return order


def get_history(db: Session, order_id: UUID) -> list[OrderStatusHistory]:
    stmt = (
        select(OrderStatusHistory)
        .where(OrderStatusHistory.order_id == order_id)
        .order_by(OrderStatusHistory.fecha_cambio, OrderStatusHistory.id)
    )
    return list(db.scalars(stmt).all())
