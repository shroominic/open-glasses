"""A time-limited, publish-only RTMP ingress, separate from the preview and OBS."""

import asyncio
import ipaddress
import json
import os
import re
import secrets
import socket
import tempfile
from contextlib import asynccontextmanager, suppress
from pathlib import Path

NGROK = "/opt/homebrew/bin/ngrok"


def _local_destination(destination: str) -> str:
    match = re.fullmatch(r"rtmp://([0-9.]+):([0-9]{1,5})/live/([A-Za-z0-9_-]+)", destination)
    if not match:
        raise RuntimeError("The receiver address is invalid.")
    host, port, key = match.groups()
    try:
        ip = ipaddress.IPv4Address(host)
        if ip.is_unspecified or ip.is_multicast or not 1 <= int(port) <= 65535:
            raise ValueError
        # The app may bind to Wi-Fi or Tailscale instead of loopback. Confirm
        # this literal address is assigned to the Mac before sending it media.
        with socket.socket() as sock:
            sock.bind((host, 0))
    except (ValueError, OSError):
        raise RuntimeError("Select a receiver address on this Mac.") from None
    # MediaMTX v1.22.1 separates the RTMP app and stream key with a fragment.
    return f"rtmp://{host}:{port}/live#{key}"


def _config(port: int, key: str, destination: str) -> dict:
    path = f"live/{key}"
    return {
        "logStructured": True,
        "rtmpAddress": f"127.0.0.1:{port}",
        "readTimeout": "10s",
        "rtsp": False,
        "hls": False,
        "webrtc": False,
        "srt": False,
        "moq": False,
        "api": False,
        "metrics": False,
        "pprof": False,
        "playback": False,
        # ngrok connections appear to originate on loopback. Never grant read
        # access on this instance, even to clients from 127.0.0.1.
        "authInternalUsers": [
            {"user": "any", "permissions": [{"action": "publish", "path": path}]}
        ],
        "paths": {path: {"overridePublisher": False, "forward": [{"dest": destination}]}},
    }


@asynccontextmanager
async def _child(name, *args, env):
    try:
        process = await asyncio.create_subprocess_exec(
            *args,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except OSError:
        raise RuntimeError(f"Could not start {name}. Check that it is installed.") from None
    try:
        yield process
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 2)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()


async def _ready(process, name: str) -> str:
    # Keep raw logs private. They can contain the destination URL or account data.
    code = ""
    try:
        async with asyncio.timeout(20):
            async for line in process.stdout:
                if match := re.search(rb"\bERR_NGROK_[0-9]+\b", line):
                    code = f" ({match[0].decode()})"
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if name == "MediaMTX":
                    if str(event.get("message")).startswith("[RTMP] started with listener on "):
                        return ""
                elif match := re.fullmatch(
                    r"tcp://([a-zA-Z0-9.-]+:[0-9]{1,5})", str(event.get("url"))
                ):
                    return match[1]
    except TimeoutError:
        raise RuntimeError(f"{name} did not start in time{code}. Try again.") from None
    if name == "ngrok":
        raise RuntimeError(f"ngrok could not open a TCP tunnel{code}. Check your ngrok account.")
    raise RuntimeError("The temporary RTMP listener could not start.")


async def _drain(process):
    while await process.stdout.read(8192):
        pass


async def serve(binary: str, destination: str, emit, *, seconds: int = 1800) -> None:
    """Tunnel only the temporary listener. Expiry and cancellation stop both children."""
    try:
        await _serve(binary, _local_destination(destination), emit, seconds)
    except (OSError, ValueError):
        raise RuntimeError("Could not prepare the temporary RTMP relay. Try again.") from None


async def _serve(binary, forward, emit, seconds):
    key = secrets.token_hex(16)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    with tempfile.TemporaryDirectory(prefix="glasses-relay-") as directory:
        config = Path(directory) / "mediamtx.yml"
        config.write_text(json.dumps(_config(port, key, forward)))
        config.chmod(0o600)
        async with _child("MediaMTX", binary, str(config), env={}) as server:
            await _ready(server, "MediaMTX")
            env = {
                k: os.environ[k]
                for k in ("HOME", "USER", "TMPDIR", "NGROK_AUTHTOKEN")
                if k in os.environ
            }
            async with _child(
                "ngrok",
                NGROK,
                "tcp",
                f"127.0.0.1:{port}",
                "--log=stdout",
                "--log-format=json",
                env=env,
            ) as tunnel:
                public = await _ready(tunnel, "ngrok")
                if server.returncode is not None or tunnel.returncode is not None:
                    raise RuntimeError("The temporary RTMP relay stopped during startup.")
                url = f"rtmp://{public}/live/{key}"
                emit({"type": "relay", "state": "active", "url": url, "count": seconds})
                tasks = [asyncio.create_task(_drain(child)) for child in (server, tunnel)]
                try:
                    done, _ = await asyncio.wait(
                        tasks, timeout=seconds, return_when=asyncio.FIRST_COMPLETED
                    )
                    if done:
                        raise RuntimeError("The temporary RTMP relay disconnected. Try again.")
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)


class Relay:
    """Own a single tunnel task for the lifetime of one local receiver."""

    def __init__(self, binary: str, destination: str, emit):
        self.binary = binary
        self.destination = destination
        self.emit = emit
        self._task = None

    def start(self):
        if self._task is not None:
            return
        self._task = asyncio.create_task(serve(self.binary, self.destination, self.emit))
        # A done callback also runs if the user stops before serve() starts.
        self._task.add_done_callback(self._finished)
        self.emit({"type": "relay", "state": "starting"})

    def _finished(self, task):
        self._task = None
        event = {"type": "relay", "state": "stopped"}
        if not task.cancelled() and (error := task.exception()):
            event["text"] = (
                str(error) if isinstance(error, RuntimeError) else "The temporary relay failed."
            )
        self.emit(event)

    def stop(self):
        if self._task and not self._task.cancelling():
            self._task.cancel()

    async def close(self):
        self.stop()
        if self._task:
            await asyncio.gather(self._task, return_exceptions=True)
