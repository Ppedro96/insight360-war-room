#!/usr/bin/env bash
# War Room launcher
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# PATH explícito: subprocess Python NÃO herda PATH do .bashrc quando lançado
# via atalho .desktop / Konsole non-interactive. Adiciona todos os diretórios
# onde os 8 CLIs IA estão instalados.
export PATH="$HOME/.grok/bin:$HOME/.npm-global/bin:$HOME/.opencode/bin:$HOME/.local/bin:$PATH"

export PYTHONPATH="$SCRIPT_DIR:$PYTHONPATH"
exec ./.venv/bin/python3 -m war_room "$@"
