import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

REPO = Path(__file__).resolve().parents[1]
INSTALL = (REPO / "install.sh").read_text()


class QdrantInstallTest(unittest.TestCase):
    def test_installed_launcher(self):
        with tempfile.TemporaryDirectory(dir=REPO) as tmp:
            root = Path(tmp)
            shutil.copytree(REPO / "mcp/qdrant-insight", root / "mcp/qdrant-insight",
                            ignore=shutil.ignore_patterns(".venv", "memory-auth.json"))
            (root / ".env").write_text("QDRANT_BASE=https://test.invalid\n")
            home = root / "home"
            block = INSTALL.split('section "4. MCP', 1)[1].split('\n', 1)[1].split('if [ ! -d', 1)[0]
            env = {"HOME": str(home), "REPO_DIR": tmp, "PATH": os.defpath}
            subprocess.run(["bash", "-eu", "-c", block], cwd=root, env=env, check=True)
            installed = home / "mcp/qdrant-insight"
            probe = installed / ".venv/bin/python3"
            probe.parent.mkdir(parents=True)
            probe.write_text('#!/bin/sh\nprintf %s "$QDRANT_BASE"\n')
            probe.chmod(0o755)
            self.assertEqual(subprocess.check_output([installed / "run.sh"], env=env, text=True),
                             "https://test.invalid")

    def test_webhook_scopes(self):
        http = Mock()
        mcp = Mock()
        mcp.FastMCP.return_value.tool.return_value = lambda f: f
        with tempfile.TemporaryDirectory(dir=REPO) as tmp:
            auth = Path(tmp) / "auth.json"
            scopes = {"read": "test-read", "write": "test-write"}
            auth.write_text(json.dumps(scopes))
            with patch.dict(os.environ, INSIGHT_MEMORY_AUTH_FILE=str(auth)), patch.dict(
                sys.modules, {"requests": http, "mcp.server.fastmcp": mcp}
            ):
                server = runpy.run_path(str(REPO / "mcp/qdrant-insight/server.py"))
                server["memoria_buscar"]("teste")
                server["memoria_salvar"]("teste", "teste", "fato")
                self.assertEqual([c.kwargs.get("headers") for c in http.post.call_args_list],
                                 [{"X-Insight-Memory-Key": v} for v in scopes.values()])

    def test_opencode_has_no_memory_registration(self):
        block = INSTALL.split("# OpenCode\n", 1)[1].split("\nPYEOF", 1)[0]
        with tempfile.TemporaryDirectory(dir=REPO) as tmp:
            config = Path(tmp) / ".config/opencode/opencode.jsonc"
            config.parent.mkdir(parents=True)
            for entries in ({}, {"qdrant-insight": {"type": "local"}}):
                config.write_text(json.dumps({"mcp": {**entries, "outro": {}}}))
                subprocess.run(["bash", "-eu", "-c", block + "\nPYEOF"], check=True,
                               env={"HOME": tmp, "PATH": os.defpath})
                self.assertEqual(json.loads(config.read_text()), {"mcp": {"outro": {}}})
