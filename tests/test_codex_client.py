"""Offline Codex protocol tests. No CLI, login or MCP connection."""

import asyncio
import base64
import json
from unittest.mock import AsyncMock, Mock

import av
import pytest

from bridge import codex_client, memory, t3

PRIVATE = "do-not-display"
THREAD = "ephemeral-thread"


class FakeCodex:
    """Script JSON-lines replies on an in-memory pipe, including out-of-order events."""

    def __init__(self):
        self.stdin = Mock(write=Mock(side_effect=self.write), drain=AsyncMock())
        self.stdout = asyncio.StreamReader()
        self.returncode = None
        self.wait = AsyncMock(return_value=0)
        self.sent = []
        self.account = {"type": "chatgpt", "email": PRIVATE}
        self.ephemeral = True
        self.error_on = None

    def feed(self, message):
        self.stdout.feed_data(json.dumps(message).encode() + b"\n")

    def event(self, method, thread=THREAD, **params):
        self.feed({"method": method, "params": {"threadId": thread, **params}})

    def write(self, data):
        message = json.loads(data)
        self.sent.append(message)
        method = message.get("method")
        if not method or "id" not in message:
            return
        ident = message["id"]
        if method == self.error_on:
            self.feed({"id": ident, "error": {"code": -1, "message": PRIVATE}})
            return
        result = {}
        if method == "account/read":
            result = {"account": self.account}
        elif method == "thread/start":
            result = {"thread": {"id": THREAD, "ephemeral": self.ephemeral}}
        self.feed({"id": ident, "result": result})

    def params(self, method):
        [request] = [item for item in self.sent if item.get("method") == method]
        return request["params"]


@pytest.fixture
async def setup(monkeypatch):
    events = []
    cli = FakeCodex()
    spawn = AsyncMock(return_value=cli)
    monkeypatch.setattr(codex_client, "binary", lambda: "/fake/codex")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setenv("OPENAI_API_KEY", PRIVATE)
    monkeypatch.setenv("CODEX_ACCESS_TOKEN", PRIVATE)
    session = codex_client.CodexClient(False, events.append, Mock(), Mock(return_value=[]))
    return session, cli, events, spawn


async def test_isolated_app_server_and_ephemeral_thread(setup):
    session, cli, events, spawn = setup
    await session._spawn("/fake/codex", [], "/fake")
    await session._initialize("/fake")
    assert spawn.call_args.args[:3] == ("/fake/codex", "app-server", "--stdio")
    for name in codex_client.FEATURES_OFF:
        assert f"features.{name}=false" in spawn.call_args.args
    assert PRIVATE not in str(spawn.call_args)
    assert "OPENAI_API_KEY" not in spawn.call_args.kwargs["env"]
    assert "CODEX_ACCESS_TOKEN" not in spawn.call_args.kwargs["env"]
    assert cli.params("initialize")["capabilities"]["experimentalApi"]
    assert cli.params("initialize")["clientInfo"]["version"] == "0.4.0"
    assert cli.params("account/read") == {"refreshToken": False}
    thread = cli.params("thread/start")
    assert thread["ephemeral"] and thread["sandbox"] == "read-only"
    assert thread["environments"] == [] and thread["approvalPolicy"] == "never"
    assert {t["name"] for t in thread["dynamicTools"]} == {
        "glasses_view",
        "recall_recent",
        "save_note",
    }
    session.recent.assert_not_called()
    assert PRIVATE not in str(cli.sent) and PRIVATE not in str(events)
    assert [msg["method"] for msg in cli.sent] == [
        "initialize",
        "initialized",
        "account/read",
        "thread/start",
    ]


@pytest.mark.parametrize("failure", ["signedOut", "apiKey", "persistent", "request"])
async def test_refuse_unverified_accounts_or_persistent_thread(setup, failure):
    session, cli, events, _ = setup
    if failure == "persistent":
        cli.ephemeral = False
    elif failure == "request":
        cli.error_on = "thread/start"
    else:
        cli.account = None if failure == "signedOut" else {"type": "apiKey", "key": PRIVATE}
    session.proc = cli
    with pytest.raises(RuntimeError) as error:
        await asyncio.wait_for(session._initialize("/fake"), 2)
    assert PRIVATE not in str(error.value) and PRIVATE not in str(events)
    assert session.thread is None


async def test_unsupported_permissions_are_denied_and_notifications_stay_private(setup):
    session, cli, events, _ = setup
    session.proc = cli
    cli.event("unrecognized", text=PRIVATE)
    cli.feed(
        {"id": "request", "method": "item/permissions/requestApproval", "params": {"text": PRIVATE}}
    )
    await session._read()
    await session._read()
    assert cli.sent[-1]["error"]["code"] == -32601
    assert not events and PRIVATE not in str(cli.sent)


