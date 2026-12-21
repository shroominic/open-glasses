"""Local preview and the consent boundary between the RTMP receiver and the realtime assistant."""

import asyncio
import datetime as dt
import secrets
import threading
from pathlib import Path

import av

from bridge.media import InputTrack, Preview
from bridge.memory import Memory
from bridge.test_signal import publish


class Controller:
    def __init__(self, emit, url: str, notes: Path, session_factory):
        self.emit = emit
        self.url = url
        self.notes = notes
        self.session_factory = session_factory
        self.agent = None
        self.online = False
        self.stream_id = None
        self.session_id = None
        self.preview = Preview()
        self.memory = Memory()
        self.remember = False
        self.last_count = 0
        self.session = None
        self.tracks = {}
        self.closing = set()
        self.test_task = None
        self.stop_test = threading.Event()

    def receiver_event(self, event):
        if event["type"] == "stream":
            self.online = event["state"] == "live"
            if self.online:
                self.stream_id = secrets.token_hex(8)
                event = {**event, "stream": self.stream_id}
            else:
                self.stream_id = None
                self.disable()
                self.preview = Preview()
                self.memory.clear()
                self.last_count = 0
        self.emit(event)

    def frame(self, frame):
        if not self.online:
            return
        if self.remember and isinstance(frame, av.VideoFrame):
            self.memory.push(frame)
            count = self.memory.count
            if self.last_count != count:
                self.last_count = count
                self.emit({"type": "memory", "count": count})
        event = self.preview.event(frame)
        if self.agent and "jpeg" in event:
            self.agent.last_jpeg = event["jpeg"]
        self.emit(event)
        if self.tracks:
            kind = "audio" if isinstance(frame, av.AudioFrame) else "video"
            self.tracks[kind].push(frame)

    def save_note(self, text: str):
        if not isinstance(text, str) or not 0 < len(text.strip()) <= 4000:
            raise ValueError("A note must contain 1 to 4,000 characters.")
        self.notes.mkdir(parents=True, exist_ok=True, mode=0o700)
        name = dt.datetime.now().strftime("%Y-%m-%d %H.%M.%S") + f" {secrets.token_hex(3)}.txt"
        path = self.notes / name
        with path.open("x", encoding="utf-8") as output:
            path.chmod(0o600)
            output.write(text.strip() + "\n")
        self.emit({"type": "note", "text": text.strip()})

    def enable(self, command):
        request_id = command["id"]
        use_t3 = command.get("t3") == "on"
        if (
            self.test_task
            or not self.online
            or command.get("stream") != self.stream_id
            or self.session
        ):
            self.emit(
                {
                    "type": "ai",
                    "id": request_id,
                    "state": "error",
                    "text": "Connect a live glasses stream first.",
                }
            )
            return
        self.tracks = {"audio": InputTrack("audio"), "video": InputTrack("video")}
        self.session_id = request_id
        self.session = asyncio.create_task(
            self._run(request_id, use_t3, command.get("t3URL", ""), **self.tracks)
        )

    async def _run(self, request_id, use_t3, relay_url, audio, video):
        task = asyncio.current_task()

        def forward(event):
            if self.session is task:
                self.emit({**event, "id": request_id})

        def save(text):
            if self.session is not task:
                raise RuntimeError("This session ended.")
            self.save_note(text)

        def recent():
            if self.session is not task or not self.remember:
                return []
            return self.memory.snapshot()

        try:
            self.agent = self.session_factory(use_t3, forward, save, recent)
            if use_t3:
                self.agent.relay_url = relay_url
            await self.agent.run(audio, video)
            forward({"type": "ai", "state": "off"})
        except RuntimeError as error:
            forward({"type": "ai", "state": "error", "text": str(error)})
        except Exception:  # noqa: BLE001
            # Do not relay request objects, credentials, SDP, or raw transport errors.
            forward({"type": "ai", "state": "error", "text": "Could not connect to Skydive."})
        finally:
            if self.session is task:
                self._stop_tracks()
                self.session = None
                self.session_id = None

    def _stop_tracks(self):
        self.agent = None
        for track in self.tracks.values():
            track.stop()
        self.tracks.clear()

    def disable(self):
        # Detach synchronously before WebRTC cleanup or any other await.
        task, self.session = self.session, None
        self._stop_tracks()
        if task:
            task.cancel()
            self.closing.add(task)
            task.add_done_callback(self.closing.discard)
            self.emit({"type": "ai", "state": "off", "id": self.session_id})
            self.session_id = None

    async def _test(self):
        self.emit({"type": "test", "state": "running"})
        try:
            await asyncio.to_thread(publish, self.url, self.stop_test)
        except (OSError, ValueError, av.FFmpegError):
            self.emit({"type": "warning", "text": "Test failed. Check the receiver and try again."})
        finally:
            self.test_task = None
            self.emit({"type": "test", "state": "off"})

    def command(self, command):
        match command.get("type"):
            case "memory":
                self.remember = command.get("state") == "on"
                if not self.remember:
                    self.disable()
                    self.memory.clear()
                    self.last_count = 0
                    self.emit({"type": "memory", "count": 0})
            case "askSkydive" if self.agent and command.get("id") == self.session_id:
                self.agent.ask(command.get("text"))
            case "approveT3" if self.agent and command.get("id") == self.session_id:
                self.agent.approve(command.get("request"), command.get("approved") == "yes")
            case "enable":
                self.enable(command)
            case "disable":
                self.disable()
            case "test" if not self.online and not self.test_task:
                self.stop_test.clear()
                self.test_task = asyncio.create_task(self._test())
            case "stopTest":
                self.stop_test.set()

    async def close(self):
        self.disable()
        self.stop_test.set()
        tasks = list(self.closing)
        if self.test_task:
            tasks.append(self.test_task)
        await asyncio.gather(*tasks, return_exceptions=True)
