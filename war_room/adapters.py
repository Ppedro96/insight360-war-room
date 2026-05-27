"""Adapters: subprocess (CLI headless) ou HTTP direto (OpenRouter)."""
import asyncio
import json
import os
import time
from pathlib import Path
from typing import Optional, Callable, Awaitable
import httpx
from war_room.personas import (
    Persona, SYSTEM_PROMPT_TEMPLATE, PERSONA_TRAITS,
    VOTE_PROMPT_TEMPLATE, DEBATE_PROMPT_TEMPLATE, SYNTHESIS_PROMPT,
    FREEFORALL_PROMPT_TEMPLATE, HANDOFF_PROMPT_TEMPLATE,
    MCP_EXEC_PROMPT_TEMPLATE,
)

# Sandbox dir: dir vazio pra CLIs não auto-explorarem nada
SANDBOX_CWD = str(Path.home() / "insight360" / "war-room" / "sandbox")
Path(SANDBOX_CWD).mkdir(parents=True, exist_ok=True)


def build_prompt(persona: Persona, recent_chat: str, sender: str,
                  message: str, qdrant_context: str = "") -> str:
    return SYSTEM_PROMPT_TEMPLATE.format(
        name=persona.name,
        role=persona.role,
        persona_traits=PERSONA_TRAITS.get(persona.key, ""),
        qdrant_context=qdrant_context or "(sem contexto Qdrant relevante para esta mensagem)",
        recent_chat=recent_chat or "(início da sessão)",
        sender=sender,
        message=message,
    )


def build_freeforall_prompt(persona: Persona, recent_chat: str, sender: str,
                             message: str, qdrant_context: str = "") -> str:
    return FREEFORALL_PROMPT_TEMPLATE.format(
        name=persona.name,
        role=persona.role,
        persona_traits=PERSONA_TRAITS.get(persona.key, ""),
        qdrant_context=qdrant_context or "(sem contexto Qdrant relevante para esta mensagem)",
        recent_chat=recent_chat or "(início da sessão)",
        sender=sender,
        message=message,
    )


def build_handoff_prompt(persona: Persona, recent_chat: str,
                          original_message: str, from_agent: str,
                          handoff_reason: str, qdrant_context: str = "") -> str:
    return HANDOFF_PROMPT_TEMPLATE.format(
        name=persona.name,
        role=persona.role,
        persona_traits=PERSONA_TRAITS.get(persona.key, ""),
        qdrant_context=qdrant_context or "(sem contexto Qdrant relevante)",
        recent_chat=recent_chat or "(início da sessão)",
        from_agent=from_agent,
        handoff_reason=handoff_reason,
        original_message=original_message,
    )


# Lista padrão de MCPs configurados nos CLIs (formato display)
DEFAULT_MCP_LIST = """- qdrant-insight: memoria_buscar(query, top_k) | memoria_salvar(conteudo, projeto, tipo)
  → use pra buscar/salvar contexto da Insight 360
- supabase: list_tables | execute_sql | get_logs | list_migrations
  → projects: your-supabase-ref (IGComment+WPP+SMS), your-supabase-ref-2 (POOL)
- notion: notion-search | notion-fetch | notion-create-pages
  → DB Tarefas Geral: your-notion-db-id"""


def build_mcp_exec_prompt(persona: Persona, recent_chat: str, sender: str,
                           message: str, qdrant_context: str = "",
                           mcp_list: str = DEFAULT_MCP_LIST) -> str:
    return MCP_EXEC_PROMPT_TEMPLATE.format(
        name=persona.name,
        role=persona.role,
        persona_traits=PERSONA_TRAITS.get(persona.key, ""),
        qdrant_context=qdrant_context or "(sem contexto Qdrant relevante)",
        recent_chat=recent_chat or "(início da sessão)",
        sender=sender,
        message=message,
        mcp_list=mcp_list,
    )


