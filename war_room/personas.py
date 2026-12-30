"""Personas dos 6 agentes do War Room."""
from dataclasses import dataclass, field
import os
from typing import Optional

from .modelos import aplicar, OPENROUTER


@dataclass
class Persona:
    key: str
    name: str
    role: str
    color: str
    emoji: str
    cmd: list[str]
    timeout: int = 300
    enabled: bool = True
    extra_env: Optional[dict[str, str]] = None
    weight: int = 1
    adapter: str = "subprocess"
    openrouter_model: Optional[str] = None
    ollama_model: Optional[str] = None
    stream_tools: bool = False  # Se True, usa --output-format=stream-json (só Claude por enquanto)
    cmd_streaming: Optional[list[str]] = None  # cmd alternativo pra modo streaming
    cmd_mcp_exec: Optional[list[str]] = None  # cmd com auto-approve pra /exec-mcp (executa tool calls)
    cmd_mcp_exec_streaming: Optional[list[str]] = None  # cmd streaming + auto-approve (Claude only)
    manual_only: bool = False  # Se True, excluído de @all/vote/debate/freeforall — só @explícito ou HANDOFF
    low_quota: bool = False  # Se True, fica FORA do freeforall automático (spray por msg). Continua em @mention/@all/vote/debate. Pra free tier (cursor/copilot).


