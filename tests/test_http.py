import pytest
from starlette.testclient import TestClient

from inverso_mcp_server.server import build_http_app

TOKEN = "token-de-prueba"
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}
HEADERS = {"Accept": "application/json, text/event-stream"}


@pytest.fixture(scope="module")
def client():
    with TestClient(build_http_app()) as c:
        yield c


def test_healthz_is_public(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_rejects_without_token(client):
    assert client.post("/mcp", json=INIT, headers=HEADERS).status_code == 401
    assert client.post("/otro-token/mcp", json=INIT, headers=HEADERS).status_code == 401


def test_bearer_header(client):
    r = client.post("/mcp", json=INIT, headers={**HEADERS, "Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200
    assert r.json()["result"]["serverInfo"]["name"] == "inverso-sqlserver"


def test_token_in_path(client):
    r = client.post(f"/{TOKEN}/mcp", json=INIT, headers=HEADERS)
    assert r.status_code == 200


def test_lists_tools(client):
    r = client.post(
        f"/{TOKEN}/mcp",
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        headers=HEADERS,
    )
    names = {t["name"] for t in r.json()["result"]["tools"]}
    assert names == {"list_schemas", "list_tables", "list_views", "describe_table", "run_query"}
