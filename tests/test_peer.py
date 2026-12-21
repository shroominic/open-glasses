"""Exercise both WebRTC endpoints on this Mac, without external signaling or STUN."""

import asyncio
import base64
import json
from unittest.mock import Mock

import pytest
from aiortc import (
    AudioStreamTrack,
    RTCConfiguration,
    RTCPeerConnection,
    RTCSessionDescription,
    VideoStreamTrack,
)

from bridge.media import InputTrack
from bridge.peer import GlassesPeer


@pytest.fixture
async def endpoints():
    remote = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    events = asyncio.Queue()
    audio, video = AudioStreamTrack(), VideoStreamTrack()
    peer = GlassesPeer(events.put_nowait, audio, video)
    try:
        yield peer, remote, audio, video, events
    finally:
        await peer.close()
        await remote.close()


async def answer(peer, remote, *, video=True):
    offer = await peer.offer()
    assert "H264/90000" in offer and "VP8/90000" not in offer
    await remote.setRemoteDescription(RTCSessionDescription(type="offer", sdp=offer))
    remote.addTrack(AudioStreamTrack())
    if not video:
        camera = next(t for t in remote.getTransceivers() if t.kind == "video")
        camera.direction = "inactive"
    await remote.setLocalDescription(await remote.createAnswer())
    return remote.localDescription.sdp


async def test_media_tracks_reply_audio_and_deliberate_stop(endpoints):
    peer, remote, audio, video, events = endpoints
    channels = asyncio.Queue()
    remote.on("datachannel", channels.put_nowait)
    async with asyncio.timeout(5):
        await peer.connect(await answer(peer, remote))
        channel = await channels.get()
        assert channel.label == "oai-events" and channel.readyState == "open"
        # The parent consumes Codex captions. Do not echo raw data-channel events.
        channel.send(json.dumps({"type": "session.output_transcript.delta", "delta": "private"}))
        incoming = {t.kind: t.receiver.track for t in remote.getTransceivers()}
        assert (await incoming["audio"].recv()).sample_rate == 48000
        assert (await incoming["video"].recv()).width == 640
        for index in range(3):
            event = await events.get()
            assert event["type"] == "reply"
            pcm = base64.b64decode(event["pcm"], validate=True)
            # Each Opus packet is 20 ms. The resampler can hold back initial samples.
            if index == 0:
                assert 0 < len(pcm) <= 960
            else:
                assert len(pcm) == 960
        await peer.close()
        await peer.wait_closed()
        assert audio.readyState == video.readyState == "ended"


async def test_rejected_video_never_reads_the_microphone(endpoints):
    peer, remote, audio, video, _ = endpoints
    audio.recv = Mock(side_effect=AssertionError)
    video.recv = Mock(side_effect=AssertionError)
    async with asyncio.timeout(5):
        with pytest.raises(RuntimeError, match="both audio and video"):
            await peer.connect(await answer(peer, remote, video=False))
    audio.recv.assert_not_called()
    video.recv.assert_not_called()


@pytest.mark.parametrize("failure", ["channel", "audio", "video"])
async def test_disconnect_stops_both_sources_and_wakes_waiter(endpoints, failure):
    peer, remote, audio, video, _ = endpoints
    channels = asyncio.Queue()
    remote.on("datachannel", channels.put_nowait)
    async with asyncio.timeout(5):
        await peer.connect(await answer(peer, remote))
        channel = await channels.get()
        if failure == "channel":
            channel.close()
        else:
            (audio if failure == "audio" else video).stop()
        with pytest.raises(RuntimeError, match="closed|stopped"):
            await peer.wait_closed()
        assert audio.readyState == video.readyState == "ended"


async def test_invalid_answer_and_close_before_start():
    audio, video = InputTrack("audio"), InputTrack("video")
    peer = GlassesPeer(Mock(), audio, video)
    try:
        await peer.offer()
        with pytest.raises(RuntimeError) as error:
            await peer.connect("private invalid SDP")
        assert "private" not in str(error.value)
    finally:
        await peer.close()
    assert audio.readyState == video.readyState == "ended"

    peer = GlassesPeer(Mock(), InputTrack("audio"), InputTrack("video"))
    await peer.close()
    await peer.close()
    await asyncio.wait_for(peer.wait_closed(), 1)


async def test_source_dropped_while_waiting_for_answer(endpoints):
    peer, remote, audio, video, _ = endpoints
    sdp = await answer(peer, remote)
    video.stop()
    with pytest.raises(RuntimeError, match="stream stopped"):
        await peer.connect(sdp)
    assert audio.readyState == "ended"


async def test_unreachable_peer_times_out_without_reading_inputs(endpoints, monkeypatch):
    peer, remote, audio, video, _ = endpoints
    sdp = await answer(peer, remote)
    await remote.close()
    audio.recv = Mock(side_effect=AssertionError)
    video.recv = Mock(side_effect=AssertionError)
    monkeypatch.setattr("bridge.peer.CONNECT_TIMEOUT", 0.1)
    with pytest.raises(RuntimeError, match="timed out|closed"):
        await peer.connect(sdp)
    audio.recv.assert_not_called()
    video.recv.assert_not_called()
