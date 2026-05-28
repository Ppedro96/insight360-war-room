#!/usr/bin/env bash
# install.sh — reinstala o War Room do zero numa máquina que JÁ tem os 6 CLIs auth'd.
# Idempotente: pode rodar várias vezes.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

C_OK="\033[1;32m✓\033[0m"
C_WARN="\033[1;33m⚠\033[0m"
C_FAIL="\033[1;31m✗\033[0m"
C_INFO="\033[1;36m▶\033[0m"

say() { echo -e "$1"; }
section() { echo -e "\n\033[1;35m═══ $1 ═══\033[0m"; }

section "1. Pré-requisitos"
for cmd in python3 git curl; do
  if command -v "$cmd" >/dev/null 2>&1; then
    say "$C_OK $cmd"
  else
    say "$C_FAIL $cmd — instale antes de prosseguir"; exit 1
  fi
done

PY_MAJ=$(python3 -c 'import sys;print(sys.version_info.major)')
PY_MIN=$(python3 -c 'import sys;print(sys.version_info.minor)')
if [ "$PY_MAJ" -lt 3 ] || { [ "$PY_MAJ" -eq 3 ] && [ "$PY_MIN" -lt 10 ]; }; then
  say "$C_FAIL Python ${PY_MAJ}.${PY_MIN} é antigo demais. Precisa >=3.10"; exit 1
fi
say "$C_OK Python ${PY_MAJ}.${PY_MIN}"

section "2. CLIs IA (instale manualmente se faltar — exigem OAuth)"
declare -A CLIS=(
  [claude]="Claude Code — https://docs.anthropic.com/en/docs/claude-code"
  [codex]="Codex CLI"
  [gemini]="Gemini CLI"
  [agy]="Antigravity CLI"
  [grok]="Grok CLI"
  [opencode]="OpenCode (opcional — usamos via OpenRouter HTTP)"
)
MISSING=()
for cli in claude codex gemini agy grok opencode; do
  if command -v "$cli" >/dev/null 2>&1; then
    say "$C_OK $cli"
  else
    say "$C_WARN $cli não encontrado — ${CLIS[$cli]}"
    MISSING+=("$cli")
  fi
