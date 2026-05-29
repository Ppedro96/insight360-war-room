# War Room — Insight 360

TUI multi-agente que orquestra **9 CLIs/APIs de IA** num único chat — 8 ativos no fan-out + 1 gerador de imagem sob demanda.

🤖 Claude · 💻 Codex · 📖 Gemini · 🚀 Antigravity · 🔴 Grok · 💰 OpenCode · ⚡ Cursor · 🧭 Copilot · 🎨 Grok-Imagine

![War Room](assets/war-room-icon.png)

---

## Agentes (9 registrados · 8 no fan-out)

| Key | Persona | Papel | Adapter | @all |
|-----|---------|-------|---------|------|
| `claude` | 🤖 Claude | Tech Lead — delega + streaming de tool calls | CLI | ✅ |
| `codex` | 💻 Codex | Senior Dev — patches | CLI | ✅ |
| `gemini` | 📖 Gemini | Code Reader (1M ctx) | CLI | ✅ |
| `antigravity` | 🚀 Antigravity | Async Worker | CLI | ✅ |
| `grok` | 🔴 Grok | Red Team | CLI | ✅ |
| `opencode` | 💰 OpenCode | Junior (OpenRouter free) | HTTP | ✅ |
| `cursor` | ⚡ Cursor | Code Surgeon | CLI | ✅ † |
| `copilot` | 🧭 Copilot | GitHub Native | CLI | ✅ † |
| `grok-imagine` | 🎨 GrokImage | Image Generator (xAI) | HTTP | ❌ ‡ |

† `low_quota`: entram em @all/vote/debate, mas ficam **fora do freeforall automático** (free tier).
‡ `manual_only`: só responde a `@grok-imagine` direto ou HANDOFF do Claude. Auto-disabled sem `XAI_API_KEY`.

---

## Instalação rápida (máquina nova)

Pré-requisitos: os CLIs precisam estar **instalados e autenticados** antes — `claude`, `codex`, `gemini`, `agy`, `grok`, `cursor-agent`, `copilot`. OpenCode e Grok-Imagine são HTTP (não precisam de CLI).

```bash
git clone https://github.com/Ppedro96/insight360-war-room.git ~/insight360/war-room
cd ~/insight360/war-room
cp .env.example .env
$EDITOR .env   # OPENROUTER_API_KEY (free em openrouter.ai/keys) + XAI_API_KEY (opcional, p/ grok-imagine)
./install.sh
```

O `install.sh` cria venv + deps, instala o MCP `qdrant-insight`, configura os MCPs (qdrant + supabase + notion + n8n) nos CLIs, distribui o onboarding e cria atalho na área de trabalho (detecta konsole/gnome-terminal/etc). Rode com `./run.sh` ou pelo ícone.

---

## Comandos

**Conversa**
- `@nome msg` · `@all msg` · prefix match (`@cla`)
- modo mention (sem `@`): Claude **auto-roteia** silenciosamente
- modo freeforall: cada agente decide contribuir ou dar `/skip`

**Decisão coletiva** — `/vote <proposta>`, `/runoff`, `/debate <tema>`, `/debate3`

**Planejamento** — `/plan <objetivo>`, `/exec`, `/jobs`, `/cancel <id>` (jobs persistidos em `~/.config/war-room/jobs.json`, TTL 24h)

**MCP & Skills** — `/exec-mcp @ag <query>` (força tool calls), `/skill list|<nome>|clear`

**Projetos** — `/project new|open|list|archive|tag|close` (cada projeto = repo git em `/mnt/hd/war-projects/`, contexto auto-injetado)

**Sessão** — `/sync` (git pull + hot reload sem perder chat), `/sync check`, `/whisper @ag`, `/continue`, `/mode`, `/agents`, `/enable`, `/disable`, `/save`, `/clear`, `/help`, `/quit`

---

## Features

- **Auto-Qdrant injection** — top_k=5 memórias (score ≥ 0.30) injetadas como contexto antes de cada chamada
- **Tool calls visíveis** (Claude) — MCP em tempo real, `↳ 🤖 Claude → Bash(...)` + resultado inline
- **Handoff explícito** — `@hand-off @gemini razão` invoca o alvo automaticamente (max 2 cascatas)
- **Auto-routing** — Claude escolhe quem chama sem @mention
- **Modo edit** (v0.8) — agentes editam o repo local; push bloqueado por `.githooks/pre-push` (env `WAR_ROOM_AGENT_CLI`); liberar com `WAR_ROOM_ALLOW_PUSH=1`
- **Hot reload** (v0.7) — `/sync` recarrega módulos via importlib sem fechar a sessão
- **Resiliência** (v0.17) — retry automático em erro transient de socket + buffer 16MB no StreamReader (stream-json com tool_result grande não estoura mais)

---

## Stack

Python 3.14 · Textual · asyncio · httpx · PyYAML · Rich

8 no fan-out (7 CLIs headless + OpenCode via OpenRouter) + Grok-Imagine (xAI) sob demanda. MCPs nos CLIs: `qdrant-insight` (stdio local) + supabase + notion + n8n.

```
war-room/
├── war_room/
│   ├── app.py          # Textual UI, comandos, workers async
│   ├── orchestrator.py # dispatch, fan-out, vote, debate, plan, handoff
│   ├── adapters.py     # invoke_subprocess + OpenRouter/xAI HTTP + streaming JSON + retry
│   ├── personas.py     # 9 personas + prompt templates
│   ├── qdrant.py       # fetch_context + memoria_salvar (webhooks n8n)
│   ├── transcripts.py  # auto-save MD por sessão
│   └── config.py
├── mcp/qdrant-insight/ # MCP server stdio Python
├── install.sh · run.sh · requirements.txt
└── AGENT-ONBOARDING-INSIGHT360.md
```

---

## Versão

**v0.17** — 28/05/2026 · resiliência de adapters (retry transient + buffer 16MB)
