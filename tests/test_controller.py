import asyncio
import base64
from fractions import Fraction

import av
import pytest
from aiortc.mediastreams import MediaStreamError

from bridge.controller import Controller
from bridge.media import InputTrack

LIVE = {"type": "stream", "state": "live"}
WAITING = {"type": "stream", "state": "waiting"}
ENABLE = {"type": "enable", "id": "first", "apiKey": "test"}


def picture(index=0):
    frame = av.VideoFrame(160, 90, "yuv420p")
    for plane in frame.planes:
        plane.update(b"\x80" * plane.buffer_size)
    frame.pts = index
    frame.time_base = Fraction(1, 30)
    return frame


def samples():
    frame = av.AudioFrame(format="s16", layout="mono", samples=960)
    frame.sample_rate = 48000
    frame.planes[0].update(b"\x10\x01" * 960)
    return frame


class SessionSpy:
    def __init__(self, key, emit, save, recent):
        self.emit, self.save, self.recent = emit, save, recent

    async def run(self, audio, video):
        self.audio, self.video = audio, video
        self.emit({"type": "ai", "state": "listening"})
        await asyncio.Event().wait()


@pytest.fixture
def controller(tmp_path):
    events, sessions = [], []

    def session(*args):
        sessions.append(SessionSpy(*args))
        return sessions[-1]

    return Controller(events.append, "unused", tmp_path, session), events, sessions


async def test_opt_in_and_new_publisher(controller):
    app, events, sessions = controller
    app.command({**ENABLE, "stream": app.stream_id})
    assert events[-1]["state"] == "error"
    app.receiver_event(LIVE)
    app.frame(picture())
    app.frame(samples())
    assert base64.b64decode(events[-2]["jpeg"])[:2] == b"\xff\xd8"
    assert len(base64.b64decode(events[-1]["pcm"])) == 1920
    assert not sessions and not app.tracks and not app.memory.count
    app.command({**ENABLE, "stream": app.stream_id})
    await asyncio.sleep(0)
    (session,) = sessions
    assert not session.recent()
    app.frame(picture(30))
    app.frame(samples())
    assert (await session.video.recv()).pts == 0
    assert (await session.audio.recv()).pts == 0
    app.receiver_event(WAITING)
    assert not app.tracks and not app.session
    with pytest.raises(MediaStreamError):
        await session.audio.recv()
    app.receiver_event(LIVE)
    app.frame(picture(90))
    assert len(sessions) == 1 and not app.tracks
    await app.close()


async def test_local_history_needs_consent_and_is_erased(controller):
    app, events, sessions = controller
    app.receiver_event(LIVE)
    app.command({"type": "memory", "state": "on"})
    app.frame(picture())
    assert not sessions and app.memory.count == 1
    app.command({**ENABLE, "stream": app.stream_id})
    await asyncio.sleep(0)
    old = sessions[0]
    assert len(old.recent()) == 1
    old.save("Remember the milk")
    (note,) = app.notes.iterdir()
    assert note.read_text() == "Remember the milk\n"
    assert note.stat().st_mode & 0o777 == 0o600
    app.command({"type": "disable"})
    assert app.memory.count == 1 and not old.recent()
    app.command({**ENABLE, "stream": app.stream_id, "id": "second"})
    await asyncio.sleep(0)
    before = len(events)
    old.emit({"type": "caption", "text": "late"})
    assert len(events) == before
    with pytest.raises(RuntimeError):
        old.save("late")
    app.command({"type": "memory", "state": "off"})
    assert not app.session and not app.memory.count and not sessions[1].recent()
    app.command({"type": "memory", "state": "on"})
    app.frame(picture(90))
    assert app.memory.count == 1
    app.receiver_event(WAITING)
    assert not app.memory.count
    await app.close()


async def test_queue_drops_backlog_and_stop_unblocks():
    track = InputTrack("video")
    for index in range(15):
        track.push(picture(index))
    assert (await track.recv()).pts == 0
    assert (await track.recv()).pts == 3000
    job = asyncio.create_task(track.recv())
    await asyncio.sleep(0)
    track.stop()
    with pytest.raises(MediaStreamError):
        await asyncio.wait_for(job, 1)


async def test_delayed_consent_cannot_enable_a_new_stream(controller):
    app, events, sessions = controller
    app.receiver_event(LIVE)
    first = app.stream_id
    app.receiver_event(WAITING)
    app.receiver_event(LIVE)
    app.command({**ENABLE, "stream": first})
    await asyncio.sleep(0)
    assert not sessions and events[-1]["state"] == "error"
    app.command({**ENABLE, "stream": app.stream_id})
    await asyncio.sleep(0)
    app.disable()
    assert events[-1] == {"type": "ai", "state": "off", "id": ENABLE["id"]}
    await app.close()