def build_vote_prompt(persona: Persona, proposta: str, recent_chat: str) -> str:
    return VOTE_PROMPT_TEMPLATE.format(
        name=persona.name,
        role=persona.role,
        proposta=proposta,
        recent_chat=recent_chat or "(início da sessão)",
    )


def build_debate_prompt(persona: Persona, topic: str, round_n: int,
                        total_rounds: int, round_context: str) -> str:
    return DEBATE_PROMPT_TEMPLATE.format(
        name=persona.name,
        role=persona.role,
        topic=topic,
        round_n=round_n,
        total_rounds=total_rounds,
        round_context=round_context,
    )


def build_synthesis_prompt(topic: str, positions: str) -> str:
    return SYNTHESIS_PROMPT.format(topic=topic, positions=positions)


OPENROUTER_FALLBACKS = [
    "openai/gpt-oss-120b:free",
    "z-ai/glm-4.5-air:free",
    "qwen/qwen3-next-80b-a3b-instruct:free",
    "nvidia/nemotron-3-super-120b-a12b:free",
]


async def invoke_openrouter(
    persona: Persona,
    prompt: str,
) -> tuple[str, float, Optional[str]]:
    api_key = os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        return ("", 0.0, "OPENROUTER_API_KEY não definida")

    primary = persona.openrouter_model or OPENROUTER_FALLBACKS[0]
    models = [primary] + [m for m in OPENROUTER_FALLBACKS if m != primary]

    start = time.monotonic()
    last_err = None
    async with httpx.AsyncClient(timeout=persona.timeout) as c:
        for model in models:
            try:
                r = await c.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                        "HTTP-Referer": "https://example.com",
                        "X-Title": "Insight360 War Room",
                    },
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.7,
                    },
                )
                d = r.json()
                if "error" in d:
                    last_err = f"{model}: {d['error'].get('message','?')[:80]}"
                    continue
                text = d["choices"][0]["message"]["content"].strip()
                return (text, time.monotonic() - start, None)
            except Exception as e:
                last_err = f"{model}: {type(e).__name__}: {e}"
                continue
    return ("", time.monotonic() - start, last_err or "todos modelos falharam")


async def invoke_subprocess(
    persona: Persona,
    prompt: str,
    cwd: Optional[str] = None,
    cmd_override: Optional[list[str]] = None,
) -> tuple[str, float, Optional[str]]:
    """Subprocess CLI headless rodando em sandbox dir vazio.
    cmd_override: substitui persona.cmd (usado por /exec-mcp).
    """
    env = os.environ.copy()
    if persona.extra_env:
        env.update(persona.extra_env)
    cmd = list(cmd_override or persona.cmd) + [prompt]
    start = time.monotonic()
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd or SANDBOX_CWD,
            env=env,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(),
                timeout=persona.timeout,
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return ("", time.monotonic() - start, f"timeout {persona.timeout}s")

        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="replace")[:500]
            return ("", time.monotonic() - start,
                    f"exit {proc.returncode}: {err}")

        text = stdout.decode("utf-8", errors="replace").strip()
        return (text, time.monotonic() - start, None)
    except FileNotFoundError as e:
        return ("", time.monotonic() - start, f"comando não encontrado: {e}")
    except Exception as e:
        return ("", time.monotonic() - start, f"erro: {type(e).__name__}: {e}")


