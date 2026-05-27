#!/usr/bin/env python3
"""
qdrant-insight-mcp — MCP server exposing Insight 360 Qdrant memory.

Two tools:
  - memoria_buscar: semantic search in Qdrant via n8n webhook
  - memoria_salvar: store new memory via n8n webhook

Backed by n8n webhooks at your-n8n.example.com.
"""
import os
import sys
import requests
from typing import Optional
from mcp.server.fastmcp import FastMCP

BASE_URL = os.environ.get(
    "INSIGHT_QDRANT_BASE",
    "https://your-n8n.example.com"
)
TIMEOUT = int(os.environ.get("INSIGHT_QDRANT_TIMEOUT", "30"))

mcp = FastMCP("qdrant-insight")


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
    Busca semantica na memoria persistente Qdrant da Insight 360.

    Use SEMPRE antes de tarefa nao-trivial: antes de mexer em workflow n8n,
    schema Supabase, afirmar que algo existe/funciona, ou criar tarefa Notion.

    Args:
        query: Pergunta em portugues natural (obrigatorio). Pode misturar
            termos tecnicos. Ex: "worker disparo wpp bug scheduler zombie".
        top_k: Numero de resultados (default 10). Use 8-15 pra contexto amplo.
        score_threshold: Limite minimo de similaridade (default 0.30).
            0.25-0.35 = recall amplo. 0.40+ = precisao alta.
        projeto: Filtro opcional. Valores: igcomment, wpp, pool, insightgpt,
            sms, infra, flowise, _ideias, _meta, geral.
        tipo: Filtro opcional. Valores: workflow, bug, concluido, configuracao,
            arquitetura, diretiva, ideia, futuro, learning, pendencias.
        origem: Filtro opcional. Valores: claude (padrao), agent_X, pedro.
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
    Salva nova memoria no Qdrant da Insight 360.

    Use ao final de CADA conversa com fato novo: bug + fix aplicado, ID de
    workflow novo, decisao arquitetural, learning sobre tool/API, credencial
    nova, schema/migracao aplicada, estado de pendencia.

    Boas praticas:
    - Granularidade: 2 memorias focadas (uma tecnica, uma de projeto) > 1 longona
    - Texto denso: inclua IDs, endpoints, comandos exatos no conteudo
    - Tags uteis: [<componente>, <acao>, <estado>]
    - Tipo correto: nao usar tudo como "learning"

    Args:
        conteudo: Texto denso da memoria. Inclua IDs/endpoints/comandos exatos.
        projeto: igcomment, wpp, pool, insightgpt, sms, infra, flowise,
            _ideias, _meta, geral.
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
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    return r.json()


if __name__ == "__main__":
    mcp.run()
