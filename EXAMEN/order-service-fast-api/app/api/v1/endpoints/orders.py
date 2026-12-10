"""Endpoints de pedidos.

Controles STRIDE aplicados aquí:
- user_id siempre sale del token validado, nunca del cuerpo (Tampering).
- Precio y totales se calculan en el servidor con datos de Product Service (Tampering).
- Un pedido ajeno responde 404, igual que uno inexistente (Information Disclosure).
- Transiciones de estado validadas por rol (Elevation of Privilege).
- Clave de idempotencia y límite por usuario (Denial of Service).
- Historial de estados y logs con request_id (Repudiation).
"""

import logging
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.clients.product_service import ProductSnapshot
from app.core.config import settings
from app.crud.order import (
    change_status,
    create_order,
    get_by_idempotency,
    get_history,
    get_order,
    list_orders,
)
from app.db.deps import get_db
from app.models.order import Order
from app.schemas.auth import AuthenticatedUser
from app.schemas.order import (
    OrderCreate,
    OrderHistoryRead,
    OrderRead,
    OrderState,
    OrderStatusUpdate,
)
from app.security.dependencies import ROLE_ADMIN, ROLE_CLIENT, is_admin, require_roles

router = APIRouter(prefix="/orders", tags=["Orders"])
audit = logging.getLogger("order-service.audit")

CENT = Decimal("0.01")

# Transiciones permitidas. Un pedido entregado o cancelado ya no cambia.
TRANSITIONS: dict[str, set[str]] = {
    "PENDIENTE": {"PAGADO", "CANCELADO"},
    "PAGADO": {"ENVIADO", "CANCELADO"},
    "ENVIADO": {"ENTREGADO"},
    "ENTREGADO": set(),
    "CANCELADO": set(),
}

def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pedido no encontrado")


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


async def _release_all(request: Request, reserved: list[tuple[int, ProductSnapshot]]) -> None:
    """Compensación: devuelve el stock reservado si el pedido no se registra."""
    product_service = request.app.state.product_service
    for cantidad, snapshot in reserved:
        await product_service.release_stock(snapshot.product_id, cantidad, request.state.request_id)


def _get_visible_order(db: Session, order_id: UUID, user: AuthenticatedUser, request: Request, *, for_update=False) -> Order:
    order = get_order(db, order_id, for_update=for_update)
    if order is None:
        raise _not_found()
    if order.user_id != user.userId and not is_admin(user):
        # Se registra el intento, pero se responde igual que si no existiera
        # para no confirmar la existencia del pedido.
        audit.warning(
            "Acceso denegado a pedido ajeno: user_id=%s order_id=%s request_id=%s",
            user.userId,
            order_id,
            request.state.request_id,
        )
        raise _not_found()
    return order


@router.post("/", response_model=OrderRead, status_code=status.HTTP_201_CREATED)
async def create_order_endpoint(
    payload: OrderCreate,
    request: Request,
    response: Response,
    idempotency_key: str = Header(
        alias="Idempotency-Key",
        min_length=8,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
        description="Identificador único generado por el cliente para evitar pedidos duplicados.",
    ),
    current_user: AuthenticatedUser = Depends(require_roles(ROLE_CLIENT)),
    db: Session = Depends(get_db),
):
    request_id = request.state.request_id

    # 1. Reintento de la misma solicitud: se devuelve el pedido ya creado.
    existing = get_by_idempotency(db, current_user.userId, idempotency_key)
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return existing

    # 2. Límite de pedidos por usuario.
    if not request.app.state.order_limiter.allow(str(current_user.userId)):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Demasiados pedidos en poco tiempo. Intente más tarde.",
        )

    # 3. Reserva atómica de stock en Product Service. Si un producto falla,
    #    se devuelve lo que ya se había reservado.
    product_service = request.app.state.product_service
    reserved: list[tuple[int, ProductSnapshot]] = []
    try:
        for item in payload.items:
            snapshot = await product_service.reserve_stock(item.product_id, item.cantidad, request_id)
            reserved.append((item.cantidad, snapshot))
    except HTTPException:
        await _release_all(request, reserved)
        raise

    # 4. Cálculo de montos en el servidor con el precio vigente al reservar.
    lines = []
    for cantidad, snapshot in reserved:
        precio = _money(snapshot.precio_venta)
        lines.append(
            {
                "product_id": snapshot.product_id,
                "sku": snapshot.sku,
                "nombre_producto": snapshot.nombre,
                "precio_unitario": precio,
                "cantidad": cantidad,
                "subtotal": precio * cantidad,
            }
        )
    subtotal = sum((line["subtotal"] for line in lines), Decimal("0.00"))
    impuesto = _money(subtotal * settings.TAX_RATE)
    total = subtotal + impuesto

    if total > settings.MAX_ORDER_TOTAL:
        await _release_all(request, reserved)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="El total del pedido supera el máximo permitido",
        )

    # 5. Registro del pedido en una transacción.
    try:
        order = create_order(
            db,
            user_id=current_user.userId,
            direccion_envio=payload.direccion_envio,
            lines=lines,
            subtotal=subtotal,
            impuesto=impuesto,
            total=total,
            idempotency_key=idempotency_key,
            request_id=request_id,
        )
    except IntegrityError:
        db.rollback()
        await _release_all(request, reserved)
        # Dos solicitudes simultáneas con la misma clave: gana la primera.
        existing = get_by_idempotency(db, current_user.userId, idempotency_key)
        if existing is not None:
            response.status_code = status.HTTP_200_OK
            return existing
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No se pudo registrar el pedido. Intente nuevamente.",
        )
    except Exception:
        db.rollback()
        await _release_all(request, reserved)
        raise

    audit.info(
        "Pedido creado: order_id=%s numero=%s user_id=%s total=%s request_id=%s",
        order.id,
        order.numero_pedido,
        current_user.userId,
        order.total,
        request_id,
    )
    return order


