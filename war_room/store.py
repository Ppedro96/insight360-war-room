"""Pool de contexto compartilhado do War Room — SQLite WAL local.

Persiste mensagens e ações de TODOS os agentes num único store pra:
  - cada agente ver o que os outros falaram/fizeram (sessão atual + janela global)
  - contexto por token-budget em vez de corte fixo de 15 msgs
  - base pro cost tracker (tokens/USD por agente)
  - trilha causal de ações write (audit + causalidade por arquivo/MCP)

Arquivo: ~/.config/war-room/warroom.db (override via env WARROOM_DB).
Toda escrita é best-effort (try/except) — o store NUNCA derruba o chat.
"""
import os
import time
import json
import sqlite3
import threading
from pathlib import Path
from datetime import datetime

DB_PATH = Path(os.environ.get(
    "WARROOM_DB", str(Path.home() / ".config" / "war-room" / "warroom.db")
))

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT    NOT NULL,
    ts         REAL    NOT NULL,
    agent      TEXT    NOT NULL,
    kind       TEXT    NOT NULL DEFAULT 'chat',
    content    TEXT    NOT NULL,
    duration   REAL,
    tokens     INTEGER,
    cost_usd   REAL
);
CREATE TABLE IF NOT EXISTS actions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT    NOT NULL,
    ts         REAL    NOT NULL,
    agent      TEXT    NOT NULL,
    type       TEXT    NOT NULL,
    target     TEXT,
    summary    TEXT,
    raw        TEXT
);
CREATE INDEX IF NOT EXISTS idx_msg_session ON messages(session_id, id);
CREATE INDEX IF NOT EXISTS idx_act_session ON actions(session_id, id);
CREATE INDEX IF NOT EXISTS idx_act_ts ON actions(ts);
"""

# Teto de chars do contexto injetado: o prompt vai inteiro no argv (1 argumento;
# MAX_ARG_STRLEN ~128KB no Linux). Cap defensivo até o prompt migrar pra stdin.
_MAX_CTX_CHARS = 60000


class WarRoomStore:
    """Store SQLite WAL thread-safe (lock interno). Best-effort em tudo."""

    def __init__(self, db_path=None):
        self.path = Path(db_path or DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # ---------- writes ----------
    def log_message(self, session_id, agent, content, kind="chat",
                    duration=None, tokens=None, cost_usd=None):
        if not content:
            return
        try:
            with self._lock:
                self._conn.execute(
                    "INSERT INTO messages(session_id,ts,agent,kind,content,duration,tokens,cost_usd) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (session_id, time.time(), agent, kind, content, duration, tokens, cost_usd),
                )
                self._conn.commit()
        except Exception:
            pass

    def log_action(self, session_id, agent, type, target=None, summary=None, raw=None):
        try:
            if raw is not None and not isinstance(raw, str):
                raw = json.dumps(raw, ensure_ascii=False, default=str)
            with self._lock:
                self._conn.execute(
                    "INSERT INTO actions(session_id,ts,agent,type,target,summary,raw) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (session_id, time.time(), agent, type, target, summary, raw),
                )
                self._conn.commit()
        except Exception:
            pass

    # ---------- reads ----------
    def recent_actions(self, session_id, limit=12, global_window_s=86400):
        """Ações da sessão atual + ações globais recentes (janela). Ordem cronológica."""
        try:
            cutoff = time.time() - global_window_s
            with self._lock:
                rows = self._conn.execute(
                    "SELECT ts,agent,type,target,summary FROM actions "
                    "WHERE session_id=? OR ts>=? ORDER BY id DESC LIMIT ?",
                    (session_id, cutoff, limit),
                ).fetchall()
            return list(reversed(rows))
        except Exception:
            return []

    def recent_messages(self, session_id, token_budget=80000):
        """Mensagens da sessão (recentes primeiro), cortadas por budget aprox (4 chars/token)."""
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT ts,agent,kind,content FROM messages "
                    "WHERE session_id=? ORDER BY id DESC",
                    (session_id,),
                ).fetchall()
        except Exception:
            return []
        char_budget = max(1, token_budget) * 4
        out, used = [], 0
        for ts, agent, kind, content in rows:
            c = len(content or "")
            if used + c > char_budget and out:
                break
            out.append((ts, agent, kind, content))
            used += c
        return list(reversed(out))

    def total_cost(self, session_id=None):
        try:
            with self._lock:
                if session_id:
                    r = self._conn.execute(
                        "SELECT COALESCE(SUM(cost_usd),0),COALESCE(SUM(tokens),0) "
                        "FROM messages WHERE session_id=?", (session_id,)).fetchone()
                else:
                    r = self._conn.execute(
                        "SELECT COALESCE(SUM(cost_usd),0),COALESCE(SUM(tokens),0) "
                        "FROM messages").fetchone()
            return {"cost_usd": r[0] or 0.0, "tokens": r[1] or 0}
        except Exception:
            return {"cost_usd": 0.0, "tokens": 0}

    def invocations(self, agents, windows):
        """Conta mensagens por agente em cada janela temporal rolling.
        agents: lista de keys. windows: dict {label: segundos}.
        Retorna {agent: {label: count}}. Usado pra estimar uso por janela."""
        out = {a: {w: 0 for w in windows} for a in agents}
        if not agents or not windows:
            return out
        now = time.time()
        ph = ",".join("?" * len(agents))
        try:
            with self._lock:
                for w, secs in windows.items():
                    cutoff = now - secs
                    rows = self._conn.execute(
                        f"SELECT agent, COUNT(*) FROM messages "
                        f"WHERE ts>=? AND agent IN ({ph}) GROUP BY agent",
                        (cutoff, *agents),
                    ).fetchall()
                    for agent, cnt in rows:
                        if agent in out:
                            out[agent][w] = cnt
        except Exception:
            pass
        return out

    def build_context(self, session_id, token_budget=16000, action_limit=12):
        """String pronta pra injetar em {recent_chat}: ações da equipe + chat por budget."""
        parts = []
        acts = self.recent_actions(session_id, limit=action_limit)
        if acts:
            lines = []
            for ts, agent, typ, target, summary in acts:
                hm = datetime.fromtimestamp(ts).strftime("%H:%M")
                tgt = f" {target}" if target else ""
                sm = f" \u2014 {summary}" if summary else ""
                lines.append(f"[{hm}] {agent} \u00b7 {typ}{tgt}{sm}")
            parts.append("A\u00c7\u00d5ES RECENTES DA EQUIPE (quem fez o qu\u00ea):\n" + "\n".join(lines))
        actions_chars = len(parts[0]) if parts else 0
        msgs = self.recent_messages(session_id, token_budget=token_budget)
        if msgs:
            lines = []
            for ts, agent, kind, content in msgs:
                hm = datetime.fromtimestamp(ts).strftime("%H:%M")
                tag = "" if kind == "chat" else f"({kind}) "
                lines.append(f"[{hm}] {agent}: {tag}{content}")
            msg_block = "\n".join(lines)
            # Cap só nas MENSAGENS (preserva o bloco de ações — a parte mais
            # valiosa da pool). Protege MAX_ARG_STRLEN sem perder "quem fez o quê".
            budget = _MAX_CTX_CHARS - actions_chars - 50
            if budget > 0 and len(msg_block) > budget:
                msg_block = "(...contexto antigo truncado...)\n" + msg_block[-budget:]
            parts.append(msg_block)
        return "\n\n".join(parts)
