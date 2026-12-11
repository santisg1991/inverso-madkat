import json
import re
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

import anyio
import pymssql
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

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


# --- Modo administración -----------------------------------------------------

_AUDIT_TABLE_RE = re.compile(r"^[\w\[\]]+(\.[\w\[\]]+){0,2}$")


def _collect_result_sets(cursor, limit: int) -> tuple[list[dict[str, Any]], int]:
    """Recorre todos los conjuntos de resultados de un lote T-SQL."""
    result_sets: list[dict[str, Any]] = []
    affected = 0
    while True:
        if cursor.description is not None:
            fetched = cursor.fetchmany(limit + 1)
            result_sets.append(
                {
                    "row_count": min(len(fetched), limit),
                    "truncated": len(fetched) > limit,
                    "rows": _rows_to_dicts(cursor, fetched[:limit]),
                }
            )
        elif cursor.rowcount and cursor.rowcount > 0:
            affected += cursor.rowcount
        if not cursor.nextset():
            break
    return result_sets, affected


_GO_RE = re.compile(r"^\s*GO\s*;?\s*$", re.IGNORECASE | re.MULTILINE)
_TIPO_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|MERGE|TRUNCATE|CREATE|ALTER|DROP|EXEC|EXECUTE)\b", re.IGNORECASE
)


def _split_batches(sql: str) -> list[str]:
    """Separa por líneas 'GO' (como SSMS/sqlcmd); GO no es T-SQL."""
    return [b.strip() for b in _GO_RE.split(sql) if b.strip()]


def _tipo_cambio(sql: str) -> str:
    found = []
    for m in _TIPO_RE.finditer(sql_guard_skeleton(sql)):
        word = m.group(1).upper()
        word = "EXEC" if word == "EXECUTE" else word
        if word not in found:
            found.append(word)
    return ("/".join(found) or "SQL")[:20]


def sql_guard_skeleton(sql: str) -> str:
    from .sql_guard import _STRIP_RE

    return _STRIP_RE.sub(" ", sql)


def _execute_sql_sync(
    sql: str, descripcion: str, tabla_afectada: str, confirmar: bool, limit: int
) -> dict[str, Any]:
    batches = _split_batches(sql)
    if not batches:
        raise ValueError("La sentencia está vacía.")
    audit = config.MCP_AUDIT_TABLE
    if confirmar and audit and not _AUDIT_TABLE_RE.match(audit):
        raise ValueError(f"MCP_AUDIT_TABLE no es un nombre de tabla válido: {audit!r}")

    result_sets: list[dict[str, Any]] = []
    affected = 0
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            for batch in batches:
                cursor.execute(batch)
                sets, rows = _collect_result_sets(cursor, limit)
                result_sets.extend(sets)
                affected += rows
            if not confirmar:
                conn.rollback()
                return {
                    "modo": "simulacion",
                    "confirmado": False,
                    "lotes": len(batches),
                    "filas_afectadas": affected,
                    "resultados": result_sets,
                    "nota": "Se ejecutó y se hizo ROLLBACK. Repite con confirmar=true para aplicar.",
                }
            if audit:
                cursor.execute(
                    f"INSERT INTO {audit} (TABLA_AFECTADA, TIPO_CAMBIO, DESCRIPCION, "
                    "FILAS_AFECTADAS, DETALLE_JSON) VALUES (%s, %s, %s, %s, %s)",
                    (
                        tabla_afectada[:100],
                        _tipo_cambio(sql),
                        descripcion[:2000],
                        affected,
                        json.dumps({"sql": sql, "origen": "inverso-mcp"}, ensure_ascii=False),
                    ),
                )
            conn.commit()
        except pymssql.Error as exc:
            conn.rollback()
            raise ValueError(f"Error en SQL Server (se hizo ROLLBACK de todo): {exc}") from exc
    return {
        "modo": "aplicado",
        "confirmado": True,
        "lotes": len(batches),
        "filas_afectadas": affected,
        "auditado_en": audit or None,
        "resultados": result_sets,
    }


async def execute_sql(
    sql: str,
    descripcion: str,
    tabla_afectada: str = "(varias)",
    confirmar: bool = False,
    max_rows: int | None = None,
) -> dict[str, Any]:
    """Ejecuta T-SQL con permisos de administración (INSERT/UPDATE/DELETE/MERGE, DDL,
    CREATE OR ALTER PROCEDURE, EXEC de SPs como sp_calcular_fact_movimientos...).

    Todo corre en UNA transacción:
    - confirmar=false (por defecto): SIMULACIÓN. Se ejecuta, se devuelven filas
      afectadas y resultados, y se hace ROLLBACK. Haz siempre esto primero y
      revisa los conteos antes de aplicar.
    - confirmar=true: se aplica (COMMIT) y se registra en dbo.Auditoria_Cambios_Manuales
      dentro de la misma transacción (si la auditoría falla, no se aplica nada).
    Se admiten varios lotes separados por líneas 'GO'. Si algo falla, ROLLBACK de todo.
    Algunas sentencias no admiten transacción (BACKUP, ALTER DATABASE...) y fallarán.
    Para consultas de solo lectura usa run_query.

    Args:
        sql: T-SQL a ejecutar (puede tener varias sentencias y lotes con GO).
        descripcion: qué se cambia y por qué (queda en la auditoría, máx. 2000 caracteres).
        tabla_afectada: tabla(s) afectadas, para la auditoría (p. ej. 'Fact_Movimientos').
        confirmar: false = simular y deshacer; true = aplicar.
        max_rows: máximo de filas por conjunto de resultados devuelto.
    """
    if not sql or not sql.strip():
        raise ValueError("La sentencia está vacía.")
    if not descripcion or not descripcion.strip():
        raise ValueError("Indica una 'descripcion' del cambio: queda registrada en la auditoría.")
    limit = config.SQLSERVER_MAX_ROWS
    if max_rows is not None:
        limit = max(1, min(max_rows, config.SQLSERVER_MAX_ROWS))
    return await _in_thread(
        _execute_sql_sync,
        sql.strip(),
        descripcion.strip(),
        (tabla_afectada or "(varias)").strip(),
        confirmar,
        limit,
    )


if config.MCP_ACCESS_MODE == "admin":
    mcp.tool(
        annotations=ToolAnnotations(
            title="Ejecutar SQL (escritura)",
            readOnlyHint=False,
            destructiveHint=True,
            idempotentHint=False,
            openWorldHint=False,
        )
    )(execute_sql)
elif config.MCP_ACCESS_MODE != "readonly":
    raise RuntimeError("MCP_ACCESS_MODE debe ser 'readonly' o 'admin'.")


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
