"""Direct ChatGPT Skydive signaling and session-bound WebRTC data channel."""

import asyncio
import base64
import ipaddress
import json
import re
import secrets
import tempfile

import httpx

from bridge import codex_client, t3
from bridge.peer import GlassesPeer

URL = "https://chatgpt.com/realtime/sd"
SESSION = {
    "type": "skydive",
    "computer": {
        "platform": "macos",
        "timing": {
            "sleep_mode": "relative",
            "client_monotonic": True,
            "client_action_freshness": True,
        },
    },
    "frame_telemetry": True,
}
T3_TOOL = {
    "type": "function",
    "name": "ask_t3",
    "description": (
        "Delegate T3 Code projects, threads, recent chats and follow-up requests "
        "to the connected T3 Code agent. It can perform supervised tasks."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "request": {
                "type": "string",
                "description": "The complete request in the wearer's words.",
            }
        },
        "required": ["request"],
        "additionalProperties": False,
    },
}
LOGIN_ERROR = "Sign in to Codex with ChatGPT to use Skydive."


async def credentials():
    # The installed Codex app-server owns the user's subscription login and refresh.
    # Only the in-memory request to ChatGPT uses this token. No auth files are copied.
    codex = codex_client.binary()
    if not codex:
        raise RuntimeError(LOGIN_ERROR)
    client = codex_client.CodexClient(False, lambda _: None, None, None)
    with tempfile.TemporaryDirectory(prefix="glasses-login-") as cwd:
        try:
            async with asyncio.timeout(20):
                await client._spawn(codex, await t3.isolated_args(codex), cwd)
                await client._handshake()
                status = await client._call(
                    "getAuthStatus", {"includeToken": True, "refreshToken": False}
                )
                if status.get("authMethod") != "chatgpt":
                    raise RuntimeError(LOGIN_ERROR)
                token = status["authToken"]
                # This is a routing hint. ChatGPT authenticates the token.
                claims = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "==="))
                account = claims["https://api.openai.com/auth"]["chatgpt_account_id"]
                if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", account):
                    raise RuntimeError(LOGIN_ERROR)
                return token, account
        except (AttributeError, KeyError, TypeError, ValueError, IndexError, OSError, TimeoutError):
            raise RuntimeError(LOGIN_ERROR) from None
        finally:
            if client.proc:
                await codex_client._stop(client.proc)


def _public_offer(sdp):
    # The answerer is ICE-lite. It needs the offer, not the Mac's network addresses.
    lines = []
    for line in sdp.splitlines():
        if line.startswith(("a=candidate:", "a=end-of-candidates")):
            continue
        if line.startswith("c=IN "):
            line = "c=IN IP4 0.0.0.0"
        if line.startswith("m="):
            line = re.sub(r"^(m=\w+) \d+ ", r"\1 9 ", line)
        lines.append(line)
    return "\r\n".join(lines) + "\r\n"


async def signal(offer, *, use_t3=False):
    token, account = await credentials()
    try:
        async with httpx.AsyncClient(timeout=20, trust_env=False, follow_redirects=False) as client:
            response = await client.post(
                URL,
                headers={
                    "Authorization": "Bearer " + token,
                    "ChatGPT-Account-ID": account,
                    "Accept": "application/json",
                    "User-Agent": "OpenGlasses/0.4.0",
                },
                json={
                    "session": {**SESSION, "tools": [T3_TOOL]} if use_t3 else SESSION,
                    "transport": {"type": "webrtc", "sdp": _public_offer(offer)},
                },
            )
    except (httpx.HTTPError, TimeoutError):
        raise RuntimeError("Could not reach Skydive. Check the network and retry.") from None
    if response.status_code not in (200, 201):
        message = {
            401: LOGIN_ERROR,
            403: "ChatGPT declined Skydive access. Check your plan and network.",
            404: "Skydive is unavailable for this account or the interface changed.",
            429: "Skydive usage limit reached. Try again later.",
        }.get(response.status_code, f"Skydive connection failed (HTTP {response.status_code}).")
        raise RuntimeError(message)
    try:
        answer = response.json()
        ident = answer["session"]["id"]
        sdp = answer["transport"]["sdp"]
        if (
            not isinstance(ident, str)
            or not ident
            or not isinstance(sdp, str)
            or not sdp.startswith("v=0")
        ):
            raise ValueError
        if answer["session"].get("type", "skydive") != "skydive":
            raise ValueError
        for line in sdp.splitlines():
            if line.startswith("a=candidate:"):
                ip = ipaddress.ip_address(line.split()[4])
                if not ip.is_global or ip.is_multicast:
                    raise ValueError
        return ident, sdp
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        raise RuntimeError("Skydive returned an invalid connection response.") from None


class SkydivePeer(GlassesPeer):
    def __init__(self, emit, audio, video, *, use_t3=False):
        super().__init__(emit, audio, video)
        self._use_t3 = use_t3
        self._expected = None
        self._verified = asyncio.Event()
        self._events = asyncio.Queue(maxsize=128)
        self._active_channel = None
        self._watch(self._channel)
        self._pc.on("datachannel", self._watch)

    def _watch(self, channel):
        channel.on("message", lambda raw: self._message(channel, raw))
        channel.on(
            "close",
            lambda: self._end("Skydive disconnected.") if channel is self._active_channel else None,
        )

    def _message(self, channel, raw):
        if self._ended.is_set():
            return
        try:
            if len(raw) > 2**20:
                raise ValueError
            data = json.loads(raw)
            kind = data["type"]
            if kind == "session.created":
                if (
                    not self._expected
                    or data["session"]["id"] != self._expected
                    or data["session"].get("type", "skydive") != "skydive"
                ):
                    self._end("Skydive returned a different session. No media was sent.")
                    return
                if self._use_t3:
                    tools = data["session"].get("tools")
                    if not isinstance(tools, list) or T3_TOOL["name"] not in tools:
                        self._end("Skydive did not register T3 Code. No media was sent.")
                        return
                self._active_channel = channel
                self._verified.set()
            elif kind in {"session.closed", "error"}:
                self._end(
                    "Skydive reached its usage limit."
                    if (data.get("error") or {}).get("code") == "limit_exceeded"
                    else "Skydive ended the session. Switch on to retry."
                )
            elif channel is self._active_channel:
                self._events.put_nowait(data)
        except (ValueError, TypeError, KeyError, AttributeError, asyncio.QueueFull):
            self._end("Could not process the Skydive session. Switch on to retry.")

    def _end(self, error=None):
        self._verified.set()
        super()._end(error)

    async def open(self):
        self._expected, answer = await signal(await self.offer(), use_t3=self._use_t3)
        await self.connect(answer)

    async def _before_media(self):
        try:
            await asyncio.wait_for(self._verified.wait(), 12)
        except TimeoutError:
            self._end("Skydive did not confirm the session. No media was sent.")
        self._check_open()

    def text(self, text):
        self._check_open()
        self._active_channel.send(
            json.dumps(
                {
                    "type": "input.text.append",
                    "event_id": "evt_" + secrets.token_hex(16),
                    "source": "typed",
                    "text": text,
                }
            )
        )

    def tool_result(self, call_id, output, *, failed=False):
        self._check_open()
        self._active_channel.send(
            json.dumps(
                {
                    "type": "tool.result.submit",
                    "event_id": "evt_" + secrets.token_hex(16),
                    "call_id": call_id,
                    "status": "failed" if failed else "succeeded",
                    "output": output,
                }
            )
        )

    async def receive(self):
        return await self._events.get()