async def tool(session, name, call, thread=THREAD, **args):
    cli = session.proc
    params = {"threadId": thread, "callId": call, "tool": name, "arguments": args}
    ident = f"request-{len(cli.sent)}"
    cli.feed({"id": ident, "method": "item/tool/call", "params": params})
    await session._read()
    reply = cli.sent[-1]
    assert reply["id"] == ident
    return reply["result"]


async def test_tools_bind_to_active_thread_and_execute_once(setup):
    session, cli, events, _ = setup
    session.thread, session.proc = THREAD, cli
    session.last_jpeg = base64.b64encode(b"camera").decode()
    assert not (await tool(session, "glasses_view", "v", thread="other"))["success"]
    result = await tool(session, "glasses_view", "v")
    assert result["contentItems"] == [
        {"type": "inputImage", "imageUrl": "data:image/jpeg;base64," + session.last_jpeg}
    ]
    assert (await tool(session, "save_note", "n", text="Buy milk"))["success"]
    assert not (await tool(session, "save_note", "n", text="Buy milk"))["success"]
    assert not (await tool(session, "save_note", "long", text="x" * 4001))["success"]
    assert not (await tool(session, "save_note", "blank", text="   "))["success"]
    assert not (await tool(session, "arbitrary_tool", "x", text=PRIVATE))["success"]
    session.stopped = True
    assert not (await tool(session, "save_note", "late", text=PRIVATE))["success"]
    assert not (await tool(session, "recall_recent", "late-view"))["success"]
    session.save.assert_called_once_with("Buy milk")
    session.recent.assert_not_called()
    assert PRIVATE not in str(events) and PRIVATE not in str(cli.sent)


async def test_recall_only_returns_unexpired_frames(setup, monkeypatch):
    session, cli, events, _ = setup
    session.thread, session.proc = THREAD, cli
    history = memory.Memory()
    now = 0
    monkeypatch.setattr(memory, "monotonic", lambda: now)
    session.recent = history.snapshot
    assert not (await tool(session, "recall_recent", "empty"))["success"]
    frame = av.VideoFrame(80, 48, "rgb24")
    frame.planes[0].update(bytes(frame.planes[0].buffer_size))
    history.push(frame)
    now = 12
    reply = await tool(session, "recall_recent", "fresh")
    label, image = reply["contentItems"]
    assert label == {"type": "inputText", "text": "12.0 seconds ago"}
    assert image["imageUrl"].startswith("data:image/jpeg;base64,")
    assert image["imageUrl"] not in str(events)
    now = 301
    assert not (await tool(session, "recall_recent", "expired"))["success"]


@pytest.mark.parametrize("mode, state", [("ChatGPT", "connected"), ("API key", "signedOut")])
async def test_login_status_never_forwards_credentials(setup, mode, state):
    _, cli, events, spawn = setup
    cli.returncode = 0
    cli.communicate = AsyncMock(return_value=(f"Logged in using {mode} {PRIVATE}".encode(), None))
    await codex_client.account(events.append)
    assert spawn.call_args.args == ("/fake/codex", "login", "status")
    assert events[-1]["state"] == state and PRIVATE not in str(events)


async def test_login_uses_browser_and_only_reports_final_account_state(setup):
    _, cli, events, spawn = setup
    login = FakeCodex()
    cli.returncode = 0
    cli.communicate = AsyncMock(return_value=(b"Logged in using ChatGPT", None))
    spawn.side_effect = [login, cli]
    await codex_client.account(events.append, sign_in=True)
    assert [call.args for call in spawn.await_args_list] == [
        ("/fake/codex", "login"),
        ("/fake/codex", "login", "status"),
    ]
    assert spawn.await_args_list[0].kwargs["stdout"] == asyncio.subprocess.DEVNULL
    assert spawn.await_args_list[0].kwargs["stderr"] == asyncio.subprocess.DEVNULL
    assert events == [{"type": "account", "state": "connected"}]


async def test_account_missing_binary_never_attempts_login(setup, monkeypatch):
    _, _, events, spawn = setup
    monkeypatch.setattr(codex_client, "binary", lambda: None)
    await codex_client.account(events.append, sign_in=True)
    spawn.assert_not_awaited()
    assert events[0]["state"] == "signedOut" and "Install" in events[0]["text"]


async def test_transport_eof_has_a_local_error(setup):
    session, cli, _, _ = setup
    session.proc = cli
    cli.stdout.feed_eof()
    with pytest.raises(RuntimeError, match="connection closed"):
        await session._read()


