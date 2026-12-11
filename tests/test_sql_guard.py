import pytest

from inverso_mcp_server.sql_guard import UnsafeQueryError, ensure_read_only


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT TOP 10 * FROM dbo.Dim_Articulos",
        "select 1;",
        "WITH x AS (SELECT 1 AS a) SELECT a FROM x",
        "SELECT 'DELETE FROM t' AS texto",
        "SELECT [update] FROM dbo.t -- drop table t",
        "SELECT * FROM t /* insert */ WHERE a = 1",
    ],
)
def test_allows_read_only(sql):
    assert ensure_read_only(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "   ;  ",
        "DELETE FROM t",
        "UPDATE t SET a = 1",
        "SELECT * INTO nueva FROM t",
        "SELECT 1; DROP TABLE t",
        "EXEC sp_who",
        "SELECT * FROM OPENROWSET('x','y','z')",
        "WITH x AS (SELECT 1 a) DELETE FROM x",
        "SELECT 1 WAITFOR DELAY '00:00:10'",
        "SELECT * FROM sys.objects WHERE name = xp_cmdshell",
    ],
)
def test_rejects_unsafe(sql):
    with pytest.raises(UnsafeQueryError):
        ensure_read_only(sql)


def test_strips_trailing_semicolon():
    assert ensure_read_only("SELECT 1 ;") == "SELECT 1"
