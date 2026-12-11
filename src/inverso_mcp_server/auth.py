"""Protección por token para el modo HTTP.

Se acepta el token de dos formas, para que sirva con cualquier cliente:

* Cabecera ``Authorization: Bearer <token>`` (Claude Code, scripts, etc.).
* Prefijo en la ruta: ``https://host/<token>/mcp`` (útil en clientes que solo
  permiten pegar una URL, como los conectores personalizados de Claude.ai).
"""

import hmac
import json


class TokenAuthMiddleware:
    def __init__(self, app, token: str, public_paths: set[str] | None = None):
        self.app = app
        self._token = token
        self._public = public_paths or set()

    def _valid(self, candidate: str) -> bool:
        return hmac.compare_digest(candidate.encode(), self._token.encode())

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        path: str = scope.get("path", "")
        if path in self._public:
            return await self.app(scope, receive, send)

        # 1) Token en la ruta: /<token>/mcp -> /mcp
        first, _, rest = path.lstrip("/").partition("/")
        if first and self._valid(first):
            new_path = "/" + rest
            scope = dict(scope)
            scope["path"] = new_path
            raw = scope.get("raw_path")
            if raw:
                scope["raw_path"] = new_path.encode()
            return await self.app(scope, receive, send)

        # 2) Token en la cabecera Authorization
        for name, value in scope.get("headers", []):
            if name == b"authorization":
                parts = value.decode("latin-1").split(" ", 1)
                if len(parts) == 2 and parts[0].lower() == "bearer" and self._valid(parts[1].strip()):
                    return await self.app(scope, receive, send)
                break

        body = json.dumps({"error": "unauthorized"}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"www-authenticate", b"Bearer"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
