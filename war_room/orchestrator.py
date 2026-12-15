"""Orchestrator: parse @mentions, dispatch fan-out, vote, debate."""
import asyncio
import re
from dataclasses import dataclass, field, replace

from .modelos import ROTEADOR
from datetime import datetime
from typing import Optional
from war_room.personas import Persona
from war_room.adapters import (
    invoke_agent, build_prompt, build_freeforall_prompt, build_handoff_prompt,
    build_vote_prompt, build_debate_prompt, build_synthesis_prompt,
    build_mcp_exec_prompt,
)
from war_room.qdrant import fetch_context, memoria_salvar
from war_room.store import WarRoomStore
from war_room.personas import ROUTING_PROMPT, PLAN_PROMPT


@dataclass
class ChatMessage:
    sender: str
    text: str
    ts: datetime = field(default_factory=datetime.now)
    duration: Optional[float] = None
    error: Optional[str] = None
    kind: str = "chat"   # chat | vote | debate | synthesis | system

    def to_short(self) -> str:
        return f"[{self.ts.strftime('%H:%M')}] {self.sender}: {self.text}"


MENTION_RE = re.compile(r"@([\w][\w-]*)", re.IGNORECASE)  # permite hífen (ex: @grok-imagine)
HANDOFF_RE = re.compile(
    r"@hand-?off\s+@([\w][\w-]*)[\s:,]*([^@\n]*?)(?=(?:\s*@hand-?off)|$|\n)",
    re.IGNORECASE,
)
VOTE_RE = re.compile(
    r"^\s*(SIM|NÃO|NAO|YES|NO)\s*[—\-:]",
    re.IGNORECASE,
)
LOCAL_MODEL_RE = re.compile(
    r"(?:^|\s)(?:model|modelo)\s*=\s*([\w./:-]+)",
    re.IGNORECASE,
)


def parse_local_model(text: str) -> Optional[str]:
    """Extrai o modelo opcional de uma chamada local (`model=<nome>`)."""
    match = LOCAL_MODEL_RE.search(text or "")
    return match.group(1) if match else None


def parse_mentions(text: str, personas: list[Persona]) -> list[str]:
    # Remove patterns @hand-off @X antes pra evitar capturar "hand-off" e o agente
    cleaned = HANDOFF_RE.sub("", text)
    mentions = MENTION_RE.findall(cleaned.lower())
    # @all NÃO inclui personas manual_only (grok-imagine, etc).
    # @explícito (@grok-imagine) OU prefix match ainda incluem.
    keys = {p.key for p in personas if p.enabled}
    targets = set()
    for m in mentions:
        if m == "all":
            return [p.key for p in personas if p.enabled and not p.manual_only]
        if m in keys:
            targets.add(m)
        else:
            for k in keys:
                if k.startswith(m):
                    targets.add(k)
                    break
    return sorted(targets)


def parse_handoffs(text: str, personas: list[Persona]) -> list[tuple[str, str]]:
    """Parse @hand-off @agente motivo. Retorna [(key, motivo), ...]."""
    matches = HANDOFF_RE.findall(text or "")
    valid_keys = {p.key for p in personas if p.enabled}
    result = []
    seen = set()
    for tag, reason in matches:
        tag = tag.lower().strip()
        reason = (reason or "").strip()
        if tag in valid_keys:
            target = tag
        else:
            cands = [k for k in valid_keys if k.startswith(tag)]
            if len(cands) == 1:
                target = cands[0]
            else:
                continue
        if target in seen:
            continue
        seen.add(target)
        result.append((target, reason or "(sem motivo)"))
    return result


def parse_vote(text: str) -> Optional[bool]:
    """Retorna True (SIM), False (NÃO), None (não reconhecido)."""
    m = VOTE_RE.match(text or "")
    if not m:
        return None
    token = m.group(1).upper()
    return token in ("SIM", "YES")


def build_recent_chat(history: list[ChatMessage], limit: int = 15) -> str:
    return "\n".join(m.to_short() for m in history[-limit:])


