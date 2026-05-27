"""Smoke test: invoca cada CLI com prompt minúsculo."""
import asyncio
from war_room.personas import build_personas
from war_room.adapters import invoke_agent


async def test_one(p):
    print(f"⏱  Testando {p.name} ({p.key})…", flush=True)
    text, dur, err = await invoke_agent(
        p,
        "Responda apenas: OK",
    )
    if err:
        print(f"   ❌ {p.key}: {err[:100]}")
    else:
        snippet = text[:80].replace("\n", " ")
        print(f"   ✅ {p.key}: {dur:.1f}s — '{snippet}…'")


async def main():
    personas = build_personas()
    # testa só 2 leves pra smoke
    quick = [p for p in personas if p.key in ("grok", "antigravity")
             and p.enabled]
    for p in quick:
        try:
            await test_one(p)
        except Exception as e:
            print(f"   💥 {p.key}: {type(e).__name__}: {e}")


asyncio.run(main())
