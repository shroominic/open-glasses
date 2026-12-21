"""The local preview always runs. Only new frames enter an armed WebRTC track."""

import asyncio
import base64
from fractions import Fraction

import av
from aiortc import MediaStreamTrack
from aiortc.mediastreams import MediaStreamError


def encoded(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def fit(frame: av.VideoFrame, limit: int) -> tuple[int, int]:
    ratio = min(1, limit / max(frame.width, frame.height))
    return tuple(max(2, int(dim * ratio) & ~1) for dim in (frame.width, frame.height))


class Preview:
    def __init__(self):
        self.encoder = None
        self.index = 0

    def event(self, frame: av.AudioFrame | av.VideoFrame) -> dict:
        if isinstance(frame, av.AudioFrame):
            # A plane can include alignment bytes past the last sample.
            return {"type": "audio", "pcm": encoded(bytes(frame.planes[0])[: frame.samples * 2])}
        width, height = fit(frame, 1280)
        if not self.encoder or (self.encoder.width, self.encoder.height) != (width, height):
            self.encoder = av.CodecContext.create("mjpeg", "w")
            self.encoder.width = width
            self.encoder.height = height
            self.encoder.pix_fmt = "yuvj420p"
            self.encoder.time_base = Fraction(1, 30)
            self.encoder.options = {"qmin": "5", "qmax": "5"}
        source = frame.reformat(width=width, height=height, format="yuvj420p")
        source.pts = self.index
        source.time_base = self.encoder.time_base
        self.index += 1
        (packet,) = self.encoder.encode(source)
        return {
            "type": "video",
            "width": frame.width,
            "height": frame.height,
            "jpeg": encoded(bytes(packet)),
        }


class InputTrack(MediaStreamTrack):
    """Bound buffering to a few frames, even while signaling is in progress."""

    def __init__(self, kind: str):
        super().__init__()
        self.kind = kind
        self._frames = asyncio.Queue(maxsize=10 if kind == "audio" else 2)
        self._samples = 0
        self._first = None
        self._last_pts = -1

    def push(self, frame):
        if self.readyState != "live":
            return
        if self._frames.full():
            self._frames.get_nowait()
        self._frames.put_nowait(frame)

    async def recv(self):
        if self.readyState != "live":
            raise MediaStreamError
        frame = await self._frames.get()
        if frame is None:
            raise MediaStreamError
        if self.kind == "audio":
            frame.pts = self._samples
            frame.time_base = Fraction(1, 48000)
            self._samples += frame.samples
        else:
            width, height = fit(frame, 1280)
            frame = frame.reformat(width=width, height=height, format="yuv420p")
            # Normalize each new session to zero and tolerate a publisher timestamp reset.
            stamp = frame.time if frame.time is not None else asyncio.get_running_loop().time()
            if self._first is None:
                self._first = stamp
            pts = round((stamp - self._first) * 90000)
            if pts <= self._last_pts:
                pts = self._last_pts + 3000
                self._first = stamp - pts / 90000
            self._last_pts = frame.pts = pts
            frame.time_base = Fraction(1, 90000)
        return frame

    def stop(self):
        super().stop()
        while not self._frames.empty():
            self._frames.get_nowait()
        self._frames.put_nowait(None)
