"""Comprueba los permisos PostgreSQL del proceso de Órdenes."""
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.session import engine


def check_permissions() -> None:
    with engine.connect() as conn:
        assert conn.execute(text("SELECT NOT rolsuper FROM pg_roles WHERE rolname = current_user")).scalar_one()
        assert not conn.execute(text("SELECT has_database_privilege(current_database(), 'TEMP')")).scalar_one()
        assert not conn.execute(text("SELECT has_schema_privilege('public', 'CREATE')")).scalar_one()

        for table in ("orders", "order_items", "order_status_history"):
            for operation in ("SELECT", "INSERT", "DELETE", "TRUNCATE", "UPDATE"):
                allowed = conn.execute(
                    text("SELECT has_table_privilege(:name, :op)"),
                    {"name": table, "op": operation},
                ).scalar_one()
                assert allowed == (operation in {"SELECT", "INSERT"}), (table, operation)

        for column in ("estado", "version", "fecha_actualizacion", "total", "user_id"):
            allowed = conn.execute(
                text("SELECT has_column_privilege('orders', :name, 'UPDATE')"),
                {"name": column},
            ).scalar_one()
            assert allowed == (column in {"estado", "version", "fecha_actualizacion"}), column

        try:
            conn.execute(text("CREATE TABLE public.smoke_orders_permissions (id integer)"))
        except DBAPIError as error:
            if error.orig.sqlstate != "42501":
                raise
        else:
            raise AssertionError("El rol de ejecución aceptó un cambio de esquema")
    print("OK: permisos de órdenes, inmutabilidad y cambio de esquema rechazado.")


if __name__ == "__main__":
    check_permissions()
