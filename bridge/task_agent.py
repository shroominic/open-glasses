"""An isolated Codex text thread for explicit requests delegated by Skydive."""

import asyncio
import tempfile
from contextlib import suppress

from bridge import codex_client, t3

START_TIMEOUT = 45
TURN_TIMEOUT = 180  # Includes the 90-second T3 review window.


class ToolAgent(codex_client.CodexClient):
    """Reuse the existing private app-server transport, tools and approval policy."""

    def __init__(self, use_t3, emit, save_note, recent):
        super().__init__(use_t3, emit, save_note, recent)
        self._directory = None
        self._busy = False
        self._turn_id = None
        self._answers = {}
        self._finished = {}

    async def start(self, relay_url: str = "") -> None:
        if self.stopped or self._directory is not None:
            raise RuntimeError("Start a new tool session.")
        codex = codex_client.binary()
        if not codex:
            raise RuntimeError("Install the Codex CLI to use assistant tools.")
        self._directory = tempfile.TemporaryDirectory(prefix="glasses-tools-")
        try:
            async with asyncio.timeout(START_TIMEOUT):
                if self.use_t3:
                    args, login_endpoint = await t3.configure(codex, relay_url)
                    if login_endpoint:
                        raise t3.T3Error("Sign in to T3 Code again before using its tools.")
                else:
                    args = await t3.isolated_args(codex)
                await self._spawn(codex, args, self._directory.name)
                await self._initialize(self._directory.name)
        except TimeoutError:
            await self.close()
            raise RuntimeError("The tool session took too long to start.") from None
        except BaseException:
            await self.close()
            raise

    def _approval(self, msg):
        # An MCP request can omit the turn ID. Never accept a conflicting one.
        if not self._turn_id or msg["params"].get("turnId") not in (None, self._turn_id):
            self._send({"id": msg["id"], "result": {"action": "decline", "content": None}})
            return
        super()._approval(msg)

    def _tool_result(self, params):
        if not self._turn_id or params.get("turnId") != self._turn_id:
            return {"success": False, "contentItems": []}
        return super()._tool_result(params)

    def _message(self, turn_id, item):
        if (
            item.get("type") == "agentMessage"
            and item.get("phase") in (None, "final_answer")
            and isinstance(item.get("text"), str)
            and item["text"].strip()
        ):
            self._answers[turn_id] = item["text"].strip()

    def _event(self, method, params):
        # Notifications may arrive before the turn/start response. Keep only the
        # response matching its ID. Never speak intermediate commentary or tool data.
        if not self._busy or self.stopped or params.get("threadId") != self.thread:
            return
        if method == "item/completed":
            self._message(params["turnId"], params["item"])
        elif method == "turn/completed":
            turn = params["turn"]
            for item in turn.get("items", []):
                self._message(turn["id"], item)
            self._finished[turn["id"]] = turn["status"]

    async def ask(self, text: str, jpeg: str | None = None) -> str:
        if not self.thread or self.stopped or self._busy:
            raise RuntimeError("The tool session is not ready.")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("A request is required.")
        inputs = [{"type": "text", "text": text.strip(), "text_elements": []}]
        if jpeg:
            inputs.append({"type": "image", "url": "data:image/jpeg;base64," + jpeg})
        self._busy = True
        self.last_jpeg = jpeg
        try:
            async with asyncio.timeout(TURN_TIMEOUT):
                result = await self._call("turn/start", {"threadId": self.thread, "input": inputs})
                turn = result["turn"]
                self._turn_id = turn["id"]
                if turn.get("status") in ("completed", "failed", "interrupted"):
                    self._event("turn/completed", {"threadId": self.thread, "turn": turn})
                while self._turn_id not in self._finished:
                    await self._read()
                if self._finished[self._turn_id] != "completed":
                    raise RuntimeError("The tool request did not complete.")
                answer = self._answers.get(self._turn_id)
                if not answer:
                    raise RuntimeError("The tool request returned no answer.")
                return answer
        except TimeoutError:
            await self.close()
            raise RuntimeError(
                "The tool request timed out. Check its status before retrying."
            ) from None
        except BaseException:
            # A cancelled turn may still have outstanding tool calls.
            # Do not reuse this thread or retry a possibly completed operation.
            await self.close()
            raise
        finally:
            self._busy = False
            self._turn_id = self.last_jpeg = None
            self._answers.clear()
            self._finished.clear()
            self._clear_approval()

    def _clear_approval(self):
        if self.pending:
            self.pending[2].cancel()
            self.pending = None
            self.emit({"type": "approval"})

    async def close(self) -> None:
        self.stopped = True
        self.last_jpeg = None
        self._clear_approval()
        try:
            if self.proc:
                if self._turn_id and self._turn_id not in self._finished:
                    with suppress(OSError, RuntimeError):
                        self._request(
                            "turn/interrupt", {"threadId": self.thread, "turnId": self._turn_id}
                        )
                await codex_client._stop(self.proc)
        finally:
            self.proc = self.thread = None
            if self._directory:
                self._directory.cleanup()
                self._directory = None