@pytest.mark.parametrize("tool", ["t3_thread_read", "t3_thread_launch", "t3_thread_send"])
async def test_approve_t3_once_for_exact_session(setup, tool):
    session, cli, events, _ = setup
    session.use_t3 = True
    session.proc = cli
    session.thread = THREAD
    args = {"message": "Review my tests", "runtimeMode": "approval-required"}
    params = {
        "serverName": t3.SERVER,
        "threadId": THREAD,
        "mode": "form",
        "_meta": {"codex_approval_kind": "mcp_tool_call", "tool_name": tool, "tool_params": args},
    }
    cli.feed({"id": "approval", "method": "mcpServer/elicitation/request", "params": params})
    await session._read()
    assert tool in events[-1]["text"] and args["message"] in events[-1]["text"]
    key = events[-1]["request"]
    session.approve("wrong", True)
    assert not cli.sent
    session.approve(key, True)
    session.approve(key, True)
    assert cli.sent == [{"id": "approval", "result": {"action": "accept", "content": {}}}]
    assert session.pending is None


@pytest.mark.parametrize("bad", ["off", "wrongServer", "wrongThread", "unsafeLaunch", "otherTool"])
async def test_no_unreviewed_t3_action(setup, bad):
    session, cli, events, _ = setup
    session.use_t3 = bad != "off"
    session.proc = cli
    session.thread = THREAD
    meta = {
        "codex_approval_kind": "mcp_tool_call",
        "tool_name": "unexpected" if bad == "otherTool" else "t3_thread_launch",
        "tool_params": {
            "runtimeMode": "full-access" if bad == "unsafeLaunch" else "approval-required"
        },
    }
    params = {
        "serverName": "other" if bad == "wrongServer" else t3.SERVER,
        "threadId": "wrong" if bad == "wrongThread" else THREAD,
        "mode": "form",
        "_meta": meta,
    }
    cli.feed({"id": "approval", "method": "mcpServer/elicitation/request", "params": params})
    await session._read()
    assert cli.sent[-1]["result"]["action"] == "decline"
    assert not events and session.pending is None


@pytest.mark.parametrize("missing", [None, "t3_thread_wait", "t3_thread_launch", "t3_project_list"])
async def test_t3_tool_check_before_any_media(setup, missing):
    session, cli, events, _ = setup
    session.use_t3 = True
    session.thread = THREAD
    tools = {name: {} for name in t3.READ_TOOLS + t3.WRITE_TOOLS if name != missing}
    session._call = AsyncMock(
        return_value={"data": [{"name": t3.SERVER, "runtimeStatus": "connected", "tools": tools}]}
    )
    if missing in t3.REQUIRED_TOOLS:
        with pytest.raises(t3.T3Error, match="limited"):
            await session._verify_t3()
    else:
        await session._verify_t3()
    assert session._call.await_args.args[1]["threadId"] == THREAD
    assert not cli.sent and not events


@pytest.mark.parametrize("ok", [False, True])
async def test_t3_login_waits_only_for_matching_attempt(setup, monkeypatch, ok):
    session, _, events, _ = setup
    session._call = AsyncMock(
        return_value={"authorizationUrl": "validated-link", "loginId": "expected"}
    )
    monkeypatch.setattr(t3, "valid_login_url", lambda link, endpoint: link == "validated-link")

    def completion(ident, success):
        return {
            "method": "mcpServer/oauthLogin/completed",
            "params": {
                "name": t3.SERVER,
                "loginId": ident,
                "success": success,
                "error": PRIVATE,
            },
        }

    session._read = AsyncMock(side_effect=[completion("other", not ok), completion("expected", ok)])
    if ok:
        await session._authorize("endpoint")
        assert events[-1]["type"] == "checking"
    else:
        with pytest.raises(t3.T3Error, match="declined"):
            await session._authorize("endpoint")
    assert session._read.await_count == 2
    assert events[0]["url"] == "validated-link"
    assert PRIVATE not in str(events)


@pytest.mark.parametrize("needs_login", [False, True])
async def test_t3_preflight_only_checks_tools(setup, monkeypatch, needs_login):
    session, _, _, spawn = setup
    session.use_t3 = True
    url = "https://prod-0011223344556677.t3coderelay.com/mcp"
    configure = AsyncMock(return_value=([], url if needs_login else None))
    monkeypatch.setattr(t3, "configure", configure)
    login, check = FakeCodex(), FakeCodex()
    spawn.side_effect = [login, check] if needs_login else [check]
    session._authorize = AsyncMock()
    session._verify_t3 = AsyncMock()
    await session.check_tools(url)
    configure.assert_awaited_once_with("/fake/codex", url)
    if needs_login:
        session._authorize.assert_awaited_once_with(url)
        login.wait.assert_awaited_once()
        assert [msg.get("method") for msg in login.sent] == ["initialize", "initialized"]
    else:
        session._authorize.assert_not_awaited()
    session._verify_t3.assert_awaited_once()
    check.wait.assert_awaited_once()
    assert check.params("thread/start")["ephemeral"]
    assert [msg["method"] for msg in check.sent] == [
        "initialize",
        "initialized",
        "account/read",
        "thread/start",
    ]
