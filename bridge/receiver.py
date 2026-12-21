"""One RTMP publisher on the LAN, one private RTSP/TCP reader on loopback."""

import asyncio
import ipaddress
import json
import re
import socket
import tempfile
from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path

import av

Frame = av.VideoFrame | av.AudioFrame


def _config(host: str, port: int, path: str, reader_port: int) -> dict:
    return {
        "logStructured": True,
        "readTimeout": "5s",
        "rtmpAddress": f"{host}:{port}",
        "rtspAddress": f"127.0.0.1:{reader_port}",
        "rtspTransports": ["tcp"],
        "webrtc": False,
        "hls": False,
        "srt": False,
        "moq": False,
        "authInternalUsers": [
            {"user": "any", "permissions": [{"action": "publish", "path": path}]},
            {
                "user": "any",
                "ips": ["127.0.0.1"],
                "permissions": [{"action": "read", "path": path}],
            },
        ],
        "paths": {path: {"overridePublisher": False}},
    }


def _frames(url: str) -> Iterator[Frame]:
    """Decode on a worker thread. Each next() pulls at most one frame into the app."""
    options = {"rtsp_transport": "tcp", "analyzeduration": "100000", "probesize": "32768"}
    resample = av.AudioResampler(format="s16", layout="mono", rate=48_000)
    with av.open(url, options=options, timeout=(6, 6)) as source:
        for packet in source.demux():
            try:
                frames = packet.decode()
            except av.InvalidDataError:
                # A reader can join between keyframes. Wait for the next decodable packet.
                continue
            for frame in frames:
                if isinstance(frame, av.VideoFrame):
                    yield frame
                elif isinstance(frame, av.AudioFrame):
                    yield from resample.resample(frame)


async def _decode(url, published, emit, on_frame):
    while True:
        await published.wait()
        live = False
        frames = _frames(url)
        while True:
            try:
                frame = await asyncio.to_thread(next, frames, None)
            except av.FFmpegError:
                # An RTSP reader is disconnected when the publisher drops or stalls.
                break
            if frame is None:
                break
            if not live:
                live = True
                emit({"type": "stream", "state": "live"})
            on_frame(frame)
        if live:
            emit({"type": "stream", "state": "waiting"})
        # A local reader can fail while RTMP remains connected. Reattach in that
        # case, but never spin on a broken or unsupported source.
        if published.is_set():
            await asyncio.sleep(0.5)


async def _monitor(stdout, path, address, published, emit):
    # MediaMTX v1.22.1 emits these JSONL events. Avoid constantly polling an idle
    # RTSP listener. Never forward raw logs: they include the private stream URL.
    publisher = None
    async for line in stdout:
        try:
            message = json.loads(line)["message"]
        except (ValueError, KeyError, TypeError):
            continue
        if message.startswith("[RTMP] started with listener on "):
            emit({"type": "stream", "state": "waiting"})
        elif message.startswith("[RTMP] [conn "):
            peer, _, event = message.removeprefix("[RTMP] [conn ").partition("] ")
            if event == f"is publishing to path '{path}'":
                publisher = peer
                published.set()
            elif peer == publisher and event.startswith("closed:"):
                publisher = None
                published.clear()
        elif not message.startswith("listen tcp "):
            continue
        elif "address already in use" in message:
            raise RuntimeError(f"Cannot listen on {address}. Close the other receiver and retry.")
        elif "can't assign requested address" in message or "cannot assign" in message:
            raise RuntimeError(f"Cannot listen on {address}. Check your Mac’s Wi-Fi connection.")
    raise RuntimeError(f"The RTMP receiver stopped. Check your network and port at {address}.")


async def receive(
    binary: str,
    host: str,
    port: int,
    key: str,
    emit: Callable[[dict], None],
    on_frame: Callable[[Frame], None],
    on_reader: Callable[[str], None] | None = None,
) -> None:
    """Run until cancelled. Both callbacks execute on the calling asyncio event loop."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        raise ValueError("Invalid RTMP stream key.")
    host = str(ipaddress.IPv4Address(host))
    path = f"live/{key}"
    # MediaMTX doesn't report the actual port when configured with port 0.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        reader_port = sock.getsockname()[1]

    with tempfile.TemporaryDirectory(prefix="glasses-") as directory:
        config = Path(directory) / "mediamtx.yml"
        config.write_text(json.dumps(_config(host, port, path, reader_port)))
        try:
            process = await asyncio.create_subprocess_exec(
                binary,
                str(config),
                env={},  # No inherited OpenAI credentials or MTX_* configuration overrides.
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except OSError as exc:
            raise RuntimeError("Cannot start MediaMTX. Rebuild the app and try again.") from exc

        published = asyncio.Event()
        url = f"rtsp://127.0.0.1:{reader_port}/{path}"
        if on_reader:
            on_reader(url)
        tasks = [
            asyncio.create_task(_monitor(process.stdout, path, f"{host}:{port}", published, emit)),
            asyncio.create_task(_decode(url, published, emit, on_frame)),
        ]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=2)
                except TimeoutError:
                    with suppress(ProcessLookupError):
                        process.kill()
                    await process.wait()
