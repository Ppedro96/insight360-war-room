"""Adapters: subprocess (CLI headless) ou HTTP direto (OpenRouter)."""
import asyncio
import json
import os
import re
import time
from pathlib import Path
from typing import Optional, Callable, Awaitable
import httpx
from .modelos import OPENROUTER, ambiente
from war_room.personas import (
    Persona, SYSTEM_PROMPT_TEMPLATE, PERSONA_TRAITS,
    VOTE_PROMPT_TEMPLATE, DEBATE_PROMPT_TEMPLATE, SYNTHESIS_PROMPT,
    FREEFORALL_PROMPT_TEMPLATE, HANDOFF_PROMPT_TEMPLATE,
    MCP_EXEC_PROMPT_TEMPLATE,
)

# Sandbox dir: dir vazio pra CLIs não auto-explorarem nada
# Modo edit: agentes rodam no repo root pra poderem ver/editar código.
# Antes era sandbox/ vazio. Mudança em v0.8 — Pedro quer agentes podendo
# fazer melhorias direto. Git push é bloqueado via .git/hooks/pre-push.
REPO_CWD = str(Path.home() / "insight360" / "war-room")
SANDBOX_CWD = REPO_CWD  # alias retrocompat
Path(SANDBOX_CWD).mkdir(parents=True, exist_ok=True)


def build_prompt(persona: Persona, recent_chat: str, sender: str,
                  message: str, qdrant_context: str = "") -> str:
    if persona.adapter == "xai_image":
        return re.sub(r"^@grok-imagine\b[\s:,]*", "", message.strip(), flags=re.I)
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
    if persona.adapter == "xai_image":
        return "\n\n".join(filter(None, (handoff_reason.strip(), original_message.strip())))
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
  → use pra buscar/salvar contexto compartilhado
- supabase: list_tables | execute_sql | get_logs | list_migrations
  → projects: <seus-project-refs-supabase>
