"""Run against the Swift test endpoint using the MCP 1.x Python client."""

import asyncio
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image


async def exercise(root, executable, host):
    env = {**os.environ, "SCANNER_HOME": str(root)}
    Image.new("RGB", (1500, 2200), "white").save(root / "page.jpg")
    params = StdioServerParameters(command=str(executable.resolve()), env=env)
    app = subprocess.Popen([host.resolve()], env=env)
    try:
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write) as client,
        ):
            info = await client.initialize()
            assert len((await client.list_tools()).tools) == 10
            print("MCP", info.protocolVersion)

            async def call(name, **kwargs):
                return await client.call_tool("scan_" + name, kwargs)

            for _ in range(100):
                if (root / "ipc/active").exists() or app.poll() is not None:
                    break
                await asyncio.sleep(0.05)
            assert app.poll() is None, app.returncode
            status = await call("status")
            assert not status.isError, status.content[0].text
            data = json.loads(status.content[0].text)
            assert not data["allowImages"] and "reviewFile" not in data
            assert not (await call("capture")).isError and (root / "accepted").exists()
            assert (await call("review", page=2)).isError
            metrics = await call("review", page=1)
            assert (
                len(metrics.content) == 1
                and json.loads(metrics.content[0].text)["possibleBlank"]
            )
            assert (await call("review", page=1, include_image=True)).isError
            (root / "images").touch()
            await asyncio.sleep(0.1)
            thumb = await call("review", page=1, include_image=True)
            assert not thumb.isError and thumb.content[1].mimeType == "image/jpeg", (
                thumb.content[0].text[:150]
            )
            jpeg = base64.b64decode(thumb.content[1].data)
            assert jpeg.startswith(b"\xff\xd8")
            (root / "images").unlink()
            await asyncio.sleep(0.1)
            assert (await call("review", page=1, include_image=True)).isError
            assert not (await call("organize", task="tune")).isError
            for _ in range(300):
                info = json.loads((await call("status")).content[0].text)["organizer"]
                if not info["running"]:
                    break
                await asyncio.sleep(0.2)
            assert info["hasReport"] and info["summary"]["best"]["strength"] in range(
                101
            ), info
            assert "report" not in info["summary"]
            assert (
                not (await call("apply_tuning")).isError and (root / "applied").exists()
            )
            assert len(list(root.glob("智能整理-*/净白对比/*.jpg"))) == 9
            (root / "stop").touch()
            assert app.wait(timeout=3) == 0
            assert not (root / "ipc/active").exists()
            assert (await call("status")).isError
            print(
                "PASS dispatch, page bounds, blank detection, image opt-in, JPEG, revocation, tuning, report, offline"
            )
    finally:
        if app.poll() is None:
            app.terminate()
            app.wait(timeout=3)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir="/tmp") as root:
        asyncio.run(exercise(Path(root), Path(sys.argv[1]), Path(sys.argv[2])))
