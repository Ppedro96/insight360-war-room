"""Limites de uso do Claude (janelas 5h e 7d) — mesma técnica do plasmoid
org.kde.plasma.claudelimits, reescrita em Python puro (sem depender do widget KDE).

Lê o OAuth token de ~/.claude/.credentials.json, faz uma chamada mínima
(haiku, max_tokens=1) em api.anthropic.com e extrai os headers
anthropic-ratelimit-unified-*. Cache de 15 min (igual o widget) pra não bater
a API a cada render. Best-effort: nunca levanta exceção pra fora.
"""
import json
import time
from pathlib import Path
import httpx

_CREDS = Path.home() / ".claude" / ".credentials.json"
_TTL = 900  # 15 min
_CACHE = {"ts": 0.0, "data": None}


def _token():
    try:
        d = json.loads(_CREDS.read_text())
        o = d["claudeAiOauth"]
        return o["accessToken"], o.get("subscriptionType", "")
    except Exception:
        return None, ""


def _reset_in(ts_str):
    try:
        mins = round((int(ts_str) - time.time()) / 60)
        if mins < 0:
            return "now"
        if mins < 60:
            return f"{mins}m"
        h = round(mins / 60)
        return f"{h}h" if h < 24 else f"{round(h / 24)}d"
    except Exception:
        return None


def claude_limits(force=False):
    """{status, h5(0-1), d7(0-1), h5_reset, d7_reset, plan, updated_at} ou None.
    Devolve o último cache válido em caso de falha."""
    now = time.time()
    if not force and _CACHE["data"] is not None and now - _CACHE["ts"] < _TTL:
        return _CACHE["data"]
    token, plan = _token()
    if not token:
        return _CACHE["data"]
    try:
        r = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "Authorization": f"Bearer {token}",
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={"model": "claude-haiku-4-5-20251001", "max_tokens": 1,
                  "messages": [{"role": "user", "content": "hi"}]},
            timeout=10,
        )
        h = {k.lower(): v for k, v in r.headers.items()}

        def gf(name):
            try:
                return float(h.get(name, ""))
            except (TypeError, ValueError):
                return None

        data = {
            "status": h.get("anthropic-ratelimit-unified-status"),
            "h5": gf("anthropic-ratelimit-unified-5h-utilization"),
            "d7": gf("anthropic-ratelimit-unified-7d-utilization"),
            "h5_reset": _reset_in(h.get("anthropic-ratelimit-unified-5h-reset")),
            "d7_reset": _reset_in(h.get("anthropic-ratelimit-unified-7d-reset")),
            "plan": plan,
            "updated_at": int(now),
        }
        if data["h5"] is not None or data["d7"] is not None:
            _CACHE.update(ts=now, data=data)
            return data
    except Exception:
        pass
    return _CACHE["data"]


# Janela + teto ESTIMADO por agente (ajustável). Claude usa fonte real (header).
# (window_label, window_seconds, cap_estimado). Cap = quantas invocações via
# War Room equivalem a "cheio" na janela — chute calibrável, não número oficial.
AGENT_WINDOWS = {
    "codex":       ("5h",  5 * 3600,    60),
    "gemini":      ("dia", 24 * 3600, 1000),   # free Google login ~1000 req/dia
    "antigravity": ("dia", 24 * 3600,  100),
    "grok":        ("mês", 30 * 86400, 500),
    "opencode":    ("dia", 24 * 3600,  200),
    "cursor":      ("dia", 24 * 3600,  150),
    "copilot":     ("mês", 30 * 86400, 300),
}


def estimated_usage(store, agents=None):
    """Uso ESTIMADO por agente (não-Claude) via invocações no store.
    Retorna {agent: {label, frac(0-1), count, cap}}. Best-effort.
    'frac' = invocações na janela / cap estimado (saturado em 1.0)."""
    if store is None:
        return {}
    cfg = {a: AGENT_WINDOWS[a] for a in (agents or AGENT_WINDOWS)
           if a in AGENT_WINDOWS}
    if not cfg:
        return {}
    windows = {label: secs for (label, secs, _cap) in cfg.values()}
    try:
        counts = store.invocations(list(cfg.keys()), windows)
    except Exception:
        return {}
    out = {}
    for ag, (label, _secs, cap) in cfg.items():
        cnt = counts.get(ag, {}).get(label, 0)
        frac = (cnt / cap) if cap else 0.0
        out[ag] = {"label": label, "frac": max(0.0, min(1.0, frac)),
                   "count": cnt, "cap": cap}
    return out


if __name__ == "__main__":
    print(json.dumps(claude_limits(force=True), indent=2))