done
if [ ${#MISSING[@]} -gt 0 ]; then
  say "$C_WARN Instale os faltantes ANTES e rode esse script de novo. Ou continue só com os que existem."
  read -p "Continuar mesmo assim? (y/N) " GO
  [[ "$GO" =~ ^[yY] ]] || exit 0
fi

section "3. Python venv + dependências"
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
  say "$C_OK venv criado"
else
  say "$C_OK venv já existe"
fi
./.venv/bin/pip install -q --upgrade pip
./.venv/bin/pip install -q -r requirements.txt
say "$C_OK requirements.txt instalado"

section "4. MCP qdrant-insight (stdio Python)"
MCP_DIR="$HOME/mcp/qdrant-insight"
mkdir -p "$MCP_DIR"
cp -f mcp/qdrant-insight/server.py "$MCP_DIR/"
cp -f mcp/qdrant-insight/run.sh "$MCP_DIR/"
chmod +x "$MCP_DIR/run.sh"
if [ ! -d "$MCP_DIR/.venv" ]; then
  python3 -m venv "$MCP_DIR/.venv"
fi
"$MCP_DIR/.venv/bin/pip" install -q --upgrade pip mcp requests
say "$C_OK qdrant-insight instalado em $MCP_DIR"

section "4b. MCP n8n-insight (npm + wrapper)"
# n8n-mcp (community package) — expõe ferramentas pros agentes auditarem n8n
N8N_MCP_DIR="$HOME/mcp/n8n-insight"
mkdir -p "$N8N_MCP_DIR"
if ! command -v n8n-mcp >/dev/null 2>&1; then
  say "Instalando n8n-mcp globalmente via npm..."
  npm i -g n8n-mcp 2>&1 | tail -2
fi
# Wrapper script com env vars do n8n da Insight 360
# Você precisa setar N8N_API_KEY antes de rodar install.sh (ou editar o wrapper depois)
if [ ! -f "$N8N_MCP_DIR/run.sh" ]; then
  N8N_KEY="${N8N_API_KEY:-PUT_YOUR_N8N_API_KEY_HERE}"
  N8N_URL="${N8N_API_URL:-https://your-n8n.example.com}"
  cat > "$N8N_MCP_DIR/run.sh" << EOF
#!/usr/bin/env bash
# Wrapper pro n8n-mcp da Insight 360
export N8N_API_URL="$N8N_URL"
export N8N_API_KEY="$N8N_KEY"
export MCP_MODE="stdio"
export DISABLE_CONSOLE_OUTPUT="true"
exec "\$(command -v n8n-mcp)" "\$@"
EOF
  chmod 700 "$N8N_MCP_DIR/run.sh"
  say "$C_OK wrapper criado: $N8N_MCP_DIR/run.sh"
  [ "$N8N_KEY" = "PUT_YOUR_N8N_API_KEY_HERE" ] && say "$C_WARN ⚠ edite $N8N_MCP_DIR/run.sh e cole sua N8N_API_KEY antes de usar"
else
  say "$C_OK n8n-insight wrapper já existe"
fi
N8N_CMD="$N8N_MCP_DIR/run.sh"

section "5. Configurar MCPs nos CLIs"
# qdrant-insight em cada CLI (todos via stdio command)
QDRANT_CMD="$MCP_DIR/run.sh"

if command -v claude >/dev/null 2>&1; then
  claude mcp add qdrant-insight "$QDRANT_CMD" --scope user >/dev/null 2>&1 || true
  claude mcp add n8n-insight "$N8N_CMD" --scope user >/dev/null 2>&1 || true
  say "$C_OK Claude: qdrant-insight (use 'claude mcp add supabase ...' e 'claude mcp add notion ...' manualmente se quiser remotos)"
fi

if command -v codex >/dev/null 2>&1; then
  python3 - <<PYEOF
import os, sys
from pathlib import Path
cfg = Path.home() / ".codex" / "config.toml"
cfg.parent.mkdir(parents=True, exist_ok=True)
text = cfg.read_text() if cfg.exists() else ""
block = f'''
[mcp_servers.qdrant-insight]
command = "{os.environ["HOME"]}/mcp/qdrant-insight/run.sh"

[mcp_servers."n8n-insight"]
command = "{os.environ["HOME"]}/mcp/n8n-insight/run.sh"
'''
if "[mcp_servers.qdrant-insight]" not in text:
    cfg.write_text(text + block)
    print("  ✓ codex: qdrant-insight adicionado")
else:
    print("  ✓ codex: qdrant-insight já configurado")
PYEOF
fi

# Gemini settings.json
python3 - <<PYEOF
import json, os
from pathlib import Path
for sub in [".gemini/settings.json", ".gemini/antigravity-cli/settings.json"]:
    p = Path.home() / sub
    if not p.parent.exists():
        continue
    cfg = {}
    if p.exists():
        try: cfg = json.loads(p.read_text())
        except: cfg = {}
    cfg.setdefault("mcpServers", {})
    key = "serverUrl" if "antigravity" in sub else "command"
    if "qdrant-insight" not in cfg["mcpServers"]:
        cfg["mcpServers"]["qdrant-insight"] = {
            "command": f"{os.environ['HOME']}/mcp/qdrant-insight/run.sh"
        }
        print(f"  ✓ {sub}: qdrant-insight adicionado")
    if "n8n-insight" not in cfg["mcpServers"]:
        cfg["mcpServers"]["n8n-insight"] = {
            "command": f"{os.environ['HOME']}/mcp/n8n-insight/run.sh"
        }
        print(f"  ✓ {sub}: n8n-insight adicionado")
    p.write_text(json.dumps(cfg, indent=2))
PYEOF

if command -v grok >/dev/null 2>&1; then
  grok mcp add qdrant-insight --command "$QDRANT_CMD" >/dev/null 2>&1
  grok mcp add n8n-insight --command "$N8N_CMD" >/dev/null 2>&1 || true || \
    say "$C_WARN grok mcp add falhou — provavelmente já existe"
  say "$C_OK grok: qdrant-insight"
fi

# OpenCode
python3 - <<PYEOF
import json, os
from pathlib import Path
p = Path.home() / ".config/opencode/opencode.jsonc"
if p.parent.exists():
    p.parent.mkdir(parents=True, exist_ok=True)
    cfg = {}
    if p.exists():
        try: cfg = json.loads(p.read_text())
        except: cfg = {}
    cfg.setdefault("mcp", {})
    if "qdrant-insight" not in cfg["mcp"]:
        cfg["mcp"]["qdrant-insight"] = {
            "type": "local",
            "command": [f"{os.environ['HOME']}/mcp/qdrant-insight/run.sh"],
        }
        p.write_text(json.dumps(cfg, indent=2))
        print("  ✓ opencode: qdrant-insight adicionado")
    else:
        print("  ✓ opencode: qdrant-insight já configurado")
PYEOF

# Cursor: ~/.cursor/mcp.json (schema mcpServers) + enable (aprova persistente).
# stdio, sem OAuth. --approve-mcps no cmd do war-room cobre o headless.
if command -v cursor-agent >/dev/null 2>&1; then
  python3 - <<PYEOF
import json, os
from pathlib import Path
p = Path.home() / ".cursor" / "mcp.json"
p.parent.mkdir(parents=True, exist_ok=True)
cfg = {}
if p.exists():
    try: cfg = json.loads(p.read_text())
    except: cfg = {}
cfg.setdefault("mcpServers", {})
h = os.environ["HOME"]
cfg["mcpServers"].setdefault("qdrant-insight", {"command": f"{h}/mcp/qdrant-insight/run.sh"})
cfg["mcpServers"].setdefault("n8n-insight", {"command": f"{h}/mcp/n8n-insight/run.sh"})
p.write_text(json.dumps(cfg, indent=2))
print("  ✓ cursor: ~/.cursor/mcp.json")
PYEOF
  cursor-agent mcp enable qdrant-insight >/dev/null 2>&1 || true
  cursor-agent mcp enable n8n-insight >/dev/null 2>&1 || true
  say "$C_OK cursor: qdrant-insight + n8n-insight (enabled)"
fi

# Copilot: copilot mcp add (stdio, sem OAuth; GitHub MCP já vem embutido)
if command -v copilot >/dev/null 2>&1; then
  copilot mcp add qdrant-insight -- "$QDRANT_CMD" >/dev/null 2>&1 || true
  copilot mcp add n8n-insight -- "$N8N_CMD" >/dev/null 2>&1 || true
  say "$C_OK copilot: qdrant-insight + n8n-insight"
fi

section "6. Onboarding compartilhado"
ONB="$REPO_DIR/AGENT-ONBOARDING-INSIGHT360.md"
if [ -f "$ONB" ]; then
  [ -d "$HOME/.claude" ] && cp -f "$ONB" "$HOME/.claude/CLAUDE.md" && say "$C_OK ~/.claude/CLAUDE.md"
  [ -d "$HOME/.codex" ] && cp -f "$ONB" "$HOME/.codex/AGENTS.md" && say "$C_OK ~/.codex/AGENTS.md"
  [ -d "$HOME/.gemini" ] && cp -f "$ONB" "$HOME/.gemini/GEMINI.md" && say "$C_OK ~/.gemini/GEMINI.md"
  [ -d "$HOME/.gemini/antigravity-cli" ] && cp -f "$ONB" "$HOME/.gemini/antigravity-cli/GEMINI.md" && say "$C_OK ~/.gemini/antigravity-cli/GEMINI.md"
  [ -d "$HOME/.config/opencode" ] && cp -f "$ONB" "$HOME/.config/opencode/AGENTS.md" && say "$C_OK ~/.config/opencode/AGENTS.md"
  [ -d "$HOME/.grok" ] && cp -f "$ONB" "$HOME/.grok/INSIGHT360.md" && say "$C_OK ~/.grok/INSIGHT360.md"
  # Cursor + Copilot leem AGENTS.md do cwd (repo). Symlink = fonte única.
  ln -sf "AGENT-ONBOARDING-INSIGHT360.md" "$REPO_DIR/AGENTS.md" && say "$C_OK $REPO_DIR/AGENTS.md (cursor+copilot)"
else
  say "$C_WARN $ONB não encontrado — crie/atualize antes de copiar pros CLIs"
fi

section "7. Config local (config.json)"
CFG_DIR="$HOME/.config/war-room"
mkdir -p "$CFG_DIR"
CFG="$CFG_DIR/config.json"
if [ ! -f "$CFG" ]; then
  if [ -f .env ]; then
    OR_KEY=$(grep -E "^OPENROUTER_API_KEY=" .env | cut -d= -f2-)
  else
    OR_KEY="${OPENROUTER_API_KEY:-}"
  fi
  if [ -z "$OR_KEY" ]; then
    say "$C_WARN sem OPENROUTER_API_KEY — copie .env.example pra .env e preencha"
    OR_KEY="REPLACE_ME"
  fi
  cat > "$CFG" <<JSON
{
  "mode": "mention",
  "openrouter_key": "$OR_KEY",
  "openrouter_model": "openai/gpt-oss-120b:free",
  "enabled_agents": ["claude", "codex", "gemini", "antigravity", "grok", "opencode", "cursor", "copilot"],
  "semaphore": 3,
  "auto_qdrant_search": true,
  "auto_qdrant_save": true,
  "auto_routing": true,
  "wizard_done": true
}
JSON
  chmod 600 "$CFG"
  say "$C_OK $CFG criado (chmod 600)"
else
  say "$C_OK $CFG já existe — não sobrescrevi"
fi

section "8. Atalho desktop"
DESKTOP_DIR=$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")
mkdir -p "$DESKTOP_DIR" "$HOME/.local/share/applications"
DESKTOP_FILE_CONTENT="[Desktop Entry]
Version=1.0
Type=Application
Name=war_room
GenericName=Insight 360 War Room
Comment=TUI multi-agente — 6 IAs em um chat unificado
Exec=konsole --workdir $REPO_DIR -e $REPO_DIR/run.sh
Icon=$REPO_DIR/assets/war-room-icon.png
Terminal=false
Categories=Development;ConsoleOnly;
StartupNotify=true"

# Detecta terminal preferido
for term in konsole gnome-terminal xfce4-terminal alacritty kitty xterm; do
  if command -v "$term" >/dev/null 2>&1; then
    case "$term" in
      konsole)         EXEC="konsole --workdir $REPO_DIR -e $REPO_DIR/run.sh" ;;
      gnome-terminal)  EXEC="gnome-terminal --working-directory=$REPO_DIR -- $REPO_DIR/run.sh" ;;
      xfce4-terminal)  EXEC="xfce4-terminal --working-directory=$REPO_DIR -e $REPO_DIR/run.sh" ;;
      alacritty)       EXEC="alacritty --working-directory $REPO_DIR -e $REPO_DIR/run.sh" ;;
      kitty)           EXEC="kitty --directory $REPO_DIR $REPO_DIR/run.sh" ;;
      xterm)           EXEC="xterm -e bash -c 'cd $REPO_DIR && ./run.sh'" ;;
    esac
    DESKTOP_FILE_CONTENT="${DESKTOP_FILE_CONTENT/Exec=konsole *run.sh/Exec=$EXEC}"
    say "$C_OK terminal detectado: $term"
    break
  fi
