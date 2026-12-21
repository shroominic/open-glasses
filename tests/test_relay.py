"""Use local MediaMTX and a stub tunnel unless the opt-in public smoke test is enabled."""

import asyncio
import os
import secrets
import socket
import threading
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit

import av
import pytest

from bridge import relay
from bridge.receiver import receive
from bridge.test_signal import publish

BINARY = Path(__file__).resolve().parents[1] / ".tools" / "mediamtx"
requires_mtx = pytest.mark.skipif(not BINARY.is_file(), reason="Run setup to install MediaMTX")


@pytest.fixture
def fake_ngrok(tmp_path, monkeypatch):
    program = tmp_path / "ngrok"
    monkeypatch.setattr(relay, "NGROK", str(program))

    def install(script):
        program.write_text("#!/bin/sh\nset -eu\n" + script)
        program.chmod(0o700)

    # Return the local listener address instead of making a real tunnel.
    install(
        'test "$1" = tcp && test "$3" = --log=stdout && test "$4" = --log-format=json || exit 1\n'
        'echo $$ > "$0.pid"\n'
        """printf '{"msg":"started tunnel","url":"tcp://%s"}\\n' "$2"\n"""
        "exec /bin/sleep 60\n"
    )
    return install


def test_tunnel_cannot_read_or_expose_other_services():
    conf = relay._config(1234, "temporary", "rtmp://127.0.0.1:1935/live#private")
    assert conf["rtmpAddress"] == "127.0.0.1:1234"
    assert conf["authInternalUsers"] == [
        {"user": "any", "permissions": [{"action": "publish", "path": "live/temporary"}]}
    ]
    assert conf["paths"]["live/temporary"]["overridePublisher"] is False
    for name in ("rtsp", "hls", "webrtc", "srt", "moq", "api", "metrics", "pprof", "playback"):
        assert conf[name] is False


@pytest.mark.parametrize(
    "destination",
    [
        "rtmp://example.test:1935/live/key",
        "rtmp://0.0.0.0:1935/live/key",
        "rtmp://127.0.0.1:1935/live/one#two",
        "rtmp://192.0.2.99:1935/live/key",
    ],
)
def test_reject_nonlocal_or_invalid_destination(destination):
    with pytest.raises(RuntimeError):
        relay._local_destination(destination)


async def stop(task):
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def try_read(url):
    with av.open(url, mode="r", timeout=(5, 5)) as reader:
        next(reader.decode())


