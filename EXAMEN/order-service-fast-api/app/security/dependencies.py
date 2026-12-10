"""Autenticación y autorización, con el mismo esquema que Product Service.

El token no se valida localmente: se consulta /auth/me en User Service, que
devuelve el usuario y sus roles vigentes. Así, un rol retirado o una cuenta
desactivada pierden acceso de inmediato, aunque el token siga sin expirar.
"""

from collections.abc import Callable

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.clients.user_service import validate_user_token
from app.schemas.auth import AuthenticatedUser

ROLE_ADMIN = "ADMIN"
ROLE_CLIENT = "CLIENTE"

bearer_scheme = HTTPBearer(
    scheme_name="BearerAuth",
    bearerFormat="JWT",
    description="JWT generado por User Service",
    auto_error=False,
)


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
) -> AuthenticatedUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Se requiere un token de acceso",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return await validate_user_token(
        client=request.app.state.user_service_client,
        token=credentials.credentials,
        request_id=request.state.request_id,
    )


def require_roles(*allowed_roles: str) -> Callable:
    allowed = {role.upper() for role in allowed_roles}

    async def role_dependency(
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> AuthenticatedUser:
        if not set(current_user.roles) & allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No posee los roles requeridos para realizar esta operación",
            )
        return current_user

    return role_dependency


def is_admin(user: AuthenticatedUser) -> bool:
    return ROLE_ADMIN in user.roles
