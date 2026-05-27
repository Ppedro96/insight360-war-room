"""Smoke test do OpenCode via OpenRouter HTTP."""
import asyncio
import os
from war_room.config import Config
from war_room.personas import build_personas
from war_room.adapters import invoke_agent


async def main():
    cfg = Config.load()
    os.environ["OPENROUTER_API_KEY"] = cfg.openrouter_key
    personas = build_personas(cfg.openrouter_model)
    opencode = next(p for p in personas if p.key == "opencode")

    print(f"Testando {opencode.name} via {opencode.adapter}")
    print(f"Modelo primário: {opencode.openrouter_model}")
    print(f"Vai cair em fallback se rate-limited...")
    print()

    text, dur, err = await invoke_agent(
        opencode,
        "Diga apenas 'OK pronto' em português.",
    )
    if err:
        print(f"❌ {err}")
    else:
        print(f"✅ {dur:.1f}s")
        print(f"   Resposta: {text[:200]}")


asyncio.run(main())