done

echo "$DESKTOP_FILE_CONTENT" > "$DESKTOP_DIR/war_room.desktop"
chmod +x "$DESKTOP_DIR/war_room.desktop"
cp "$DESKTOP_DIR/war_room.desktop" "$HOME/.local/share/applications/"
chmod +x "$HOME/.local/share/applications/war_room.desktop"
gio set "$DESKTOP_DIR/war_room.desktop" metadata::trusted true 2>/dev/null || true
update-desktop-database "$HOME/.local/share/applications/" 2>/dev/null || true
say "$C_OK atalho criado em $DESKTOP_DIR e no menu de apps"

section "✅ Instalação concluída"
cat <<NEXT

Próximos passos manuais:
  1. Auth dos CLIs (cada um abre OAuth no browser):
       claude        # primeira execução autentica
       codex login
       gemini auth
       agy login
       grok login
  2. MCPs remotos opcionais (supabase, notion) — não automatizei porque
     a auth é OAuth por CLI. Comandos:
       claude mcp add --transport http supabase https://mcp.supabase.com/mcp
       claude mcp add --transport http notion https://mcp.notion.com/mcp
  3. Verifique OPENROUTER_API_KEY em $CFG
  4. Roda: ./run.sh   OU clica no atalho war_room na área de trabalho
NEXT
