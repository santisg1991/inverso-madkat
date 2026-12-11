from contextlib import contextmanager
from typing import Iterator

import pymssql

from . import config


@contextmanager
def get_connection() -> Iterator[pymssql.Connection]:
    conn = pymssql.connect(
        server=config.SQLSERVER_HOST,
        port=config.SQLSERVER_PORT,
        user=config.SQLSERVER_USER,
        password=config.SQLSERVER_PASSWORD,
        database=config.SQLSERVER_DATABASE,
        login_timeout=15,
        timeout=config.SQLSERVER_QUERY_TIMEOUT,
        appname="inverso-mcp",
    )
    try:
        yield conn
    finally:
        # Nunca se hace commit: cualquier cambio accidental se descarta.
        try:
            conn.rollback()
        finally:
            conn.close()
