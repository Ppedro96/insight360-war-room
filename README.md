# War Room — Insight 360

TUI multi-agente que orquestra 6 CLIs IA num chat unificado:
🤖 Claude · 💻 Codex · 📖 Gemini · 🚀 Antigravity · 🔴 Grok · 💰 OpenCode (OpenRouter)

![War Room](assets/war-room-icon.png)

---

## Instalação rápida (máquina nova)

**Pré-requisitos:** os 6 CLIs IA precisam estar **instalados e autenticados** antes:

| CLI | Comando | Auth |
|-----|---------|------|
| Claude Code | `claude` | OAuth no primeiro `claude` |
| Codex | `codex` | `codex login` |
| Gemini | `gemini` | `gemini auth` |
| Antigravity | `agy` | `agy login` |
| Grok | `grok` | `grok login` |
| OpenCode | (não obrigatório — usado via HTTP OpenRouter) | — |

**Depois**:

```bash
git clone https://github.com/Ppedro96/insight360-war-room.git ~/insight360/war-room
cd ~/insight360/war-room
cp .env.example .env
$EDITOR .env   # cola sua OPENROUTER_API_KEY (free tier em openrouter.ai/keys)
./install.sh
```

O `install.sh` faz:
1. Verifica Python ≥3.10
2. Lista CLIs IA presentes/ausentes
3. Cria venv + instala `requirements.txt`
4. Setup do MCP `qdrant-insight` em `~/mcp/qdrant-insight/`
5. Configura MCPs nos 6 CLIs (claude/codex/gemini/agy/grok/opencode)
6. Copia onboarding pros 6 lugares
7. Cria `~/.config/war-room/config.json` com sua OpenRouter key
8. Cria atalho na área de trabalho (detecta terminal: konsole, gnome-terminal, etc.)

Rode com `./run.sh` ou clique no ícone "war_room" na área de trabalho.

---

## Comandos

### Conversa
- `@nome msg` — fala com agente (claude, codex, gemini, antigravity, grok, opencode)
- `@all msg` — todos respondem
- `@cla msg` — prefix match
- (sem `@`, modo mention) — Claude **auto-roteia** silenciosamente
- (modo freeforall) — cada agente decide se contribui ou responde `/skip`

### Decisão coletiva
- `/vote <proposta>` — votação SIM/NÃO com resumo
- `/runoff` — desempata último voto chamando só os empatados
- `/debate <topico>` — 2 rodadas + síntese (auto-salva no Qdrant)
- `/debate3 <topico>` — 3 rodadas (mais profundo)

### Planejamento e execução
- `/plan <objetivo>` — Claude monta plano YAML multi-step (preview)
- `/exec` — executa plano em background (paraleliza por dependências)
- `/jobs` — lista jobs background
- `/cancel <job_id>` — cancela job

### Conversa lateral
- `/whisper @agente msg` — chamada privada (não vai pro histórico)
- `/continue` — retoma últimos 3KB do transcript anterior

### Sessão
- `/mode mention|freeforall` — alterna modo
- `/agents` — status dos agentes
- `/enable <key>` · `/disable <key>` — toggle agente
- `/clear` · `/save` · `/help` · `/quit`

---

## Features especiais

- **Auto-Qdrant injection**: antes de cada chamada, busca top_k=5 memórias relevantes (score ≥ 0.30) e injeta como contexto. Agentes ficam contextualizados com Insight 360 sem precisar explicar tudo.
- **Tool calls visíveis** (Claude): vê em tempo real quando Claude usa MCP (`↳ 🤖 Claude → Bash(command=ls /tmp)` + resultado inline).
- **Handoff explícito**: agente pode terminar com `@hand-off @gemini razão` — war-room invoca Gemini automaticamente (max 2 cascatas).
- **Spinner vivo com cores**: status bar mostra elapsed time por agente (yellow <10s → orange <30s → red ≥30s).
- **Auto-routing**: Claude decide quem chamar sem você precisar @mention.

---

## Stack

- Python 3.10+, Textual TUI, asyncio, httpx, PyYAML
- 5 CLIs em headless mode + 1 HTTP direto (OpenRouter free tier)
- MCPs nos CLIs: `qdrant-insight` (stdio Python local) + supabase + notion (remote)
- Memória persistente: Qdrant via webhooks n8n (`your-n8n.example.com`)

## Arquitetura

```
war-room/
├── war_room/          # código Python
│   ├── app.py         # Textual UI, comandos, workers async
│   ├── orchestrator.py # multi-agente: dispatch, fan-out, vote, debate, plan, handoff
│   ├── adapters.py    # invoke_subprocess + OpenRouter HTTP + streaming JSON
│   ├── personas.py    # 6 personas + prompt templates
│   ├── qdrant.py      # webhooks fetch_context + memoria_salvar
│   ├── transcripts.py # auto-save MD por sessão
│   └── config.py      # ~/.config/war-room/config.json
├── mcp/
│   └── qdrant-insight/ # MCP server stdio Python
├── assets/             # ícone, etc.
├── install.sh          # reinstala tudo do zero
├── run.sh              # launcher
├── requirements.txt    # deps Python
└── AGENT-ONBOARDING-INSIGHT360.md
```

---

## Versão

v0.3 — 27/05/2026
