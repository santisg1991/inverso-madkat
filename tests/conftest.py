import os

# Valores de prueba: los tests no se conectan a SQL Server.
os.environ.setdefault("SQLSERVER_HOST", "127.0.0.1")
os.environ.setdefault("SQLSERVER_USER", "test")
os.environ.setdefault("SQLSERVER_PASSWORD", "test")
os.environ.setdefault("SQLSERVER_DATABASE", "inverso")
os.environ.setdefault("MCP_AUTH_TOKEN", "token-de-prueba")
