"""Cliente Qdrant via webhooks n8n. Endpoint via env QDRANT_BASE (fallback: .env do projeto)."""
import os
import httpx
from pathlib import Path
from typing import Optional

_BASE_CACHE = None


def _qdrant_base() -> str:
    """Endpoint do n8n. Prioriza env QDRANT_BASE; se ausente, lê do .env do projeto."""
    global _BASE_CACHE
    if _BASE_CACHE is not None:
        return _BASE_CACHE
    v = os.environ.get("QDRANT_BASE", "").strip()
    if not v:
        try:
            env = Path(__file__).resolve().parent.parent / ".env"
            for line in env.read_text().splitlines():
                s = line.strip()
                if s.startswith("QDRANT_BASE=") and not s.startswith("#"):
                    v = s.split("=", 1)[1].strip().strip('"').strip("'")
                    break
        except Exception:
            v = ""
    _BASE_CACHE = v
    return v


async def memoria_buscar(
    query: str,
    top_k: int = 5,
    score_threshold: float = 0.30,
    projeto: Optional[str] = None,
    tipo: Optional[str] = None,
    tags: Optional[list[str]] = None,
) -> dict:
    """Busca semântica na memória persistente."""
    base = _qdrant_base()
    if not base:
        return {"resultados": []}
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(
            f"{base}/webhook/memoria-buscar",
            json={
                "query": query,
                "top_k": top_k,
                "score_threshold": score_threshold,
                "filtros": {
                    "projeto": projeto,
                    "tipo": tipo,
                    "origem": None,
                    "tags": tags,
                },
            },
        )
        r.raise_for_status()
        return r.json()


async def memoria_salvar(
    conteudo: str,
    projeto: str,
    tipo: str,
    tags: Optional[list[str]] = None,
    origem: str = "war-room",
) -> dict:
    """Salva fato novo na memória persistente."""
    base = _qdrant_base()
    if not base:
        return {}
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(
            f"{base}/webhook/memoria-salvar",
            json={
                "conteudo": conteudo,
                "projeto": projeto,
                "tipo": tipo,
                "origem": origem,
                "tags": tags or [],
            },
        )
        r.raise_for_status()
        return r.json()


async def fetch_context(query: str, top_k: int = 5,
                         score_threshold: float = 0.30) -> str:
    """
    Busca no Qdrant e formata resultado como bloco pra injetar no prompt.
    Retorna string vazia se sem resultados ou em caso de erro.
    """
    try:
        d = await memoria_buscar(query, top_k=top_k,
                                  score_threshold=score_threshold)
    except Exception:
        return ""

    resultados = d.get("resultados", [])
    if not resultados:
        return ""

    lines = ["[CONTEXTO DA MEMÓRIA QDRANT]"]
    for r in resultados:
        proj = r.get("projeto", "?")
        tipo = r.get("tipo", "?")
        tags = r.get("tags", [])
        score = r.get("score", 0)
        conteudo = r.get("conteudo", "")[:600]
        tags_str = f" [{','.join(tags[:4])}]" if tags else ""
        lines.append(
            f"\n• ({proj}/{tipo}, score={score:.2f}{tags_str})\n  {conteudo}"
        )
    lines.append("\n[FIM DA MEMÓRIA]\n")
    return "\n".join(lines)
