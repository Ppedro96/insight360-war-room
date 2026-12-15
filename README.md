# War Room — Insight 360

TUI multi-agente que orquestra **10 personas de IA** num único chat — 6 no fan-out + 4 sob demanda.

🤖 Claude · 🧠 Fable · 💻 Codex · 🚀 Antigravity · 🔴 Grok · ⚡ Cursor · 🧭 Copilot · 💰 OpenCode · 🖥️ Local · 🎨 Grok-Imagine

![War Room](assets/war-room-icon.png)

---

## Agentes (10 registrados · 6 no fan-out)

| Key | Persona | Papel | Adapter | @all |
|-----|---------|-------|---------|------|
| `claude` | 🤖 Claude | Tech Lead — delega + streaming de tool calls | CLI | ✅ |
| `fable` | 🧠 Fable | Encerrador de impasse — só entra quando a roda trava | CLI | ❌ ‡ |
| `codex` | 💻 Codex | Senior Dev — patches | CLI | ✅ |
| `antigravity` | 🚀 Antigravity | Code Reader / Async | CLI | ✅ |
| `grok` | 🔴 Grok | Red Team | CLI | ✅ |
| `opencode` | 💰 OpenCode | Texto mecânico (OpenRouter free) | HTTP | ❌ ‡ |
| `cursor` | ⚡ Cursor | Code Surgeon | CLI | ✅ † |
| `copilot` | 🧭 Copilot | GitHub Native | CLI | ✅ † |
| `local` | 🖥️ Local | Qwen3 14B/GPU ou 30B/CPU | Ollama HTTP | ❌ ‡ |
| `grok-imagine` | 🎨 GrokImage | Image Generator (xAI) | HTTP | ❌ ‡ |

† `low_quota`: entram em @all/vote/debate, mas ficam **fora do freeforall automático** (free tier).
‡ `manual_only`: só responde por `@menção` direta ou HANDOFF. As personas locais são opt-in; GrokImage é auto-disabled sem `XAI_API_KEY`. O OpenCode responde sozinho, sem ferramenta nem memória; o Fable é chamado pelo fluxo de conversa quando sobra impasse.

---

## Instalação rápida (máquina nova)

Pré-requisitos: os CLIs precisam estar **instalados e autenticados** antes — `claude`, `codex`, `agy`, `grok`, `cursor-agent`, `copilot`. OpenCode e Grok-Imagine são HTTP; as personas locais exigem Ollama em `127.0.0.1:11434`.

```bash
git clone https://github.com/Ppedro96/insight360-war-room.git ~/insight360/war-room
cd ~/insight360/war-room
cp .env.example .env
$EDITOR .env   # OPENROUTER_API_KEY (free em openrouter.ai/keys) + XAI_API_KEY (opcional, p/ grok-imagine)
./install.sh
```

O `install.sh` cria venv + deps, instala o MCP `qdrant-insight`, configura os MCPs (qdrant + supabase + notion + n8n) nos CLIs e cria atalho na área de trabalho (detecta konsole/gnome-terminal/etc). Rode com `./run.sh` ou pelo ícone.

---

## Comandos

**Conversa**
- `@nome msg` · `@all msg` · prefix match (`@cla`)
- local sob demanda: `/enable local` + `@local tarefa`; 30B em CPU: `@local model=qwen3:30b-a3b tarefa`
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
- **Handoff explícito** — `@hand-off @antigravity razão` invoca o alvo automaticamente (max 2 cascatas)
- **Auto-routing** — Claude escolhe quem chama sem @mention
- **Modo edit** (v0.8) — agentes editam o repo local; push bloqueado por `.githooks/pre-push` (env `WAR_ROOM_AGENT_CLI`); liberar com `WAR_ROOM_ALLOW_PUSH=1`
- **Hot reload** (v0.7) — `/sync` recarrega módulos via importlib sem fechar a sessão
- **Resiliência** (v0.17) — retry automático em erro transient de socket + buffer 16MB no StreamReader (stream-json com tool_result grande não estoura mais)
- **Ollama sob demanda** (v0.21) — Qwen3 14B na P6000 com `keep_alive: "0"`; Qwen3 30B-A3B forçado à CPU com `keep_alive: "5m"`
- **Conversa entre as IAs** (v0.22) — `war_room/conversa.py`: réplica (cada IA lê e critica as outras), passagem de bola, síntese com a recomendação e, se sobrar impasse, desempate do Fable com a decisão voltando pra roda. Hoje quem usa esse fluxo é um runner externo (MCP/Telegram), que não faz parte deste repositório
- **Modelos num lugar só** (v0.22) — `war_room/modelos.py`: modelo, esforço e tempo limite de cada IA

---

## Stack

Python 3.14 · Textual · asyncio · httpx · PyYAML · Rich

6 CLIs headless no fan-out + Fable, OpenCode (OpenRouter), Ollama local e Grok-Imagine sob demanda. MCPs nos CLIs: `qdrant-insight` (stdio local) + supabase + notion + n8n.

```
war-room/
├── war_room/
│   ├── app.py          # Textual UI, comandos, workers async
│   ├── orchestrator.py # dispatch, fan-out, vote, debate, plan, handoff
│   ├── adapters.py     # subprocess + OpenRouter/xAI/Ollama HTTP + streaming + retry
│   ├── personas.py     # 10 personas + prompt templates
│   ├── modelos.py      # modelo, esforço e tempo limite de cada IA
│   ├── conversa.py     # réplica, passagem de bola, síntese, desempate e fecho
│   ├── formato.py      # como o resultado de um job é apresentado
│   ├── qdrant.py       # fetch_context + memoria_salvar (webhooks n8n)
│   ├── transcripts.py  # auto-save MD por sessão
│   └── config.py
├── mcp/qdrant-insight/ # MCP server stdio Python
├── tests/              # adapter do Ollama e fluxo da conversa (IAs de mentira)
└── install.sh · run.sh · requirements.txt
```

---

## Versão

**v0.22** — 15/12/2026 · IAs conversam entre si (réplica, síntese e passagem de bola) + Fable como encerrador de impasse + modelos num lugar só
