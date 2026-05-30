"""War Room — Textual TUI."""
import json
import time
from datetime import datetime
from pathlib import Path
from textual.app import App, ComposeResult
from textual.containers import Vertical, Horizontal
from textual.widgets import Header, Footer, Input, RichLog, Static, TextArea, Button
from textual.binding import Binding
from textual.message import Message
import subprocess
from textual.theme import Theme
from rich.text import Text

from war_room.config import Config, ensure_dirs
from war_room.personas import build_personas
from war_room.orchestrator import Orchestrator, ChatMessage, parse_handoffs
from war_room.transcripts import Transcript
from war_room.qdrant import fetch_context
from war_room.limits import claude_limits, estimated_usage


SLASH_HELP = """\
[b]Comandos:[/b]
  [cyan]@nome msg[/cyan]            → fala com agente (claude, codex, gemini, antigravity, grok, opencode)
  [cyan]@all msg[/cyan]             → todos respondem em paralelo
  [cyan]/vote <proposta>[/cyan]     → votação SIM/NÃO com todos
  [cyan]/debate <topico>[/cyan]     → 2 rodadas de debate + síntese final do Claude
  [cyan]/debate3 <topico>[/cyan]    → 3 rodadas (mais profundo)
  [cyan]/plan <objetivo>[/cyan]     → Claude monta plano YAML multi-step (preview)
  [cyan]/exec[/cyan]                → executa último plano em background
  [cyan]/jobs[/cyan]                → lista jobs em background
  [cyan]/cancel <job_id>[/cyan]     → cancela job em execução
  [cyan]/whisper @agente msg[/cyan] → conversa privada (não vira contexto pros outros)
  [cyan]/runoff[/cyan]              → desempata último voto chamando só os do empate
  [cyan]/continue[/cyan]            → retoma último transcript como contexto
  [cyan]/skill <nome>[/cyan]        → injeta SKILL.md no system prompt (/skill list, /skill clear)
  [cyan]/exec-mcp @ag query[/cyan]  → força agente a usar MCPs (supabase/notion/qdrant)
  [cyan]/sync[/cyan]                → git pull + hot reload (personas/adapters/orch) sem perder chat
  [cyan]/sync check[/cyan]          → mostra HEAD atual + se há atualizações remotas
  [cyan]/project new <nome>[/cyan]  → criar projeto novo em /mnt/hd/war-projects/
  [cyan]/project open <nome>[/cyan] → abrir projeto (CWD muda, contexto auto-carregado)
  [cyan]/project list[/cyan]        → listar projetos ativos + archived
  [cyan]/project archive <nome>[/cyan] → mover pra _archived/
  [cyan]/project tag v0.X[/cyan]    → criar git tag + entrada no CHANGELOG
  [cyan]/mode mention[/cyan]        → muda modo
  [cyan]/mode freeforall[/cyan]
  [cyan]/agents[/cyan]              → lista agentes ativos
  [cyan]/enable nome[/cyan]
  [cyan]/disable nome[/cyan]
  [cyan]/clear[/cyan]               → limpa tela (histórico mantido)
  [cyan]/pool[/cyan]                → mostra a pool de contexto (ações + msgs da sessão)
  [cyan]/cost[/cyan]                → custo/tokens da sessão e total
  [cyan]/limits[/cyan]              → mostra/oculta o box de uso (Claude real + outros estimados)
  [cyan]/save[/cyan]                → força save de transcript
  [cyan]/help[/cyan]
  [cyan]/quit[/cyan]
"""


SLASH_COMMANDS = ["help","mode","agents","enable","disable","clear","save","vote",
                  "debate3","plan","exec","exec-mcp","jobs","cancel","whisper",
                  "runoff","continue","skill","sync","project","pool","cost","limits","quit"]


def read_clipboard() -> str:
    for cmd in (["wl-paste","-n"], ["xclip","-selection","clipboard","-o"], ["xsel","-b"]):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=2)
            if r.returncode == 0 and r.stdout:
                return r.stdout
        except Exception:
            continue
    return ""


class Composer(TextArea):
    """Multi-line: Enter envia, Shift/Alt+Enter ou Ctrl+J quebra linha, Tab completa / e @."""
    MAX_LINES = 6

    class Submitted(Message):
        def __init__(self, value: str) -> None:
            self.value = value
            super().__init__()

    def __init__(self, agent_keys=None, **kw):
        super().__init__(**kw)
        self.agent_keys = list(agent_keys or [])
        self._history: list[str] = []
        self._hist_idx = None
        self._cmpl = None

    def _line_col(self):
        row, col = self.cursor_location
        lines = self.text.split("\n")
        if row >= len(lines):
            row = len(lines) - 1
        return row, col, lines

    def _cur_token(self):
        row, col, lines = self._line_col()
        before = lines[row][:col]
        i = before.rfind(" ")
        return before[i+1:]

    def _replace_token(self, new_tok):
        row, col, lines = self._line_col()
        before = lines[row][:col]; after = lines[row][col:]
        i = before.rfind(" ")
        lines[row] = before[:i+1] + new_tok + after
        self.clear(); self.insert("\n".join(lines))

    def _complete(self):
        tok = self._cur_token()
        # ciclo: token inalterado desde a ultima completacao -> proximo match
        if self._cmpl and tok == self._cmpl["active"]:
            m = self._cmpl
            m["idx"] = (m["idx"] + 1) % len(m["matches"])
            choice = m["prefix"] + m["matches"][m["idx"]]
            self._replace_token(choice); m["active"] = choice
            return True
        # nova completacao
        if tok.startswith("/"):
            base = tok[1:]; pool = SLASH_COMMANDS; pre = "/"
        elif tok.startswith("@"):
            base = tok[1:]; pool = self.agent_keys + ["all"]; pre = "@"
        else:
            return False
        matches = [c for c in pool if c.startswith(base)] or pool
        choice = pre + matches[0]
        self._replace_token(choice)
        self._cmpl = {"prefix": pre, "matches": matches, "idx": 0, "active": choice}
        return True

    def _hist_set(self, val):
        self.clear(); self.insert(val)

    def _fit(self):
        n = self.text.count("\n") + 1
        try:
            self.styles.height = min(self.MAX_LINES, max(3, n))
        except Exception:
            pass

    async def _on_key(self, event) -> None:
        key = event.key
        if key == "enter":
            event.prevent_default(); event.stop()
            txt = self.text.strip()
            if txt:
                self._history.append(txt); self._hist_idx = None
                self.post_message(self.Submitted(txt)); self.clear()
            self._fit(); return
        if key in ("shift+enter", "alt+enter", "ctrl+j"):
            event.prevent_default(); event.stop()
            self.insert("\n"); self._fit(); return
        if key == "tab" and self._complete():
            event.prevent_default(); event.stop(); return
        if key == "ctrl+y":
            event.prevent_default(); event.stop()
            clip = read_clipboard()
            if clip:
                self.insert(clip.replace("\r\n", "\n"))
            self._fit(); return
        if key == "escape":
            event.prevent_default(); event.stop()
            self.clear(); self._hist_idx = None; self._fit(); return
        if key == "up" and "\n" not in self.text and self._history:
            event.prevent_default(); event.stop()
            self._hist_idx = (len(self._history) - 1) if self._hist_idx is None else max(0, self._hist_idx - 1)
            self._hist_set(self._history[self._hist_idx]); return
        if key == "down" and self._hist_idx is not None and "\n" not in self.text:
            event.prevent_default(); event.stop()
            if self._hist_idx < len(self._history) - 1:
                self._hist_idx += 1; self._hist_set(self._history[self._hist_idx])
            else:
                self._hist_idx = None; self.clear()
            return
        await super()._on_key(event)
        self._fit()



INSIGHT_THEME = Theme(
    name="insight",
    primary="#a974ff",      # roxo
    secondary="#e879c7",    # rosa
    accent="#f0abfc",       # rosa claro / lavanda
    foreground="#ece7f5",   # branco suave
    background="#0a0618",   # fundo bem escuro
    surface="#161029",
    panel="#211640",
    success="#5ee0a8",
    warning="#e8b86b",
    error="#f4789a",
    boost="#2a1d52",
    dark=True,
    variables={
        "text-muted": "#8b82a8",
        "border": "#a974ff",
        "block-cursor-background": "#a974ff",
        "block-cursor-foreground": "#0a0618",
        "block-cursor-text-style": "none",
    },
)


