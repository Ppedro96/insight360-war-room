#!/usr/bin/env bash
# qdrant-insight MCP server launcher
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Carrega .env do repo (raiz, 2 níveis acima) se existir — pega QDRANT_BASE
ENV_FILE="$DIR/war-room.env"
[ -L "$ENV_FILE" ] || ENV_FILE="$DIR/../../.env"
[ -f "$ENV_FILE" ] && set -a && . "$ENV_FILE" && set +a
exec "$DIR/.venv/bin/python3" "$DIR/server.py"
