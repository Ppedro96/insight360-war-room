#!/usr/bin/env bash
# qdrant-insight MCP server launcher
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$DIR/.venv/bin/python3" "$DIR/server.py"