def assert_stopped(event):
    with socket.socket() as sock:
        assert sock.connect_ex(("127.0.0.1", urlsplit(event["url"]).port)) != 0
    pid = int(Path(relay.NGROK + ".pid").read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


@requires_mtx
async def test_real_forwarding_read_denial_and_shutdown(fake_ngrok):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    destination = f"rtmp://127.0.0.1:{port}/live/original"
    events = asyncio.Queue()
    video, audio = asyncio.Event(), asyncio.Event()

    def on_frame(frame):
        if isinstance(frame, av.AudioFrame):
            assert frame.sample_rate == 48000 and frame.format.name == "s16"
            audio.set()
        elif isinstance(frame, av.VideoFrame):
            assert (frame.width, frame.height) == (1280, 720)
            video.set()

    receiver = asyncio.create_task(
        receive(str(BINARY), "127.0.0.1", port, "original", events.put_nowait, on_frame)
    )
    try:
        assert (await asyncio.wait_for(events.get(), 5))["state"] == "waiting"
        tunnel = asyncio.create_task(relay.serve(str(BINARY), destination, events.put_nowait))
        try:
            active = await asyncio.wait_for(events.get(), 5)
            assert active["state"] == "active" and active["count"] == 1800
            url = active["url"]
            assert url.startswith("rtmp://127.0.0.1:") and "original" not in url
            stop_media = threading.Event()
            sender = asyncio.create_task(asyncio.to_thread(publish, url, stop_media, 25))
            try:
                assert (await asyncio.wait_for(events.get(), 12))["state"] == "live"
                await asyncio.wait_for(asyncio.gather(audio.wait(), video.wait()), 4)
                with pytest.raises(av.FFmpegError) as rejected:
                    await asyncio.to_thread(try_read, url)
                assert not isinstance(rejected.value, TimeoutError)
                assert not sender.done() and events.empty()
            finally:
                stop_media.set()
                await sender
        finally:
            await stop(tunnel)
        assert_stopped(active)
        assert (await asyncio.wait_for(events.get(), 7))["state"] == "waiting"
        assert not receiver.done()
    finally:
        await stop(receiver)


@requires_mtx
async def test_expiry_and_rotating_key(fake_ngrok):
    events = []
    for _ in range(2):
        await relay.serve(
            str(BINARY), "rtmp://127.0.0.1:1935/live/private", events.append, seconds=0
        )
        assert_stopped(events[-1])
    assert urlsplit(events[0]["url"]).path != urlsplit(events[1]["url"]).path


@requires_mtx
async def test_ngrok_error_sanitized(fake_ngrok):
    fake_ngrok("echo 'ERR_NGROK_1234 secret-do-not-print'; exit 1\n")
    events = []
    with pytest.raises(RuntimeError, match="ERR_NGROK_1234") as error:
        await relay.serve(str(BINARY), "rtmp://127.0.0.1:1935/live/private", events.append)
    assert not events and "secret" not in str(error.value) and "private" not in str(error.value)


async def test_start_and_immediate_stop_are_idempotent(monkeypatch):
    async def never_started(*args):
        pytest.fail("Cancelled before the first event loop tick")

    monkeypatch.setattr(relay, "serve", never_started)
    events = []
    tunnel = relay.Relay("unused", "unused", events.append)
    tunnel.start()
    tunnel.start()
    assert events == [{"type": "relay", "state": "starting"}]
    tunnel.stop()
    tunnel.stop()
    await tunnel.close()
    await tunnel.close()
    assert events[1:] == [{"type": "relay", "state": "stopped"}]


@requires_mtx
async def test_lifecycle_stops_children_before_reporting_stopped(fake_ngrok):
    queue = asyncio.Queue()
    tunnel = relay.Relay(str(BINARY), "rtmp://127.0.0.1:1935/live/private", queue.put_nowait)
    try:
        tunnel.start()
        assert queue.get_nowait()["state"] == "starting"
        active = await asyncio.wait_for(queue.get(), 5)
        assert active["state"] == "active"
        tunnel.start()
        tunnel.stop()
        assert await asyncio.wait_for(queue.get(), 5) == {"type": "relay", "state": "stopped"}
        assert_stopped(active)
    finally:
        await tunnel.close()


@pytest.mark.parametrize("failure", [None, RuntimeError("Safe failure."), ValueError("private")])
async def test_lifecycle_expiry_error_and_restart(failure, monkeypatch):
    async def finish(*args):
        if failure:
            raise failure

    monkeypatch.setattr(relay, "serve", finish)
    queue = asyncio.Queue()
    tunnel = relay.Relay("unused", "unused", queue.put_nowait)
    for _ in range(2):
        tunnel.start()
        assert queue.get_nowait()["state"] == "starting"
        event = await asyncio.wait_for(queue.get(), 1)
        assert event["state"] == "stopped"
        assert ("text" in event) == bool(failure)
        assert "private" not in str(event)
        if isinstance(failure, RuntimeError):
            assert event["text"] == "Safe failure."
    await tunnel.close()


@requires_mtx
@pytest.mark.skipif(
    os.getenv("OPEN_GLASSES_NGROK_SMOKE") != "1",
    reason="Only run on explicit request. Opens a temporary public ngrok TCP endpoint.",
)
async def test_public_ngrok_synthetic_smoke():
    """Send generated test bars and a test tone to a private, isolated receiver."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    key = secrets.token_hex(16)
    events = asyncio.Queue()
    video, audio = asyncio.Event(), asyncio.Event()

    def on_frame(frame):
        if isinstance(frame, av.AudioFrame) and frame.sample_rate == 48000:
            audio.set()
        elif isinstance(frame, av.VideoFrame) and (frame.width, frame.height) == (1280, 720):
            video.set()

    receiver = asyncio.create_task(
        receive(str(BINARY), "127.0.0.1", port, key, events.put_nowait, on_frame)
    )
    tunnel = relay.Relay(str(BINARY), f"rtmp://127.0.0.1:{port}/live/{key}", events.put_nowait)
    halt = threading.Event()
    sender = None
    try:
        assert (await asyncio.wait_for(events.get(), 5))["state"] == "waiting"
        tunnel.start()
        assert events.get_nowait()["state"] == "starting"
        event = await asyncio.wait_for(events.get(), 25)
        if event["state"] != "active":
            pytest.fail(event.get("text", "Tunnel did not open."), pytrace=False)
        sender = asyncio.create_task(asyncio.to_thread(publish, event["url"], halt, 20))
        await asyncio.wait_for(asyncio.gather(video.wait(), audio.wait()), 18)
    finally:
        halt.set()
        await tunnel.close()
        await stop(receiver)
        if sender:
            await asyncio.gather(sender, return_exceptions=True)
