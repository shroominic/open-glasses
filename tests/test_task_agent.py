"""Scripted app-server transport. No CLI, credentials, model or MCP server."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from bridge import codex_client, t3, task_agent

THREAD = "private-thread"
TURN = "one-turn"


class Pipe:
    def __init__(self):
        self.stdout = asyncio.StreamReader()
        self.stdin = Mock(write=Mock(side_effect=self.receive), drain=AsyncMock())
        self.returncode = None
        self.wait = AsyncMock(return_value=0)
        self.sent = []
        self.started = asyncio.Event()
        self.early = False

    def feed(self, **message):
        self.stdout.feed_data(json.dumps(message).encode() + b"\n")

    def notice(self, method, thread=THREAD, **params):
        self.feed(method=method, params={"threadId": thread, **params})

    def finish(self, status="completed", turn_id=TURN, items=None):
        self.notice("turn/completed", turn={"id": turn_id, "status": status, "items": items or []})

    def say(self, text, phase="final_answer", thread=THREAD, turn=TURN):
        self.notice(
            "item/completed",
            thread,
            turnId=turn,
            item={"type": "agentMessage", "phase": phase, "text": text},
        )

    def receive(self, raw):
        msg = json.loads(raw)
        self.sent.append(msg)
        method = msg.get("method")
        if method is None or "id" not in msg:
            return
        if method == "initialize":
            result = {}
        elif method == "account/read":
            result = {"account": {"type": "chatgpt"}}
        elif method == "thread/start":
            result = {"thread": {"id": THREAD, "ephemeral": True}}
        elif method == "mcpServerStatus/list":
            result = {
                "data": [
                    {
                        "name": t3.SERVER,
                        "runtimeStatus": "connected",
                        "tools": {key: {} for key in t3.REQUIRED_TOOLS},
                    }
                ]
            }
        elif method == "turn/start":
            self.started.set()
            if self.early:
                self.say("Early answer")
                self.finish()
            result = {"turn": {"id": TURN, "status": "inProgress"}}
        elif method == "turn/interrupt":
            return
        else:
            pytest.fail(f"Unexpected method: {method}")
        self.feed(id=msg["id"], result=result)


@pytest.fixture
async def session(monkeypatch):
    pipe = Pipe()
    monkeypatch.setattr(codex_client, "binary", lambda: "/fake/codex")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=pipe))
    monkeypatch.setattr(t3, "isolated_args", AsyncMock(return_value=[]))
    monkeypatch.setattr(t3, "configure", AsyncMock(return_value=([], None)))
    events = []
    agent = task_agent.ToolAgent(False, events.append, Mock(), Mock(return_value=[]))
    try:
        yield agent, pipe, events
    finally:
        await agent.close()


async def test_text_only_tool_thread_and_early_completion(session):
    agent, pipe, events = session
    await agent.start()
    t3.isolated_args.assert_awaited_once_with("/fake/codex")
    t3.configure.assert_not_awaited()
    pipe.early = True
    assert await agent.ask("  Find my phone.  ") == "Early answer"
    assert not events
    requests = {m.get("method"): m.get("params") for m in pipe.sent}
    options = requests["thread/start"]
    assert options["ephemeral"] and options["sandbox"] == "read-only"
    assert options["environments"] == [] and options["approvalPolicy"] == "never"
    assert requests["turn/start"] == {
        "threadId": THREAD,
        "input": [{"type": "text", "text": "Find my phone.", "text_elements": []}],
    }
    assert not any("realtime" in method for method in requests)
    cwd = Path(options["cwd"])
    assert cwd.is_dir()
    await agent.close()
    assert not cwd.exists()
    assert agent.stopped and not agent.thread
    pipe.wait.assert_awaited_once()


async def test_only_deliver_this_turn_final_message_and_matching_tools(session):
    agent, pipe, _ = session
    await agent.start()
    task = asyncio.create_task(agent.ask("Remember this", "anBlZw=="))
    await pipe.started.wait()
    with pytest.raises(RuntimeError, match="not ready"):
        await agent.ask("Overlap")
    assert pipe.sent[-1]["params"]["input"][-1] == {
        "type": "image",
        "url": "data:image/jpeg;base64,anBlZw==",
    }
    for turn in ("old-turn", TURN):
        pipe.feed(
            method="item/tool/call",
            id=turn,
            params={
                "tool": "save_note",
                "callId": turn,
                "threadId": THREAD,
                "turnId": turn,
                "arguments": {"text": "Saved"},
            },
        )
    pipe.say("Do not relay this", phase="commentary")
    pipe.say("Final answer")
    pipe.say("Stale", turn="old-turn")
    pipe.finish(turn_id="old-turn")
    pipe.say("Other thread", thread="different")
    pipe.say("Interim", phase="partial_answer")
    pipe.finish()
    assert await task == "Final answer"
    assert agent.last_jpeg is None and not agent._answers
    agent.save.assert_called_once_with("Saved")
    assert [m["result"]["success"] for m in pipe.sent if "result" in m] == [False, True]


async def test_supervised_approval_and_final_message_in_completion(session):
    agent, pipe, events = session
    agent.use_t3 = True
    await agent.start("selected-relay")
    t3.configure.assert_awaited_once_with("/fake/codex", "selected-relay")
    assert any(m.get("method") == "mcpServerStatus/list" for m in pipe.sent)
    task = asyncio.create_task(agent.ask("Send T3 a task"))
    await pipe.started.wait()
    waiting = asyncio.Event()

    def emit(event):
        events.append(event)
        waiting.set()

    agent.emit = emit
    for turn in ("old-turn", TURN):
        pipe.feed(
            method="mcpServer/elicitation/request",
            id=turn,
            params={
                "threadId": THREAD,
                "turnId": turn,
                "serverName": t3.SERVER,
                "mode": "form",
                "_meta": {
                    "tool_name": "t3_thread_launch",
                    "tool_params": {"runtimeMode": "approval-required", "message": "Task"},
                    "codex_approval_kind": "mcp_tool_call",
                },
            },
        )
    await asyncio.wait_for(waiting.wait(), 1)
    assert len(events) == 1 and "Task" in events[0]["text"]
    agent.approve(events[0]["request"], True)
    pipe.finish(items=[{"type": "agentMessage", "text": "Done"}])
    assert await task == "Done"
    assert [m["result"]["action"] for m in pipe.sent if "result" in m] == ["decline", "accept"]
    assert events[-1] == {"type": "approval"}


@pytest.mark.parametrize("cancel", [True, False])
async def test_interrupt_unfinished_turn_and_release_on_cancel_or_timeout(
    session, monkeypatch, cancel
):
    agent, pipe, _ = session
    await agent.start()
    monkeypatch.setattr(task_agent, "TURN_TIMEOUT", 1 if cancel else 0.02)
    task = asyncio.create_task(agent.ask("Don't replay", "anBlZw=="))
    await pipe.started.wait()
    if cancel:
        task.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else RuntimeError):
        await asyncio.wait_for(task, 2)
    assert pipe.sent[-1]["method"] == "turn/interrupt"
    assert pipe.sent[-1]["params"] == {"threadId": THREAD, "turnId": TURN}
    assert agent.stopped and not agent.last_jpeg and agent.proc is None
    pipe.wait.assert_awaited_once()


async def test_requires_current_t3_grant_before_starting_tools(session):
    agent, pipe, _ = session
    agent.use_t3 = True
    t3.configure.return_value = [], "must-authorize"
    with pytest.raises(t3.T3Error):
        await agent.start()
    assert agent.stopped and agent._directory is None and not pipe.sent


@pytest.mark.parametrize("status", ["failed", "interrupted", "completed"])
async def test_no_commentary_in_place_of_answer(session, status):
    agent, pipe, _ = session
    await agent.start()
    task = asyncio.create_task(agent.ask("Check something"))
    await pipe.started.wait()
    pipe.say("Not the answer", phase="commentary")
    pipe.finish(status=status)
    with pytest.raises(RuntimeError, match="no answer|did not complete"):
        await task
    assert agent.stopped
