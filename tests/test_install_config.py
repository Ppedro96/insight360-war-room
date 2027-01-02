import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class InstallConfigTest(unittest.TestCase):
    def test_preserves_existing_unreadable_configs(self):
        repo = Path(__file__).resolve().parents[1]
        script = (repo / "install.sh").read_text()
        cases = [
            ("# Gemini/Antigravity", ".gemini/settings.json", '{"broken":'),
            ("# Gemini/Antigravity", ".gemini/antigravity-cli/settings.json", '{"broken":'),
            ("# OpenCode\n", ".config/opencode/opencode.jsonc",
             '{\n  // config\n  "model": "custom",\n  "mcp": {"github": {}},\n}'),
            ("# Cursor: ~/.cursor", ".cursor/mcp.json", '{"broken":'),
        ]
        for marker, name, content in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory(dir=repo) as home:
                path = Path(home) / name
                path.parent.mkdir(parents=True)
                path.write_text(content)
                block = script.split(marker, 1)[1].split("python3 - <<PYEOF\n", 1)[1]
                block = block.split("\nPYEOF", 1)[0]
                subprocess.run(["python3", "-"], input=block, text=True, check=True,
                               env={**os.environ, "HOME": home}, capture_output=True)
                self.assertEqual(path.read_text(), content)
