"""Check the built app on an independent loopback port. Never use the glasses or OpenAI."""

import asyncio
import base64
import json
import socket
import tempfile
from pathlib import Path


async def smoke():
    resources = Path(__file__).resolve().parents[1] / "dist/Open Glasses.app/Contents/Resources"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    with tempfile.TemporaryDirectory() as directory:
        process = await asyncio.create_subprocess_exec(
            resources / "glasses-media/glasses-media",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--binary",
            resources / "mediamtx",
            "--notes",
            str(Path(directory) / "Notes"),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            limit=2**21,
        )

        def send(**message):
            process.stdin.write(json.dumps(message).encode() + b"\n")

        async def read():
            data = await process.stdout.readline()
            assert data, "Helper unexpectedly exited"
            event = json.loads(data)
            assert event["type"] not in {"fatal", "warning", "ai"}, event
            return event

        try:
            async with asyncio.timeout(120):
                send(key="local-smoke")
                obs = await read()
                assert obs["type"] == "obs" and obs["text"].startswith("rtsp://127.0.0.1:")
                assert (await read())["state"] == "waiting"
                send(type="account")
                assert (await read())["state"] in {"connected", "signedOut"}
                send(type="memory", state="on")
                send(type="test")
                video = audio = saved = 0
                while video < 30 or audio < 40 or saved < 2:
                    event = await read()
                    if event["type"] == "video":
                        assert (event["width"], event["height"]) == (1280, 720)
                        assert base64.b64decode(event["jpeg"]).startswith(b"\xff\xd8")
                        video += 1
                    elif event["type"] == "audio" and any(base64.b64decode(event["pcm"])):
                        audio += 1
                    elif event["type"] == "memory":
                        saved = event["count"]
                send(type="stopTest")
                while (await read()).get("state") != "waiting":
                    pass
                assert not list(Path(directory).iterdir())
                print(
                    f"PASS: {video} video frames, {audio} audio buffers, {saved} in-memory frames."
                )
        finally:
            process.stdin.close()
            await asyncio.wait_for(process.wait(), 8)
            assert process.returncode == 0
        with socket.socket() as sock:
            assert sock.connect_ex(("127.0.0.1", port)) != 0, "Receiver failed to stop"


if __name__ == "__main__":
    asyncio.run(smoke())
