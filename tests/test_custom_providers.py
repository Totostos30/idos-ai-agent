"""Custom OpenAI- and Anthropic-compatible providers: validation, payload conversion and routing."""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TMP = pathlib.Path(tempfile.mkdtemp(prefix="idos-custom-"))
os.environ["IDOS_HOME"] = str(TMP)
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from core import anthropic, config, providers, vision  # noqa: E402
from core import router as R  # noqa: E402
from core.keystore import KeyStore  # noqa: E402

OPENAI_KEY = "sk-gateway-test-0001"
CLAUDE_KEY = "sk-claude-test-0002"
SERVER = None
BASE = ""


class Fake:
    seen: list = []
    models: list = [{"id": "model-b"}, {"id": "model-a"}]


def sse(events: list[dict]) -> bytes:
    return "".join("data: " + json.dumps(e, ensure_ascii=False) + "\n\n" for e in events).encode()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        Fake.seen.append({"method": "GET", "path": self.path,
                          "key": self.headers.get("x-api-key") or self.headers.get("Authorization")})
        if self.path.endswith("/balance"):
            self._send(200, json.dumps({"balance": 12345}).encode(), "application/json")
            return
        self._send(200, json.dumps({"data": Fake.models}).encode(), "application/json")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.loads(raw or b"{}")
        Fake.seen.append({"method": "POST", "path": self.path, "body": body,
                          "key": self.headers.get("x-api-key"),
                          "auth": self.headers.get("Authorization"),
                          "version": self.headers.get("anthropic-version")})
        if self.path.endswith("/messages"):
            if body.get("stream"):
                events = [
                    {"type": "message_start", "message": {"model": "claude-test", "usage": {"input_tokens": 11}}},
                    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "При"}},
                    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "вет"}},
                    {"type": "content_block_stop", "index": 0},
                    {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 5}},
                    {"type": "message_stop"},
                ]
                self._send(200, sse(events), "text/event-stream")
            else:
                payload = {"model": "claude-test", "stop_reason": "end_turn", "content": [{"type": "text", "text": "Привет"}],
                           "usage": {"input_tokens": 7, "output_tokens": 3}}
                self._send(200, json.dumps(payload).encode(), "application/json")
            return
        events = [{"model": "model-a", "choices": [{"delta": {"content": "Привет"}}]},
                  {"model": "model-a", "choices": [{"delta": {"content": "!"}}]},
                  {"model": "model-a", "choices": [{"delta": {}, "finish_reason": "stop"}],
                   "usage": {"prompt_tokens": 7, "completion_tokens": 5, "total_tokens": 12}}]
        self._send(200, sse(events) + b"data: [DONE]\n\n", "text/event-stream")


def setUpModule():
    global SERVER, BASE
    SERVER = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=SERVER.serve_forever, daemon=True).start()
    BASE = f"http://127.0.0.1:{SERVER.server_address[1]}"


def tearDownModule():
    if SERVER is not None:
        SERVER.shutdown()
        SERVER.server_close()