class WarRoomApp(App):
    CSS = """
    Screen { layout: vertical; background: $background; }
    Header { background: $panel; color: $primary; text-style: bold; }
    Footer { background: $panel; color: $text-muted; }
    #chat { height: 1fr; border: round $secondary; padding: 1 2; background: $background; }
    #limits { dock: right; width: auto; max-width: 24; height: 1fr; background: $panel; color: $foreground; padding: 0 1; border: round $secondary; }
    #bottombar { dock: bottom; height: auto; margin: 0 2 1 2; background: $surface; border: round $primary; padding: 0 1; }
    #hint { height: 1; padding: 0 1; color: $text-muted; }
    #inputrow { height: auto; }
    #composer { width: 1fr; height: 3; max-height: 6; background: transparent; color: $foreground; padding: 0 1; }
    #paste { width: auto; min-width: 8; height: 3; border: none; background: $primary; color: $background; text-style: bold; margin-left: 1; }
    #paste:hover { background: $accent; }
    """
    BINDINGS = [
        Binding("ctrl+c", "quit", "Sair", priority=True),
        Binding("ctrl+l", "clear", "Limpar"),
    ]

    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        personas = build_personas(cfg.openrouter_model)
        self.current_project = None  # {name, path, yaml, briefing}
        # aplica enabled da config — mas respeita personas que se auto-desabilitam
        # (ex: grok-imagine sem XAI_API_KEY no env)
        import os as _os
        for p in personas:
            in_config = p.key in cfg.enabled_agents
            # grok-imagine só liga se XAI_API_KEY existir + estiver na config
            if p.key == "grok-imagine":
                p.enabled = in_config and bool(_os.environ.get("XAI_API_KEY"))
            else:
                p.enabled = in_config
        self.orch = Orchestrator(personas, semaphore=cfg.semaphore, auto_save_qdrant=cfg.auto_qdrant_save)
        self.transcript = Transcript(self.orch.personas)
        self.pending: set[str] = set()
        # spinner: timestamp inicial por agente pending pra mostrar elapsed
        self.pending_started_at: dict[str, float] = {}
        # Jobs background: id → {name, started_at, status, worker}
        self.jobs: dict[str, dict] = {}
        self._job_counter = 0
        # Active skill (injetada no system prompt da próxima chamada)
        self.active_skill: dict | None = None  # {name, path, content}

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield RichLog(id="chat", wrap=True, markup=True, highlight=False)
        yield Vertical(
            Static("", id="hint"),
            Horizontal(
                Composer(agent_keys=[p.key for p in self.orch.personas.values()], soft_wrap=False, id="composer"),
                Button("📋 Colar", id="paste", variant="primary"),
                id="inputrow",
            ),
            id="bottombar",
        )
        yield Footer()
        # Sidebar de uso/limites — dock à direita, resolvida por último pra
        # header/footer ficarem com largura total e a barra ocupar só o miolo.
        yield Static("", id="limits")

    def on_mount(self) -> None:
        self.register_theme(INSIGHT_THEME)
        self.theme = "insight"
        self.title = "Insight 360 — War Room"
        self.sub_title = f"modo: {self.cfg.mode}  ·  {len(self.orch.enabled())} agentes"
        log = self.query_one("#chat", RichLog)
        self._render_splash(log)
        self.query_one(Composer).focus()
        # Timer pra spinner ao vivo (refresh elapsed time a cada 0.5s)
        self.set_interval(0.5, self._refresh_status)
        # Box de limites/uso (topo): Claude real (header) + outros estimados (store)
        self._claude_limits_cache = None
        self._limits_visible = True
        self._render_limits()
        self.run_worker(self._fetch_limits_worker, thread=True)
        self.set_interval(900, lambda: self.run_worker(self._fetch_limits_worker, thread=True))
        # _render_limits roda junto do _refresh_status (0.5s) — estado ao vivo
        # Carrega jobs persistidos (running -> marca como interrupted)
        self._load_jobs()
        interrupted = sum(1 for j in self.jobs.values() if j["status"] == "interrupted")
        if interrupted:
            log.write(f"[yellow]⚠ {interrupted} job(s) interrompido(s) por restart anterior — veja /jobs[/]")
        # Recupera jobs persistidos (TTL 24h)
        


    # ===== LIMITES / USO (box do topo) =====

    @staticmethod
    def _usage_bar(frac, width=8):
        """Barra unicode colorida por nível (verde<50%, amarelo<80%, vermelho)."""
        frac = max(0.0, min(1.0, frac or 0.0))
        filled = int(round(frac * width))
        color = "green3" if frac < 0.5 else ("yellow" if frac < 0.8 else "red")
        return (f"[{color}]" + "█" * filled + "[/]"
                + "[grey37]" + "░" * (width - filled) + "[/]")

    def _fetch_limits_worker(self):
        """Roda em thread (httpx bloqueia). Busca limites reais do Claude e re-renderiza."""
        try:
            self._claude_limits_cache = claude_limits(force=True)
        except Exception:
            pass
        try:
            self.call_from_thread(self._render_limits)
        except Exception:
            pass

    def _render_limits(self):
        """Monta o box: linha do Claude (real) + linha dos outros (estimado via store)."""
        try:
            st = self.query_one("#limits", Static)
        except Exception:
            return
        if not getattr(self, "_limits_visible", True):
            st.display = False
            return
        st.display = True

        lines = []
        # --- Claude: janelas reais (header anthropic-ratelimit-unified-*) ---
        cl = getattr(self, "_claude_limits_cache", None)
        if cl and (cl.get("h5") is not None or cl.get("d7") is not None):
            h5 = cl.get("h5") or 0.0
            d7 = cl.get("d7") or 0.0
            plan = (cl.get("plan") or "").capitalize()
            lines.append(f"[b]Claude[/] [dim]{plan}[/]")
            lines.append(f"5h {self._usage_bar(h5, 4)} {h5 * 100:.0f}% [dim]{cl.get('h5_reset') or ''}[/]")
            lines.append(f"7d {self._usage_bar(d7, 4)} {d7 * 100:.0f}% [dim]{cl.get('d7_reset') or ''}[/]")
        else:
            lines.append("[b]Claude[/]")
            lines.append("[dim]carregando…[/]")

        # --- Outros: estimado por invocações no store (cascata vertical) ---
        now_ = time.time()
        if not hasattr(self, "_usage_cache") or now_ - getattr(self, "_usage_cache_ts", 0) > 5:
            self._usage_cache = estimated_usage(getattr(self.orch, "store", None))
            self._usage_cache_ts = now_
        est = self._usage_cache
        try:
            enabled = {p.key for p in self.orch.enabled()}
        except Exception:
            enabled = set(est.keys())
        others = []
        for ag in ("codex", "gemini", "antigravity", "grok", "opencode", "cursor", "copilot"):
            if ag not in enabled or ag not in est:
                continue
            d = est[ag]
            name = self.orch.personas[ag].name if ag in self.orch.personas else ag
            nm = name[:8].ljust(8)
            others.append(f"[dim]{nm}[/] {self._usage_bar(d['frac'], 4)} {d['frac'] * 100:.0f}%")
        if others:
            lines.append("")
            lines.append("[grey37]─ estim ─[/]")
            lines.extend(others)

        # --- estado ao vivo: quem está pensando agora (reusa pending) ---
        lines.append("")
        lines.append("[grey37]─ estado ─[/]")
        if self.pending:
            nowp = time.time()
            sp = self._spinner_char()
            for key in sorted(self.pending):
                started = self.pending_started_at.get(key, nowp)
                el = nowp - started
                color = "yellow" if el < 10 else ("#ff8c00" if el < 30 else "red")
                p = self.orch.personas.get(key)
                nm = (p.name if p else key)[:8]
                lines.append(f"[{color}]{sp} {nm} {el:.0f}s[/]")
        else:
            lines.append("[green]idle[/]")

        # --- sessão: info que estava na barra de status removida ---
        lines.append("")
        lines.append("[grey37]─ sessão ─[/]")
        lines.append(f"[dim]modo[/] {self.cfg.mode}")
        lines.append(f"[dim]msgs[/] {len(self.orch.history)}")
        running = sum(1 for j in self.jobs.values() if j.get("status") == "running")
        if running:
            lines.append(f"[yellow]jobs {running}[/]")
        try:
            store = getattr(self.orch, "store", None)
            cost = store.total_cost(self.orch.session_id)["cost_usd"] if store else 0.0
            if cost and cost > 0:
                lines.append(f"[dim]custo[/] ${cost:.4f}")
        except Exception:
            pass

        st.update("\n".join(lines))
        try:
            st.border_title = "Uso"
            st.border_subtitle = "↻15m /limits"
        except Exception:
            pass

    # ===== SPLASH (fastfetch-style: logo + info compacta) =====

    LOGO_LINES = [
        "    ██╗    ██╗ █████╗ ██████╗     ██████╗  ██████╗  ██████╗ ███╗   ███╗",
        "    ██║    ██║██╔══██╗██╔══██╗    ██╔══██╗██╔═══██╗██╔═══██╗████╗ ████║",
        "    ██║ █╗ ██║███████║██████╔╝    ██████╔╝██║   ██║██║   ██║██╔████╔██║",
        "    ██║███╗██║██╔══██║██╔══██╗    ██╔══██╗██║   ██║██║   ██║██║╚██╔╝██║",
        "    ╚███╔███╔╝██║  ██║██║  ██║    ██║  ██║╚██████╔╝╚██████╔╝██║ ╚═╝ ██║",
        "     ╚══╝╚══╝ ╚═╝  ╚═╝╚═╝  ╚═╝    ╚═╝  ╚═╝ ╚═════╝  ╚═════╝ ╚═╝     ╚═╝",
    ]

    def _render_splash(self, log) -> None:
        """Splash estilo fastfetch: logo gradient laranja-magenta + info compacta à direita.
        Sem listar comandos — usa /help pra ver."""
        from datetime import datetime as _dt
        from pathlib import Path as _P

        # Gradient roxo → rosa (brand Insight 360 — tema escuro)
        # a974ff → e879c7 → f0abfc
        colors = ["#8b5cf6", "#a974ff", "#c06ae8", "#d76bd0", "#e879c7", "#f0abfc"]

        # Info compacta direita do logo
        version = "v0.20"
        try:
            import subprocess as _sp
            commit = _sp.check_output(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=str(_P(__file__).parent.parent),
                stderr=_sp.DEVNULL, text=True
            ).strip()
        except Exception:
            commit = "?"

        agents = self.orch.enabled()
        agents_str = " ".join(f"[{p.color}]{p.emoji}[/]" for p in agents)
        manual_only = [p for p in self.orch.personas.values()
                       if p.enabled and p.manual_only]
        manual_str = " ".join(f"[{p.color}]{p.emoji}[/]" for p in manual_only) if manual_only else "[dim]—[/]"

        info_lines = [
            f"  [bold]Insight 360[/]  ·  War Room {version}  ·  [dim]{commit}[/]",
            f"  [dim]agentes ativos:[/]  {agents_str}",
            f"  [dim]manual-only:[/]    {manual_str}",
            f"  [dim]modo:[/]           [cyan]{self.cfg.mode}[/]",
            f"  [dim]skill ativa:[/]    {self.active_skill['name'] if self.active_skill else '[dim]—[/]'}",
            f"  [dim]projeto:[/]        {self.current_project['name'] if self.current_project else '[dim]—[/]'}",
            f"  [dim]transcript:[/]    {_P(self.transcript.path).name}",
        ]

        # Renderiza logo gradient
        log.write("")
        for i, line in enumerate(self.LOGO_LINES):
            color = colors[i % len(colors)]
            log.write(f"[{color}]{line}[/]")
        log.write("")

        # Info lines
        for line in info_lines:
            log.write(line)

        # Footer com prompt pra /help
        log.write("")
        log.write("  [dim]digite[/] [bold cyan]/help[/] [dim]pra lista de comandos  ·[/]  "
                  "[dim]/quit pra sair[/]")
        log.write("")

        # Avisos importantes (jobs interrompidos)
        self._load_jobs()
        interrupted = sum(1 for j in self.jobs.values() if j["status"] == "interrupted")
        if interrupted:
            log.write(f"  [yellow]⚠ {interrupted} job(s) interrompido(s) por restart anterior — veja /jobs[/]")
            log.write("")

    # ===== utils =====

    _SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def _spinner_char(self) -> str:
        idx = int(time.time() * 10) % len(self._SPINNER_FRAMES)
        return self._SPINNER_FRAMES[idx]

    def _status_text(self) -> str:
        n_msgs = len(self.orch.history)
        if not self.pending:
            return (f" [dim]modo:[/]{self.cfg.mode}  "
                    f"[dim]msgs:[/]{n_msgs}  "
                    f"[green]idle[/]")
        # Mostra elapsed por agente pending com cor
        now = time.time()
        spinner = self._spinner_char()
        parts = []
        for key in sorted(self.pending):
            started = self.pending_started_at.get(key, now)
            elapsed = now - started
            # cor escala: <10s amarelo, <30s laranja, >=30s vermelho
            if elapsed < 10:
                color = "yellow"
            elif elapsed < 30:
                color = "#ff8c00"
            else:
                color = "red"
            p = self.orch.personas.get(key)
            label = f"{p.emoji} {p.name}" if p else key
            parts.append(f"[{color}]{label} {elapsed:.0f}s[/]")
        return (f" [dim]modo:[/]{self.cfg.mode}  "
                f"[dim]msgs:[/]{n_msgs}  "
                f"{spinner} pensando: " + " │ ".join(parts))

    def _refresh_status(self) -> None:
        self._render_limits()

    def _mark_pending(self, key: str) -> None:
        self.pending.add(key)
        self.pending_started_at[key] = time.time()
        self._refresh_status()

    def _mark_done(self, key: str) -> None:
        self.pending.discard(key)
        self.pending_started_at.pop(key, None)
        self._refresh_status()

    # Regex pra detectar blocos diff/patch e SQL com syntax highlight
    _CODE_BLOCK_RE = __import__('re').compile(
        r'```(\w*)\n(.*?)```', __import__('re').DOTALL
    )

    def _render_text_with_diffs(self, text: str, agent_color: str) -> None:
        """Escreve texto da reply detectando blocos ```diff/patch/sql/python``` 
        e renderizando com syntax highlight via rich/markup."""
        log = self.query_one("#chat", RichLog)
        rest = text
        for m in self._CODE_BLOCK_RE.finditer(text):
            # Texto antes do bloco
            before = rest[:rest.find(m.group(0))]
            if before:
                for line in before.splitlines():
                    log.write(f"  [{agent_color}]│[/] {line}")
            # Renderiza o bloco
            lang = (m.group(1) or '').lower()
            code = m.group(2)
            self._render_code_block(lang, code, agent_color)
            # Avança rest
            rest = rest[rest.find(m.group(0)) + len(m.group(0)):]
        # Resto após último bloco
        for line in rest.splitlines():
            log.write(f"  [{agent_color}]│[/] {line}")

    def _render_code_block(self, lang: str, code: str, agent_color: str) -> None:
        """Renderiza bloco de código com cores apropriadas."""
        log = self.query_one("#chat", RichLog)
        log.write(f"  [{agent_color}]│[/] [dim]```{lang or 'code'}[/]")
        if lang in ("diff", "patch"):
            for line in code.splitlines():
                if line.startswith("+++") or line.startswith("---"):
                    log.write(f"  [{agent_color}]│[/] [bold cyan]{self._escape_markup(line)}[/]")
                elif line.startswith("@@"):
                    log.write(f"  [{agent_color}]│[/] [bold magenta]{self._escape_markup(line)}[/]")
                elif line.startswith("+"):
                    log.write(f"  [{agent_color}]│[/] [green]{self._escape_markup(line)}[/]")
                elif line.startswith("-"):
                    log.write(f"  [{agent_color}]│[/] [red]{self._escape_markup(line)}[/]")
                else:
                    log.write(f"  [{agent_color}]│[/] [dim]{self._escape_markup(line)}[/]")
        elif lang in ("sql",):
            for line in code.splitlines():
                # Keywords em destaque
                import re as _re2
                hl = _re2.sub(
                    r'\b(SELECT|FROM|WHERE|JOIN|LEFT|RIGHT|INNER|GROUP BY|ORDER BY|LIMIT|INSERT|UPDATE|DELETE|CREATE|TABLE|INDEX|VALUES|AND|OR|NOT|NULL|IS|AS)\b',
                    lambda m: f"[bold blue]{m.group(0)}[/]",
                    self._escape_markup(line),
                    flags=_re2.IGNORECASE,
                )
                log.write(f"  [{agent_color}]│[/] {hl}")
        elif lang in ("python", "py", "javascript", "js", "typescript", "ts", "bash", "sh", "yaml", "yml", "json"):
            for line in code.splitlines():
                log.write(f"  [{agent_color}]│[/] [#a8c5e0]{self._escape_markup(line)}[/]")
        else:
            for line in code.splitlines():
                log.write(f"  [{agent_color}]│[/] [dim]{self._escape_markup(line)}[/]")
        log.write(f"  [{agent_color}]│[/] [dim]```[/]")

    @staticmethod
    def _escape_markup(s: str) -> str:
        """Escapa caracteres especiais do Rich markup pra evitar parse errors."""
        return s.replace("[", "\\[").replace("]", "]")

    def _make_event_handler(self, agent_key: str):
        """Cria event handler async pra um agente específico — mostra tool_use/result inline."""
        async def handler(event_type: str, data: dict):
            log = self.query_one("#chat", RichLog)
            p = self.orch.personas.get(agent_key)
            if not p:
                return
            if event_type == "tool_use":
                tool_name = data.get("name", "?")
                tool_input = data.get("input", {})
                # Resume input pra 1 linha
                if isinstance(tool_input, dict):
                    pairs = []
                    for k, v in list(tool_input.items())[:3]:
                        vs = str(v).replace("\n", " ")[:60]
                        pairs.append(f"{k}={vs}")
                    args_str = " ".join(pairs)
                else:
                    args_str = str(tool_input)[:120]
                log.write(
                    f"   [dim {p.color}]↳ {p.emoji} {p.name}[/] "
                    f"[dim italic]→ {tool_name}([/]"
                    f"[dim]{args_str}[/]"
                    f"[dim italic])[/]"
                )
                try:
                    store = getattr(self.orch, "store", None)
                    if store:
                        _atype = ("mcp_write" if tool_name.startswith("mcp__")
                                  else "file_edit" if tool_name in ("Edit", "Write", "MultiEdit", "NotebookEdit")
                                  else "cmd" if tool_name == "Bash" else "tool")
                        store.log_action(self.orch.session_id, agent_key,
                                         _atype, target=tool_name, summary=args_str)
                except Exception:
                    pass
            elif event_type == "tool_result":
                summary = data.get("summary", "")
                if summary:
                    log.write(f"   [dim]   ← {summary}[/]")
        return handler

    async def _process_handoffs(self, reply: ChatMessage, original_message: str,
                                 qdrant_ctx: str, depth: int = 0) -> None:
        """Detecta @hand-off no texto da reply e dispara chamadas pros agentes alvo.
        depth: profundidade atual (max 2 pra evitar loop infinito)."""
        if depth >= 2:
            return
        personas_list = list(self.orch.personas.values())
        handoffs = parse_handoffs(reply.text or "", personas_list)
        for target_key, reason in handoffs:
            # Não fazer handoff pra si mesmo
            if target_key == reply.sender:
                continue
            from_name = self.orch.personas[reply.sender].name
            to_p = self.orch.personas[target_key]
            self._write_system(
                f"🔁 handoff: {self.orch.personas[reply.sender].emoji} {from_name} → "
                f"{to_p.emoji} {to_p.name}  [dim]({reason})[/dim]"
            )
            self._mark_pending(target_key)
            handoff_reply = await self.orch.call_handoff(
                target_key, original_message, reply.sender, reason, qdrant_ctx,
            )
            self.orch.post(handoff_reply)
            self._write_msg(handoff_reply)
            self._mark_done(target_key)
            # Recursão pra cascata (depth+1)
            await self._process_handoffs(
                handoff_reply, original_message, qdrant_ctx, depth + 1,
            )

    def _write_msg(self, msg: ChatMessage) -> None:
        log = self.query_one("#chat", RichLog)
        ts = msg.ts.strftime("%H:%M:%S")
        if msg.sender == "Pedro":
            log.write(f"\n[bold cyan][{ts}]  👤 Pedro[/]")
            log.write(f"  {msg.text}")
        elif msg.sender == "system":
            log.write(f"\n[bold yellow]» {msg.text}[/]")
        else:
            p = self.orch.personas[msg.sender]
            meta = f" [dim]{msg.duration:.1f}s[/]" if msg.duration else ""
            err = f" [red]ERR: {msg.error}[/]" if msg.error else ""
            kind_tag = ""
            if msg.kind == "vote":
                kind_tag = " [magenta][VOTO][/]"
            elif msg.kind == "debate":
                kind_tag = " [yellow][DEBATE][/]"
            elif msg.kind == "synthesis":
                kind_tag = " [green bold][SÍNTESE][/]"
            log.write(f"\n[bold {p.color}][{ts}]  {p.emoji} {p.name}[/] "
                      f"[dim italic]{p.role}[/]{kind_tag}{meta}{err}")
            self._render_text_with_diffs(msg.text or "(vazio)", p.color)
        self.transcript.append(msg)

    def _write_system(self, text: str) -> None:
        log = self.query_one("#chat", RichLog)
        log.write(f"[dim italic]» {text}[/]")

    # ===== eventos =====

    def _update_hint(self, text: str) -> None:
        from war_room.orchestrator import parse_mentions
        import re as _re
        hint = self.query_one("#hint", Static)
        t = text.strip()
        if not t:
            hint.update("[dim]Enter envia · Ctrl+J nova linha · Tab completa / e @ · Ctrl+Y ou 📋 cola[/]")
            return
        if t.startswith("/"):
            cmd = t[1:].split(" ")[0] if len(t) > 1 else ""
            if cmd in SLASH_COMMANDS:
                hint.update(f"[bold #a974ff]/{cmd}[/] [green]✓[/]")
            else:
                ms = [c for c in SLASH_COMMANDS if c.startswith(cmd)]
                if ms:
                    hint.update("[dim]↹[/] " + "  ".join(f"[#a974ff]/{m}[/]" for m in ms[:8]))
                else:
                    hint.update(f"[red]✗ /{cmd}[/] [dim]desconhecido[/]")
            return
        if "@" in t:
            valid = set(self.orch.personas.keys()) | {"all"}
            parts = []
            for r in _re.findall(r"@([a-zA-Z][\w-]*)", t):
                ok = any(k.startswith(r.lower()) for k in valid)
                parts.append(f"[green]@{r}[/]" if ok else f"[red]@{r}?[/]")
            keys = parse_mentions(t, list(self.orch.personas.values()))
            names = ", ".join(self.orch.personas[k].name for k in keys if k in self.orch.personas)
            hint.update("→ " + " ".join(parts) + (f"  [dim]({names})[/]" if names else ""))
            return
        hint.update(f"[dim]modo {self.cfg.mode} · Enter envia[/]")

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        try:
            self._update_hint(self.query_one(Composer).text)
        except Exception:
            pass

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "paste":
            comp = self.query_one(Composer)
            clip = read_clipboard()
            if clip:
                comp.insert(clip.replace("\r\n", "\n"))
            comp.focus()

    async def on_composer_submitted(self, event: Composer.Submitted) -> None:
        text = event.value.strip()
        if not text:
            return

        if text.startswith("/"):
            await self._handle_slash(text)
            return

        # Mensagem normal
        msg = ChatMessage(sender="Pedro", text=text)
        self.orch.post(msg)
        self._write_msg(msg)

        # Detecta @mentions explícitas
        from war_room.orchestrator import parse_mentions
        explicit = parse_mentions(text, list(self.orch.personas.values()))

        if explicit:
            # @mention sempre vence: fan-out direto pros mencionados
            for k in explicit:
                self._mark_pending(k)
            self._refresh_status()
            self.run_worker(
                self._run_fanout(explicit, "Pedro", text),
                exclusive=False, thread=False,
            )
        elif self.cfg.mode == "freeforall":
            # Free-for-all real: cada agente decide se responde
            for p in self.orch.enabled():
                self._mark_pending(p.key)
            self._refresh_status()
            self.run_worker(
                self._run_freeforall("Pedro", text),
                exclusive=False, thread=False,
            )
        elif self.cfg.auto_routing:
            # Auto-routing: Claude decide silenciosamente quem responde
            self.run_worker(
                self._run_autoroute("Pedro", text),
                exclusive=False, thread=False,
            )
        else:
            self._write_system(
                "ninguém foi mencionado. Use @nome, @all, /mode freeforall ou ative auto_routing."
            )

    def _inject_skill(self, qdrant_ctx: str) -> str:
        """Prefixa o contexto com a skill ativa, se houver."""
        if not self.active_skill:
            return qdrant_ctx
        skill_block = (
            f"[SKILL ATIVA: {self.active_skill['name']}]\n"
            f"Você DEVE seguir as instruções desta skill ao produzir deliverables:\n\n"
            f"{self.active_skill['content']}\n\n"
            f"[FIM DA SKILL]\n\n"
        )
        return skill_block + qdrant_ctx

    async def _run_fanout(self, targets, sender, text):
        # 1. Busca Qdrant em paralelo (não bloqueia)
        qdrant_ctx = ""
        if self.cfg.auto_qdrant_search:
            self._write_system(f"🔍 buscando memória Qdrant pra {len(targets)} agente(s)...")
            qdrant_ctx = await fetch_context(text, top_k=5, score_threshold=0.30)
            n = qdrant_ctx.count("• (") if qdrant_ctx else 0
            if n:
                self._write_system(f"✓ {n} memórias encontradas — injetando no contexto dos agentes")
            else:
                self._write_system("✓ sem memórias relevantes (agentes respondem só com chat)")

        # Injetar skill ativa (se houver)
        qdrant_ctx = self._inject_skill(self._inject_project_context(qdrant_ctx))

        # 2. Fan-out com contexto
        async for reply in self.orch.fan_out(targets, sender, text, qdrant_ctx, on_event_factory=self._make_event_handler):
            self.orch.post(reply)
            self._write_msg(reply)
            self._mark_done(reply.sender)
            self._refresh_status()
            # Handoffs encadeados (se o agente passou pra outro)
            await self._process_handoffs(reply, text, qdrant_ctx)

    async def _run_freeforall(self, sender, text):
        # 1. Busca Qdrant
        qdrant_ctx = ""
        if self.cfg.auto_qdrant_search:
            self._write_system("🔍 buscando memória Qdrant...")
            qdrant_ctx = await fetch_context(text, top_k=5, score_threshold=0.30)
            n = qdrant_ctx.count("• (") if qdrant_ctx else 0
            self._write_system(
                f"✓ {n} memórias encontradas" if n else "✓ sem memórias relevantes"
            )

        # Injetar skill ativa
        qdrant_ctx = self._inject_skill(self._inject_project_context(qdrant_ctx))

        # 2. Free-for-all: cada agente decide
        self._write_system("💬 modo livre — cada agente decide se contribui (silêncio é OK)")
        async for reply in self.orch.dispatch_freeforall(sender, text, qdrant_ctx):
            # Em freeforall, msgs system (skip indicators) também aparecem
            self.orch.post(reply) if reply.kind != "system" else None
            self._write_msg(reply)
            self._mark_done(reply.sender)
            self._refresh_status()
            # Handoffs em freeforall também (só pra replies reais, não /skip)
            if reply.kind == "chat":
                await self._process_handoffs(reply, text, qdrant_ctx)
        # Clear pending de quem deu skip
        self.pending.clear()
        self.pending_started_at.clear()
        self._refresh_status()

    async def _run_autoroute(self, sender, text):
        """Claude roteia silenciosamente, depois fan-out pros agentes escolhidos."""
        # 1. Qdrant pra contexto do router (e dos agentes alvo)
        qdrant_ctx = ""
        if self.cfg.auto_qdrant_search:
            self._write_system("🔍 buscando memória Qdrant pra roteamento...")
            qdrant_ctx = await fetch_context(text, top_k=5, score_threshold=0.30)
            n = qdrant_ctx.count("• (") if qdrant_ctx else 0
            self._write_system(
                f"✓ {n} memórias encontradas" if n else "✓ sem memórias relevantes"
            )

        # Injetar skill ativa
        qdrant_ctx = self._inject_skill(self._inject_project_context(qdrant_ctx))

        # 2. Claude roteia
        self._write_system("🧭 roteando com Claude (Tech Lead)...")
        targets, reason = await self.orch.route_message(text, qdrant_ctx)
        if not targets:
            self._write_system(f"⚠ sem rota válida: {reason}")
            return

        agents_str = ", ".join(
            f"{self.orch.personas[k].emoji} {self.orch.personas[k].name}"
            for k in targets
        )
        self._write_system(f"→ rota: {agents_str}  [dim]({reason})[/dim]")

        # 3. Marca pending e fan-out
        for k in targets:
            self._mark_pending(k)
        self._refresh_status()
        async for reply in self.orch.fan_out(targets, sender, text, qdrant_ctx, on_event_factory=self._make_event_handler):
            self.orch.post(reply)
            self._write_msg(reply)
            self._mark_done(reply.sender)
            await self._process_handoffs(reply, text, qdrant_ctx)

    async def _handle_slash(self, text: str) -> None:
        parts = text.strip().split(maxsplit=1)
        cmd = parts[0].lstrip("/").lower()
        arg = parts[1] if len(parts) > 1 else ""

        if cmd in ("quit", "exit", "q"):
            self.exit()
        elif cmd == "clear":
            self.query_one("#chat", RichLog).clear()
            self._write_system("tela limpa (histórico mantido na memória)")
        elif cmd == "help":
            self.query_one("#chat", RichLog).write(SLASH_HELP)
        elif cmd == "agents":
            lines = []
            for p in self.orch.personas.values():
                status = "[green]on[/]" if p.enabled else "[red]off[/]"
                lines.append(f"  {p.emoji} [{p.color}]{p.name}[/] "
                             f"({p.key}) — {p.role}  {status}")
            self.query_one("#chat", RichLog).write("\n".join(lines))
        elif cmd == "enable" and arg in self.orch.personas:
            self.orch.personas[arg].enabled = True
            self.cfg.enabled_agents = [k for k, p in self.orch.personas.items()
                                       if p.enabled]
            self.cfg.save()
            self._write_system(f"{arg} ativado.")
            self.sub_title = f"modo: {self.cfg.mode}  ·  " \
                             f"{len(self.orch.enabled())} agentes"
        elif cmd == "disable" and arg in self.orch.personas:
            self.orch.personas[arg].enabled = False
            self.cfg.enabled_agents = [k for k, p in self.orch.personas.items()
                                       if p.enabled]
            self.cfg.save()
            self._write_system(f"{arg} desativado.")
            self.sub_title = f"modo: {self.cfg.mode}  ·  " \
                             f"{len(self.orch.enabled())} agentes"
        elif cmd == "mode" and arg in ("mention", "freeforall"):
            self.cfg.mode = arg
            self.cfg.save()
            self.sub_title = f"modo: {self.cfg.mode}  ·  " \
                             f"{len(self.orch.enabled())} agentes"
            self._refresh_status()
            self._write_system(f"modo agora: {arg}")
        elif cmd == "save":
            self._write_system(f"transcript em: {self.transcript.path}")
        elif cmd == "pool":
            store = getattr(self.orch, "store", None)
            log = self.query_one("#chat", RichLog)
            if not store:
                self._write_system("store/pool indisponível nesta sessão.")
                return
            acts = store.recent_actions(self.orch.session_id, limit=20)
            msgs = store.recent_messages(self.orch.session_id, token_budget=4000)
            log.write(f"[b]🗂  Pool de contexto[/] [dim](sessão {self.orch.session_id})[/]")
            if acts:
                log.write("[b]ações recentes da equipe:[/]")
                for ts, agent, typ, target, summary in acts:
                    hm = datetime.fromtimestamp(ts).strftime("%H:%M")
                    tgt = f" {target}" if target else ""
                    sm = f" — {summary}" if summary else ""
                    log.write(f"  [dim]{hm}[/] {agent} · {typ}{tgt}{sm}")
            else:
                log.write("  [dim](nenhuma ação write registrada ainda)[/]")
            log.write(f"[dim]{len(msgs)} mensagens no contexto recente[/]")
        elif cmd == "cost":
            store = getattr(self.orch, "store", None)
            if not store:
                self._write_system("store/cost indisponível nesta sessão.")
                return
            sess = store.total_cost(self.orch.session_id)
            allt = store.total_cost()
            self._write_system(
                f"💰 custo — sessão: ${sess['cost_usd']:.4f} / {sess['tokens']} tok  ·  "
                f"total: ${allt['cost_usd']:.4f} / {allt['tokens']} tok  "
                f"[dim](tokens/custo populam quando capturarmos usage dos CLIs)[/]"
            )
        elif cmd == "limits":
            self._limits_visible = not getattr(self, "_limits_visible", True)
            self._render_limits()
            self._write_system(
                f"box de uso {'visível' if self._limits_visible else 'oculto'}."
            )
            if self._limits_visible:
                self.run_worker(self._fetch_limits_worker, thread=True)
        elif cmd == "vote":
            if not arg:
                self._write_system("uso: /vote <proposta>")
                return
            self._write_system(f"🗳️  VOTAÇÃO iniciada: \"{arg}\"")
            targets = [p.key for p in self.orch.enabled()]
            for k in targets:
                self._mark_pending(k)
            self._refresh_status()
            self.run_worker(self._run_vote(arg),
                            exclusive=False, thread=False)
        elif cmd in ("debate", "debate2"):
            if not arg:
                self._write_system("uso: /debate <tópico>")
                return
            self._write_system(f"⚔️  DEBATE iniciado (2 rodadas): \"{arg}\"")
            for k in [p.key for p in self.orch.enabled()]:
                self._mark_pending(k)
            self._refresh_status()
            self.run_worker(self._run_debate(arg, 2),
                            exclusive=False, thread=False)
        elif cmd == "debate3":
            if not arg:
                self._write_system("uso: /debate3 <tópico>")
                return
            self._write_system(f"⚔️  DEBATE profundo (3 rodadas): \"{arg}\"")
            for k in [p.key for p in self.orch.enabled()]:
                self._mark_pending(k)
            self._refresh_status()
            self.run_worker(self._run_debate(arg, 3),
                            exclusive=False, thread=False)
        elif cmd == "plan":
            if not arg:
                self._write_system("uso: /plan <objetivo>")
                return
            self._write_system(f"📋 montando plano para: \"{arg}\"")
            self._mark_pending("claude")
            self.run_worker(self._run_plan(arg),
                            exclusive=False, thread=False)
        elif cmd == "exec":
            if not getattr(self, "_last_plan", None):
                self._write_system("não há plano salvo. Use /plan <objetivo> primeiro.")
                return
            job_id = self._start_job("exec-plan")
            self._write_system(f"▶ executando plano em background ({job_id}) — use /jobs pra ver status")
            self.run_worker(self._run_exec_tracked(job_id),
                            exclusive=False, thread=False)
        elif cmd == "jobs":
            self._list_jobs()
        elif cmd == "cancel":
            if not arg:
                self._write_system("uso: /cancel <job_id>")
                return
            self._cancel_job(arg.strip())
        elif cmd == "whisper":
            # /whisper @agente mensagem  — chamada privada, não posta no chat history
            if not arg:
                self._write_system("uso: /whisper @agente <mensagem>")
                return
            from war_room.orchestrator import parse_mentions
            targets = parse_mentions(arg, list(self.orch.personas.values()))
            if not targets:
                self._write_system("nenhum agente válido em @ — uso /whisper @claude pergunta privada")
                return
            # Remove @mentions do texto
            import re as _re
            clean_msg = _re.sub(r"@\w+", "", arg).strip()
            self._write_system(f"🤫 whisper privado para {', '.join(targets)}")
            self.run_worker(self._run_whisper(targets, clean_msg),
                            exclusive=False, thread=False)
        elif cmd == "runoff":
            if not getattr(self, "_last_vote_tied", None):
                self._write_system("nenhum voto em empate na sessão atual. Use /vote primeiro.")
                return
            tied = self._last_vote_tied
            self._write_system(f"⚔ runoff entre {len(tied)} agentes empatados: " + ", ".join(tied))
            self.run_worker(self._run_runoff(),
                            exclusive=False, thread=False)
        elif cmd == "continue":
            self._load_last_transcript()
        elif cmd == "skill":
            self._handle_skill_cmd(arg)
        elif cmd == "sync":
            self.run_worker(self._handle_sync(arg.strip()),
                            exclusive=False, thread=False)
            return
        elif cmd == "project":
            self.run_worker(self._handle_project(arg.strip()),
                            exclusive=False, thread=False)
            return
        elif cmd == "exec-mcp":
            if not arg:
                self._write_system("uso: /exec-mcp @agente <query>")
                return
            from war_room.orchestrator import parse_mentions
            targets = parse_mentions(arg, list(self.orch.personas.values()))
            if not targets:
                self._write_system("precisa de @agente. Ex: /exec-mcp @claude liste tabelas wpp_*")
                return
            import re as _re
            query = _re.sub(r"@\w+", "", arg).strip()
            self._write_system(f"🔧 modo MCP-exec: {', '.join(targets)} vai USAR MCPs pra responder")
            for k in targets:
                self._mark_pending(k)
            self.run_worker(self._run_mcp_exec(targets, query),
                            exclusive=False, thread=False)
        else:
            self._write_system(f"comando desconhecido: /{cmd}. Use /help.")

    async def _run_vote(self, proposta: str):
        from war_room.orchestrator import parse_vote
        sim_voters = []
        nao_voters = []
        async for msg in self.orch.vote(proposta):
            self.orch.post(msg)
            self._write_msg(msg)
            self._mark_done(msg.sender)
            self._refresh_status()
            # Track votos pra runoff
            if msg.kind == "vote" and msg.sender != "system":
                v = parse_vote(msg.text)
                if v is True:
                    sim_voters.append(msg.sender)
                elif v is False:
                    nao_voters.append(msg.sender)

        # Empate → guarda state pra /runoff
        if len(sim_voters) == len(nao_voters) and (sim_voters or nao_voters):
            self._last_vote_tied = sim_voters + nao_voters
            self._last_vote_proposta = proposta
            self._write_system(
                f"⚖ empate detectado entre {len(self._last_vote_tied)} agentes — use /runoff pra desempatar"
            )
        else:
            self._last_vote_tied = None

    async def _run_debate(self, topic: str, rounds: int):
        async for msg in self.orch.debate(topic, rounds=rounds):
            self.orch.post(msg)
            self._write_msg(msg)
            self._mark_done(msg.sender)
            self._refresh_status()

    async def _run_plan(self, objective: str):
        # 1. Qdrant context
        qdrant_ctx = ""
        if self.cfg.auto_qdrant_search:
            self._write_system("🔍 buscando memória Qdrant pra contextualizar plano...")
            qdrant_ctx = await fetch_context(objective, top_k=5, score_threshold=0.30)
            n = qdrant_ctx.count("• (") if qdrant_ctx else 0
            self._write_system(
                f"✓ {n} memórias encontradas" if n else "✓ sem memórias relevantes"
            )

        # 2. Pede plano ao Claude
        plan, raw, err = await self.orch.make_plan(objective, qdrant_ctx)
        self._mark_done("claude")
        if err:
            self._write_system(f"⚠ erro montando plano: {err}")
            return
        if not plan:
            self._write_system("⚠ plano inválido")
            return

        # 3. Salva pra /exec
        self._last_plan = plan
        self._last_objective = objective
        self._last_qdrant_ctx = qdrant_ctx

        # 4. Mostra preview
        log = self.query_one("#chat", RichLog)
        log.write("\n[bold green]═══ PLANO PROPOSTO ═══[/]")
        steps = plan.get("plan", [])
        for s in steps:
            agent = s.get("agent", "?")
            p = self.orch.personas.get(agent)
            emoji = p.emoji if p else "🤷"
            name = p.name if p else agent
            deps = s.get("depends_on") or []
            deps_str = f" [dim](depende: {deps})[/]" if deps else ""
            log.write(f"  [bold]{s.get('step', '?')}.[/] {emoji} [bold]{name}[/]: {s.get('task', '?')}{deps_str}")

        risks = plan.get("risks") or []
        if risks:
            log.write("\n[yellow][bold]Riscos:[/]")
            for r in risks:
                log.write(f"  • [yellow]{r}[/]")

        est = plan.get("estimated_minutes")
        if est:
            log.write(f"\n[dim]Estimativa: ~{est} min[/]")

        log.write("\n[bold cyan]Use /exec para executar.[/]")

    async def _run_exec(self):
        plan = self._last_plan
        objective = self._last_objective
        qdrant_ctx = self._last_qdrant_ctx
        async for msg in self.orch.execute_plan(plan, objective, qdrant_ctx):
            self.orch.post(msg) if msg.kind != "system" else None
            self._write_msg(msg)
            if msg.sender in self.orch.personas:
                self._mark_done(msg.sender)
            self._refresh_status()

    # ===== JOBS BACKGROUND =====

    def _start_job(self, name: str) -> str:
        self._job_counter += 1
        job_id = f"job{self._job_counter}"
        self.jobs[job_id] = {
            "name": name,
            "started_at": time.time(),
            "status": "running",
            "ended_at": None,
            "result": None,
            "cancel": False,
        }
        self._save_jobs()
        return job_id

    def _finish_job(self, job_id: str, status: str = "done", result: str = "") -> None:
        if job_id in self.jobs:
            self.jobs[job_id]["status"] = status
            self.jobs[job_id]["ended_at"] = time.time()
            self.jobs[job_id]["result"] = result
            self._save_jobs()

    def _list_jobs(self) -> None:
        if not self.jobs:
            self._write_system("nenhum job em background.")
            return
        log = self.query_one("#chat", RichLog)
        log.write("\n[bold cyan]═══ JOBS ═══[/]")
        now = time.time()
        for jid, j in sorted(self.jobs.items()):
            elapsed = (j["ended_at"] or now) - j["started_at"]
            status = j["status"]
            color = {
                "running": "yellow",
                "done": "green",
                "failed": "red",
                "cancelled": "dim",
            }.get(status, "white")
            log.write(
                f"  [{color}]{jid}[/]  [dim]{j['name']}[/]  "
                f"[{color}]{status}[/]  [dim]{elapsed:.0f}s[/]"
            )
            if j.get("result"):
                log.write(f"     [dim]→ {j['result'][:120]}[/]")

    def _cancel_job(self, job_id: str) -> None:
        if job_id not in self.jobs:
            self._write_system(f"job {job_id} não existe.")
            return
        j = self.jobs[job_id]
        if j["status"] != "running":
            self._write_system(f"job {job_id} já terminou (status={j['status']}).")
            return
        j["cancel"] = True
        self._finish_job(job_id, "cancelled", "cancelado pelo usuário")
        self._write_system(f"⊘ job {job_id} marcado pra cancelar (efetivo no próximo step)")

    # ===== JOBS PERSISTENCE =====

    JOBS_FILE = Path.home() / ".config" / "war-room" / "jobs.json"
    JOBS_TTL_HOURS = 24

    def _save_jobs(self) -> None:
        try:
            self.JOBS_FILE.parent.mkdir(parents=True, exist_ok=True)
            self.JOBS_FILE.write_text(json.dumps(self.jobs, default=str, indent=2))
        except Exception:
            pass  # best-effort, não quebra a sessão

    def _load_jobs(self) -> None:
        if not self.JOBS_FILE.exists():
            return
        try:
            data = json.loads(self.JOBS_FILE.read_text())
        except Exception:
            return
        cutoff = time.time() - self.JOBS_TTL_HOURS * 3600
        kept = 0
        running_recovered = []
        for jid, j in data.items():
            # Drop jobs expirados
            ts = j.get("started_at", 0)
            try:
                ts = float(ts)
            except (TypeError, ValueError):
                ts = 0
            if ts < cutoff:
                continue
            # Jobs que ficaram "running" mas processo morreu: marcar como interrupted
            if j.get("status") == "running":
                j["status"] = "interrupted"
                j["ended_at"] = time.time()
                j["result"] = "processo encerrado antes de completar"
                running_recovered.append(jid)
            self.jobs[jid] = j
            # Atualiza counter pra evitar colisão de IDs
            try:
                n = int(jid.replace("job", ""))
                if n > self._job_counter:
                    self._job_counter = n
            except ValueError:
                pass
            kept += 1
        if kept:
            self._write_system(f"📂 {kept} job(s) carregados do disco")
            if running_recovered:
                self._write_system(f"   ⚠ {len(running_recovered)} estavam running e foram marcados como interrupted")

    async def _run_whisper(self, targets, msg):
        """Chamada privada: não posta no history (não vira contexto dos outros)."""
        qdrant_ctx = ""
        if self.cfg.auto_qdrant_search:
            qdrant_ctx = await fetch_context(msg, top_k=3, score_threshold=0.30)
        # Marca pending
        for k in targets:
            self._mark_pending(k)
        # Roda em paralelo sem postar no orch.history
        async for reply in self.orch.fan_out(targets, "Pedro", msg, qdrant_ctx,
                                              on_event_factory=self._make_event_handler):
            # NÃO chama self.orch.post(reply) — fica fora do histórico
            self._write_msg(reply)
            self._mark_done(reply.sender)

    async def _run_runoff(self):
        """Re-vota com apenas os agentes do empate. Usa última proposta."""
        proposta = getattr(self, "_last_vote_proposta", None) or "(proposta perdida)"
        tied = self._last_vote_tied
        self._write_system(f"🗳️  runoff: \"{proposta}\"")
        # Mark pending dos empatados
        for k in tied:
            self._mark_pending(k)
        # Chama vote_one direto pros empatados
        import asyncio as _asyncio
        from war_room.orchestrator import parse_vote
        tasks = {_asyncio.create_task(self.orch.vote_one(k, proposta)): k for k in tied}
        sim = 0; nao = 0
        for coro in _asyncio.as_completed(tasks):
            reply = await coro
            self.orch.post(reply)
            self._write_msg(reply)
            self._mark_done(reply.sender)
            v = parse_vote(reply.text)
            if v is True:
                sim += 1
            elif v is False:
                nao += 1
        outcome = "APROVADO" if sim > nao else "REJEITADO" if nao > sim else "AINDA EMPATE"
        self._write_system(f"📊 RUNOFF: SIM={sim} NÃO={nao} → {outcome}")
        # Limpa tied state se desempatou
        if outcome != "AINDA EMPATE":
            self._last_vote_tied = None

    async def _run_mcp_exec(self, targets, query):
        """Roda call_with_mcp_exec em paralelo pros targets. Mostra tool calls inline."""
        # 1. Qdrant
        qdrant_ctx = ""
        if self.cfg.auto_qdrant_search:
            qdrant_ctx = await fetch_context(query, top_k=5, score_threshold=0.30)
            n = qdrant_ctx.count("• (") if qdrant_ctx else 0
            self._write_system(f"✓ {n} memórias Qdrant" if n else "✓ sem memórias")
        qdrant_ctx = self._inject_skill(self._inject_project_context(qdrant_ctx))

        # 2. Fan-out via call_with_mcp_exec
        import asyncio as _asyncio
        tasks = {}
        for k in targets:
            handler = self._make_event_handler(k)
            tasks[_asyncio.create_task(
                self.orch.call_with_mcp_exec(k, "Pedro", query, qdrant_ctx, on_event=handler)
            )] = k
        for coro in _asyncio.as_completed(tasks):
            reply = await coro
            self.orch.post(reply)
            self._write_msg(reply)
            self._mark_done(reply.sender)
            # Handoffs em mcp-exec também
            if reply.kind == "chat":
                await self._process_handoffs(reply, query, qdrant_ctx)

    # ===== PROJECTS (/project new|open|list|archive|tag) =====

    WAR_PROJECTS_ROOT = Path("/mnt/hd/war-projects")

    AVAILABLE_TEMPLATES = ["python-saas", "nextjs-app", "n8n-workflow-pack", "static-landing"]

    async def _handle_project(self, arg: str) -> None:
        """Sub-comandos de /project."""
        import asyncio as _aio
        import shlex
        log = self.query_one("#chat", RichLog)

        if not arg:
            self._write_system(
                "uso: /project new|open|list|archive|tag — veja /help"
            )
            return

        parts = shlex.split(arg) if arg else []
        sub = parts[0].lower() if parts else ""
        rest = parts[1:]

        if sub == "list":
            await self._project_list()
        elif sub == "new":
            await self._project_new(rest)
        elif sub == "open":
            await self._project_open(rest)
        elif sub == "archive":
            await self._project_archive(rest)
        elif sub == "tag":
            await self._project_tag(rest)
        elif sub == "close":
            self.current_project = None
            self._write_system("✓ projeto fechado (CWD volta pro war-room)")
        else:
            self._write_system(f"sub-comando /project '{sub}' desconhecido. Use list|new|open|archive|tag|close")

    async def _project_list(self) -> None:
        log = self.query_one("#chat", RichLog)
        root = self.WAR_PROJECTS_ROOT
        if not root.exists():
            self._write_system(f"⚠ {root} não existe — diretório não criado ainda")
            return
        ativos = sorted(
            p for p in root.iterdir()
            if p.is_dir() and not p.name.startswith("_") and (p / ".war-room").exists()
        )
        archived_dir = root / "_archived"
        archived = sorted(archived_dir.iterdir()) if archived_dir.exists() else []

        log.write("\n[bold cyan]═══ PROJETOS ═══[/]")
        if ativos:
            log.write("[bold]Ativos:[/]")
            for p in ativos:
                marker = "[bold green]● aberto[/]" if (
                    self.current_project and self.current_project["path"] == str(p)
                ) else "[dim]○[/dim]"
                # ler descrição do yaml
                desc = ""
                yml = p / ".war-room" / "project.yaml"
                if yml.exists():
                    for line in yml.read_text().splitlines():
                        if line.startswith("description:"):
                            desc = line.split(":", 1)[1].strip()
                            break
                log.write(f"  {marker} [bold]{p.name}[/]  [dim]— {desc[:60]}[/]")
        else:
            log.write("  [dim](nenhum projeto ativo)[/]")
        if archived:
            log.write("[bold]Archived:[/]")
            for p in archived:
                if p.is_dir():
                    log.write(f"  [dim]· {p.name}[/]")
        log.write("")

    async def _project_new(self, args: list) -> None:
        """/project new <nome> [template] [-d 'descrição']"""
        import asyncio as _aio
        log = self.query_one("#chat", RichLog)
        if not args:
            self._write_system("uso: /project new <nome> [template] (templates: " +
                               ", ".join(self.AVAILABLE_TEMPLATES) + ")")
            return

        name = args[0].strip().replace(" ", "-").lower()
        template = "python-saas"  # default
        description = ""
        for i, a in enumerate(args[1:], 1):
            if a in self.AVAILABLE_TEMPLATES:
                template = a
            elif a == "-d" and i + 1 < len(args):
                description = args[i + 1]

        # Validar nome
        import re as _re
        if not _re.match(r"^[a-z0-9][a-z0-9\-]*$", name):
            self._write_system(f"⚠ nome inválido: '{name}'. Use a-z, 0-9, hífen.")
            return

        root = self.WAR_PROJECTS_ROOT
        dest = root / name
        if dest.exists():
            self._write_system(f"⚠ projeto '{name}' já existe em {dest}")
            return
        tpl_dir = root / "_templates" / template
        if not tpl_dir.exists():
            self._write_system(f"⚠ template '{template}' não encontrado em {tpl_dir}")
            return

        self._write_system(f"📦 criando '{name}' (template: {template})...")

        # Copiar template
        import shutil
        try:
            shutil.copytree(str(tpl_dir), str(dest))
        except Exception as e:
            self._write_system(f"⚠ erro ao copiar template: {e}")
            return

        # Substituir placeholders
        from datetime import datetime as _dt
        ts = _dt.now().isoformat(timespec="seconds")
        ts_date = ts[:10]
        descr_final = description or f"Projeto {name} criado em {ts_date}"
        name_py = name.replace("-", "_")  # nome python-compatible

        replacements = {
            "__PROJECT_NAME__": name,
            "__PROJECT_DESCRIPTION__": descr_final,
            "__TIMESTAMP__": ts,
            "___TIMESTAMP_DATE___": ts_date,
        }
        # Walk recursivo + substitui em texto + renomeia dirs com __project_name__
        for p in list(dest.rglob("*")):
            if p.is_file():
                try:
                    content = p.read_text(encoding="utf-8")
                    new_content = content
                    for k, v in replacements.items():
                        new_content = new_content.replace(k, v)
                    if "__project_name__" in new_content:
                        new_content = new_content.replace("__project_name__", name_py)
                    if new_content != content:
                        p.write_text(new_content, encoding="utf-8")
                except (UnicodeDecodeError, PermissionError):
                    pass  # binário ou problema de acesso

        # Renomear pastas com __project_name__
        for p in list(dest.rglob("__project_name__")):
            if p.is_dir():
                new_path = p.with_name(name_py)
                p.rename(new_path)

        # git init + initial commit
        async def _gitcmd(*args, cwd=str(dest)):
            proc = await _aio.create_subprocess_exec(
                "git", *args, cwd=cwd,
                stdout=_aio.subprocess.PIPE, stderr=_aio.subprocess.PIPE
            )
            await proc.communicate()
            return proc.returncode

        await _gitcmd("init", "-b", "main")
        await _gitcmd("add", ".")
        await _gitcmd("-c", "user.email=ppedro96@users.noreply.github.com",
                      "-c", "user.name=Pedro Vieira",
                      "commit", "-m", f"chore: initial commit (template {template})")
        await _gitcmd("tag", "v0.1", "-m", "initial structure")

        # Atualizar README raiz com novo projeto
        await self._refresh_root_readme()

        log.write(f"[green]✓ projeto criado:[/] [bold]{dest}[/]")
        log.write(f"  [dim]template: {template}  ·  git: main @ v0.1[/]")
        log.write(f"  [dim]use /project open {name} pra começar[/]")

    async def _project_open(self, args: list) -> None:
        """/project open <nome> — carrega .war-room/ como contexto"""
        log = self.query_one("#chat", RichLog)
        if not args:
            self._write_system("uso: /project open <nome>")
            return
        name = args[0]
        dest = self.WAR_PROJECTS_ROOT / name
        if not dest.exists():
            self._write_system(f"⚠ projeto '{name}' não existe")
            return
        war_dir = dest / ".war-room"
        if not war_dir.exists():
            self._write_system(f"⚠ {dest} não tem .war-room/ — não é projeto war-room")
            return

        # Carregar yaml + briefing
        yml = (war_dir / "project.yaml").read_text(encoding="utf-8") if (war_dir / "project.yaml").exists() else ""
        briefing = (war_dir / "briefing.md").read_text(encoding="utf-8") if (war_dir / "briefing.md").exists() else ""
        decisions = (war_dir / "decisions.md").read_text(encoding="utf-8") if (war_dir / "decisions.md").exists() else ""

        self.current_project = {
            "name": name,
            "path": str(dest),
            "yaml": yml,
            "briefing": briefing,
            "decisions": decisions,
        }

        log.write(f"\n[bold cyan]📂 projeto aberto:[/] [bold]{name}[/]  [dim]({dest})[/]")
        log.write(f"  [dim]project.yaml: {len(yml)} chars  ·  briefing: {len(briefing)} chars  ·  decisions: {len(decisions)} chars[/]")
        log.write(f"  [dim]contexto será injetado nas chamadas dos agentes daqui em diante[/]")
        log.write("")

    async def _project_archive(self, args: list) -> None:
        import shutil
        if not args:
            self._write_system("uso: /project archive <nome>")
            return
        name = args[0]
        src_p = self.WAR_PROJECTS_ROOT / name
        if not src_p.exists():
            self._write_system(f"⚠ projeto '{name}' não existe")
            return
        dst_p = self.WAR_PROJECTS_ROOT / "_archived" / name
        if dst_p.exists():
            self._write_system(f"⚠ já existe em archived: {dst_p}")
            return
        dst_p.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src_p), str(dst_p))
        if self.current_project and self.current_project["name"] == name:
            self.current_project = None
        await self._refresh_root_readme()
        self._write_system(f"✓ '{name}' movido pra _archived/")

    async def _project_tag(self, args: list) -> None:
        """/project tag v0.X [-m mensagem]"""
        import asyncio as _aio
        log = self.query_one("#chat", RichLog)
        if not args:
            self._write_system("uso: /project tag v0.X [-m mensagem]")
            return
        if not self.current_project:
            self._write_system("⚠ nenhum projeto aberto. Use /project open <nome>")
            return
        tag = args[0]
        msg = " ".join(args[args.index("-m") + 1:]) if "-m" in args else f"release {tag}"

        cwd = self.current_project["path"]
        async def _g(*a):
            proc = await _aio.create_subprocess_exec(
                "git", *a, cwd=cwd,
                stdout=_aio.subprocess.PIPE, stderr=_aio.subprocess.PIPE
            )
            out, err = await proc.communicate()
            return proc.returncode, out.decode(), err.decode()

        rc, _, err = await _g("tag", tag, "-m", msg)
        if rc != 0:
            self._write_system(f"⚠ git tag falhou: {err[:200]}")
            return

        # Atualizar CHANGELOG.md (insert no topo)
        from datetime import datetime as _dt
        changelog_path = Path(cwd) / "CHANGELOG.md"
        if changelog_path.exists():
            old_content = changelog_path.read_text(encoding="utf-8")
            new_entry = f"\n## {tag} ({_dt.now().date()})\n- {msg}\n"
            # Inserir após o título
            lines = old_content.splitlines(keepends=True)
            for i, line in enumerate(lines):
                if line.startswith("# Changelog"):
                    lines.insert(i + 1, new_entry)
                    break
            else:
                lines.insert(0, f"# Changelog{new_entry}")
            changelog_path.write_text("".join(lines), encoding="utf-8")
        log.write(f"[green]✓ tag {tag} criada em {self.current_project['name']}[/]")
        log.write(f"  [dim]msg: {msg}[/]")
        log.write(f"  [dim]CHANGELOG.md atualizado[/]")

    async def _refresh_root_readme(self) -> None:
        """Atualiza README.md raiz com lista auto de projetos."""
        root = self.WAR_PROJECTS_ROOT
        readme = root / "README.md"
        if not readme.exists():
            return
        ativos = sorted(
            p for p in root.iterdir()
            if p.is_dir() and not p.name.startswith("_") and (p / ".war-room").exists()
        )
        archived_dir = root / "_archived"
        archived = sorted(archived_dir.iterdir()) if archived_dir.exists() else []

        new_block_lines = []
        if ativos:
            for p in ativos:
                desc = ""
                yml = p / ".war-room" / "project.yaml"
                if yml.exists():
                    for line in yml.read_text().splitlines():
                        if line.startswith("description:"):
                            desc = line.split(":", 1)[1].strip()
                            break
                new_block_lines.append(f"- [{p.name}](./{p.name}/) — {desc}")
        else:
            new_block_lines.append("_(nenhum projeto ainda — use /project new no War Room)_")

        new_block = "\n".join(new_block_lines)
        content = readme.read_text(encoding="utf-8")
        import re as _re
        content = _re.sub(
            r"<!-- AUTO_PROJECTS_LIST_START -->.*?<!-- AUTO_PROJECTS_LIST_END -->",
            f"<!-- AUTO_PROJECTS_LIST_START -->\n{new_block}\n<!-- AUTO_PROJECTS_LIST_END -->",
            content,
            flags=_re.DOTALL,
        )
        readme.write_text(content, encoding="utf-8")

    def _inject_project_context(self, qdrant_ctx: str) -> str:
        """Prepend contexto do projeto aberto (yaml + briefing + decisions) ao qdrant_ctx."""
        if not self.current_project:
            return qdrant_ctx
        p = self.current_project
        block = (
            f"[PROJETO ATIVO: {p['name']}]\n"
            f"Path: {p['path']}\n"
            f"---\n"
            f"## project.yaml\n{p['yaml']}\n"
            f"## briefing.md\n{p['briefing'][:2500]}\n"
            f"## decisions.md\n{p['decisions'][:1500]}\n"
            f"---\n[FIM CONTEXTO DO PROJETO]\n\n"
        )
        return block + (qdrant_ctx or "")

    # ===== SYNC (git pull + hot reload sem perder chat) =====

    async def _handle_sync(self, arg: str) -> None:
        """Sincroniza war-room com GitHub e recarrega módulos em runtime.
        
        /sync       → git pull --ff-only + reload personas/adapters/orchestrator
        /sync check → mostra HEAD local + se há commits remotos
        
        IMPORTANTE: app.py não pode ser recarregado em runtime (é a classe que
        está executando agora). Se /sync detectar mudanças em app.py, avisa
        Pedro pra fazer restart manual (Ctrl+C + ./run.sh).
        """
        import asyncio as _asyncio
        import subprocess as _sp
        from pathlib import Path as _P

        repo = _P.home() / "insight360" / "war-room"
        log = self.query_one("#chat", RichLog)

        # Helper pra rodar git sem bloquear o loop
        async def _git(*args, timeout=30):
            proc = await _asyncio.create_subprocess_exec(
                "git", *args, cwd=str(repo),
                stdout=_asyncio.subprocess.PIPE,
                stderr=_asyncio.subprocess.PIPE,
            )
            try:
                out, err = await _asyncio.wait_for(proc.communicate(), timeout=timeout)
            except _asyncio.TimeoutError:
                proc.kill()
                return (1, "", f"timeout {timeout}s")
            return (proc.returncode, out.decode("utf-8", "replace"),
                    err.decode("utf-8", "replace"))

        # --- /sync check: só mostra status ---
        if arg == "check":
            self._write_system("🔍 verificando estado do repo...")
            rc, branch, _ = await _git("rev-parse", "--abbrev-ref", "HEAD")
            rc2, head, _ = await _git("rev-parse", "--short", "HEAD")
            rc3, head_msg, _ = await _git("log", "-1", "--format=%s")
            log.write(f"  [dim]branch:[/] {branch.strip()}")
            log.write(f"  [dim]HEAD:[/]   {head.strip()} — {head_msg.strip()}")
            # fetch sem merge pra comparar
            rc4, _, fetch_err = await _git("fetch", "--quiet", "origin")
            if rc4 != 0:
                log.write(f"  [yellow]⚠ fetch falhou:[/] {fetch_err[:120]}")
                return
            rc5, behind, _ = await _git("rev-list", "--count", "HEAD..@{upstream}")
            rc6, ahead, _ = await _git("rev-list", "--count", "@{upstream}..HEAD")
            behind, ahead = behind.strip(), ahead.strip()
            if behind == "0" and ahead == "0":
                log.write("  [green]✓ sincronizado com origin[/]")
            elif behind != "0":
                log.write(f"  [yellow]⇩ {behind} commit(s) atrás[/] — use /sync pra puxar")
                rc7, log_remote, _ = await _git("log", "--oneline",
                                                  f"-{min(int(behind), 5)}", "HEAD..@{upstream}")
                for line in log_remote.strip().splitlines():
                    log.write(f"    [dim]{line}[/]")
            if ahead != "0":
                log.write(f"  [cyan]⇧ {ahead} commit(s) local não pushed[/]")
            return

        # --- /sync (default): pull + reload ---
        self._write_system("🔄 sincronizando com origin/main...")
        rc1, _, _ = await _git("rev-parse", "--short", "HEAD")
        old_head = rc1 and "?" or _

        # Capturar HEAD antes
        _, old_head, _ = await _git("rev-parse", "--short", "HEAD")
        old_head = old_head.strip()

        # Status: nenhum uncommitted change que atrapalhe pull?
        rc, dirty, _ = await _git("status", "--porcelain")
        if dirty.strip():
            log.write("  [yellow]⚠ working tree tem mudanças locais:[/]")
            for line in dirty.strip().splitlines()[:5]:
                log.write(f"    [dim]{line}[/]")
            log.write("  [dim]→ /sync vai usar --ff-only, abortará se houver conflito[/]")

        # Pull
        rc, out, err = await _git("pull", "--ff-only", "origin", "main", timeout=60)
        if rc != 0:
            self._write_system(f"⚠ git pull falhou (exit {rc}):")
            for line in (err or out).strip().splitlines()[:6]:
                log.write(f"    [red]{line}[/]")
            return

        _, new_head, _ = await _git("rev-parse", "--short", "HEAD")
        new_head = new_head.strip()

        if old_head == new_head:
            self._write_system(f"✓ já estava em {old_head} — nada pra recarregar")
            return

        # Listar arquivos mudados entre old_head e new_head
        _, diff_out, _ = await _git("diff", "--name-only", old_head, new_head)
        changed_files = [f.strip() for f in diff_out.strip().splitlines() if f.strip()]
        log.write(f"  [green]✓ {old_head} → {new_head}[/]  [dim]({len(changed_files)} arquivo(s))[/]")
        for f in changed_files[:10]:
            log.write(f"    [dim]· {f}[/]")
        if len(changed_files) > 10:
            log.write(f"    [dim]... +{len(changed_files)-10} mais[/]")

        # Decidir o que dá pra recarregar
        py_files = [f for f in changed_files if f.startswith("war_room/") and f.endswith(".py")]
        app_changed = "war_room/app.py" in py_files
        # Módulos seguros pra reload (não pode reload app.py em runtime)
        reloadable = [f for f in py_files if f != "war_room/app.py"]

        if not py_files:
            self._write_system("✓ nenhum .py modificado — nada pra recarregar")
            return

        # Avisar sobre jobs running antes do reload
        running_jobs = [jid for jid, j in self.jobs.items() if j["status"] == "running"]
        if running_jobs:
            log.write(f"  [yellow]⚠ {len(running_jobs)} job(s) running serão preservados, "
                      f"mas usarão CÓDIGO ANTIGO até terminarem[/]")

        # Hot reload
        if reloadable:
            log.write(f"  [cyan]🔁 recarregando {len(reloadable)} módulo(s)...[/]")
            import importlib
            import sys as _sys
            # Ordem importa: módulos sem deps primeiro
            reload_order = [
                "war_room.qdrant",
                "war_room.transcripts",
                "war_room.config",
                "war_room.personas",
                "war_room.adapters",
                "war_room.orchestrator",
            ]
            reloaded = []
            failed = []
            for mod_name in reload_order:
                mod_file = mod_name.replace(".", "/") + ".py"
                if mod_file not in py_files:
                    continue
                if mod_name not in _sys.modules:
                    continue
                try:
                    importlib.reload(_sys.modules[mod_name])
                    reloaded.append(mod_name)
                except Exception as e:
                    failed.append((mod_name, str(e)[:120]))
            for m in reloaded:
                log.write(f"    [green]✓ {m}[/]")
            for m, err in failed:
                log.write(f"    [red]✗ {m}: {err}[/]")

            # Reconstruir orchestrator preservando state
            if "war_room.personas" in reloaded or "war_room.orchestrator" in reloaded:
                try:
                    from war_room.personas import build_personas
                    from war_room.orchestrator import Orchestrator
                    import os as _os

                    # Preservar state
                    old_history = self.orch.history
                    old_active_skill = self.active_skill

                    new_personas = build_personas(self.cfg.openrouter_model)
                    for p in new_personas:
                        in_config = p.key in self.cfg.enabled_agents
                        if p.key == "grok-imagine":
                            p.enabled = in_config and bool(_os.environ.get("XAI_API_KEY"))
                        else:
                            p.enabled = in_config

                    self.orch = Orchestrator(
                        new_personas,
                        semaphore=self.cfg.semaphore,
                        auto_save_qdrant=self.cfg.auto_qdrant_save,
                    )
                    # Restaurar history
                    self.orch.history.extend(old_history)
                    # Skill ativa permanece (já está em self.active_skill)
                    log.write(f"  [green]✓ Orchestrator reconstruído ({len(self.orch.personas)} personas, history preservada)[/]")
                except Exception as e:
                    log.write(f"  [red]✗ falha ao reconstruir Orchestrator: {type(e).__name__}: {e}[/]")
                    log.write(f"  [yellow]→ módulos recarregados mas Orchestrator pode estar inconsistente.[/]")
                    log.write(f"  [yellow]   recomendo restart manual (Ctrl+C + ./run.sh).[/]")

        # Aviso final sobre app.py
        if app_changed:
            self._write_system(
                "⚠ war_room/app.py mudou — não dá pra recarregar em runtime. "
                "Saia com /quit e rode ./run.sh pra aplicar as mudanças do app."
            )
        else:
            self._write_system(f"✓ sync completo: {old_head} → {new_head}")

    def _load_last_transcript(self) -> None:
        """Carrega último transcript salvo e injeta no orch.history (read-only context)."""
        from pathlib import Path
        transcripts_dir = Path.home() / "insight360" / "war-room" / "transcripts"
        if not transcripts_dir.exists():
            self._write_system("sem dir de transcripts.")
            return
        files = sorted(transcripts_dir.glob("session-*.md"), reverse=True)
        # Pula o transcript da sessão atual
        current_path = str(self.transcript.path)
        for f in files:
            if str(f) == current_path:
                continue
            content = f.read_text(encoding="utf-8")
            self._write_system(f"📂 carregando {f.name} ({len(content)} chars) como contexto...")
            # Injeta como msg system única — não polui o display, só vira recent_chat
            from war_room.orchestrator import ChatMessage
            ctx_msg = ChatMessage(
                sender="system",
                text=f"[CONTEXTO DA SESSÃO ANTERIOR - {f.name}]\n" + content[-3000:],
                kind="system",
            )
            self.orch.history.append(ctx_msg)
            self._write_system(f"✓ últimos 3KB injetados no contexto. Agentes verão isso na próxima msg.")
            return
        self._write_system("nenhum transcript anterior encontrado.")

    # ===== SKILL BRIDGE =====

    SKILL_SEARCH_PATHS = [
        Path.home() / "insight360" / "skills",
        Path.home() / ".config" / "Claude" / "local-agent-mode-sessions" / "skills-plugin",
    ]

    def _find_skill(self, name: str) -> Path | None:
        """Procura SKILL.md em múltiplos paths conhecidos. Suporta match exato e prefixo.
        Usa iterdir + rglob fallback porque rglob não segue symlinks de DIR."""
        name = name.lower()
        candidates = []
        for base in self.SKILL_SEARCH_PATHS:
            if not base.exists():
                continue
            # 1. iterdir direto (segue symlinks de DIR)
            try:
                for child in base.iterdir():
                    if child.is_dir() or child.is_symlink():
                        skill_md = child / "SKILL.md"
                        if skill_md.exists():
                            parent_name = child.name.lower()
                            if parent_name == name:
                                return skill_md
                            if parent_name.startswith(name):
                                candidates.append((parent_name, skill_md))
            except OSError:
                pass
            # 2. rglob como fallback (pega skills em subdirs profundos como Claude config)
            try:
                for skill_md in base.rglob("SKILL.md"):
                    parent_name = skill_md.parent.name.lower()
                    if parent_name == name:
                        return skill_md
                    if parent_name.startswith(name):
                        candidates.append((parent_name, skill_md))
            except OSError:
                pass
        if len(candidates) == 1:
            return candidates[0][1]
        if candidates:
            candidates.sort(key=lambda c: len(c[0]))
            return candidates[0][1]
        return None

    def _list_skills(self) -> list[tuple[str, Path]]:
        """Lista todas as skills disponíveis com path.
        Combina iterdir + rglob pra pegar tanto symlinks de DIR quanto subdirs profundos."""
        seen_names = set()
        result = []
        for base in self.SKILL_SEARCH_PATHS:
            if not base.exists():
                continue
            # iterdir primeiro (symlinks de DIR)
            try:
                for child in base.iterdir():
                    if child.is_dir() or child.is_symlink():
                        skill_md = child / "SKILL.md"
                        if skill_md.exists() and child.name not in seen_names:
                            seen_names.add(child.name)
                            result.append((child.name, skill_md))
            except OSError:
                pass
            # rglob (subdirs)
            try:
                for skill_md in base.rglob("SKILL.md"):
                    name = skill_md.parent.name
                    if name not in seen_names:
                        seen_names.add(name)
                        result.append((name, skill_md))
            except OSError:
                pass
        return sorted(result, key=lambda x: x[0])

    def _handle_skill_cmd(self, arg: str) -> None:
        arg = arg.strip()
        if not arg or arg == "list":
            skills = self._list_skills()
            if not skills:
                self._write_system("nenhuma SKILL.md encontrada nos paths conhecidos.")
                return
            log = self.query_one("#chat", RichLog)
            log.write("\n[bold cyan]═══ SKILLS DISPONÍVEIS ═══[/]")
            for name, path in skills:
                active = " [green](ativa)[/]" if self.active_skill and self.active_skill["name"] == name else ""
                log.write(f"  • [bold]{name}[/]{active}  [dim]{path}[/]")
            log.write("\n[dim]Use /skill <nome> pra ativar, /skill clear pra remover.[/]")
            return

        if arg == "clear":
            if self.active_skill:
                self._write_system(f"🧹 skill '{self.active_skill['name']}' removida do contexto")
                self.active_skill = None
            else:
                self._write_system("nenhuma skill ativa.")
            return

        # Carrega skill por nome
        path = self._find_skill(arg)
        if not path:
            self._write_system(f"skill '{arg}' não encontrada. Use /skill list pra ver disponíveis.")
            return
        try:
            content = path.read_text(encoding="utf-8")
        except Exception as e:
            self._write_system(f"erro lendo {path}: {e}")
            return
        skill_name = path.parent.name
        self.active_skill = {
            "name": skill_name,
            "path": str(path),
            "content": content,
        }
        size_kb = len(content) / 1024
        self._write_system(
            f"📚 skill '[bold]{skill_name}[/]' carregada ({size_kb:.1f}KB) — "
            f"injetada no system prompt das próximas chamadas"
        )

    async def _run_exec_tracked(self, job_id: str):
        """execute_plan tracked como job — checa cancel entre steps."""
        plan = self._last_plan
        objective = self._last_objective
        qdrant_ctx = self._last_qdrant_ctx
        step_count = 0
        try:
            async for msg in self.orch.execute_plan(plan, objective, qdrant_ctx):
                # Check cancel
                if self.jobs.get(job_id, {}).get("cancel"):
                    self._write_system(f"⊘ {job_id} cancelado.")
                    return
                self.orch.post(msg) if msg.kind != "system" else None
                self._write_msg(msg)
                if msg.sender in self.orch.personas:
                    self._mark_done(msg.sender)
                self._refresh_status()
                if msg.kind != "system":
                    step_count += 1
            self._finish_job(job_id, "done", f"{step_count} steps executados")
        except Exception as e:
            self._finish_job(job_id, "failed", f"{type(e).__name__}: {e}")
            raise

    def action_clear(self) -> None:
        self.query_one("#chat", RichLog).clear()
