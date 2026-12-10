"""Crea las tablas de order_db y las reglas de inmutabilidad.

Los triggers se aplican a nivel de base de datos, por lo que se cumplen
incluso si alguien ejecuta SQL directamente o logra una inyección:

- order_status_history: no admite UPDATE ni DELETE (evidencia de auditoría).
- order_items: no admite UPDATE ni DELETE (lo comprado no cambia).
- orders: no admite DELETE (los pedidos se cancelan, no se borran).

Todas las sentencias son texto fijo; no reciben datos de usuarios.
"""

import os

from psycopg import sql
from sqlalchemy import text

from app.core.config import settings

from app.db.session import Base, engine
from app.models import order  # noqa: F401  (registra los modelos)

_PROTECTION_SQL = [
    """
    CREATE OR REPLACE FUNCTION secureshop_block_change() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION 'Operación % no permitida sobre %', TG_OP, TG_TABLE_NAME
            USING ERRCODE = 'insufficient_privilege';
    END;
    $$ LANGUAGE plpgsql
    """,
    "DROP TRIGGER IF EXISTS trg_history_inmutable ON order_status_history",
    """
    CREATE TRIGGER trg_history_inmutable
    BEFORE UPDATE OR DELETE ON order_status_history
    FOR EACH ROW EXECUTE FUNCTION secureshop_block_change()
    """,
    "DROP TRIGGER IF EXISTS trg_items_inmutable ON order_items",
    """
    CREATE TRIGGER trg_items_inmutable
    BEFORE UPDATE OR DELETE ON order_items
    FOR EACH ROW EXECUTE FUNCTION secureshop_block_change()
    """,
    "DROP TRIGGER IF EXISTS trg_orders_sin_borrado ON orders",
    """
    CREATE TRIGGER trg_orders_sin_borrado
    BEFORE DELETE ON orders
    FOR EACH ROW EXECUTE FUNCTION secureshop_block_change()
    """,
]


def grant_runtime_permissions(cursor, name: str, password: str) -> None:
    role = sql.Identifier(name)
    database = sql.Identifier(settings.DB_NAME)
    cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,))
    if cursor.fetchone() is None:
        cursor.execute(sql.SQL("CREATE ROLE {}").format(role))
    cursor.execute(
        sql.SQL(
            "ALTER ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
            "NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD {}"
        ).format(role, sql.Literal(password))
    )
    cursor.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC, {}").format(database, role))
    cursor.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, role))
    cursor.execute(sql.SQL("REVOKE ALL ON SCHEMA public FROM PUBLIC, {}").format(role))
    cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
    cursor.execute(
        sql.SQL(
            "REVOKE ALL ON public.orders, public.order_items, public.order_status_history FROM PUBLIC, {}"
        ).format(role)
    )
    cursor.execute(
        sql.SQL(
            "GRANT SELECT, INSERT ON public.orders, public.order_items, public.order_status_history TO {}"
        ).format(role)
    )
    cursor.execute(
        sql.SQL("GRANT UPDATE (estado, version, fecha_actualizacion) ON public.orders TO {}").format(role)
    )


def init_db(runtime_user: str | None = None, runtime_password: str | None = None) -> None:
    if (runtime_user is not None or runtime_password is not None) and (
        not runtime_user or not runtime_password or runtime_user == settings.DB_USER
    ):
        raise ValueError("DB_RUNTIME_USER y DB_RUNTIME_PASSWORD deben definir un rol aparte")
    with engine.begin() as connection:
        Base.metadata.create_all(bind=connection)
        for statement in _PROTECTION_SQL:
            connection.execute(text(statement))
        if runtime_user and runtime_password:
            with connection.connection.driver_connection.cursor() as cursor:
                grant_runtime_permissions(cursor, runtime_user, runtime_password)


if __name__ == "__main__":
    init_db(os.getenv("DB_RUNTIME_USER"), os.getenv("DB_RUNTIME_PASSWORD"))
