"""Smoke test: valida fixes Antigravity/Codex + parsing vote."""
import asyncio, os
from war_room.config import Config
from war_room.personas import build_personas
from war_room.adapters import invoke_agent, SANDBOX_CWD
from war_room.orchestrator import parse_vote


async def test_speed():
    cfg = Config.load()
    if cfg.openrouter_key:
        os.environ["OPENROUTER_API_KEY"] = cfg.openrouter_key
    personas = build_personas(cfg.openrouter_model)
    print(f"sandbox cwd: {SANDBOX_CWD}")
    print()

    # Testa só os 2 que estavam lentos: Antigravity e Codex
    targets = [p for p in personas if p.key in ("antigravity", "codex")]
    for p in targets:
        print(f"⏱  {p.name} ({' '.join(p.cmd)})…", flush=True)
        text, dur, err = await invoke_agent(
            p,
            "Responda apenas: pronto"
        )
        if err:
            print(f"   ❌ {p.key}: {err[:120]}")
        else:
            snip = text[:80].replace("\n", " ")
            print(f"   ✅ {p.key}: {dur:.1f}s — '{snip}'")
        print()


def test_vote_parser():
    cases = [
        ("SIM — porque acho que sim", True),
        ("NÃO — discordo", False),
        ("NAO sem acento", False),
        ("YES — yeah", True),
        ("Não sei...", None),
        ("Talvez sim mas...", None),
        ("", None),
    ]
    print("=== Vote parser ===")
    for txt, exp in cases:
        got = parse_vote(txt)
        ok = "✅" if got == exp else "❌"
        print(f"  {ok} {txt!r:40s} → {got}  (esperado {exp})")


async def main():
    test_vote_parser()
    print()
    await test_speed()


asyncio.run(main())
