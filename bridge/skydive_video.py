"""H.264 frames with the capture clock used by Skydive's command channel."""

import asyncio
import re
import struct
import time
from collections import deque
from fractions import Fraction

import av
from aiortc import MediaStreamTrack
from aiortc.mediastreams import MediaStreamError

FPS = 12
NTP_EPOCH_MS = 2_208_988_800_000
VIDEO_CLOCK = Fraction(1, 90_000)
_CAPTURE_ID = bytes.fromhex("768bb58b6d65473fa68d5354494d4503")
_START = b"\x00\x00\x00\x01"
_PREFIX = re.compile(rb"\x00\x00\x00?\x01")


def _timing(ntp_ms: int, mono_us: int) -> bytes:
    # An H.264 user_data_unregistered SEI. The last timestamp is unavailable.
    ntp = ((ntp_ms << 32) // 1000) % (1 << 64)
    payload = _CAPTURE_ID + struct.pack(">QQq", ntp, mono_us, -(1 << 63))
    result = bytearray((6, 5, len(payload)))
    for byte in payload:
        if byte <= 3 and result.endswith(b"\x00\x00"):
            result.append(3)  # H.264 emulation prevention
        result.append(byte)
    result.append(0x80)
    return bytes(result)


def _encoder(width: int, height: int) -> av.VideoCodecContext:
    codec = av.CodecContext.create("libx264", "w")
    codec.width, codec.height = width, height
    codec.pix_fmt = "yuv420p"
    codec.time_base = VIDEO_CLOCK
    codec.framerate = Fraction(FPS)
    codec.gop_size = FPS
    codec.bit_rate = 1_000_000
    codec.profile = "Baseline"
    codec.options = {"tune": "zerolatency", "preset": "veryfast", "level": "31", "forced-idr": "1"}
    return codec


def _encode(codec, frame, pts, timing, force_keyframe):
    picture = frame.reformat(format="yuv420p")
    picture.pts, picture.time_base = pts, VIDEO_CLOCK
    picture.pict_type = (
        av.video.frame.PictureType.I if force_keyframe else av.video.frame.PictureType.NONE
    )
    (encoded,) = codec.encode(picture)
    # Replace x264's encoder metadata. Emit one clock before the first slice,
    # even if x264 used multiple slices. aiortc handles RTP fragmentation.
    access_unit = bytearray()
    for unit in _PREFIX.split(bytes(encoded)):
        if not unit or unit[0] & 31 == 6:
            continue
        if timing and unit[0] & 31 in (1, 5):
            access_unit.extend(_START + timing)
            timing = None
        access_unit.extend(_START + unit)
    if timing is not None:
        raise MediaStreamError
    packet = av.Packet(bytes(access_unit))
    packet.pts = packet.dts = pts
    packet.time_base = VIDEO_CLOCK
    packet.is_keyframe = encoded.is_keyframe
    return packet


class SkydiveVideo(MediaStreamTrack):
    """Only remember clock pairs for this stream, never a second copy of its video."""

    kind = "video"

    def __init__(self, source: MediaStreamTrack):
        super().__init__()
        self._source = source
        self._recent = deque(maxlen=FPS * 4)
        self._encoder = None
        self._first = None
        self._next = 0.0
        self._force = False
        source.on("ended", self.stop)

    def fresh(self, ntp_ms: int) -> bool:
        # A service that truncates NTP's fractional seconds can lose 1 ms.
        if type(ntp_ms) is not int:
            return False
        now = time.monotonic_ns()
        return any(
            0 <= stamp - ntp_ms <= 1 and 0 <= now - sent < 4_000_000_000
            for stamp, sent in self._recent
        )

    def request_keyframe(self):
        self._force = True

    async def recv(self) -> av.Packet:
        if self.readyState != "live":
            raise MediaStreamError
        delay = self._next - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        frame = await self._source.recv()
        if self.readyState != "live":
            raise MediaStreamError
        now = time.monotonic_ns()
        stamp = time.time_ns() // 1_000_000 + NTP_EPOCH_MS
        self._next = now / 1e9 + 1 / FPS
        if self._first is None:
            self._first = now
        pts = (now - self._first) * 90_000 // 1_000_000_000
        if self._encoder is None or (frame.width, frame.height) != (
            self._encoder.width,
            self._encoder.height,
        ):
            self._encoder = _encoder(frame.width, frame.height)
        force, self._force = self._force, False
        packet = await asyncio.to_thread(
            _encode, self._encoder, frame, pts, _timing(stamp, now // 1000), force
        )
        if self.readyState != "live":
            raise MediaStreamError
        self._recent.append((stamp, now))
        return packet

    def stop(self):
        if self.readyState == "live":
            self._recent.clear()
            self._encoder = None
            super().stop()
            self._source.stop()
