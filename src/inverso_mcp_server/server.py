from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

import anyio
import pymssql
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from . import config
from .db import get_connection
from .sql_guard import ensure_read_only

mcp = FastMCP(
    "inverso-sqlserver",
    instructions=(
        "Acceso de solo lectura a la base SQL Server 'inverso' (producción). "
        "Usa list_schemas/list_tables/list_views/describe_table para explorar y "
        "run_query para consultas SELECT en sintaxis T-SQL (TOP n, GETDATE(), etc.)."
    ),
    host=config.MCP_HOST,
    port=config.MCP_PORT,
    # Sin estado y con respuestas JSON: funciona detrás de cualquier proxy o
    # balanceador y con varias réplicas.
    stateless_http=True,
    json_response=True,
    # El acceso lo protege el token (auth.py); el Host público lo decide el despliegue.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)

_LIST_LIMIT = 500


def _jsonable(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    return value


def _rows_to_dicts(cursor, rows) -> list[dict[str, Any]]:
    columns = [col[0] for col in cursor.description]
    return [dict(zip(columns, (_jsonable(v) for v in row))) for row in rows]


def _fetch_all(sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, params)
        return _rows_to_dicts(cursor, cursor.fetchall())


# pymssql es bloqueante: en modo HTTP cada consulta corre en un hilo aparte
# para no frenar al resto de clientes.
async def _in_thread(fn, *args):
    return await anyio.to_thread.run_sync(fn, *args)


@mcp.tool()
async def list_schemas() -> list[str]:
    """Lista los esquemas de la base 'inverso' que contienen tablas o vistas visibles."""
    rows = await _in_thread(
        _fetch_all,
        "SELECT DISTINCT TABLE_SCHEMA FROM INFORMATION_SCHEMA.TABLES ORDER BY TABLE_SCHEMA",
    )
    return [row["TABLE_SCHEMA"] for row in rows]


@mcp.tool()
async def list_tables(schema: str | None = None) -> list[dict[str, Any]]:
    """Lista las tablas de la base 'inverso'.

    Args:
        schema: esquema a filtrar (opcional; p. ej. 'dbo').
    """
    sql = (
        f"SELECT TOP {_LIST_LIMIT} TABLE_SCHEMA, TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
        "WHERE TABLE_TYPE = 'BASE TABLE'"
    )
    params: tuple = ()
    if schema:
        sql += " AND TABLE_SCHEMA = %s"
        params = (schema,)
    sql += " ORDER BY TABLE_SCHEMA, TABLE_NAME"
    return await _in_thread(_fetch_all, sql, params)


@mcp.tool()
async def list_views(schema: str | None = None) -> list[dict[str, Any]]:
    """Lista las vistas de la base 'inverso'.

    Args:
        schema: esquema a filtrar (opcional; p. ej. 'dbo').
    """
    sql = f"SELECT TOP {_LIST_LIMIT} TABLE_SCHEMA, TABLE_NAME FROM INFORMATION_SCHEMA.VIEWS"
    params: tuple = ()
    if schema:
        sql += " WHERE TABLE_SCHEMA = %s"
        params = (schema,)
    sql += " ORDER BY TABLE_SCHEMA, TABLE_NAME"
    return await _in_thread(_fetch_all, sql, params)


@mcp.tool()
async def describe_table(table_name: str, schema: str | None = None) -> list[dict[str, Any]]:
    """Describe las columnas de una tabla o vista (nombre, tipo, longitud, nulabilidad).

    Args:
        table_name: nombre de la tabla o vista.
        schema: esquema (opcional; p. ej. 'dbo').
    """
    sql = (
        "SELECT COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH, NUMERIC_PRECISION, "
        "NUMERIC_SCALE, IS_NULLABLE, ORDINAL_POSITION "
        "FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = %s"
    )
    params: tuple = (table_name,)
    if schema:
        sql += " AND TABLE_SCHEMA = %s"
        params = (table_name, schema)
    sql += " ORDER BY ORDINAL_POSITION"
    rows = await _in_thread(_fetch_all, sql, params)
    if not rows:
        raise ValueError(
            f"No se encontró la tabla '{table_name}'"
            f"{f' en el esquema {schema}' if schema else ''}, "
            "o el usuario no tiene privilegios sobre ella."
        )
    return rows


def _run_query_sync(safe_sql: str, limit: int) -> dict[str, Any]:
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute(safe_sql)
            if cursor.description is None:
                raise ValueError("La consulta no devolvió un conjunto de resultados.")
            fetched = cursor.fetchmany(limit + 1)
        except pymssql.Error as exc:
            raise ValueError(f"Error ejecutando la consulta en SQL Server: {exc}") from exc
        truncated = len(fetched) > limit
        rows = _rows_to_dicts(cursor, fetched[:limit])
    return {"row_count": len(rows), "truncated": truncated, "rows": rows}


@mcp.tool()
async def run_query(sql: str, max_rows: int | None = None) -> dict[str, Any]:
    """Ejecuta una consulta T-SQL SELECT de solo lectura contra la base 'inverso'.

    Solo se permiten sentencias SELECT/WITH. No se permiten INSERT, UPDATE,
    DELETE, DDL, EXEC, SELECT INTO, ni apilar varias sentencias. Nada se
    confirma (commit) nunca.

    Args:
        sql: la consulta SELECT a ejecutar (sintaxis T-SQL: TOP n, GETDATE(), etc.).
        max_rows: límite de filas a devolver (por defecto el configurado en
            el servidor; nunca se puede superar ese máximo).
    """
    safe_sql = ensure_read_only(sql)

    limit = config.SQLSERVER_MAX_ROWS
    if max_rows is not None:
        limit = max(1, min(max_rows, config.SQLSERVER_MAX_ROWS))

    return await _in_thread(_run_query_sync, safe_sql, limit)


def _check_db() -> None:
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT 1")
        cursor.fetchone()


def build_http_app():
    """App ASGI para el modo remoto: MCP en /mcp, protegido por token, más /healthz."""
    from .auth import TokenAuthMiddleware

    if not config.MCP_AUTH_TOKEN:
        raise RuntimeError(
            "MCP_AUTH_TOKEN es obligatorio en modo http: sin él cualquiera en Internet "
            "podría consultar la base. Genera uno con: "
            "python -c \"import secrets; print(secrets.token_urlsafe(32))\""
        )

    from starlette.responses import JSONResponse
    from starlette.routing import Route

    app = mcp.streamable_http_app()

    async def healthz(request):
        # /healthz       -> el proceso está vivo
        # /healthz?db=1  -> además comprueba que llega a SQL Server (vía ZeroTier)
        if request.query_params.get("db"):
            try:
                await _in_thread(_check_db)
            except Exception as exc:  # noqa: BLE001
                return JSONResponse({"status": "error", "db": str(exc)}, status_code=503)
            return JSONResponse({"status": "ok", "db": "ok"})
        return JSONResponse({"status": "ok"})

    app.router.routes.append(Route("/healthz", healthz, methods=["GET"]))
    return TokenAuthMiddleware(app, config.MCP_AUTH_TOKEN, public_paths={"/healthz"})


def main() -> None:
    if config.MCP_TRANSPORT in ("http", "streamable-http"):
        import uvicorn

        uvicorn.run(
            build_http_app(),
            host=config.MCP_HOST,
            port=config.MCP_PORT,
            proxy_headers=True,
            forwarded_allow_ips="*",
        )
    else:
        mcp.run()


if __name__ == "__main__":
    main()
