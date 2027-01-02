import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from war_room import adapters


@pytest.mark.parametrize("case", ["stderr", "stdout", "callback", "readline"])
def test_stream_lifecycle(case):
    scripts = {
        "stderr": "import sys; sys.stderr.write('x'*1000000); sys.exit(7)",
        "stdout": "import os,time; os.close(1); time.sleep(2)",
        "callback": """import time
print('{"type":"assistant","message":{"content":[{"type":"text","text":"ok"}]}}', flush=True)
time.sleep(2)""",
        "readline": "import time; print('x'*5000, flush=True); time.sleep(2)",
    }

    async def run():
        async def callback(*args):
            raise ValueError("callback")

        persona = SimpleNamespace(key="test", extra_env={}, timeout=0.5)
        start = asyncio.create_subprocess_exec
        child = None

        async def capture(*args, **kwargs):
            nonlocal child
            child = await start(*args, **kwargs)
            return child

        with patch.object(asyncio, "create_subprocess_exec", capture), patch.object(
            adapters, "STREAM_BUFFER_LIMIT", 1024
        ):
            try:
                _, _, error = await adapters._invoke_subprocess_streaming_once(
                    persona, "", callback, os.getcwd(), [sys.executable, "-c", scripts[case]]
                )
                assert child.returncode is not None
                if case == "stderr":
                    assert error == "exit 7: " + "x" * 300
                elif case == "stdout":
                    assert error == "timeout 0.5s"
                else:
                    assert error.startswith("erro stream: ValueError:")
            finally:
                if child and child.returncode is None:
                    child.kill()
                    await child.communicate()

    asyncio.run(run())
