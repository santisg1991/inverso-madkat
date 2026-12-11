"""Configuración por variables de entorno (o archivo .env).

En la nube se pasan como variables del contenedor; en local se siguen
leyendo de un `.env` en la raíz del proyecto, como en la versión anterior.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(_PROJECT_ROOT / ".env")
load_dotenv()


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(
            f"Falta la variable de entorno '{name}'. Copia .env.example a .env y complétala."
        )
    return value


# --- Base de datos -----------------------------------------------------------
SQLSERVER_HOST = _require("SQLSERVER_HOST")
SQLSERVER_PORT = int(os.environ.get("SQLSERVER_PORT", "1433"))
SQLSERVER_USER = _require("SQLSERVER_USER")
SQLSERVER_PASSWORD = _require("SQLSERVER_PASSWORD")
SQLSERVER_DATABASE = _require("SQLSERVER_DATABASE")
SQLSERVER_MAX_ROWS = int(os.environ.get("SQLSERVER_MAX_ROWS", "200"))
SQLSERVER_QUERY_TIMEOUT = int(os.environ.get("SQLSERVER_QUERY_TIMEOUT", "60"))

# --- Modo de acceso ----------------------------------------------------------
# "readonly" (por defecto): solo consultas SELECT.
# "admin": además expone execute_sql, que puede modificar la base (DML/DDL/EXEC).
#          Úsalo con una cuenta con permisos de escritura.
MCP_ACCESS_MODE = os.environ.get("MCP_ACCESS_MODE", "readonly").strip().lower()
# Tabla donde se registra cada cambio confirmado por execute_sql (en la misma
# transacción). Vacío = no auditar.
MCP_AUDIT_TABLE = os.environ.get("MCP_AUDIT_TABLE", "dbo.Auditoria_Cambios_Manuales").strip()

# --- Transporte MCP ----------------------------------------------------------
# "stdio" (local, como antes) o "http" (servidor remoto, Streamable HTTP).
MCP_TRANSPORT = os.environ.get("MCP_TRANSPORT", "stdio").strip().lower()
MCP_HOST = os.environ.get("MCP_HOST", "0.0.0.0")
MCP_PORT = int(os.environ.get("PORT", os.environ.get("MCP_PORT", "8000")))

# Token obligatorio en modo http. Se acepta como cabecera
# "Authorization: Bearer <token>" o como prefijo de ruta: /<token>/mcp
MCP_AUTH_TOKEN = os.environ.get("MCP_AUTH_TOKEN", "").strip()