async def invoke_subprocess_streaming(
    persona: Persona,
    prompt: str,
    on_event: Callable[[str, dict], Awaitable[None]],
    cwd: Optional[str] = None,
    cmd_override: Optional[list[str]] = None,
) -> tuple[str, float, Optional[str]]:
    """Roda CLI com --output-format=stream-json e emite eventos por linha.
    Eventos emitidos:
      - ("thinking", {"text": "..."})  — pensamento parcial
      - ("tool_use", {"name": "X", "input": {...}})  — agente chamou tool
      - ("tool_result", {"summary": "..."})  — resultado de tool
      - ("text", {"chunk": "..."})  — chunk de resposta final
    Retorna (texto_final, duracao, erro).
    """
    if cmd_override:
        # /exec-mcp: cmd_override força modo não-streaming pra preservar exit codes
        return await invoke_subprocess(persona, prompt, cwd=cwd, cmd_override=cmd_override)
    env = os.environ.copy()
    if persona.extra_env:
        env.update(persona.extra_env)
    # Usa cmd_streaming se disponível (output-format=stream-json), senão cmd normal
    base_cmd = persona.cmd_streaming if persona.cmd_streaming else persona.cmd
    cmd = list(base_cmd) + [prompt]
    start = time.monotonic()
    full_text = ""
    err: Optional[str] = None

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd or SANDBOX_CWD,
            env=env,
        )
    except FileNotFoundError as e:
        return ("", time.monotonic() - start, f"comando não encontrado: {e}")

    async def read_stream():
        nonlocal full_text
        assert proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            try:
                evt = json.loads(line.decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                continue

            etype = evt.get("type")
            if etype == "assistant":
                msg = evt.get("message", {})
                for c in msg.get("content", []):
                    ct = c.get("type")
                    if ct == "tool_use":
                        await on_event("tool_use", {
                            "name": c.get("name", "?"),
                            "input": c.get("input", {}),
                        })
                    elif ct == "text":
                        chunk = c.get("text", "")
                        if chunk:
                            full_text += chunk
                            await on_event("text", {"chunk": chunk})
                    elif ct == "thinking":
                        # Thinking não emite por padrão (verboso demais)
                        pass
            elif etype == "user":
                # tool_results
                msg = evt.get("message", {})
                for c in msg.get("content", []):
                    if c.get("type") == "tool_result":
                        raw = c.get("content", "")
                        # content pode ser string OU lista de dict {type:text, text:"..."}
                        if isinstance(raw, list):
                            raw = " ".join(
                                (it.get("text", "") if isinstance(it, dict) else str(it))
                                for it in raw
                            )
                        summary = str(raw).replace("\n", " ").strip()[:200]
                        await on_event("tool_result", {"summary": summary})
            elif etype == "result":
                # Resultado final — sobrescreve full_text se presente
                final = evt.get("result", "")
                if final:
                    full_text = final

    try:
        await asyncio.wait_for(read_stream(), timeout=persona.timeout)
        await proc.wait()
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        err = f"timeout {persona.timeout}s"
    except Exception as e:
        err = f"erro stream: {type(e).__name__}: {e}"

    if not err and proc.returncode and proc.returncode != 0:
        stderr_bytes = await proc.stderr.read() if proc.stderr else b""
        err = f"exit {proc.returncode}: {stderr_bytes.decode(errors='replace')[:300]}"

    return (full_text, time.monotonic() - start, err)


async def invoke_agent(
    persona: Persona,
    prompt: str,
    cwd: Optional[str] = None,
    extra_env: Optional[dict] = None,
    on_event: Optional[Callable[[str, dict], Awaitable[None]]] = None,
    mcp_exec: bool = False,
) -> tuple[str, float, Optional[str]]:
    """mcp_exec=True faz usar persona.cmd_mcp_exec (auto-approve tool calls)."""
    if persona.adapter == "openrouter":
        # OpenRouter não tem MCP — em /exec-mcp ele responde "sem MCPs"
        return await invoke_openrouter(persona, prompt)
    cmd_override = persona.cmd_mcp_exec if (mcp_exec and persona.cmd_mcp_exec) else None
    # Streaming só quando: persona suporta E callback foi passado E não tem cmd_override
    if persona.stream_tools and on_event is not None and cmd_override is None:
        return await invoke_subprocess_streaming(persona, prompt, on_event, cwd=cwd)
    return await invoke_subprocess(persona, prompt, cwd=cwd, cmd_override=cmd_override)
