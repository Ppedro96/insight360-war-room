#!/usr/bin/env python3
"""
qdrant-insight-mcp — MCP server exposing a Qdrant memory via n8n webhooks.

Two tools:
  - memoria_buscar: semantic search in Qdrant via n8n webhook
  - memoria_salvar: store new memory via n8n webhook

Endpoint configurável via env INSIGHT_QDRANT_BASE.
"""
import json
import os
from pathlib import Path
import sys
import requests
from typing import Optional
from mcp.server.fastmcp import FastMCP

BASE_URL = os.environ.get("INSIGHT_QDRANT_BASE") or os.environ.get("QDRANT_BASE", "")
TIMEOUT = int(os.environ.get("INSIGHT_QDRANT_TIMEOUT", "30"))

mcp = FastMCP("qdrant-insight")


def _memory_headers(scope: str) -> dict:
    default = Path.home() / "mcp/qdrant-insight/memory-auth.json"
    path = Path(os.environ.get("INSIGHT_MEMORY_AUTH_FILE", default))
    try:
        key = json.loads(path.read_text()).get(scope)
    except (OSError, ValueError, AttributeError):
        key = None
    return {"X-Insight-Memory-Key": key} if key else {}


@mcp.tool()
def memoria_buscar(
    query: str,
    top_k: int = 10,
    score_threshold: float = 0.30,
    projeto: Optional[str] = None,
    tipo: Optional[str] = None,
    origem: Optional[str] = None,
    tags: Optional[list[str]] = None,
) -> dict:
    """
    Busca semantica na memoria persistente Qdrant.

    Use SEMPRE antes de tarefa nao-trivial: antes de afirmar que algo
    existe/funciona, ou de iniciar trabalho que dependa de contexto anterior.

    Args:
        query: Pergunta em portugues natural (obrigatorio). Pode misturar
            termos tecnicos.
        top_k: Numero de resultados (default 10). Use 8-15 pra contexto amplo.
        score_threshold: Limite minimo de similaridade (default 0.30).
            0.25-0.35 = recall amplo. 0.40+ = precisao alta.
        projeto: Filtro opcional por projeto.
        tipo: Filtro opcional. Ex: workflow, bug, concluido, configuracao,
            arquitetura, diretiva, ideia, futuro, learning, pendencias.
        origem: Filtro opcional por origem.
        tags: Lista de tags pra filtrar (AND).

    Returns:
        dict com {ok, query, filtros, total, resultados:[{id, score, conteudo,
        projeto, tipo, origem, tags, timestamp}]}
    """
    filtros = {
        "projeto": projeto,
        "tipo": tipo,
        "origem": origem,
        "tags": tags,
    }
    payload = {
        "query": query,
        "top_k": top_k,
        "score_threshold": score_threshold,
        "filtros": filtros,
    }
    r = requests.post(
        f"{BASE_URL}/webhook/memoria-buscar",
        json=payload,
        headers=_memory_headers("read"),
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    return r.json()


@mcp.tool()
def memoria_salvar(
    conteudo: str,
    projeto: str,
    tipo: str,
    tags: Optional[list[str]] = None,
    origem: str = "claude",
) -> dict:
    """
    Salva nova memoria no Qdrant.

    Use ao final de CADA conversa com fato novo: bug + fix aplicado, decisao
    arquitetural, learning sobre tool/API, schema/migracao, estado de pendencia.

    Boas praticas:
    - Granularidade: 2 memorias focadas > 1 longona
    - Texto denso: inclua IDs, comandos exatos no conteudo
    - Tags uteis: [<componente>, <acao>, <estado>]
    - Tipo correto: nao usar tudo como "learning"

    Args:
        conteudo: Texto denso da memoria. Inclua IDs/comandos exatos.
        projeto: identificador do projeto.
        tipo: workflow, bug, concluido, configuracao, arquitetura, diretiva,
            ideia, futuro, learning, pendencias.
        tags: Lista de tags livres pra busca futura.
        origem: Default "claude". Use "agent_X" se for outro agente.

    Returns:
        dict com {ok, id, projeto, tipo, tags, timestamp, qdrant_status}
    """
    payload = {
        "conteudo": conteudo,
        "projeto": projeto,
        "tipo": tipo,
        "origem": origem,
        "tags": tags or [],
    }
    r = requests.post(
        f"{BASE_URL}/webhook/memoria-salvar",
        json=payload,
        headers=_memory_headers("write"),
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    return r.json()


if __name__ == "__main__":
    mcp.run()