class Orchestrator:
    def __init__(self, personas: list[Persona], semaphore: int = 3, auto_save_qdrant: bool = True):
        self.auto_save_qdrant = auto_save_qdrant
        self.personas = {p.key: p for p in personas}
        self.history: list[ChatMessage] = []
        self.sem = asyncio.Semaphore(semaphore)
        self.session_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            self.store = WarRoomStore()
        except Exception:
            self.store = None

    def enabled(self) -> list[Persona]:
        """Todas as personas habilitadas, incluindo manual_only.
        Use fan_out_targets() pra exclusão automática em vote/debate/freeforall."""
        return [p for p in self.personas.values() if p.enabled]

    def fan_out_targets(self) -> list[Persona]:
        """Personas que entram em fan-out automático (@all, vote, debate, freeforall).
        Exclui manual_only — essas só são invocadas explicitamente ou via HANDOFF."""
        return [p for p in self.personas.values() if p.enabled and not p.manual_only]

    def post(self, msg: ChatMessage) -> None:
        self.history.append(msg)
        if getattr(self, "store", None):
            self.store.log_message(
                self.session_id, msg.sender, msg.text or "",
                kind=getattr(msg, "kind", "chat"), duration=msg.duration,
            )

    def build_context(self) -> str:
        """Contexto injetado nos agentes: pool de ações da equipe + chat por
        token-budget. Fallback pro history in-memory se o store falhar."""
        store = getattr(self, "store", None)
        if store:
            try:
                ctx = store.build_context(self.session_id)
                if ctx:
                    return ctx
            except Exception:
                pass
        return build_recent_chat(self.history)

    async def dispatch(
        self,
        sender: str,
        message: str,
        explicit_targets: Optional[list[str]] = None,
        mode: str = "mention",
    ) -> list[str]:
        if explicit_targets:
            return explicit_targets
        targets = parse_mentions(message, list(self.personas.values()))
        if targets:
            return targets
        if mode == "freeforall":
            return [p.key for p in self.enabled()]
        return []

    async def call_one(self, key: str, sender: str, message: str,
                       qdrant_context: str = "",
                       on_event=None) -> ChatMessage:
        p = self.personas[key]
        async with self.sem:
            recent = self.build_context()
            prompt = build_prompt(p, recent, sender, message, qdrant_context)
            model = parse_local_model(message) if p.adapter == "ollama" else None
            text, dur, err = await invoke_agent(
                p, prompt, on_event=on_event, model=model)
            return ChatMessage(
                sender=p.key, text=text or "", duration=dur, error=err,
            )

    async def fan_out(self, targets: list[str], sender: str, message: str,
                      qdrant_context: str = "",
                      on_event_factory=None):
        """Yield ChatMessage à medida que cada agente termina.
        on_event_factory: func(agent_key) -> async event_handler. Permite handler por agente."""
        tasks = {}
        for k in targets:
            handler = on_event_factory(k) if on_event_factory else None
            tasks[asyncio.create_task(
                self.call_one(k, sender, message, qdrant_context, on_event=handler)
            )] = k
        for coro in asyncio.as_completed(tasks):
            yield await coro

    # ===== FREE-FOR-ALL REAL (agente decide se responde) =====

    async def call_one_freeforall(self, key: str, sender: str, message: str,
                                    qdrant_context: str = "") -> ChatMessage:
        """Pergunta ao agente se quer responder. Resposta '/skip' indica não-resposta."""
        p = self.personas[key]
        async with self.sem:
            recent = self.build_context()
            prompt = build_freeforall_prompt(p, recent, sender, message, qdrant_context)
            text, dur, err = await invoke_agent(p, prompt)
            return ChatMessage(
                sender=p.key, text=text or "", duration=dur, error=err,
            )

    async def dispatch_freeforall(self, sender: str, message: str,
                                    qdrant_context: str = ""):
        """
        Free-for-all real: cada agente decide se responde baseado no escopo.
        Garante que pelo menos Claude responda se ninguém quiser.
        Yields ChatMessage só pros que NÃO mandaram /skip.
        """
        # low_quota (cursor/copilot free tier) ficam FORA do spray automático por mensagem
        # — continuam disponíveis via @explícito, @all, /vote, /debate.
        targets = [p.key for p in self.fan_out_targets() if not p.low_quota]
        responded = []

        # Fan-out perguntando se contribuem
        tasks = {
            asyncio.create_task(
                self.call_one_freeforall(k, sender, message, qdrant_context)
            ): k
            for k in targets
        }
        for coro in asyncio.as_completed(tasks):
            reply = await coro
            # Filtra /skip — agente decidiu não responder
            txt_stripped = (reply.text or "").strip().lower()
            is_skip = (
                txt_stripped == "/skip"
                or txt_stripped.startswith("/skip ")
                or txt_stripped.startswith("/skip\n")
                # Também filtra "skip" puro caso o modelo esqueça a barra
                or txt_stripped in ("skip", "skip.", "(skip)")
            )
            if is_skip:
                # emite system message indicando skip silencioso (kind=system)
                yield ChatMessage(
                    sender="system",
                    text=f"  └─ {self.personas[reply.sender].emoji} {self.personas[reply.sender].name}: /skip",
                    kind="system",
                )
                continue
            responded.append(reply.sender)
            yield reply

        # Fallback: se ninguém respondeu, força Claude
        if not responded and "claude" in self.personas and self.personas["claude"].enabled:
            yield ChatMessage(
                sender="system",
                text="↳ ninguém quis contribuir, chamando Claude (Tech Lead) por padrão...",
                kind="system",
            )
            reply = await self.call_one("claude", sender, message, qdrant_context)
            yield reply

    # ===== AUTO-ROUTING (Claude roteia silenciosamente) =====

    async def route_message(self, message: str,
                              qdrant_context: str = "") -> tuple[list[str], str]:
        """
        Claude lê a mensagem e decide quais agentes responder.
        Retorna (lista_de_keys, reason). Lista vazia se Claude desabilitado.
        """
        if "claude" not in self.personas or not self.personas["claude"].enabled:
            return ([], "Claude desabilitado, sem auto-routing")

        prompt = ROUTING_PROMPT.format(
            qdrant_context=qdrant_context or "(sem contexto Qdrant)",
            message=message,
        )
        async with self.sem:
            text, dur, err = await invoke_agent(
                replace(self.personas["claude"], cmd=ROTEADOR, timeout=120), prompt)
        if err or not text:
            # Fallback: Claude direto
            return (["claude"], f"erro no router ({err}), fallback Claude")

        # Parse ROUTE: a,b,c
        route_match = re.search(r"ROUTE:[ \t]*([\w, \t-]+)", text, re.IGNORECASE)  # só a linha do ROUTE: com \s engolia "REASON" e perdia a última IA
        reason_match = re.search(r"REASON:\s*(.+?)(?:\n|$)", text, re.IGNORECASE)
        if not route_match:
            return (["claude"], "router sem ROUTE válido, fallback Claude")
        keys_raw = route_match.group(1).strip()
        keys = [k.strip().lower() for k in keys_raw.split(",") if k.strip()]
        # Filtra só agentes que existem E estão enabled
        valid = [k for k in keys if k in self.personas and self.personas[k].enabled
                 and (k == "opencode" or not self.personas[k].manual_only)]  # sob demanda (fable) nunca entra pela rota
        if len(valid) > 1:
            valid = [k for k in valid if k != "opencode"]  # texto mecânico: só sozinho
        valid = list(dict.fromkeys(valid))[:3]
        if not valid:
            return (["claude"], "router sugeriu agentes inválidos, fallback Claude")
        reason = reason_match.group(1).strip() if reason_match else "sem razão dada"
        return (valid, reason)

    # ===== PLAN (Claude monta plano de execução multi-step) =====

    async def make_plan(self, objective: str,
                         qdrant_context: str = "") -> tuple[Optional[dict], str, Optional[str]]:
        """Pede Claude pra montar plano YAML. Retorna (plan_dict, raw_yaml, err)."""
        if "claude" not in self.personas or not self.personas["claude"].enabled:
            return (None, "", "Claude desabilitado, sem plan possível")
        prompt = PLAN_PROMPT.format(
            qdrant_context=qdrant_context or "(sem contexto Qdrant)",
            objective=objective,
        )
        async with self.sem:
            text, dur, err = await invoke_agent(self.personas["claude"], prompt)
        if err or not text:
            return (None, "", err or "claude retornou vazio")

        # Parse YAML (extrai bloco entre ```yaml e ```)
        m = re.search(r"```ya?ml\s*\n(.*?)```", text, re.DOTALL)
        yaml_raw = m.group(1) if m else text
        try:
            import yaml
            plan = yaml.safe_load(yaml_raw)
            return (plan, yaml_raw, None)
        except ImportError:
            return (None, yaml_raw, "PyYAML não instalado (pip install pyyaml)")
        except Exception as e:
            return (None, yaml_raw, f"erro parsing YAML: {type(e).__name__}: {e}")

    async def execute_plan(self, plan: dict, original_objective: str,
                            qdrant_context: str = ""):
        """Executa um plano respeitando dependências. Yields ChatMessage."""
        steps = plan.get("plan", [])
        if not steps:
            yield ChatMessage(sender="system", text="plano vazio, nada a executar.", kind="system")
            return

        # Mapeia step → status (pending/done/failed)
        status: dict[int, str] = {s["step"]: "pending" for s in steps}
        results: dict[int, str] = {}

        max_iters = len(steps) + 3
        for _ in range(max_iters):
            # Quais steps podem rodar AGORA (deps satisfeitas)?
            ready = []
            for s in steps:
                if status[s["step"]] != "pending":
                    continue
                deps = s.get("depends_on", []) or []
                if all(status.get(d) == "done" for d in deps):
                    ready.append(s)
            if not ready:
                # Sem prontos: ou acabou ou tem falha bloqueando
                if all(v != "pending" for v in status.values()):
                    break
                yield ChatMessage(
                    sender="system",
                    text="⚠ plano travado — algum step falhou e bloqueia dependências.",
                    kind="system",
                )
                break

            # Roda os prontos em paralelo
            yield ChatMessage(
                sender="system",
                text=f"▶ executando {len(ready)} step(s) em paralelo: " +
                     ", ".join(f"#{s['step']}" for s in ready),
                kind="system",
            )

            async def run_step(s):
                step_id = s["step"]
                agent_key = s.get("agent", "claude").lower()
                task_desc = s.get("task", "")
                # Compõe prompt: objetivo + task + outputs de deps
                deps_ctx = "\n".join(
                    f"[step {d} - {steps[d-1].get('agent','?')}]: {results.get(d,'')[:400]}"
                    for d in (s.get("depends_on") or [])
                )
                full_msg = (
                    f"OBJETIVO MAIOR: {original_objective}\n\n"
                    f"SEU STEP #{step_id}: {task_desc}\n\n"
                    + (f"OUTPUTS DOS STEPS ANTERIORES:\n{deps_ctx}\n\n" if deps_ctx else "")
                    + "Execute SEU step e responda direto."
                )
                if agent_key not in self.personas or not self.personas[agent_key].enabled:
                    return step_id, ChatMessage(
                        sender="system",
                        text=f"⚠ step #{step_id} sugeriu agent={agent_key} (inválido), pulando.",
                        kind="system",
                    ), False
                reply = await self.call_one(agent_key, "PlanRunner", full_msg, qdrant_context)
                return step_id, reply, not bool(reply.error)

            tasks = [asyncio.create_task(run_step(s)) for s in ready]
            for coro in asyncio.as_completed(tasks):
                step_id, msg, ok = await coro
                yield msg
                if ok:
                    status[step_id] = "done"
                    results[step_id] = msg.text
                else:
                    status[step_id] = "failed"

        done = sum(1 for v in status.values() if v == "done")
        failed = sum(1 for v in status.values() if v == "failed")
        yield ChatMessage(
            sender="system",
            text=f"✅ plano finalizado: {done}/{len(steps)} steps ok, {failed} falharam.",
            kind="system",
        )

    # ===== HANDOFF (agente A passa pra agente B) =====

    async def call_handoff(self, target_key: str, original_message: str,
                            from_agent_key: str, handoff_reason: str,
                            qdrant_context: str = "") -> ChatMessage:
        """Invoca agente alvo via handoff: ele sabe quem chamou e o motivo."""
        target = self.personas[target_key]
        from_name = self.personas[from_agent_key].name if from_agent_key in self.personas else from_agent_key
        async with self.sem:
            recent = self.build_context()
            prompt = build_handoff_prompt(
                target, recent, original_message,
                from_name, handoff_reason, qdrant_context,
            )
            model = (
                parse_local_model(handoff_reason)
                if target.adapter == "ollama" else None
            )
            text, dur, err = await invoke_agent(target, prompt, model=model)
            msg = ChatMessage(
                sender=target.key, text=text or "", duration=dur, error=err,
                kind="chat",
            )
            return msg

    # ===== MCP EXECUTION (força agente a usar MCPs disponíveis) =====

    async def call_with_mcp_exec(self, key: str, sender: str, message: str,
                                   qdrant_context: str = "",
                                   on_event=None) -> ChatMessage:
        """Invoca agente em modo MCP-exec: prompt força chamadas reais a MCPs.
        Usa persona.cmd_mcp_exec quando disponível pra auto-aprovar tool calls."""
        p = self.personas[key]
        async with self.sem:
            recent = self.build_context()
            prompt = build_mcp_exec_prompt(p, recent, sender, message, qdrant_context)
            text, dur, err = await invoke_agent(p, prompt, on_event=on_event, mcp_exec=True)
            return ChatMessage(
                sender=p.key, text=text or "", duration=dur, error=err,
            )

    # ===== VOTE =====

    async def vote_one(self, key: str, proposta: str) -> ChatMessage:
        p = self.personas[key]
        async with self.sem:
            recent = self.build_context()
            prompt = build_vote_prompt(p, proposta, recent)
            text, dur, err = await invoke_agent(p, prompt)
            return ChatMessage(
                sender=p.key, text=text or "", duration=dur, error=err,
                kind="vote",
            )

    async def vote(self, proposta: str):
        """Yields votos à medida que chegam, mais resumo final no fim."""
        targets = [p.key for p in self.fan_out_targets()]
        tasks = {asyncio.create_task(self.vote_one(k, proposta)): k
                 for k in targets}
        votes: dict[str, Optional[bool]] = {}
        for coro in asyncio.as_completed(tasks):
            msg = await coro
            v = parse_vote(msg.text)
            votes[msg.sender] = v
            yield msg
        # Resumo final
        sim = sum(1 for v in votes.values() if v is True)
        nao = sum(1 for v in votes.values() if v is False)
        abst = sum(1 for v in votes.values() if v is None)
        result = ("APROVADO" if sim > nao
                  else "REJEITADO" if nao > sim
                  else "EMPATE")
        summary = (f"📊 SIM={sim}  NÃO={nao}  abstenção={abst}  → {result}")
        yield ChatMessage(sender="system", text=summary, kind="vote",
                          duration=None)

    # ===== DEBATE =====

    async def debate_one(self, key: str, topic: str, round_n: int,
                         total: int, round_context: str) -> ChatMessage:
        p = self.personas[key]
        async with self.sem:
            prompt = build_debate_prompt(
                p, topic, round_n, total, round_context,
            )
            text, dur, err = await invoke_agent(p, prompt)
            return ChatMessage(
                sender=p.key, text=text or "",
                duration=dur, error=err, kind="debate",
            )

    async def debate(self, topic: str, rounds: int = 2):
        """
        Yields msgs à medida que chegam.
        Round 1: paralelo (sem ver outros).
        Round 2..N: cada agente vê respostas dos outros e refina.
        Síntese final por Claude.
        """
        targets = [p.key for p in self.fan_out_targets()]
        positions: dict[str, str] = {}  # key -> última posição

        for r in range(1, rounds + 1):
            if r == 1:
                round_context = "Esta é a rodada inicial — dê sua opinião sem ver os outros."
            else:
                # Mostra posições atuais dos outros
                lines = []
                for k, txt in positions.items():
                    p = self.personas[k]
                    lines.append(f"{p.emoji} {p.name} disse:\n{txt[:6000]}")
                round_context = (
                    "Posições atuais dos outros agentes na rodada anterior:\n\n"
                    + "\n\n".join(lines)
                    + "\n\nAgora dê sua réplica/refinamento."
                )

            tasks = {
                asyncio.create_task(
                    self.debate_one(k, topic, r, rounds, round_context)
                ): k
                for k in targets
            }
            for coro in asyncio.as_completed(tasks):
                msg = await coro
                if msg.text and not msg.error:
                    positions[msg.sender] = msg.text
                yield msg

            # Marcador de fim de rodada
            yield ChatMessage(
                sender="system",
                text=f"━━━ fim da rodada {r}/{rounds} ━━━",
                kind="debate",
            )

        # Síntese final por Claude
        if "claude" in self.personas and self.personas["claude"].enabled:
            positions_text = "\n\n".join(
                f"{self.personas[k].emoji} {self.personas[k].name}:\n{v}"
                for k, v in positions.items()
            )
            prompt = build_synthesis_prompt(topic, positions_text)
            text, dur, err = await invoke_agent(
                self.personas["claude"], prompt,
            )
            yield ChatMessage(
                sender="claude", text=text or "",
                duration=dur, error=err, kind="synthesis",
            )

            # Auto-save síntese no Qdrant
            if text and not err and self.auto_save_qdrant:
                try:
                    save_content = (
                        f"Debate War Room ({rounds} rodadas) sobre: {topic[:200]}\n\n"
                        f"SÍNTESE FINAL (Claude Tech Lead): {text[:1500]}"
                    )
                    await memoria_salvar(
                        conteudo=save_content,
                        projeto="war-room",
                        tipo="sintese-debate",
                        tags=["debate", "sintese", f"rodadas-{rounds}"],
                        origem="war-room",
                    )
                    yield ChatMessage(
                        sender="system",
                        text="💾 síntese salva no Qdrant (memória persistente)",
                        kind="debate",
                    )
                except Exception as e:
                    yield ChatMessage(
                        sender="system",
                        text=f"⚠ falha ao salvar síntese no Qdrant: {type(e).__name__}",
                        kind="debate",
                    )

            yield ChatMessage(
                sender="system",
                text="💡 Síntese pronta. Use @agente para perguntas adicionais, "
                     "/vote pra ratificar, ou /debate de novo se precisar refinar.",
                kind="debate",
            )
