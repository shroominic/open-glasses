"""Check the capture clock after independent H.264 decoding, including over RTP."""

import asyncio
import struct
import time
from fractions import Fraction

import av
import pytest
from aiortc import (
    RTCConfiguration,
    RTCPeerConnection,
    RTCRtpSender,
    VideoStreamTrack,
)
from aiortc.mediastreams import MediaStreamError

from bridge.media import InputTrack
from bridge.skydive_video import SkydiveVideo


def capture_clock(frame):
    [data] = [
        bytes(item) for item in frame.side_data.values() if item.type.name == "SEI_UNREGISTERED"
    ]
    identifier, ntp, mono_us, unused = struct.unpack(">16sQQq", data)
    assert identifier == bytes.fromhex("768bb58b6d65473fa68d5354494d4503")
    assert unused == -(1 << 63)
    return round(ntp * 1000 / (1 << 32)), mono_us


async def test_packet_timing_keyframes_resizing_and_stop(monkeypatch):
    source = InputTrack("video")
    video = SkydiveVideo(source)
    decoder = av.CodecContext.create("h264", "r")
    previous = None
    try:
        for i, width in enumerate([1280, 1280, 1280, 640]):
            if i == 2:
                video.request_keyframe()
            frame = av.VideoFrame(width, 720 if width == 1280 else 360, "yuv420p")
            for plane in frame.planes:
                plane.update(bytes(plane.buffer_size))
            source.push(frame)
            before = time.time_ns() // 1_000_000
            packet = await video.recv()
            assert packet.pts == packet.dts
            assert packet.time_base == Fraction(1, 90000)
            assert packet.is_keyframe == (i != 1)
            if previous is not None:
                assert packet.pts - previous >= 7499
            else:
                assert packet.pts == 0
            previous = packet.pts
            (decoded,) = decoder.decode(packet)
            assert decoded.width == width
            stamp, monotonic_us = capture_clock(decoded)
            assert before <= stamp - 2_208_988_800_000 <= time.time_ns() // 1_000_000
            assert 0 < monotonic_us <= time.monotonic_ns() // 1000
            assert video.fresh(stamp) and video.fresh(stamp - 1)
            assert not video.fresh(stamp + 1) and not video.fresh(stamp - 30)
            assert not video.fresh(str(stamp))
        with monkeypatch.context() as fake:
            fake.setattr(time, "monotonic_ns", lambda: monotonic_us * 1000 + 4_001_000_000)
            assert not video.fresh(stamp)
        assert video.fresh(stamp)
    finally:
        video.stop()
    assert source.readyState == video.readyState == "ended"
    assert not video.fresh(stamp)
    with pytest.raises(MediaStreamError):
        await video.recv()


async def test_source_end_wakes_blocked_track():
    source = InputTrack("video")
    video = SkydiveVideo(source)
    waiting = asyncio.create_task(video.recv())
    await asyncio.sleep(0)
    source.stop()
    with pytest.raises(MediaStreamError):
        await asyncio.wait_for(waiting, 1)
    assert video.readyState == "ended"


async def test_webrtc_receiver_gets_skydive_timing_on_both_idr_and_delta_frames():
    left, right = (RTCPeerConnection(RTCConfiguration(iceServers=[])) for _ in range(2))
    video = SkydiveVideo(VideoStreamTrack())
    try:
        async with asyncio.timeout(5):
            camera = left.addTransceiver(video, direction="sendonly")
            camera.setCodecPreferences(
                [
                    c
                    for c in RTCRtpSender.getCapabilities("video").codecs
                    if c.mimeType == "video/H264"
                ]
            )
            await left.setLocalDescription(await left.createOffer())
            await right.setRemoteDescription(left.localDescription)
            await right.setLocalDescription(await right.createAnswer())
            await left.setRemoteDescription(right.localDescription)
            receiver = right.getReceivers()[0].track
            first, second = await receiver.recv(), await receiver.recv()
            assert first.key_frame and not second.key_frame
            early, later = capture_clock(first), capture_clock(second)
            assert early[0] < later[0] and early[1] < later[1]
            assert video.fresh(early[0]) and video.fresh(later[0])
    finally:
        video.stop()
        await asyncio.gather(left.close(), right.close())
