import asyncio
import os
import shutil
import signal
import socket
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import av
import pytest

from bridge.receiver import _config, receive

BINARY = Path(__file__).resolve().parents[1] / ".tools" / "mediamtx"
HOST = "127.0.0.1"
KEY = "test_720p-30"
requires_receiver = pytest.mark.skipif(not BINARY.is_file(), reason="Run setup to install MediaMTX")


def test_private_reader_and_one_publish_path():
    path = f"live/{KEY}"
    config = _config("192.168.1.23", 1935, path, 9000)
    assert config["rtmpAddress"] == "192.168.1.23:1935"
    assert config["rtspAddress"] == "127.0.0.1:9000"
    assert config["rtspTransports"] == ["tcp"]
    assert config["paths"] == {path: {"overridePublisher": False}}
    assert all(not config[service] for service in ("hls", "srt", "webrtc", "moq"))
    publisher, reader = config["authInternalUsers"]
    assert publisher["permissions"] == [{"action": "publish", "path": path}]
    assert reader["ips"] == ["127.0.0.1"]
    assert reader["permissions"] == [{"action": "read", "path": path}]


async def test_key_must_be_one_literal_path_component():
    with pytest.raises(ValueError, match="stream key"):
        await receive("unused", HOST, 1935, "abc/def", print, print)


@requires_receiver
async def test_port_busy_does_not_report_waiting():
    states = []
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        sock.listen()
        port = sock.getsockname()[1]
        with pytest.raises(RuntimeError, match=str(port)):
            async with asyncio.timeout(4):
                await receive(str(BINARY), HOST, port, KEY, states.append, print)
    assert not states


@asynccontextmanager
async def publisher(port, key=KEY):
    process = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-re",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=1280x720:rate=30",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=44100",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-tune",
        "zerolatency",
        "-g",
        "30",
        "-c:a",
        "aac",
        "-f",
        "flv",
        f"rtmp://{HOST}:{port}/live/{key}",
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        yield process
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()


@requires_receiver
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg required to publish test media")
async def test_publish_decode_stall_and_reconnect():
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]

    events = asyncio.Queue()
    audio = asyncio.Event()
    video = asyncio.Event()
    loop = asyncio.get_running_loop()

    def on_frame(frame):
        assert asyncio.get_running_loop() == loop
        if isinstance(frame, av.AudioFrame):
            assert frame.layout.name == "mono"
            assert frame.format.name == "s16"
            assert frame.sample_rate == 48000
            if any(bytes(frame.planes[0])[: frame.samples * 2]):
                audio.set()
        if isinstance(frame, av.VideoFrame):
            assert (frame.width, frame.height) == (1280, 720)
            video.set()

    async def expect(state):
        assert await asyncio.wait_for(events.get(), 9) == {"type": "stream", "state": state}

    task = asyncio.create_task(receive(str(BINARY), HOST, port, KEY, events.put_nowait, on_frame))
    try:
        await expect("waiting")
        async with publisher(port, "wrong-key") as rogue:
            assert await asyncio.wait_for(rogue.wait(), 8) != 0
        assert events.empty()
        async with publisher(port) as first:
            await expect("live")
            await asyncio.wait_for(asyncio.gather(audio.wait(), video.wait()), 5)
            os.kill(first.pid, signal.SIGSTOP)
            await expect("waiting")
        audio.clear()
        video.clear()
        async with publisher(port):
            await expect("live")
            await asyncio.wait_for(asyncio.gather(audio.wait(), video.wait()), 5)
        await expect("waiting")
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection(HOST, port)