- notion: notion-search | notion-fetch | notion-create-pages
  → DB de tarefas: <seu-notion-db-id>"""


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


OPENROUTER_FALLBACKS = OPENROUTER

OLLAMA_CHAT_URL = "http://127.0.0.1:11434/api/chat"
OLLAMA_DEFAULT_MODEL = "qwen3:14b"
OLLAMA_CPU_MODEL = "qwen3:30b-a3b"


async def invoke_ollama(
    persona: Persona,
    prompt: str,
    model: Optional[str] = None,
    on_event: Optional[Callable[[str, dict], Awaitable[None]]] = None,
) -> tuple[str, float, Optional[str]]:
    """Invoca o Ollama local e acumula os chunks NDJSON da resposta."""
    selected_model = model or persona.ollama_model or OLLAMA_DEFAULT_MODEL
    payload = {
        "model": selected_model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": True,
        "keep_alive": "5m" if selected_model == OLLAMA_CPU_MODEL else "0",
    }
    if selected_model == OLLAMA_CPU_MODEL:
        payload["options"] = {"num_gpu": 0}

    start = time.monotonic()
    full_text = ""
    try:
        async with httpx.AsyncClient(timeout=persona.timeout) as c:
            async with c.stream("POST", OLLAMA_CHAT_URL, json=payload) as response:
                if response.status_code < 200 or response.status_code >= 300:
                    body = (await response.aread()).decode("utf-8", errors="replace")
                    return (
                        "",
                        time.monotonic() - start,
                        f"HTTP {response.status_code}: {body[:200]}",
                    )

                line_number = 0
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    line_number += 1
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        return (
                            full_text,
                            time.monotonic() - start,
                            f"NDJSON inválido na linha {line_number}",
                        )

                    if not isinstance(event, dict):
                        return (
                            full_text,
                            time.monotonic() - start,
                            f"NDJSON inválido na linha {line_number}",
                        )
                    if "error" in event:
                        detail = event["error"]
                        if isinstance(detail, dict):
                            detail = detail.get("message") or detail
                        return (
                            full_text,
                            time.monotonic() - start,
                            f"Ollama: {detail}",
                        )

                    message = event.get("message") or {}
                    chunk = message.get("content", "") if isinstance(message, dict) else ""
                    if chunk:
                        full_text += chunk
                        if on_event is not None:
                            await on_event("text", {"chunk": chunk})
    except Exception as e:
        return (
            full_text,
            time.monotonic() - start,
            f"Ollama: {type(e).__name__}: {e}",
        )

    return (full_text, time.monotonic() - start, None)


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
                        "HTTP-Referer": "https://github.com/Ppedro96/insight360-war-room",
                        "X-Title": "War Room",
                    },
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.7,
                        "reasoning": {"effort": "high"},
                    },
                )
                d = r.json()
                if "error" in d:
                    last_err = f"{model}: {d['error'].get('message','?')[:80]}"
                    continue
                text = (d["choices"][0]["message"].get("content") or "").strip()
                if not text:
                    last_err = f"{model}: resposta vazia"
                    continue
                persona.ultimo_modelo = d.get("model") or model
                return (text, time.monotonic() - start, None)
            except Exception as e:
                last_err = f"{model}: {type(e).__name__}: {e}"
                continue
    return ("", time.monotonic() - start, last_err or "todos modelos falharam")


async def invoke_xai_image(
    persona: Persona,
    prompt: str,
) -> tuple[str, float, Optional[str]]:
    """Gera imagem via API xAI grok-2-image. Salva PNG em ~/insight360/war-room/output/.
    Retorna path do arquivo gerado como 'texto' da resposta.

    """
    api_key = os.environ.get("XAI_API_KEY")
    if not api_key:
        return ("", 0.0,
                "XAI_API_KEY não definida — adicione no ~/insight360/war-room/.env. "
                "Obter em https://console.x.ai/")

    image_prompt = prompt[:1024]

    output_dir = Path.home() / "insight360" / "war-room" / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    ts = int(time.time())
    fname = f"grok-image-{ts}.png"
    fpath = output_dir / fname

    start = time.monotonic()
    model = persona.openrouter_model or "grok-2-image-1212"
    try:
        async with httpx.AsyncClient(timeout=persona.timeout) as c:
            r = await c.post(
                "https://api.x.ai/v1/images/generations",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "prompt": image_prompt,
                    "n": 1,
                    "response_format": "b64_json",
                },
            )
            if r.status_code != 200:
                return ("", time.monotonic() - start,
                        f"HTTP {r.status_code}: {r.text[:200]}")
            d = r.json()
            if "error" in d:
                return ("", time.monotonic() - start,
                        f"xAI error: {d['error'].get('message','?')[:200]}")

            b64 = d["data"][0].get("b64_json")
            if not b64:
                return ("", time.monotonic() - start,
                        f"sem b64_json no response: {str(d)[:200]}")
            import base64
            fpath.write_bytes(base64.b64decode(b64))

            revised = d["data"][0].get("revised_prompt", image_prompt[:120])
            response_text = (
                f"🖼️ imagem gerada: `{fpath}`\n"
                f"prompt usado: {revised}\n"
                f"abra com: `xdg-open {fpath}` ou veja em ~/insight360/war-room/output/"
            )
            return (response_text, time.monotonic() - start, None)
    except Exception as e:
        return ("", time.monotonic() - start, f"{type(e).__name__}: {e}")


# v0.17: retry automático em erros transient de conexão (socket closed etc).
# Causa: Claude Code CLI / APIs caem com socket hangup intermitente; sem retry
# qualquer soluço de rede virava ERR de primeira (incidente 28/05 23:05-23:08).
TRANSIENT_ERR_PATTERNS = (
    "socket connection was closed", "socket hang up", "connection reset",
    "econnreset", "etimedout", "fetch failed", "overloaded",
    "502", "503", "connection error", "network error",
)


def _is_transient(err: Optional[str]) -> bool:
    return bool(err) and any(p in err.lower() for p in TRANSIENT_ERR_PATTERNS)


# v0.17: buffer do StreamReader no streaming. Default asyncio é 64KB/linha;
# stream-json com tool_result grande (execute_sql, list workflows n8n) estoura
# numa linha só -> ValueError "Separator is found, but chunk is longer than limit".
STREAM_BUFFER_LIMIT = 16 * 1024 * 1024  # 16MB


async def invoke_subprocess(
    persona: Persona,
    prompt: str,
    cwd: Optional[str] = None,
    cmd_override: Optional[list[str]] = None,
) -> tuple[str, float, Optional[str]]:
    """Wrapper com retry transient (v0.17): 3 tentativas, backoff 1.5s->3s.
    Só refaz quando o erro casa TRANSIENT_ERR_PATTERNS; erro real passa direto.
    """
    last: tuple[str, float, Optional[str]] = ("", 0.0, None)
    for attempt in range(3):
        text, dur, err = await _invoke_subprocess_once(
            persona, prompt, cwd=cwd, cmd_override=cmd_override)
        if not _is_transient(err):
            return (text, dur, err)
        last = (text, dur, err)
        if attempt < 2:
            await asyncio.sleep(1.5 * (attempt + 1))
    return last


async def _invoke_subprocess_once(
    persona: Persona,
    prompt: str,
    cwd: Optional[str] = None,
    cmd_override: Optional[list[str]] = None,
) -> tuple[str, float, Optional[str]]:
    """Subprocess CLI headless rodando no repo root (modo edit v0.8+).
    cmd_override: substitui persona.cmd (usado por /exec-mcp).
    """
    env = os.environ.copy()
    if persona.extra_env:
        env.update(persona.extra_env)
    # v0.8: marca env pra .git/hooks/pre-push detectar e bloquear push automático
    env["WAR_ROOM_AGENT_CLI"] = persona.key
    ambiente(env)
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
    """Wrapper com retry transient (v0.17). Só refaz se o erro for transient
    E NADA de texto tiver sido emitido ainda (text == "") — assim nunca
    duplica chunks já escritos na tela. 3 tentativas, backoff 1.5s->3s.
    """
    last: tuple[str, float, Optional[str]] = ("", 0.0, None)
    for attempt in range(3):
        text, dur, err = await _invoke_subprocess_streaming_once(
            persona, prompt, on_event, cwd=cwd, cmd_override=cmd_override)
        if not _is_transient(err) or text:
            return (text, dur, err)
        last = (text, dur, err)
        if attempt < 2:
            await asyncio.sleep(1.5 * (attempt + 1))
    return last


async def _invoke_subprocess_streaming_once(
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
    
    Quando cmd_override é passado, ele substitui persona.cmd_streaming
    (caso típico: /exec-mcp + Claude → cmd_mcp_exec_streaming com auto-approve).
    """
    env = os.environ.copy()
    if persona.extra_env:
        env.update(persona.extra_env)
    # Prioridade: cmd_override > cmd_streaming > cmd
    if cmd_override:
        base_cmd = cmd_override
    elif persona.cmd_streaming:
        base_cmd = persona.cmd_streaming
    else:
        base_cmd = persona.cmd
    cmd = list(base_cmd) + [prompt]
    # v0.8: env var pra hook git pre-push detectar agente
    env["WAR_ROOM_AGENT_CLI"] = persona.key
    ambiente(env)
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
            limit=STREAM_BUFFER_LIMIT,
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

    stderr_ini = bytearray()

    async def read_stderr():
        while chunk := await proc.stderr.read(65536):
            stderr_ini.extend(chunk[:1200 - len(stderr_ini)])

    async def read_ate_sair():
        await read_stream()
        await proc.wait()

    leitor_err = asyncio.create_task(read_stderr())
    try:
        await asyncio.wait_for(read_ate_sair(), timeout=persona.timeout)
        # Um filho do CLI pode herdar o stderr e segurar o pipe aberto: o resultado não espera por ele.
        await asyncio.wait({leitor_err}, timeout=2)
    except asyncio.TimeoutError:
        err = f"timeout {persona.timeout}s"
    except Exception as e:
        err = f"erro stream: {type(e).__name__}: {e}"
    finally:
        leitor_err.cancel()
        await asyncio.gather(leitor_err, return_exceptions=True)
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()

    if not err and proc.returncode:
        err = f"exit {proc.returncode}: {stderr_ini.decode(errors='replace')[:300]}"

    return (full_text, time.monotonic() - start, err)


