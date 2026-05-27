"""Auto-save de transcripts em markdown."""
from datetime import datetime
from pathlib import Path
from war_room.config import TRANSCRIPTS_DIR
from war_room.orchestrator import ChatMessage
from war_room.personas import Persona


class Transcript:
    def __init__(self, personas: dict[str, Persona]):
        self.personas = personas
        self.path = TRANSCRIPTS_DIR / f"session-{datetime.now():%Y%m%d-%H%M%S}.md"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as f:
            f.write(f"# War Room — {datetime.now():%Y-%m-%d %H:%M}\n\n")

    def append(self, msg: ChatMessage) -> None:
        if msg.sender == "system":
            label = "⚙️ **system**"
        elif msg.sender in self.personas:
            p = self.personas[msg.sender]
            label = f"{p.emoji} **{p.name}** ({p.role})"
        else:
            label = f"👤 **{msg.sender}**"

        ts = msg.ts.strftime("%H:%M:%S")
        meta = ""
        if msg.duration:
            meta += f" `{msg.duration:.1f}s`"
        if msg.kind and msg.kind not in ("chat",):
            meta += f" `[{msg.kind}]`"
        if msg.error:
            meta += f" `ERR: {msg.error[:80]}`"

        with self.path.open("a", encoding="utf-8") as f:
            f.write(f"### [{ts}] {label}{meta}\n\n")
            f.write(f"{msg.text}\n\n---\n\n")
