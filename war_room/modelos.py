"""Modelo, esforço, timeout e binário de cada IA: fonte única do War Room (15/12/2026).
Vale pro runner (MCP e Telegram/OpenClaw), pra ponte MCP local e pro TUI. Trocar modelo = editar só aqui."""
import asyncio, os, re
from pathlib import Path

_CLIS = Path.home() / ".local/opt/warroom-clis"
def _bin(p, padrao): return str(p) if p.exists() else padrao
# codex e claude: cópia própria, pra atualizar sem derrubar sessões abertas nem mexer no CLI global.
# O claude daqui precisa ser 2.1.358 ou mais novo: os anteriores não reconhecem o Opus 5.6.
# agy: MCP com "disabled": true na config faz o modo -p travar esperando conexão; remover a entrada em vez de desligar
BIN = {k: _bin(_CLIS / "node_modules/.bin" / k, k) for k in ("codex", "claude")}

FLAGS = {
    "claude": ["--model", "claude-opus-5-6", "--effort", "high"],
    "fable": ["--model", "fable", "--effort", "xhigh"],          # só sob demanda
    "codex": ["--model", "gpt-6.2-astra", "-c", "model_reasoning_effort=high"],
    "antigravity": ["--model", "gemini-4-carbon-high"],
    "grok": ["--model", "grok-4.7", "--effort", "high"],
    "cursor": ["--model", "auto"],                                # plano Free: só Auto e Grok
    "copilot": ["--model", "auto"],                               # plano Free: só Auto
}
# Fora da réplica (30/12/2026): em 39 jobs a roda esperava 113 s só pela réplica do Grok, e em 10 conclusões refeitas sem ela
# não apareceu perda clara. Ele responde a primeira rodada em high, e as outras leem e criticam. Pra voltar atrás: set()
SEM_REPLICA = {"grok"}
NOME = {"claude": "Opus 5.6 (high)", "fable": "Fable 5.2 (xhigh)", "codex": "gpt-6.2-astra (high)",
        "antigravity": "Gemini 4 Carbon (high)", "grok": "grok-4.7 (high)", "cursor": "Auto", "copilot": "Auto"}
TIMEOUT = {"claude": 900, "fable": 1800, "codex": 1200, "antigravity": 900, "grok": 900,
           "cursor": 600, "copilot": 600, "opencode": 600}
# OpenRouter só com :free (sem custo). O primeiro é sempre o GLM mais novo; se estiver congestionado, desce a lista.
OPENROUTER = ["~z-ai/glm-latest:free", "nvidia/nemotron-3-ultra-550b-a55b:free",
              "nvidia/nemotron-3.5-super-vl:free", "google/gemma-4-31b-it:free"]
# Roteador: mesmo Opus, esforço baixo e sem ferramentas/MCP, porque só escolhe quem responde.
# --safe-mode: sem CLAUDE.md, plugins e hooks da máquina (mantém o login). Em 29/12/2026 a regra "confira o estado real"
# do AGENTS.md chegava aqui sem ferramenta nenhuma, e a síntese às vezes saía como chamada de Bash escrita em texto.
ROTEADOR = [BIN["claude"], "-p", "--safe-mode", "--output-format", "text", "--no-session-persistence", "--strict-mcp-config",
            "--tools", "", "--model", "claude-opus-5-6", "--effort", "low"]

# Síntese da discussão: Opus com esforço alto, também sem ferramentas (trabalha só com o que as IAs disseram)
SINTETIZADOR = ROTEADOR[:-1] + ["high"]


def aplicar_cmd(key, cmd):
    if not cmd or key not in FLAGS:
        return cmd
    c = [BIN.get(cmd[0], cmd[0])] + list(cmd[1:])
    while "--model" in c:
        i = c.index("--model"); del c[i:i + 2]
    return c[:-1] + FLAGS[key] + c[-1:] if c[-1] == "-p" else c + FLAGS[key]


def aplicar(personas):
    for p in personas:
        for campo in ("cmd", "cmd_streaming", "cmd_mcp_exec", "cmd_mcp_exec_streaming"):
            setattr(p, campo, aplicar_cmd(p.key, getattr(p, campo)))
        p.timeout = TIMEOUT.get(p.key, p.timeout)
    return personas


def exibe(p):
    return getattr(p, "ultimo_modelo", None) or NOME.get(p.key) or p.openrouter_model or p.ollama_model or "?"


def ambiente(env):
    """Via SSH o Antigravity ignora o login da carteira do sistema; sem essas variáveis ele usa o normal."""
    for k in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
        env.pop(k, None)
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    return env


_SEGREDO = [
    re.compile(r"\b(?:xai|sk|sbp|ghp|gho|ghs|github_pat|glpat|nvapi|gsk|tvly|jina|whsec|apify_api)[-_][A-Za-z0-9_\-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{15,}(?:\.[A-Za-z0-9_\-]+)*"),
    re.compile(r"\b[A-Fa-f0-9]{32,}\b"),
]
_CAMPO = re.compile(r"(?i)\b((?:token|api[_-]?key|secret|password|passwd|senha|bearer)(?:[ \t]+\w+){0,4}[ \t]*[=:][ \t]*)[\"']?([^\s\"',;)]{6,})")
def mascara(t):
    """Tira chave/senha do contexto da memória antes de mandar pras IAs (várias são de fora)."""
    for r in _SEGREDO:
        t = r.sub("[oculto]", t or "")
    return _CAMPO.sub(r"\1[oculto]", t)


_LOGIN = {
    "claude": ([BIN["claude"], "auth", "status"], r'"loggedIn":\s*true'),
    "codex": ([BIN["codex"], "login", "status"], r"Logged in"),
    "antigravity": (["agy", "models"], r"gemini-"),
    "grok": (["grok", "models"], r"You are logged in"),
    "cursor": (["cursor-agent", "status"], r"Logged in"),
}
async def login(p):
    """True/False = conferido agora; None = não deu pra conferir."""
    k = "claude" if p.key == "fable" else p.key
    try:
        if k == "copilot":
            t = (Path.home() / ".copilot/config.json").read_text()
            return bool(re.search(r'"loggedInUsers"\s*:\s*\[\s*[{"]', t))
        if k == "opencode":
            import httpx
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.get("https://openrouter.ai/api/v1/key",
                                headers={"Authorization": f"Bearer {os.environ.get('OPENROUTER_API_KEY', '')}"})
            return r.status_code == 200
        if k not in _LOGIN:
            return None
        cmd, ok = _LOGIN[k]
        pr = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                  stderr=asyncio.subprocess.STDOUT, env=ambiente(os.environ.copy()))
        try:
            o, _ = await asyncio.wait_for(pr.communicate(), 30)
        except asyncio.TimeoutError:
            pr.kill(); await pr.wait(); return None
        return bool(re.search(ok, o.decode(errors="replace")))
    except Exception:
        return None
