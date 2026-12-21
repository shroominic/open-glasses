"""Publish a short, real H.264 + AAC signal through the same RTMP URL as the glasses."""

import threading
import time

import av


def publish(url: str, stop: threading.Event, seconds: float = 15):
    with (
        av.open("testsrc2=size=1280x720:rate=30", format="lavfi") as pattern,
        av.open("sine=frequency=440:sample_rate=48000:beep_factor=2", format="lavfi") as tone,
        av.open(url, mode="w", format="flv", timeout=3) as output,
    ):
        video = output.add_stream("libx264", rate=30)
        video.width, video.height = 1280, 720
        video.pix_fmt = "yuv420p"
        video.options = {"preset": "ultrafast", "tune": "zerolatency", "g": "30", "crf": "25"}
        audio = output.add_stream("aac", rate=48000)
        audio.layout = "mono"
        pictures, samples = pattern.decode(video=0), tone.decode(audio=0)
        picture, sample = next(pictures), next(samples)
        start = time.monotonic()
        while not stop.is_set():
            stamp = min(picture.time, sample.time)
            if stamp >= seconds or stop.wait(max(0, start + stamp - time.monotonic())):
                break
            if picture.time <= sample.time:
                output.mux(video.encode(picture))
                picture = next(pictures)
            else:
                output.mux(audio.encode(sample))
                sample = next(samples)
        output.mux(video.encode())
        output.mux(audio.encode())