class CustomProviderConfigTest(unittest.TestCase):
    def test_normalizes_openai_provider(self):
        info = providers.custom_provider("gateway", {
            "name": "Шлюз", "base": "https://gw.example/v1/", "models": ["m1"], "vision": ["m2"],
            "headers": {"X-Org": "idos"}, "params": {"temperature": 0.2},
            "model_params": {"m1": {"top_p": 0.9}}, "input_budget": 100000})
        self.assertEqual(info["base"], "https://gw.example/v1")
        self.assertEqual(info["kind"], "openai")
        self.assertEqual(info["chat_path"], "/chat/completions")
        self.assertEqual(info["models"], ["m1", "m2"])          # зрение добавляется в список
        self.assertEqual(info["auth"]["header"], "Authorization")
        self.assertEqual(info["auth"]["prefix"], "Bearer ")
        self.assertTrue(info["custom"])

    def test_network_and_image_settings_are_validated(self):
        info = providers.custom_provider("gateway", {
            "base": "https://gw.example/v1", "proxy": "http://127.0.0.1:8080", "timeout_s": 12,
            "retry": 2, "retry_delay_s": 0.5, "image_max_side": 1024, "image_max_mb": 2.5,
            "balance_path": "/balance"})
        self.assertEqual((info["proxy"], info["timeout_s"], info["retry"]), ("http://127.0.0.1:8080", 12.0, 2))
        self.assertEqual((info["image_max_side"], info["image_max_mb"]), (1024, 2.5))
        self.assertEqual(info["balance_path"], "/balance")
        for bad in ({"proxy": "socks5://host:1"}, {"timeout_s": 301}, {"retry": 11},
                    {"retry_delay_s": -1}, {"image_max_side": 9000}, {"image_max_mb": 101},
                    {"balance_path": "balance"}):
            with self.assertRaises(ValueError):
                providers.custom_provider("gateway", {"base": "https://gw.example/v1", **bad})

    def test_prices_are_validated(self):
        info = providers.custom_provider("gateway", {
            "base": "https://gw.example/v1", "price_in": 0.5, "price_out": 1.5,
            "models": [{"id": "m1", "price_in": 0.1, "price_out": 0}]})
        self.assertEqual((info["price_in"], info["price_out"]), (0.5, 1.5))
        self.assertEqual((info["model_info"]["m1"]["price_in"], info["model_info"]["m1"]["price_out"]), (0.1, 0.0))
        for bad in ({"price_in": -1}, {"price_out": "abc"}, {"models": [{"id": "m", "price_in": 1e9}]}):
            with self.assertRaises(ValueError):
                providers.custom_provider("gateway", {"base": "https://gw.example/v1", **bad})

    def test_model_cache_is_validated(self):
        info = providers.custom_provider("gateway", {"base": "https://gw.example/v1",
                                                     "model_cache": ["m1", "m2"], "models_updated_at": 123})
        self.assertEqual(info["model_cache"], ["m1", "m2"])
        self.assertEqual(info["models_updated_at"], 123.0)
        with self.assertRaises(ValueError):
            providers.custom_provider("gateway", {"base": "https://gw.example/v1", "model_cache": ["bad id"]})
        with self.assertRaises(ValueError):
            providers.custom_provider("gateway", {"base": "https://gw.example/v1", "models_updated_at": -1})

    def test_normalizes_anthropic_provider(self):
        info = providers.custom_provider("claude-gw", {"kind": "anthropic-messages", "base": "https://gw.example",
                                                       "models": ["claude-x"]})
        self.assertEqual(info["kind"], "anthropic")
        self.assertEqual(info["chat_path"], "/messages")
        self.assertEqual(info["auth"]["header"], "x-api-key")
        self.assertEqual(info["auth"]["prefix"], "")

    def test_model_objects_and_reasoning(self):
        info = providers.custom_provider("gw", {
            "base": "https://gw.example/v1",
            "models": [{"id": "m1", "name": "Умная", "context": 128000, "max_output": 8000,
                        "vision": True, "reasoning": "high"},
                       {"id": "m2", "reasoning": "off"}],
        })
        self.assertEqual(info["models"], ["m1", "m2"])
        self.assertEqual(info["vision"], ["m1"])
        first = info["model_info"]["m1"]
        self.assertEqual((first["context"], first["max_output"], first["reasoning"]), (128000, 8000, "high"))
        self.assertEqual(first["name"], "Умная")
        self.assertEqual(info["model_info"]["m2"]["reasoning"], "none")
        self.assertEqual(info["model_entries"][1], {"id": "m2", "reasoning": "none"})

    def test_auth_defaults_follow_endpoint(self):
        openai = providers.custom_provider("gw", {"base": "https://gw.example/v1"})
        self.assertEqual((openai["auth"]["header"], openai["auth"]["prefix"]), ("Authorization", "Bearer "))
        anthropic = providers.custom_provider("gw", {"kind": "anthropic", "base": "https://gw.example/v1"})
        self.assertEqual((anthropic["auth"]["header"], anthropic["auth"]["prefix"]), ("x-api-key", ""))
        custom = providers.custom_provider("gw", {"base": "https://gw.example/v1", "auth": {"header": "api-key"}})
        self.assertEqual((custom["auth"]["header"], custom["auth"]["prefix"]), ("api-key", ""))
        prefixed = providers.custom_provider("gw", {"base": "https://gw.example/v1", "auth": {"header": "X-Custom"}})
        self.assertEqual(prefixed["auth"]["prefix"], "Bearer ")
        explicit = providers.custom_provider("gw", {"base": "https://gw.example/v1", "auth": {"prefix": "Token "}})
        self.assertEqual((explicit["auth"]["header"], explicit["auth"]["prefix"]), ("Authorization", "Token "))
        # Регрессия: форма когда-то срезала хвостовой пробел и сохраняла "Bearer",
        # из-за чего ключ уходил как "Bearer<key>" и провайдер отвечал 401.
        repaired = providers.custom_provider("gw", {"base": "https://gw.example/v1", "auth": {"prefix": "Bearer"}})
        self.assertEqual(repaired["auth"]["prefix"], "Bearer ")

    def test_name_falls_back_to_id(self):
        info = providers.custom_provider("my-gateway", {"base": "https://gw.example/v1"})
        self.assertEqual(info["name"], "my-gateway")

    def test_model_capacity_and_reasoning_validation(self):
        for models in ([{"id": "m", "reasoning": "extreme"}],
                       [{"id": "m", "context": 0}],
                       [{"id": "m", "max_output": -5}],
                       [{"id": "m"}, {"id": "m"}]):
            with self.assertRaises(ValueError):
                providers.custom_provider("gw", {"base": "https://gw.example/v1", "models": models})

    def test_rejects_bad_configs(self):
        for config in ({"base": "ftp://x"}, {"base": "https://x", "kind": "grpc"},
                       {"base": "https://x", "chat_path": "messages"}, {"base": ""},
                       {"base": "https://x", "models": ["bad model"]},
                       {"base": "https://x", "params": []}):
            with self.assertRaises(ValueError):
                providers.custom_provider("bad", config)
        with self.assertRaises(ValueError):
            providers.custom_provider("Bad ID", {"base": "https://x"})

    def test_skips_invalid_entries(self):
        table = {"ok": {"base": "https://gw.example/v1"}, "broken": {"base": "nope"}}
        self.assertEqual(list(providers.custom_providers(table)), ["ok"])