async def invoke_agent(
    persona: Persona,
    prompt: str,
    cwd: Optional[str] = None,
    extra_env: Optional[dict] = None,
    on_event: Optional[Callable[[str, dict], Awaitable[None]]] = None,
    mcp_exec: bool = False,
    model: Optional[str] = None,
) -> tuple[str, float, Optional[str]]:
    """mcp_exec=True usa persona.cmd_mcp_exec(_streaming) pra auto-approve tool calls.

    Matriz de decisão:
    - mcp_exec=True + stream_tools + on_event + cmd_mcp_exec_streaming  → streaming + auto-approve (Claude)
    - mcp_exec=True + cmd_mcp_exec                                       → não-streaming + auto-approve
    - mcp_exec=False + stream_tools + on_event                           → streaming normal
    - default                                                            → não-streaming normal
    """
    if persona.adapter == "openrouter":
        return await invoke_openrouter(persona, prompt)
    if persona.adapter == "xai_image":
        return await invoke_xai_image(persona, prompt)
    if persona.adapter == "ollama":
        return await invoke_ollama(
            persona, prompt, model=model, on_event=on_event)

    # MCP exec mode com streaming (Claude vê tool calls ao vivo)
    if (mcp_exec and persona.cmd_mcp_exec_streaming
            and persona.stream_tools and on_event is not None):
        return await invoke_subprocess_streaming(
            persona, prompt, on_event, cwd=cwd,
            cmd_override=persona.cmd_mcp_exec_streaming,
        )

    # MCP exec mode sem streaming (Codex/Gemini)
    if mcp_exec and persona.cmd_mcp_exec:
        return await invoke_subprocess(
            persona, prompt, cwd=cwd,
            cmd_override=persona.cmd_mcp_exec,
        )

    # Streaming normal (sem MCP exec)
    if persona.stream_tools and on_event is not None:
        return await invoke_subprocess_streaming(persona, prompt, on_event, cwd=cwd)

    # Default: subprocess simples
    return await invoke_subprocess(persona, prompt, cwd=cwd)