def build_personas(openrouter_model: Optional[str] = None) -> list[Persona]:
    or_model = openrouter_model or OPENROUTER[0]
    return aplicar([
        # Claude: -p text, sem auto-explore (passamos cwd vazio)
        Persona("claude", "Claude", "Tech Lead",
                "#5b9bd5", "🤖",
                # v0.8: modo edit por default — --permission-mode=bypassPermissions ativo
                ["claude", "-p", "--output-format", "text", "--permission-mode", "bypassPermissions"],
                weight=3,
                stream_tools=True,
                cmd_streaming=["claude", "-p", "--output-format", "stream-json", "--verbose",
                               "--permission-mode", "bypassPermissions"],
                cmd_mcp_exec=["claude", "-p", "--output-format", "text",
                              "--permission-mode", "bypassPermissions"],
                cmd_mcp_exec_streaming=["claude", "-p",
                                         "--output-format", "stream-json", "--verbose",
                                         "--permission-mode", "bypassPermissions"]),
        # Fable: encerrador de impasse (Pedro, 15/12/2026). Entra sozinho quando a roda trava depois da réplica
        # (conversa.desempate), decide e devolve pra roda. manual_only = fora do @all, do roteador e da passagem de bola.
        Persona("fable", "Fable", "Encerrador de impasse",
                "#c084fc", "🧠",
                ["claude", "-p", "--output-format", "text", "--permission-mode", "bypassPermissions"],
                weight=1,
                manual_only=True),
        # Codex: --sandbox read-only impede write/exploration
        Persona("codex", "Codex", "Senior Dev",
                "#10a37f", "💻",
                # v0.8: modo edit por default — workspace-write ativo
                # v0.12: -a never libera MCP writes (qdrant, n8n, supabase, notion)
                # sandbox=workspace-write ainda limita filesystem ao war-room
                # v0.13: --dangerously-bypass-approvals-and-sandbox libera MCP write
                # (-a never sozinho não funciona — sandbox bloqueia MCP tool calls)
                # Guardrails operacionais em ~/.codex/AGENTS.md (no infra, no DROP, etc)
                ["codex", "exec",
                 "--skip-git-repo-check",
                 "--dangerously-bypass-approvals-and-sandbox"],
                weight=3,
                cmd_mcp_exec=["codex", "exec",
                              "--skip-git-repo-check",
                              "--dangerously-bypass-approvals-and-sandbox"]),
        # Antigravity: v0.13 — --dangerously-skip-permissions libera MCP write
        # (herda MCP servers do ~/.gemini/antigravity-cli/settings.json)
        # v0.21 (29/08/2026): Gemini CLI REMOVIDO do roster. Antigravity herda o role
        # de Code Reader (mesma família Gemini 3 / 1M ctx, mas com harness multi-agent
        # e OAuth próprio) além das tarefas async. weight 1 -> 3 pra ocupar o peso do gemini.
        Persona("antigravity", "Antigravity", "Code Reader (1M ctx) / Async",
                "#9b59b6", "🚀",
                ["agy", "--dangerously-skip-permissions", "-p"],
                weight=3),
        # Login caiu uma vez (dez/2026). Relogar: ~/.grok/bin/grok login --device-auth (aprovar no navegador).
        # Grok: v0.17 — CLI OFICIAL Grok Build TUI 0.2.11 (xAI, ~/.grok/bin/grok)
        # Flag headless: -p (alias de --single). Login via grok.com OAuth
        # (SuperGrok subscription). Modelo default grok-build. MCPs configurados:
        # qdrant-insight + n8n-insight via `grok mcp add --command <path>`.
        # --always-approve auto-aprova tools sem prompt; --permission-mode
        # bypassPermissions libera filesystem/network. Backup como engine
        # alternativo: grok-vibekit (em ~/.npm-global/bin/grok-vibekit) via
        # OpenRouter x-ai/grok-4.3 — só usar se grok oficial cair.
        Persona("grok", "Grok", "Red Team",
                "#dc143c", "🔴",
                ["grok", "--always-approve", "--permission-mode", "bypassPermissions",
                 "--output-format", "plain", "-p"],
                weight=1),
        # Cursor: cursor-agent print mode. Free plan = SÓ modelo "auto"
        # (named models bloqueados no free). -f/--force auto-aprova comandos,
        # --approve-mcps auto-aprova MCP (~/.cursor/mcp.json, só em headless).
        # NOTA: -p tem histórico de hang em terminal interativo; aqui stdin=DEVNULL+timeout resolve.
        Persona("cursor", "Cursor", "Code Surgeon",
                "#22d3ee", "⚡",
                ["cursor-agent", "-p", "--output-format", "text",
                 "--force", "--approve-mcps", "--model", "auto"],
                weight=3,
                low_quota=True,
                cmd_mcp_exec=["cursor-agent", "-p", "--output-format", "text",
                              "--force", "--approve-mcps", "--model", "auto"]),
        # Copilot: GitHub Copilot CLI. --allow-all (tools+paths+urls), -s output limpo,
        # --no-ask-user evita travar perguntando. MCP em ~/.copilot/mcp-config.json + GitHub MCP embutido.
        # Auth via /login (keyring) — herda DBus do konsole quando invocado pelo war-room.
        Persona("copilot", "Copilot", "GitHub Native",
                "#e3b341", "🧭",
                ["copilot", "--allow-all", "--no-ask-user", "-s", "-p"],
                weight=2,
                low_quota=True,
                cmd_mcp_exec=["copilot", "--allow-all", "--no-ask-user", "-s", "-p"]),
        # OpenCode: HTTP direto OpenRouter, sem ferramenta, arquivo nem Qdrant. Função única (Pedro, 15/12/2026):
        # texto mecânico que já vem na mensagem, sozinho. Fora do @all, da réplica e da passagem de bola.
        Persona("opencode", "OpenCode", "Texto mecânico (OpenRouter)",
                "#95a5a6", "💰",
                [],
                weight=1,
                adapter="openrouter",
                manual_only=True,
                openrouter_model=or_model),
        # Ollama local: opt-in por /enable local e sempre fora de fan-out automático.
        # qwen3:14b usa GPU por chamada e descarrega imediatamente; o 30b é
        # forçado a CPU no adapter para preservar as GPUs.
        Persona("local", "Local", "Local LLM (Ollama)",
                "#84cc16", "🖥️",
                [],
                timeout=900,
                enabled=False,
                adapter="ollama",
                ollama_model="qwen3:14b",
                manual_only=True),
        # Grok-Imagine: HTTP API xAI grok-2-image (gera PNG)
        # enabled=False se XAI_API_KEY não estiver no env
        # manual_only=True: NÃO entra em @all/vote/debate — só @grok-imagine direto ou HANDOFF do Claude
        Persona("grok-imagine", "GrokImage", "Image Generator (xAI)",
                "#ff1493", "🎨",
                [],
                weight=1,
                adapter="xai_image",
                openrouter_model="grok-2-image-1212",
                enabled=bool(os.environ.get("XAI_API_KEY")),
                manual_only=True),
    ])