@router.get("/", response_model=list[OrderRead])
def list_orders_endpoint(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    estado: OrderState | None = Query(None),
    user_id: UUID | None = Query(None, description="Solo para ADMIN. Se ignora para otros roles."),
    current_user: AuthenticatedUser = Depends(require_roles(ROLE_ADMIN, ROLE_CLIENT)),
    db: Session = Depends(get_db),
):
    # Un cliente solo ve sus pedidos: el filtro lo impone el servidor con el
    # usuario del token, sin importar el user_id que envíe.
    owner = user_id if is_admin(current_user) else current_user.userId
    return list_orders(db, user_id=owner, estado=estado, skip=(page - 1) * limit, limit=limit)


@router.get("/{order_id}", response_model=OrderRead)
def get_order_endpoint(
    order_id: UUID,
    request: Request,
    current_user: AuthenticatedUser = Depends(require_roles(ROLE_ADMIN, ROLE_CLIENT)),
    db: Session = Depends(get_db),
):
    return _get_visible_order(db, order_id, current_user, request)


@router.get("/{order_id}/history", response_model=list[OrderHistoryRead])
def get_order_history_endpoint(
    order_id: UUID,
    request: Request,
    current_user: AuthenticatedUser = Depends(require_roles(ROLE_ADMIN, ROLE_CLIENT)),
    db: Session = Depends(get_db),
):
    _get_visible_order(db, order_id, current_user, request)
    return get_history(db, order_id)


@router.patch("/{order_id}/status", response_model=OrderRead)
async def update_order_status_endpoint(
    order_id: UUID,
    payload: OrderStatusUpdate,
    request: Request,
    current_user: AuthenticatedUser = Depends(require_roles(ROLE_ADMIN, ROLE_CLIENT)),
    db: Session = Depends(get_db),
):
    request_id = request.state.request_id
    # Bloquea la fila para que dos cambios simultáneos no se crucen.
    order = _get_visible_order(db, order_id, current_user, request, for_update=True)
    nuevo = payload.estado

    # Un cliente solo puede cancelar su propio pedido mientras está pendiente.
    if not is_admin(current_user) and not (order.estado == "PENDIENTE" and nuevo == "CANCELADO"):
        db.rollback()
        audit.warning(
            "Cambio de estado no autorizado: user_id=%s order_id=%s %s->%s request_id=%s",
            current_user.userId,
            order_id,
            order.estado,
            nuevo,
            request_id,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tiene permiso para realizar este cambio de estado",
        )

    if nuevo not in TRANSITIONS[order.estado]:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"No se permite cambiar un pedido de {order.estado} a {nuevo}",
        )

    # Al cancelar se devuelve el stock antes de confirmar el cambio.
    if nuevo == "CANCELADO":
        product_service = request.app.state.product_service
        for item in order.items:
            if not await product_service.release_stock(item.product_id, item.cantidad, request_id):
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="No se pudo devolver el stock. Intente nuevamente.",
                )

    anterior = order.estado
    try:
        order = change_status(db, order, nuevo, current_user.userId, request_id)
    except StaleDataError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El pedido fue modificado por otra operación. Intente nuevamente.",
        )

    audit.info(
        "Estado de pedido cambiado: order_id=%s %s->%s por user_id=%s request_id=%s",
        order.id,
        anterior,
        nuevo,
        current_user.userId,
        request_id,
    )
    return order