class AnthropicPayloadTest(unittest.TestCase):
    def test_messages_tools_and_images(self):
        messages = [
            {"role": "system", "content": "Ты Эйдос."},
            {"role": "user", "content": [
                {"type": "text", "text": "что на картинке?"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                {"type": "image_url", "image_url": {"url": "https://example.com/a.jpg"}},
            ]},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": "weather", "arguments": "{\"city\":\"Москва\"}"}}]},
            {"role": "tool", "tool_call_id": "call_1", "content": "12 °C"},
        ]
        tools = [{"type": "function", "function": {"name": "weather", "description": "погода",
                                                   "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}}]
        payload = anthropic.build_payload("claude-x", messages, tools=tools, max_tokens=512, temperature=0.4,
                                          params={"top_p": 0.8}, tool_choice="auto", stream=True)
        self.assertEqual(payload["system"], "Ты Эйдос.")
        self.assertEqual(payload["max_tokens"], 512)
        self.assertEqual(payload["top_p"], 0.8)
        self.assertTrue(payload["stream"])
        user = payload["messages"][0]
        self.assertEqual(user["role"], "user")
        self.assertEqual(user["content"][1]["source"]["type"], "base64")
        self.assertEqual(user["content"][1]["source"]["media_type"], "image/png")
        self.assertEqual(user["content"][2]["source"]["type"], "url")
        assistant = payload["messages"][1]
        self.assertEqual(assistant["content"][0]["type"], "tool_use")
        self.assertEqual(assistant["content"][0]["input"], {"city": "Москва"})
        result = payload["messages"][2]
        self.assertEqual(result["role"], "user")
        self.assertEqual(result["content"][0]["type"], "tool_result")
        self.assertEqual(result["content"][0]["tool_use_id"], "call_1")
        self.assertEqual(payload["tools"][0]["name"], "weather")
        self.assertIn("input_schema", payload["tools"][0])
        self.assertEqual(payload["tool_choice"], {"type": "auto"})

    def test_stream_accumulator(self):
        acc = anthropic.StreamAccumulator()
        self.assertEqual(acc.feed({"type": "message_start", "message": {"model": "m", "usage": {"input_tokens": 10}}}), "")
        acc.feed({"type": "content_block_start", "index": 0, "content_block": {"type": "text"}})
        self.assertEqual(acc.feed({"type": "content_block_delta", "index": 0,
                                   "delta": {"type": "text_delta", "text": "да"}}), "да")
        acc.feed({"type": "content_block_start", "index": 1,
                  "content_block": {"type": "tool_use", "id": "tu_1", "name": "clock"}})
        acc.feed({"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta",
                                                                       "partial_json": "{\"seconds\":"}})
        acc.feed({"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta",
                                                                       "partial_json": "60}"}})
        acc.feed({"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 4}})
        done = acc.result()
        self.assertEqual(done.text, "да")
        self.assertEqual(done.finish_reason, "tool_calls")
        self.assertEqual(done.tool_calls[0]["name"], "clock")
        self.assertEqual(done.tool_calls[0]["arguments"], "{\"seconds\":60}")
        self.assertEqual(done.usage["total_tokens"], 14)

    def test_parse_response(self):
        done = anthropic.parse_response({"model": "m", "stop_reason": "end_turn",
                                         "content": [{"type": "text", "text": "готово"}],
                                         "usage": {"input_tokens": 2, "output_tokens": 3}})
        self.assertEqual(done.text, "готово")
        self.assertEqual(done.finish_reason, "stop")
        self.assertEqual(done.usage["total_tokens"], 5)


class CustomRouterTest(unittest.TestCase):
    counter = 0

    def setUp(self):
        CustomRouterTest.counter += 1
        base = TMP / f"case{CustomRouterTest.counter}"
        base.mkdir()
        self.settings = config.Settings(base / "settings.json")
        self.settings.set("models.max_wait_seconds", 3)
        self.settings.set("models.timeout", 20)
        self.settings.set("models.custom_providers", {
            "gateway": {"name": "Шлюз", "kind": "openai", "base": f"{BASE}/openai/v1",
                        "models": ["model-a"], "params": {"temperature": 0.1},
                        "model_params": {"model-a": {"top_p": 0.5}}},
            "claudegw": {"name": "Claude GW", "kind": "anthropic", "base": f"{BASE}/anthropic/v1",
                         "models": ["claude-x"], "input_budget": 64000},
        })
        Fake.models = [{"id": "model-b"}, {"id": "model-a"}]
        self.keys = KeyStore(base / "keys.json", base / "none.env", environ={})
        self.keys.add("gateway", OPENAI_KEY, extra=("gateway",))
        self.keys.add("claudegw", CLAUDE_KEY, extra=("claudegw",))
        self.router = R.Router(self.settings, self.keys, emit=lambda *args: None, state_file=base / "state.json")
        Fake.seen = []

    def chat(self, **kwargs):
        return asyncio.run(self.router.chat([{"role": "user", "content": "привет"}], stream=True, **kwargs))

    def test_registry_and_keys(self):
        self.assertTrue(self.router.has_provider("gateway"))
        public = self.router.providers()["gateway"]
        self.assertTrue(public["custom"])
        self.assertEqual(public["kind"], "openai")
        self.assertEqual(public["base"], f"{BASE}/openai/v1")
        self.assertTrue(public["has_key"])
        self.assertEqual(self.router.chain_for(), [])
        self.settings.set("models.active", "gateway:model-a")
        self.assertEqual(self.router.chain_for(), ["gateway:model-a"])
        self.assertEqual(self.router.default_model("gateway"), "model-a")

    def test_openai_stream_and_params(self):
        self.settings.set("models.active", "gateway:model-a")
        done = self.chat()
        self.assertEqual(done.text, "Привет!")
        self.assertEqual(done.provider, "gateway")
        seen = Fake.seen[-1]
        self.assertEqual(seen["path"], "/openai/v1/chat/completions")
        self.assertEqual(seen["auth"], "Bearer " + OPENAI_KEY)
        self.assertEqual(seen["body"]["model"], "model-a")
        self.assertEqual(seen["body"]["temperature"], 0.1)
        self.assertEqual(seen["body"]["top_p"], 0.5)

    def test_anthropic_stream_headers_and_payload(self):
        self.settings.set("models.active", "claudegw:claude-x")
        done = self.chat(tools=[{"type": "function", "function": {"name": "clock", "parameters": {"type": "object"}}}])
        self.assertEqual(done.text, "Привет")
        self.assertEqual(done.finish_reason, "stop")
        seen = Fake.seen[-1]
        self.assertEqual(seen["path"], "/anthropic/v1/messages")
        self.assertEqual(seen["key"], CLAUDE_KEY)
        self.assertIsNone(seen["auth"])
        self.assertEqual(seen["version"], "2023-06-01")
        self.assertEqual(seen["body"]["max_tokens"], 1200)
        self.assertEqual(seen["body"]["tools"][0]["name"], "clock")

    def test_anthropic_non_stream(self):
        self.settings.set("models.active", "claudegw:claude-x")
        done = asyncio.run(self.router.chat([{"role": "user", "content": "привет"}], stream=False))
        self.assertEqual(done.text, "Привет")
        self.assertEqual(done.finish_reason, "stop")
        self.assertEqual(done.usage["total_tokens"], 10)
        self.assertEqual(Fake.seen[-1]["path"], "/anthropic/v1/messages")

    def test_reasoning_and_output_cap(self):
        self.settings.set("models.custom_providers", {
            "gateway": {"name": "Шлюз", "base": f"{BASE}/openai/v1",
                        "models": [{"id": "model-a", "reasoning": "high", "max_output": 100}]},
        })
        self.settings.set("models.active", "gateway:model-a")
        self.chat()
        body = Fake.seen[-1]["body"]
        self.assertEqual(body["max_tokens"], 100)
        self.assertEqual(body["reasoning_effort"], "high")

    def test_anthropic_reasoning_budget(self):
        self.settings.set("models.custom_providers", {
            "claudegw": {"name": "Claude GW", "kind": "anthropic", "base": f"{BASE}/anthropic/v1",
                         "models": [{"id": "claude-x", "reasoning": "high", "max_output": 20000}]},
        })
        self.settings.set("models.active", "claudegw:claude-x")
        self.chat()
        body = Fake.seen[-1]["body"]
        self.assertEqual(body["thinking"], {"type": "enabled", "budget_tokens": 8192})
        self.assertGreaterEqual(body["max_tokens"], 9216)

    def test_models_endpoint(self):
        names = asyncio.run(self.router.list_models("gateway"))
        self.assertEqual(names, ["model-a", "model-b"])
        self.assertEqual(Fake.seen[-1]["path"], "/openai/v1/models")
        self.assertEqual(Fake.seen[-1]["key"], "Bearer " + OPENAI_KEY)

    def test_provider_timeout_and_network_retry(self):
        self.settings.set("models.custom_providers", {"gateway": {
            "name": "Шлюз", "base": f"{BASE}/openai/v1", "models": ["model-a"],
            "timeout_s": 12, "retry": 1, "retry_delay_s": 0}})
        self.settings.set("models.active", "gateway:model-a")
        self.assertEqual(self.router._timeout("gateway"), 12.0)
        self.assertEqual(self.router._timeout(), 20.0)  # models.timeout из setUp
        calls = []

        async def fake(url, payload=None, headers=None, method=None, timeout=60.0, proxy=""):
            calls.append({"timeout": timeout, "proxy": proxy})
            if len(calls) == 1:
                raise R.llm.NetworkError("временный сбой")
            return ({"model": "model-a", "choices": [{"message": {"content": "после повтора"},
                                                       "finish_reason": "stop"}]}, {})

        with unittest.mock.patch.object(R.llm, "request_json_async", fake):
            done = asyncio.run(self.router.chat([{"role": "user", "content": "привет"}], stream=False))
        self.assertEqual(done.text, "после повтора")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["timeout"], 12.0)

    def test_vision_provider_image_limits(self):
        class Limiter:
            class Router:
                settings = {"models.vision": "gw:model-v"}
                @staticmethod
                def chain_for(purpose):
                    return ["gw:model-v"]
                @staticmethod
                def _info(provider):
                    return {"image_max_side": 640, "image_max_mb": 1.5}
            router = Router()

        self.assertEqual(vision._provider_limits(Limiter()), (640, 1.5))

    def test_usage_cost_model_prices(self):
        self.settings.set("models.custom_providers", {"gateway": {
            "name": "Шлюз", "base": f"{BASE}/openai/v1", "price_in": 2, "price_out": 3,
            "models": [{"id": "model-a", "price_in": 0.5, "price_out": 1.0}]}})
        self.settings.set("models.active", "gateway:model-a")
        self.chat()
        bucket = self.router.status()["accounts"][0]["buckets"]["model-a"]
        self.assertEqual((bucket["prompt_today"], bucket["completion_today"]), (7, 5))
        self.assertAlmostEqual(bucket["cost_today"], 0.0085, places=6)
        usage = self.router.status()["usage"]["gateway"]
        self.assertEqual(usage["tokens_today"], 12)
        self.assertAlmostEqual(usage["cost_today"], 0.0085, places=6)

    def test_usage_cost_provider_fallback(self):
        self.settings.set("models.custom_providers", {"gateway": {
            "name": "Шлюз", "base": f"{BASE}/openai/v1", "price_in": 2, "price_out": 3,
            "models": [{"id": "model-a"}]}})
        self.settings.set("models.active", "gateway:model-a")
        self.chat()
        bucket = self.router.status()["accounts"][0]["buckets"]["model-a"]
        self.assertAlmostEqual(bucket["cost_today"], 0.029, places=6)

    def test_refresh_models_cache_and_delta(self):
        started = time.time()
        result = asyncio.run(self.router.refresh_models("gateway"))
        self.assertEqual(result["models"], ["model-a", "model-b"])
        self.assertEqual(result["added"], ["model-b"])
        self.assertEqual(result["missing"], [])
        self.assertGreaterEqual(result["updated_at"], started)
        raw = self.settings.get("models.custom_providers")["gateway"]
        self.assertEqual(raw["model_cache"], ["model-a", "model-b"])
        self.assertGreaterEqual(raw["models_updated_at"], started)
        public = self.router.providers()["gateway"]
        self.assertEqual(public["cached_models"], 2)
        # The provider dropped a model: configured rows are untouched, the cache and delta report it.
        Fake.models = [{"id": "model-b"}]
        again = asyncio.run(self.router.refresh_models("gateway"))
        self.assertEqual(again["added"], ["model-b"])
        self.assertEqual(again["missing"], ["model-a"])
        self.assertEqual(self.router.providers()["gateway"]["cached_models"], 1)
        self.assertEqual(self.settings.get("models.custom_providers")["gateway"]["models"], ["model-a"])

    def test_balance_endpoint_and_last_used(self):
        self.settings.set("models.custom_providers", {"gateway": {
            "name": "Шлюз", "base": f"{BASE}/openai/v1", "models": ["model-a"], "balance_path": "/balance"}})
        self.settings.set("models.active", "gateway:model-a")
        account = self.router.accounts()[0]
        self.assertEqual(asyncio.run(self.router.balance(account)), 12345)
        self.chat()
        self.assertGreater(self.router.status()["accounts"][0]["last_used_at"], 0)

    def test_probe_detects_model_capabilities(self):
        Fake.models = [
            {"id": "vision-m", "context_length": 128000, "max_output_tokens": 8192,
             "architecture": {"input_modalities": ["text", "image"]}},
            {"id": "plain-m", "context_window": 32000, "top_provider": {"max_completion_tokens": 4096}},
        ]
        info = providers.custom_provider("probe-gw", {"base": f"{BASE}/openai/v1"})
        details = asyncio.run(self.router.probe_provider_details(info, "sk-probe-000000"))
        by_id = {item["id"]: item for item in details}
        self.assertEqual(by_id["vision-m"]["context"], 128000)
        self.assertEqual(by_id["vision-m"]["max_output"], 8192)
        self.assertTrue(by_id["vision-m"]["vision"])
        self.assertEqual(by_id["plain-m"]["context"], 32000)
        self.assertEqual(by_id["plain-m"]["max_output"], 4096)
        self.assertNotIn("vision", by_id["plain-m"])
        self.assertEqual([item["id"] for item in details], ["plain-m", "vision-m"])
        self.assertEqual(asyncio.run(self.router.probe_provider(info, "sk-probe-000000")),
                         ["plain-m", "vision-m"])

    def test_probe_unsaved(self):
        info = providers.custom_provider("newgw", {"base": f"{BASE}/new/v1"})
        names = asyncio.run(self.router.probe_provider(info, "sk-probe-000000"))
        self.assertEqual(names, ["model-a", "model-b"])
        self.assertEqual(Fake.seen[-1]["key"], "Bearer sk-probe-000000")

    def test_budget_uses_custom_context(self):
        self.settings.set("models.active", "claudegw:claude-x")
        self.assertGreaterEqual(self.router.budget_tokens(), 2500)
        self.settings.set("models.active", "gateway:model-a")
        self.assertGreater(self.router.budget_tokens(), 1000)

    def test_catalog_groups_models_by_provider(self):
        catalog = {item["spec"]: item for item in self.router.catalog()}
        self.assertIn("gateway:model-a", catalog)          # своя модель
        self.assertNotIn("groq:openai/gpt-oss-120b", catalog)  # встроенных провайдеров нет
        gateway = catalog["gateway:model-a"]
        self.assertEqual(gateway["provider"], "Шлюз")
        self.assertEqual(gateway["provider_id"], "gateway")
        self.assertTrue(gateway["ready"])
        self.assertTrue(gateway["custom"])
        self.assertNotIn("gateway:model-a:free", catalog)


if __name__ == "__main__":
    unittest.main()
