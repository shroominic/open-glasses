import io
from fractions import Fraction
from itertools import pairwise
from types import SimpleNamespace

import av
import pytest

from bridge import memory


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(memory, "monotonic", lambda: clock.now)
    return clock


def picture(value, width=96, height=64):
    frame = av.VideoFrame(width, height, "rgb24")
    plane = frame.planes[0]
    plane.update(bytes([value]) * plane.buffer_size)
    return frame


def test_bounded_sampling_skips_noise_and_keeps_static_baseline(clock):
    history = memory.Memory()
    history.push(picture(20))
    clock.now = 0.49
    history.push(picture(210))
    clock.now = 0.5
    history.push(picture(22))
    clock.now = 1.0
    history.push(picture(20))
    assert history.count == 1

    clock.now = 10
    history.push(picture(20))
    clock.now = 10.5
    history.push(picture(210))
    assert [age for age, _ in history.snapshot()] == [10.5, 0.5, 0.0]


def test_local_change_is_detected_even_with_low_average_difference(clock):
    history = memory.Memory()
    history.push(picture(0))
    clock.now = 1
    frame = picture(0)
    data = memoryview(frame.planes[0])
    for y in range(12):
        start = y * frame.planes[0].line_size
        data[start : start + 36] = b"\xff" * 36
    history.push(frame)
    assert history.count == 2


@pytest.mark.parametrize("size,expected", [((1280, 720), (640, 360)), ((720, 1280), (360, 640))])
def test_jpeg_preserves_aspect_and_input_timing(clock, size, expected):
    frame = picture(122, *size)
    frame.time_base, frame.pts = Fraction(1, 90_000), 80_000
    history = memory.Memory()
    history.push(frame)
    assert (frame.width, frame.height) == size
    assert (frame.time_base, frame.pts) == (Fraction(1, 90_000), 80_000)
    [(age, jpeg)] = history.snapshot()
    assert age == 0 and jpeg.startswith(b"\xff\xd8")
    with av.open(io.BytesIO(jpeg), format="mjpeg") as stream:
        image = next(stream.decode(video=0))
        assert (image.width, image.height) == expected


def test_expiry_during_idle_and_clear_reset(clock):
    history = memory.Memory()
    history.push(picture(0))
    clock.now = 100
    history.push(picture(255))
    clock.now = 300.1
    assert history.count == 1
    clock.now = 400.1
    assert history.snapshot() == []

    history.push(picture(255))
    assert history.count == 1
    history.clear()
    assert history.count == 0 and history.snapshot() == []
    history.push(picture(255))
    assert history.count == 1


def test_bytes_limit_evicts_oldest_first(clock, monkeypatch):
    history = memory.Memory()
    monkeypatch.setattr(memory, "_compress", lambda frame: (b"x" * 500_000, 0))
    for second in range(60):
        clock.now = second
        history.push(picture((second % 2) * 255))
    assert 0 < history.count <= 48
    assert history.snapshot()[0][0] == history.count - 1
    assert history.snapshot()[-1][0] == 0


def test_selection_covers_time_and_includes_a_brief_distinct_view(clock):
    history = memory.Memory()
    scenes = [picture(30), picture(63)]
    for second in range(300):
        clock.now = second
        history.push(picture(240) if second == 123 else scenes[second % 2])
    assert history.count == 300
    ages = [age for age, _ in history.snapshot()]
    assert len(ages) == 40
    assert ages == sorted(ages, reverse=True)
    assert (ages[0], ages[-1]) == (299, 0)
    assert 299 - 123 in ages
    assert max(a - b for a, b in pairwise(ages)) <= 20
