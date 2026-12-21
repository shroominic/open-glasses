"""Short-lived, in-memory visual context for questions about the recent past."""

from collections import deque
from dataclasses import dataclass
from fractions import Fraction
from time import monotonic

import av
from av.video.reformatter import Interpolation

WINDOW_SECONDS = 300
MAX_BYTES = 24_000_000
MAX_IMAGES = 40
CHECK_INTERVAL = 0.5
BASELINE_INTERVAL = 10
_GRID_BYTES = 16 * 12 * 3
# Allow for the packed color grid (up to 576 bytes), object and deque overhead.
_ENTRY_OVERHEAD = 1024

# Encode each channel as 0, 1, 3, 7, ... so XOR + bit_count measures the
# difference in brightness levels across the grid without a Python pixel loop.
_LEVELS = bytes((1 << (value // 32)) - 1 for value in range(256))


@dataclass(slots=True)
class _Image:
    at: float
    jpeg: bytes
    signature: int
    detail: float


def _colors(frame: av.VideoFrame) -> bytes:
    small = frame.reformat(width=16, height=12, format="rgb24", interpolation=Interpolation.AREA)
    plane = small.planes[0]
    data = bytes(plane)
    # FFmpeg may align rows to more than 16 * 3 bytes.
    return b"".join(data[i : i + 48] for i in range(0, 12 * plane.line_size, plane.line_size))


def _changed(previous: bytes, current: bytes) -> bool:
    differences = [abs(x - y) for x, y in zip(previous, current)]
    # Detect both broad changes and a small object entering a static view.
    return sum(differences) >= 7 * _GRID_BYTES or sum(d >= 40 for d in differences) >= 12


def _compress(frame: av.VideoFrame) -> tuple[bytes, float]:
    ratio = min(1, 640 / max(frame.width, frame.height))
    encoder = av.CodecContext.create("mjpeg", "w")
    encoder.width = max(2, int(frame.width * ratio) & ~1)
    encoder.height = max(2, int(frame.height * ratio) & ~1)
    encoder.pix_fmt = "yuvj420p"
    encoder.time_base = Fraction(1, 1)
    encoder.options = {"qmin": "6", "qmax": "6"}
    image = frame.reformat(width=encoder.width, height=encoder.height, format=encoder.pix_fmt)
    # Sample neighboring luma pixels to favor sharp views over motion blur.
    plane = memoryview(image.planes[0])
    stride = image.planes[0].line_size
    edges = [
        abs(plane[i] - plane[i + 1])
        for start in range(0, image.height * stride, 9 * stride)
        for i in range(start, start + image.width - 1, 11)
    ]
    detail = min(1.0, sum(edges) / (12 * len(edges)))
    (packet,) = encoder.encode(image)
    return bytes(packet), detail


def _select(images: list[_Image]) -> list[_Image]:
    if len(images) <= MAX_IMAGES:
        return images

    # Keep both ends, then choose views far from those already selected in
    # time and appearance. Sharpness breaks ties between otherwise similar views.
    spread = (images[-1].at - images[0].at) / (MAX_IMAGES / 2)
    remaining = set(range(len(images)))
    nearest = [1.0] * len(images)
    for step in range(MAX_IMAGES):
        if step < 2:
            index = 0 if step == 0 else len(images) - 1
        else:
            index = max(remaining, key=lambda i: nearest[i] + 0.1 * images[i].detail)
        remaining.remove(index)
        chosen = images[index]
        for i in remaining:
            frame = images[i]
            gap = min(1, abs(frame.at - chosen.at) / spread)
            change = min(1, (frame.signature ^ chosen.signature).bit_count() / _GRID_BYTES)
            nearest[i] = min(nearest[i], 0.55 * gap + 0.35 * change)
    return [image for i, image in enumerate(images) if i not in remaining]


class Memory:
    """Call from one event loop. Only sampled JPEGs and small visual summaries persist."""

    def __init__(self):
        self._images: deque[_Image] = deque()
        self.clear()

    def clear(self):
        self._images.clear()
        self._size = 0
        self._previous = b""
        self._next_check = 0.0

    def _prune(self, now: float):
        cutoff = now - WINDOW_SECONDS
        while self._images and (self._images[0].at < cutoff or self._size > MAX_BYTES):
            self._size -= len(self._images.popleft().jpeg) + _ENTRY_OVERHEAD
        if not self._images:
            self._previous = b""

    @property
    def count(self) -> int:
        self._prune(monotonic())
        return len(self._images)

    def push(self, frame: av.VideoFrame):
        now = monotonic()
        self._prune(now)
        if now < self._next_check:
            return
        self._next_check = now + CHECK_INTERVAL
        colors = _colors(frame)
        baseline_due = not self._images or now - self._images[-1].at >= BASELINE_INTERVAL
        if not baseline_due and not _changed(self._previous, colors):
            return
        jpeg, detail = _compress(frame)
        signature = int.from_bytes(colors.translate(_LEVELS), "little")
        self._images.append(_Image(now, jpeg, signature, detail))
        self._previous = colors
        self._size += len(jpeg) + _ENTRY_OVERHEAD
        self._prune(now)

    def snapshot(self) -> list[tuple[float, bytes]]:
        now = monotonic()
        self._prune(now)
        return [(now - image.at, image.jpeg) for image in _select(list(self._images))]
