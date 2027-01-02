import json
import unittest
from unittest.mock import patch

import httpx

from war_room import adapters
from war_room.personas import build_personas


class ImagePromptTests(unittest.IsolatedAsyncioTestCase):
    async def test_prompt_enviado(self):
        persona = next(p for p in build_personas() if p.key == "grok-imagine")
        pedido = "@grok-imagine mockup dark mode\nMensagem do Pedro: painel"
        motivo = "gerar diagrama"
        prompts = [
            (adapters.build_prompt(persona, "chat", "Pedro via OpenClaw", pedido), pedido.split(" ", 1)[1]),
            (adapters.build_handoff_prompt(persona, "chat", pedido, "Claude", motivo),
             motivo + "\n\n" + pedido),
        ]
        for prompt, esperado in prompts:
            with self.subTest(esperado=esperado):
                enviados = []

                def handler(request):
                    enviados.append(json.loads(request.content)["prompt"])
                    return httpx.Response(400)

                client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
                with patch.dict("os.environ", XAI_API_KEY="teste"), \
                     patch.object(adapters.Path, "mkdir"), \
                     patch.object(adapters.httpx, "AsyncClient", return_value=client):
                    await adapters.invoke_agent(persona, prompt)
                self.assertEqual(enviados, [esperado])
