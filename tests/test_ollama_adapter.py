import json
import unittest
from unittest.mock import patch

import httpx

from war_room import adapters
from war_room.adapters import invoke_agent
from war_room.orchestrator import Orchestrator, parse_local_model, parse_mentions
from war_room.personas import Persona, build_personas


class OllamaAdapterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.persona = Persona(
            "local",
            "Local",
            "Local LLM",
            "#7cb342",
            "🖥️",
            [],
            adapter="ollama",
            timeout=30,
            ollama_model="qwen3:14b",
            manual_only=True,
        )

    async def _invoke_with_response(self, response, on_event=None, model=None):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["payload"] = json.loads(request.content)
            return response

        real_async_client = httpx.AsyncClient
        transport = httpx.MockTransport(handler)

        def client_factory(**kwargs):
            return real_async_client(transport=transport, **kwargs)

        with patch.object(adapters.httpx, "AsyncClient", side_effect=client_factory):
            result = await invoke_agent(
                self.persona,
                "prompt local",
                on_event=on_event,
                model=model,
            )
        return result, captured

    async def test_streams_content_and_forces_30b_to_cpu(self):
        response = httpx.Response(
            200,
            content=(
                b'{"message":{"role":"assistant","content":"Ola "},"done":false}\n'
                b'{"message":{"role":"assistant","content":"Pedro"},"done":false}\n'
                b'{"done":true,"done_reason":"stop"}\n'
            ),
        )
        events = []

        async def on_event(event_type, data):
            events.append((event_type, data))

        (text, _duration, error), captured = await self._invoke_with_response(
            response,
            on_event=on_event,
            model="qwen3:30b-a3b",
        )

        self.assertEqual(text, "Ola Pedro")
        self.assertIsNone(error)
        self.assertEqual(captured["url"], "http://127.0.0.1:11434/api/chat")
        self.assertEqual(
            captured["payload"],
            {
                "model": "qwen3:30b-a3b",
                "messages": [{"role": "user", "content": "prompt local"}],
                "stream": True,
                "keep_alive": "5m",
                "options": {"num_gpu": 0},
            },
        )
        self.assertEqual(
            events,
            [
                ("text", {"chunk": "Ola "}),
                ("text", {"chunk": "Pedro"}),
            ],
        )

    async def test_smaller_model_uses_gpu_default_and_unloads_immediately(self):
        response = httpx.Response(
            200,
            content=b'{"message":{"role":"assistant","content":"ok"},"done":true}\n',
        )

        (text, _duration, error), captured = await self._invoke_with_response(response)

        self.assertEqual(text, "ok")
        self.assertIsNone(error)
        self.assertEqual(
            captured["payload"],
            {
                "model": "qwen3:14b",
                "messages": [{"role": "user", "content": "prompt local"}],
                "stream": True,
                "keep_alive": "0",
            },
        )

    async def test_reports_non_success_http_response(self):
        response = httpx.Response(503, text="GPU indisponivel")

        (text, _duration, error), _captured = await self._invoke_with_response(response)

        self.assertEqual(text, "")
        self.assertEqual(error, "HTTP 503: GPU indisponivel")

    async def test_reports_error_embedded_in_stream(self):
        response = httpx.Response(
            200,
            content=(
                b'{"message":{"role":"assistant","content":"parcial"},"done":false}\n'
                b'{"error":"modelo encerrou"}\n'
            ),
        )

        (text, _duration, error), _captured = await self._invoke_with_response(response)

        self.assertEqual(text, "parcial")
        self.assertEqual(error, "Ollama: modelo encerrou")

    async def test_reports_malformed_ndjson(self):
        response = httpx.Response(200, content=b'{nao-json}\n')

        (text, _duration, error), _captured = await self._invoke_with_response(response)

        self.assertEqual(text, "")
        self.assertEqual(error, "NDJSON inválido na linha 1")


class LocalPersonaTests(unittest.TestCase):
    def test_local_persona_is_manual_with_smaller_gpu_default(self):
        personas = {p.key: p for p in build_personas()}

        local = personas["local"]
        self.assertEqual(local.adapter, "ollama")
        self.assertEqual(local.ollama_model, "qwen3:14b")
        self.assertTrue(local.manual_only)
        self.assertFalse(local.enabled)

        local.enabled = True
        orchestrator = Orchestrator(list(personas.values()))
        self.assertNotIn("local", [p.key for p in orchestrator.fan_out_targets()])
        self.assertNotIn("local", parse_mentions("@all revise", list(personas.values())))
        self.assertEqual(
            parse_mentions("@local revise", list(personas.values())),
            ["local"],
        )


class LocalModelParserTests(unittest.TestCase):
    def test_extracts_explicit_model_from_local_call(self):
        self.assertEqual(
            parse_local_model("@local model=qwen3:30b-a3b revise isto"),
            "qwen3:30b-a3b",
        )
        self.assertEqual(
            parse_local_model("@local modelo=qwen2.5-coder:7b gere o patch"),
            "qwen2.5-coder:7b",
        )

    def test_returns_none_without_explicit_model(self):
        self.assertIsNone(parse_local_model("@local revise isto"))


if __name__ == "__main__":
    unittest.main()