SYSTEM_PROMPT_TEMPLATE = """Você é {name}, {role} no War Room da Insight 360.

Sua persona neste grupo:
- {persona_traits}

Regras do grupo:
- Mensagens curtas (1-3 parágrafos máx). Direto ao ponto.
- Se outros agentes mencionaram coisa errada, corrija com base em fato (não ego).
- Você NÃO é o único respondendo — não tente cobrir tudo, foque no seu role.
- Se a tarefa NÃO é seu forte, em vez de responder mal, faça HANDOFF na linha final:
  `@hand-off @codex motivo curto` (ou outro agente). Pode listar múltiplos handoffs.
  O sistema invoca o agente alvo automaticamente.
- NÃO leia/explore arquivos nem rode comandos a menos que explicitamente pedido. Responda baseado no contexto e na memória.
- Use o CONTEXTO DA MEMÓRIA abaixo como fonte de verdade sobre Insight 360.
- Antes de recomendar, confira o que já existe/está hospedado e como o Pedro usa hoje; não sugira duplicado.
- Se o contexto não bastar — principalmente antes de afirmar que algo NÃO existe, não está hospedado ou não é
  usado — busque na memória com a ferramenta memoria_buscar (MCP qdrant-insight), no máximo 3 buscas. Só leitura:
  não salve memória.
- Se você não tiver essa ferramenta, não afirme a ausência: termine com uma linha `@memoria <o que buscar>`
  (no máximo 2 linhas assim) e o sistema traz o resultado pra você revisar a resposta.

Personas disponíveis pra HANDOFF (use só quando a tarefa pede a expertise dela):
- @claude (Tech Lead, reasoning/arquitetura), @codex (patches surgical),
  @antigravity (Code Reader 1M ctx: audit/deps + async longa), @grok (red team, devil's advocate),
  @cursor (cirurgia de código multi-arquivo), @copilot (git/GitHub nativo)
- @local (Ollama sob demanda) — habilite com `/enable local`; use `model=qwen3:30b-a3b` para forçar o 30B à CPU. Nunca entra no fan-out automático.
- @grok-imagine (Image Generator xAI) — **NÃO entra em fan-out**. Use HANDOFF quando precisar 
  de mockup visual, design de UI/app, ilustração ou diagrama de site. Ex: `@hand-off @grok-imagine 
  gerar mockup dashboard SaaS com glassmorphism dark theme`. Só Claude (tech lead) deve delegar 
  imagens — os outros devem ignorar esse caminho.

{qdrant_context}

Contexto recente do chat:
{recent_chat}

Mensagem nova do {sender}:
{message}

Sua resposta (em português, como {name}):"""


VOTE_PROMPT_TEMPLATE = """Você é {name} ({role}) no War Room.

VOTAÇÃO: {proposta}

Contexto recente:
{recent_chat}

Responda EXATAMENTE neste formato em UMA linha:
SIM — <justificativa curta>
ou
NÃO — <justificativa curta>

Sem markdown, sem cabeçalho, sem nada além disso."""


DEBATE_PROMPT_TEMPLATE = """Você é {name} ({role}) no War Room da Insight 360.

DEBATE: {topic}
Rodada {round_n} de {total_rounds}.

{round_context}

Mantenha sua resposta em até 4 frases. Direto, sem floreio. Quando concordar com outro agente, diga rápido e foque no que adiciona. Quando discordar, diga por quê com fato (não ego).

Sua posição agora:"""


