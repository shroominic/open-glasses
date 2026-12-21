"""WebRTC media for a Codex realtime thread. Codex handles signaling and captions."""

import asyncio
from collections.abc import Callable

import av
from aiortc import (
    MediaStreamTrack,
    RTCConfiguration,
    RTCPeerConnection,
    RTCRtpSender,
    RTCSessionDescription,
)

from bridge.media import encoded

CONNECT_TIMEOUT = 15


class GlassesPeer:
    def __init__(
        self, emit: Callable[[dict], None], audio: MediaStreamTrack, video: MediaStreamTrack
    ):
        self._emit = emit
        self._audio = audio
        self._video = video
        self._ready = asyncio.Event()
        self._ended = asyncio.Event()
        self._error = None
        self._replies = None
        self._pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        # Negotiate without attaching the live sources. A rejected video track or
        # missing data channel must not silently start an audio-only session.
        self._voice = self._pc.addTransceiver("audio", direction="sendrecv")
        self._camera = self._pc.addTransceiver("video", direction="sendonly")
        self._camera.setCodecPreferences(
            [c for c in RTCRtpSender.getCapabilities("video").codecs if c.mimeType == "video/H264"]
        )
        self._channel = self._pc.createDataChannel("oai-events")
        self._channel.on("open", self._state_changed)
        self._channel.on("close", self._state_changed)
        self._pc.on("connectionstatechange", self._state_changed)
        for track in (audio, video):
            track.on("ended", lambda: self._end("The glasses stream stopped."))

    def _state_changed(self):
        if self._pc.connectionState in {"failed", "closed"} or self._channel.readyState == "closed":
            self._end("The realtime connection closed.")
        elif self._pc.connectionState == "connected" and self._channel.readyState == "open":
            self._ready.set()

    def _end(self, error: str | None = None):
        if self._ended.is_set():
            return
        self._error = error
        self._ended.set()
        self._ready.set()  # Also wake connect() when a source ends during setup.
        self._voice.sender.replaceTrack(None)
        self._camera.sender.replaceTrack(None)
        self._audio.stop()
        self._video.stop()

    def _check_open(self):
        if self._audio.readyState != "live" or self._video.readyState != "live":
            self._end("The glasses stream stopped.")
        if self._ended.is_set():
            raise RuntimeError(self._error or "The realtime session stopped.")

    async def offer(self) -> str:
        self._check_open()
        try:
            await self._pc.setLocalDescription(await self._pc.createOffer())
        except Exception:  # noqa: BLE001 - keep raw transport data out of the UI
            raise RuntimeError("Could not prepare the realtime audio and video offer.") from None
        self._check_open()
        return self._pc.localDescription.sdp

    async def connect(self, answer_sdp: str) -> None:
        self._check_open()
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT):
                await self._pc.setRemoteDescription(
                    RTCSessionDescription(type="answer", sdp=answer_sdp)
                )
                if (
                    self._voice.currentDirection != "sendrecv"
                    or self._camera.currentDirection != "sendonly"
                ):
                    self._end("The realtime service did not accept both audio and video.")
                await self._ready.wait()
        except TimeoutError:
            self._end("The realtime connection timed out. Check your network and try again.")
        except Exception:  # noqa: BLE001 - invalid SDP can include private connection details
            self._end("Could not negotiate the realtime audio and video connection.")
        self._check_open()
        await self._before_media()
        self._voice.sender.replaceTrack(self._audio)
        self._camera.sender.replaceTrack(self._video)
        self._replies = asyncio.create_task(self._receive_audio())
        self._replies.add_done_callback(
            lambda _: self._end("The realtime audio reply track ended.")
        )

    async def _before_media(self):
        """Session-specific verification happens before either source is attached."""

    async def _receive_audio(self):
        track = self._voice.receiver.track
        resampler = av.AudioResampler(format="s16", layout="mono", rate=24_000)
        while not self._ended.is_set():
            frame = await track.recv()
            if self._ended.is_set():
                return
            for samples in resampler.resample(frame):
                # Exclude any alignment padding at the end of the audio plane.
                pcm = bytes(samples.planes[0])[: samples.samples * 2]
                self._emit({"type": "reply", "pcm": encoded(pcm)})

    async def wait_closed(self) -> None:
        await self._ended.wait()
        if self._error:
            raise RuntimeError(self._error)

    async def close(self) -> None:
        self._end()
        if self._replies:
            self._replies.cancel()
            await asyncio.gather(self._replies, return_exceptions=True)
        await self._pc.close()
