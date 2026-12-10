"""Autenticación de llamadas internas entre microservicios.

Los endpoints de stock solo deben ser usados por Order Service. Se protegen
con un secreto compartido enviado en la cabecera X-Service-Token, que se
compara en tiempo constante para no filtrar información por temporización.
"""

import hmac

from fastapi import Header, HTTPException, status

from app.core.config import settings


async def require_service_token(
    x_service_token: str | None = Header(default=None, alias="X-Service-Token"),
) -> None:
    expected = settings.INTERNAL_SERVICE_TOKEN

    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Comunicación interna no configurada",
        )

    if x_service_token is None or not hmac.compare_digest(
        x_service_token.encode(), expected.encode()
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Servicio no autorizado",
        )
