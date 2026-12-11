"""Modo admin: execute_sql con una conexión simulada (sin SQL Server)."""
import asyncio
from contextlib import contextmanager

import pytest

from inverso_mcp_server import config, server


class FakeCursor:
    def __init__(self, log):
        self.log = log
        self.description = None
        self.rowcount = 0
        self._sets = []

    def execute(self, sql, params=None):
        self.log.append(("execute", sql, params))
        if sql.startswith("INSERT INTO dbo.Auditoria"):
            return
        # Simula: un UPDATE de 3 filas seguido de un SELECT
        self._sets = [(None, 3, []), ((("id",),), -1, [(1,), (2,)])]
        self._load()

    def _load(self):
        desc, rc, rows = self._sets.pop(0)
        self.description, self.rowcount, self._rows = desc, rc, rows

    def fetchmany(self, n):
        return self._rows[:n]

    def nextset(self):
        if self._sets:
            self._load()
            return True
        return None


class FakeConn:
    def __init__(self, log):
        self.log = log

    def cursor(self):
        return FakeCursor(self.log)

    def commit(self):
        self.log.append(("commit",))

    def rollback(self):
        self.log.append(("rollback",))


@pytest.fixture()
def log(monkeypatch):
    entries = []

    @contextmanager
    def fake_conn():
        yield FakeConn(entries)

    monkeypatch.setattr(server, "get_connection", fake_conn)
    return entries


def run(**kw):
    return asyncio.run(server.execute_sql(**kw))


def test_simulation_rolls_back(log):
    r = run(sql="UPDATE t SET a=1; SELECT id FROM t", descripcion="prueba")
    assert r["modo"] == "simulacion" and r["filas_afectadas"] == 3
    assert r["resultados"][0]["rows"] == [{"id": 1}, {"id": 2}]
    assert ("commit",) not in log and ("rollback",) in log


def test_confirm_commits_and_audits(log):
    r = run(sql="UPDATE t SET a=1; SELECT id FROM t", descripcion="prueba", confirmar=True)
    assert r["modo"] == "aplicado"
    assert any(e[0] == "execute" and "Auditoria_Cambios_Manuales" in e[1] for e in log)
    assert ("commit",) in log


def test_requires_description(log):
    with pytest.raises(ValueError):
        run(sql="UPDATE t SET a=1", descripcion="  ")


def test_go_batches_and_tipo(log):
    sql = "UPDATE t SET a=1\nGO\nCREATE OR ALTER PROCEDURE p AS SELECT 1\ngo"
    r = run(sql=sql, descripcion="d", tabla_afectada="t", confirmar=True)
    assert r["lotes"] == 2
    audit = [e for e in log if e[0] == "execute" and "Auditoria" in e[1]][0]
    assert audit[2][0] == "t" and audit[2][1] == "UPDATE/CREATE/ALTER"


def test_bad_audit_table(log, monkeypatch):
    monkeypatch.setattr(config, "MCP_AUDIT_TABLE", "x; DROP TABLE y")
    with pytest.raises(ValueError):
        run(sql="UPDATE t SET a=1", descripcion="d", confirmar=True)
    assert ("commit",) not in log
