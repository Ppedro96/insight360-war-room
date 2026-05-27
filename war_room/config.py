"""Config persistente do War Room."""
import json
import os
from pathlib import Path
from dataclasses import dataclass, asdict, field
from typing import Optional

CONFIG_DIR = Path.home() / ".config" / "war-room"
CONFIG_FILE = CONFIG_DIR / "config.json"
TRANSCRIPTS_DIR = Path.home() / "insight360" / "war-room" / "transcripts"


@dataclass
class Config:
    mode: str = "mention"          # "mention" | "freeforall"
    openrouter_key: Optional[str] = None
    openrouter_model: str = "deepseek/deepseek-chat"
    enabled_agents: list[str] = field(default_factory=lambda: [
        "claude", "codex", "gemini", "antigravity", "grok", "opencode", "grok-imagine"
    ])
    semaphore: int = 3
    auto_qdrant_search: bool = True
    auto_qdrant_save: bool = True
    auto_routing: bool = True
    wizard_done: bool = False

    @classmethod
    def load(cls) -> "Config":
        if CONFIG_FILE.exists():
            data = json.loads(CONFIG_FILE.read_text())
            return cls(**{k: v for k, v in data.items()
                          if k in cls.__dataclass_fields__})
        return cls()

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(asdict(self), indent=2))


def ensure_dirs() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    TRANSCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