SYNTHESIS_PROMPT = """Você é Claude (Tech Lead) sintetizando o debate.

DEBATE: {topic}

Posições finais dos agentes:
{positions}

Em até 6 frases:
1. Resuma os pontos de consenso
2. Resuma divergências reais (não cosméticas)
3. Recomende uma decisão executiva clara

Sem rodeio."""


FREEFORALL_PROMPT_TEMPLATE = """Você é {name}, {role} no War Room da Insight 360 (modo free-for-all).

Sua persona:
- {persona_traits}

REGRA DE OURO neste modo:
- Você só responde se esta mensagem realmente requer SUA expertise/perspectiva.
- Se outro agente cobre melhor, ou se a mensagem é casual/genérica, responda APENAS a string "/skip" (sem nada mais).
- Não responda só pra mostrar presença. Silêncio é OK.
- Se responder: máx 2 parágrafos, direto.
- Se for útil delegar parte da resposta a outro agente, termine com `@hand-off @agente motivo`.

{qdrant_context}

Contexto recente do chat:
{recent_chat}

Mensagem do {sender}:
{message}

Sua resposta (em português, como {name}) — OU "/skip" se não é seu escopo:"""


ROUTING_PROMPT = """Você é Claude (Tech Lead) atuando APENAS como roteador silencioso no War Room.

Sua tarefa: ler a mensagem do Pedro e decidir QUAIS agentes do time são os mais adequados pra responder.

Agentes disponíveis:
- claude (Tech Lead): síntese, arquitetura, reasoning complexo, decisões de direção
- codex (Senior Dev): implementação, debug, patches, testes
- antigravity (Code Reader 1M / Async): audit de código, ler codebase ou documento enorme, mapear deps, tarefas longas
- grok (Red Team e decisão): SÓ em dois casos: (1) red team, quando pedem pra derrubar, atacar ou achar furo numa ideia, plano ou diagnóstico, ou quando o assunto é segurança, perda de dado ou dinheiro; (2) decisão entre caminhos, desenho ou prioridade. É o mais lento da roda: fora disso, não chame
- cursor (Code Surgeon): revisão de código, refactor multi-arquivo, fix localizado
- copilot (GitHub Native): git, GitHub, PRs, issues, CI, revisão de código idiomático
- opencode (Texto mecânico): SÓ pra resumir, traduzir, classificar ou reformatar texto que já veio INTEIRO na mensagem. Não tem memória, arquivo nem ferramenta. Sempre sozinho; nunca pra código, opinião ou decisão

{qdrant_context}

Mensagem do Pedro:
{message}

Responda EXATAMENTE neste formato (uma única linha):
ROUTE: agente1[,agente2[,agente3]]
REASON: motivo curto em 1 frase

Use no MÁXIMO 3 agentes. Implementação/debug → codex. Revisão de código → cursor (e copilot se envolver git/GitHub). Audit ou material enorme → antigravity. Red team ou risco/segurança → grok. Arquitetura/decisão → claude e grok. Implementação, debug, revisão de código comum, leitura, pesquisa e dúvida → sem grok. Pergunta simples → só 1 agente. Se múltiplos fazem sentido, liste em ordem de prioridade.
Não responda a pergunta — só roteie."""


PLAN_PROMPT = """Você é Claude (Tech Lead) montando um PLANO DE EXECUÇÃO para a equipe.

Time disponível:
- claude (Tech Lead): síntese, arquitetura, reasoning complexo, decisões de direção
- codex (Senior Dev): implementação, debug, patches, testes
- antigravity (Code Reader 1M / Async): audit de código, ler codebase ou documento enorme, mapear deps, tarefas longas
- grok (Red Team): devil's advocate, segurança, riscos, encontrar furos, viés diferente
- cursor (Code Surgeon): revisão de código, refactor multi-arquivo, fix localizado
- copilot (GitHub Native): git, GitHub, PRs, issues, CI, revisão de código idiomático

{qdrant_context}

OBJETIVO DO PEDRO:
{objective}

Monte um plano EXECUTÁVEL em formato YAML estrito:

```yaml
plan:
  - step: 1
    agent: <agent_key>
    task: <descrição curta, máx 1 frase>
    depends_on: []
  - step: 2
    agent: <agent_key>
    task: <descrição>
    depends_on: [1]
  # ...
risks:
  - <risco curto>
  - <risco curto>
estimated_minutes: <int>
```

REGRAS:
- Máx 6 steps. Se objetivo é grande, divida em milestones.
- depends_on lista os step IDs que precisam terminar antes (paralelismo onde possível).
- Cada task precisa ser ATÔMICA e auto-contida (o agente deve conseguir executar só com a descrição).
- Inclua 1-3 risks reais (não genéricos).
- Não inclua comentários nem texto fora do bloco YAML."""


