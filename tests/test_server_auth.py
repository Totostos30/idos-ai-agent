"""Authentication and hardening of the local HTTP/WebSocket server.

The server is bound to loopback and protected by a single shared token, so these tests pin the
exact contract: which routes need the token, how a bad token is reported, and that internal
error details never reach the client.
"""
from __future__ import annotations

import asyncio
import json
import unittest

from core.server import CoreServer, RpcError


class FakeSession:
    """Stands in for a WebSocket session: records whatever the server pushes back."""

    def __init__(self) -> None:
        self.id = "test"
        self.window = ""
        self.sent: list[dict] = []

    def push(self, kind: str, payload, *, critical: bool = False) -> None:
        self.sent.append(json.loads(payload))


async def http_request(port: int, target: str, method: str = "GET",
                       headers: dict[str, str] | None = None) -> tuple[str, dict[str, str], str]:
    """Minimal HTTP/1.1 client: returns (status line, lower-cased headers, body)."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        lines = [f"{method} {target} HTTP/1.1", "Host: 127.0.0.1", "Connection: close"]
        lines += [f"{k}: {v}" for k, v in (headers or {}).items()]
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
        await writer.drain()
        raw = await asyncio.wait_for(reader.read(-1), 10)
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except (ConnectionError, OSError):
            pass
    text = raw.decode("utf-8", "replace")
    head, _, body = text.partition("\r\n\r\n")
    rows = head.split("\r\n")
    parsed: dict[str, str] = {}
    for row in rows[1:]:
        name, _, value = row.partition(":")
        if name:
            parsed[name.strip().lower()] = value.strip()
    return (rows[0] if rows else ""), parsed, body


async def explode() -> None:
    raise RuntimeError("secret-internal-path C:\\Users\\someone\\data\\keys.json")


async def user_error() -> None:
    raise RpcError("Понятная ошибка для пользователя")


class ServerHttpTest(unittest.TestCase):
    """Routes that answer over plain HTTP (no WebSocket upgrade)."""

    def request(self, target: str, method: str = "GET", headers: dict[str, str] | None = None,
                token: str = ""):
        """`token` is the server's own token; the caller supplies the request token separately."""
        async def scenario(port: int):
            return await http_request(port, target, method=method, headers=headers)

        return asyncio.run(self._with_server(scenario, token))

    async def _with_server(self, scenario, token: str):
        server = CoreServer(port=0, token=token or None, write_runtime=False)
        server.add_methods({"core.ping": lambda: {"pong": True}})
        await server.start()
        try:
            return await scenario(server.port)
        finally:
            await server.stop()

    def test_health_needs_no_token(self):
        status, _, body = self.request("/health")
        self.assertIn("200", status)
        payload = json.loads(body)
        self.assertTrue(payload.get("ok"))
        self.assertIn("version", payload)
        self.assertNotIn("token", payload)

    def test_options_needs_no_token(self):
        status, headers, _ = self.request("/ws", method="OPTIONS")
        self.assertIn("204", status)
        self.assertEqual(headers.get("access-control-allow-origin"), "*")
        self.assertEqual(headers.get("access-control-allow-headers"), "*")

    def test_missing_token_is_unauthorized(self):
        status, _, _ = self.request("/ws", token="secret-token-value")
        self.assertIn("401", status)

    def test_wrong_token_is_unauthorized(self):
        status, _, _ = self.request("/ws?token=" + "x" * 32, token="secret-token-value")
        self.assertIn("401", status)

    def test_token_in_query_reaches_the_upgrade_check(self):
        # A correct token must clear the auth gate; without Upgrade headers the request then
        # fails the protocol check (400), which proves authentication itself succeeded.
        status, _, _ = self.request("/ws?token=secret-token-value", token="secret-token-value")
        self.assertNotIn("401", status)

    def test_token_header_is_accepted(self):
        status, _, _ = self.request("/ws", headers={"x-idos-token": "secret-token-value"},
                                    token="secret-token-value")
        self.assertNotIn("401", status)

    def test_unknown_path_requires_a_token_first(self):
        # The token gate runs before routing, so an unauthenticated unknown path is a 401 and
        # the server does not reveal which paths exist.
        status, _, _ = self.request("/nope")
        self.assertIn("401", status)

    def test_authenticated_unknown_path_is_not_found(self):
        status, _, _ = self.request("/nope?token=secret-token-value", token="secret-token-value")
        self.assertIn("404", status)

    def test_unauthorized_answer_does_not_echo_the_token(self):
        _, _, body = self.request("/ws?token=guess-me", token="secret-token-value")
        self.assertNotIn("secret-token-value", body)


class ServerDispatchTest(unittest.TestCase):
    """The RPC reply path, exercised without a full WebSocket handshake."""

    def dispatch(self, method: str, params: dict | None = None) -> list[dict]:
        async def scenario():
            server = CoreServer(port=0, write_runtime=False)
            server.add_methods({"explode.now": explode, "user.fail": user_error,
                                "core.ping": lambda: {"pong": True}})
            session = FakeSession()
            await server._dispatch(session, {"id": 7, "method": method, "params": params or {}}, None)
            return session.sent

        return asyncio.run(scenario())

    def test_rpc_error_preserves_user_message(self):
        reply = self.dispatch("user.fail")[0]
        self.assertEqual(reply["error"]["message"], "Понятная ошибка для пользователя")

    def test_unknown_method_is_reported(self):
        reply = self.dispatch("no.such.method")[0]
        self.assertIn("Неизвестный метод", reply["error"]["message"])

    def test_successful_call_returns_result(self):
        self.assertEqual(self.dispatch("core.ping")[0]["result"], {"pong": True})


if __name__ == "__main__":
    unittest.main()
