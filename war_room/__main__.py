"""Wizard de primeira execução + entry point."""
import os
import shutil
import sys
from rich.console import Console
from rich.prompt import Prompt, Confirm
from rich.panel import Panel
from rich.table import Table

from war_room.config import Config, ensure_dirs
from war_room.personas import build_personas

c = Console()


def check_cli(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def wizard(cfg: Config) -> Config:
    """Wizard primeira execução. Retorna cfg atualizada."""
    c.print(Panel.fit(
        "[bold cyan]Insight 360 — War Room[/]\n"
        "Sala de chat com 9 agentes IA trabalhando juntos.\n"
        "[dim]Esta tela aparece só na primeira execução.[/]",
        border_style="cyan",
    ))

    # Verifica binários instalados
    bins = {
        "claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI",
        "agy": "Antigravity", "grok": "Grok Build", "opencode": "OpenCode",
        "cursor-agent": "Cursor", "copilot": "GitHub Copilot",
    }
    tbl = Table(title="CLIs detectados", show_header=False, box=None)
    tbl.add_column(style="bold")
    tbl.add_column()
    available = []
    for binname, label in bins.items():
        if check_cli(binname):
            tbl.add_row(f"✓ {label}", "[green]instalado[/]")
            available.append(binname.replace("agy", "antigravity").replace("cursor-agent", "cursor"))
        else:
            tbl.add_row(f"✗ {label}", "[red]não encontrado[/]")
    c.print(tbl)

    # Modo padrão
    c.print()
    mode = Prompt.ask(
        "[bold]Modo padrão de interação[/]\n"
        "  [cyan]mention[/]    — você dirige com @nome, @all\n"
        "  [cyan]freeforall[/] — todos veem tudo, qualquer um responde\n",
        choices=["mention", "freeforall"],
        default="mention",
    )
    cfg.mode = mode

    # OpenCode + OpenRouter
    c.print()
    if check_cli("opencode"):
        if Confirm.ask("[bold]Habilitar OpenCode com OpenRouter?[/] "
                       "(modelos baratos: DeepSeek, Kimi)", default=False):
            key = os.environ.get("OPENROUTER_API_KEY") or Prompt.ask(
                "Cole sua OPENROUTER_API_KEY [dim](ou Enter pra pular)[/]",
                default="",
                password=True,
            )
            if key:
                cfg.openrouter_key = key
                cfg.openrouter_model = Prompt.ask(
                    "Modelo OpenRouter",
                    default="deepseek/deepseek-chat",
                )
                if "opencode" not in cfg.enabled_agents:
                    cfg.enabled_agents.append("opencode")
                c.print("[green]✓ OpenCode ativado.[/]")
    cfg.enabled_agents = [a for a in cfg.enabled_agents if a in available]

    cfg.wizard_done = True
    cfg.save()
    c.print(Panel.fit(
        "[green]✓ Configurado.[/]  Carregando a sala…",
        border_style="green",
    ))
    return cfg


def main():
    ensure_dirs()
    cfg = Config.load()
    if not cfg.wizard_done:
        cfg = wizard(cfg)

    # Exporta OPENROUTER_API_KEY pro env (OpenCode usa)
    if cfg.openrouter_key:
        os.environ["OPENROUTER_API_KEY"] = cfg.openrouter_key

    from war_room.app import WarRoomApp
    WarRoomApp(cfg).run()


if __name__ == "__main__":
    main()