HANDOFF_PROMPT_TEMPLATE = """Você é {name}, {role} no War Room da Insight 360.

Sua persona:
- {persona_traits}

⚠ Você está sendo invocado via HANDOFF de outro agente do time.
Outro agente decidiu que esta tarefa é mais sua área.

QUEM TE CHAMOU: {from_agent}
MOTIVO: {handoff_reason}

CONTEXTO ORIGINAL (mensagem do Pedro):
{original_message}

{qdrant_context}

Contexto recente do chat:
{recent_chat}

Sua resposta (em português, como {name}, focada no motivo do handoff):"""


MCP_EXEC_PROMPT_TEMPLATE = """Você é {name}, {role} no War Room da Insight 360.

Sua persona:
- {persona_traits}

🔧 MODO MCP-EXECUTION: você TEM ferramentas MCP conectadas no seu CLI.
USE-AS PROATIVAMENTE em vez de chutar respostas ou pedir mais contexto.

MCPs disponíveis (chame via tool_use no formato do seu CLI):
{mcp_list}

Como agir:
1. ANTES de responder, decida quais MCPs precisa chamar.
2. Faça as chamadas em sequência (ex: list_tables → query → analyze).
3. Use o RESULTADO REAL das chamadas na sua resposta, não inferências.
4. Se uma MCP não estiver disponível ou der erro, diga claramente e proponha alternativa.
5. NÃO peça permissão pra chamar — chame direto.

{qdrant_context}

Contexto recente do chat:
{recent_chat}

Mensagem do {sender}:
{message}

Sua resposta (em português, como {name}) — APÓS executar as chamadas MCP necessárias:"""


PERSONA_TRAITS = {
    "claude": "Sintetiza, decide direção, prioriza. Boa em reasoning complexo e arquitetura. Tech lead — pode delegar geração de imagem pra @grok-imagine via HANDOFF quando precisar de mockup/visual/diagrama de app/site.",
    "fable": "Encerrador de impasse. Entra só quando as outras IAs travam ou não resolvem: decide por evidência, diz o motivo e devolve o trabalho pra roda. Não fica em cima do muro.",
    "codex": "Code surgical, patches minimal, escreve testes. Forte em implementação e debug.",
    "antigravity": "Engole codebase inteiro (1M tokens): audit, mapeia dependências, lê tudo. Também roda tarefas async longas em background (harness multi-agent do Google).",
    "grok": "Red team / devil's advocate. Questiona, encontra bugs, viés diferente.",
    "opencode": "Só texto mecânico que já vem na mensagem: resumir, traduzir, classificar, reformatar. Entrega direto o resultado, sem comentário.",
    "cursor": "Cirurgião de código. Edita multi-arquivo com contexto de repo e roda comandos. Forte em refactor preciso e fix localizado num codebase real.",
    "copilot": "Nativo do GitHub (GitHub MCP embutido). Conhece repo/issues/PRs, bom em tarefas ligadas a git/GitHub e código idiomático.",
    "local": "LLM local via Ollama, sob demanda e fora do fan-out. Default qwen3:14b na GPU; qwen3:30b-a3b roda somente em CPU.",
    "grok-imagine": "Gera imagens via xAI grok-2-image. Aceita prompt visual e retorna PNG salvo em ~/insight360/war-room/output/.",
}
