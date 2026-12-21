"""Offline protocol checks. No real credentials, user video or network connections."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from aiortc import AudioStreamTrack, VideoStreamTrack

from bridge import skydive
from bridge import skydive_transport as transport

TOKEN = "private-test-token"
IDENT = "test-session"
SDP = "v=0\r\nc=IN IP4 192.168.1.1\r\nm=video 5234 UDP/TLS/RTP/SAVPF 99\r\na=candidate:a 1 udp 1 192.168.1.2 5234 typ host\r\na=end-of-candidates\r\n"


@pytest.fixture
def post(monkeypatch):
    monkeypatch.setattr(transport, "credentials", AsyncMock(return_value=(TOKEN, "workspace")))
    reply = Mock(
        return_value=httpx.Response(
            201, json={"session": {"id": IDENT}, "transport": {"sdp": "v=0\r\n"}}
        )
    )
    client = httpx.AsyncClient
    monkeypatch.setattr(
        transport.httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(reply), **kwargs),
    )
    return reply


async def test_direct_skydive_uses_chatgpt_signin_and_strips_host_addresses(post):
    assert await transport.signal(SDP) == (IDENT, "v=0\r\n")
    req = post.call_args.args[0]
    assert req.method == "POST" and str(req.url) == "https://chatgpt.com/realtime/sd"
    assert req.headers["Authorization"] == "Bearer " + TOKEN
    assert req.headers["ChatGPT-Account-ID"] == "workspace"
    body = json.loads(req.content)
    assert body["session"]["type"] == "skydive"
    assert "tools" not in body["session"]
    assert (
        body["session"]["frame_telemetry"]
        and body["session"]["computer"]["timing"]["client_action_freshness"]
    )
    assert body["transport"]["type"] == "webrtc"
    assert not any(
        part in body["transport"]["sdp"] for part in ("192.168.", "candidate", "5234", TOKEN)
    )


@pytest.mark.parametrize("code", [302, 401, 403, 404, 429, 500])
async def test_no_redirects_no_realtime_fallback_or_leaked_body(post, code):
    post.return_value = httpx.Response(
        code, text=TOKEN, headers={"location": "https://example.org"}
    )
    with pytest.raises(RuntimeError) as err:
        await transport.signal(SDP)
    assert TOKEN not in str(err.value)
    post.assert_called_once()


@pytest.mark.parametrize(
    "session,sdp", [({"id": IDENT, "type": "realtime"}, "v=0"), ({}, "v=0"), ({"id": IDENT}, SDP)]
)
async def test_reject_wrong_service_or_nonpublic_media_peer(post, session, sdp):
    post.return_value = httpx.Response(200, json={"session": session, "transport": {"sdp": sdp}})
    with pytest.raises(RuntimeError, match="invalid"):
        await transport.signal(SDP)


async def test_matching_data_channel_required_before_attaching_tracks():
    peer = transport.SkydivePeer(Mock(), AudioStreamTrack(), VideoStreamTrack())
    try:
        channel, other = Mock(), Mock()
        peer._expected = IDENT
        check = asyncio.create_task(peer._before_media())
        await asyncio.sleep(0)
        assert not check.done()
        peer._message(channel, json.dumps({"type": "session.created", "session": {"id": IDENT}}))
        await check
        peer.text("test instructions")
        assert json.loads(channel.send.call_args.args[0])["type"] == "input.text.append"
        peer._message(other, '{"type":"computer.commands"}')
        peer._message(channel, '{"type":"input.accepted"}')
        assert (await peer.receive())["type"] == "input.accepted"
        peer._message(channel, '{"type":"session.created","session":{"id":"different"}}')
        with pytest.raises(RuntimeError, match="different session"):
            await peer.wait_closed()
        assert peer._audio.readyState == peer._video.readyState == "ended"
    finally:
        await peer.close()


def batch(text="Red.", number=1, tick=123, action="computer.label", op="ready"):
    return {
        "type": "computer.commands",
        "batch_seq": number,
        "updates": [
            {
                "op": op,
                "input_video_capture_ntp_ms": tick,
                "command": {"type": action, "text": text},
            }
        ],
    }


@pytest.fixture
def glasses():
    events = []
    g = skydive.Skydive(False, events.append, Mock(), Mock(return_value=[]))
    g.video = Mock(fresh=Mock(side_effect=lambda tick: tick == 123))
    g.peer = Mock()
    return g, events


async def test_require_instructions_fresh_frames_labels_and_unique_batches(glasses):
    g, events = glasses
    g._event(batch())
    assert events == []
    g._event({"type": "input.accepted"})
    events.clear()
    for i, kind in enumerate(
        (
            "computer.click",
            "computer.type",
            "computer.text",
            "computer.key",
            "computer.press",
            "computer.move",
        )
    ):
        g._event(batch("NOTE: hidden", number=i + 10, action=kind))
    g._event(batch("NOTE: hidden", number=7, op="proposed"))
    g._event(batch("NOTE: hidden", number=8, tick=None))
    g._event(batch("NOTE: hidden", number=9, tick=122))
    g._event(batch("no action", number=6))
    assert events == [] and not g.save.called
    g._event(batch())
    g._event(batch("NOTE: duplicate"))
    assert events == [{"type": "answer", "text": "Red."}]
    g._event(batch("NOTE: bread", number=2))
    g._event(batch("NOTE: bread", number=3))
    g.save.assert_called_once_with("bread")


async def test_safety_holds_and_block_terminate(glasses):
    g, _ = glasses
    g._event({"type": "input.accepted"})
    g._event({"type": "computer.safety.started"})
    g._event(batch("NOTE: hidden"))
    g.save.assert_not_called()
    with pytest.raises(RuntimeError, match="safety"):
        g._event({"type": "computer.safety.finished", "outcome": "blocked"})


async def test_tool_opt_in_does_not_leak_between_sessions(post):
    await transport.signal(SDP, use_t3=True)
    tools = json.loads(post.call_args.args[0].content)["session"]["tools"]
    assert [tool["name"] for tool in tools] == ["ask_t3"]
    assert tools[0]["parameters"]["required"] == ["request"]
    await transport.signal(SDP)
    assert "tools" not in json.loads(post.call_args.args[0].content)["session"]


async def test_t3_registration_required_before_media():
    peer = transport.SkydivePeer(Mock(), AudioStreamTrack(), VideoStreamTrack(), use_t3=True)
    try:
        peer._expected = IDENT
        peer._message(Mock(), json.dumps({"type": "session.created", "session": {"id": IDENT}}))
        with pytest.raises(RuntimeError, match="register T3"):
            await peer._before_media()
        assert peer._audio.readyState == peer._video.readyState == "ended"
    finally:
        await peer.close()


async def test_tool_result_on_verified_channel():
    peer = transport.SkydivePeer(Mock(), AudioStreamTrack(), VideoStreamTrack(), use_t3=True)
    try:
        peer._expected = IDENT
        channel = Mock()
        peer._message(
            channel,
            json.dumps({"type": "session.created", "session": {"id": IDENT, "tools": ["ask_t3"]}}),
        )
        await peer._before_media()
        peer.tool_result("call", "done")
        result = json.loads(channel.send.call_args.args[0])
        assert result.pop("event_id").startswith("evt_")
        assert result == {
            "type": "tool.result.submit",
            "call_id": "call",
            "status": "succeeded",
            "output": "done",
        }
    finally:
        await peer.close()


def call(key="example", request="Read my latest chat."):
    return {
        "type": "tool.call",
        "name": "ask_t3",
        "call_id": key,
        "arguments": {"request": request},
        "input_video_capture_ntp_ms": 123,
    }


async def test_opt_in_and_serial_delegation(glasses):
    g, events = glasses
    g._event({"type": "input.accepted"})
    g._event(call())
    assert not g.worker
    g.use_t3 = True
    g.last_jpeg = "frame"
    g.agent = Mock(stopped=False, ask=AsyncMock(return_value="Project found"))
    g._event(batch("T3: Never execute the old label shortcut"))
    assert not g.worker
    g._event(call("first", "Check for Open Glasses"))
    g._event(call("overlap"))
    await g.worker
    g._event(call("first"))
    g.agent.ask.assert_awaited_once_with(
        "Use T3 Code MCP for this wearer request. Check for Open Glasses", None
    )
    assert {"type": "answer", "text": "Project found"} in events
    results = g.peer.tool_result.call_args_list
    assert len(results) == 2
    assert results[0].args[0] == "overlap" and results[0].kwargs["failed"]
    assert results[1].args[0] == "first" and not results[1].kwargs["failed"]
    assert "Project found" not in results[1].args[1]
    g.approve("key", True)
    g.agent.approve.assert_called_once_with("key", True)


async def test_stale_malformed_and_unsafe_calls_do_not_run(glasses):
    g, _ = glasses
    g.use_t3 = True
    g._event(call("early"))
    g._event({"type": "input.accepted"})
    g._event({**call("stale"), "input_video_capture_ntp_ms": 122})
    g._event({**call("unknown"), "name": "other"})
    g._event({**call("malformed"), "arguments": []})
    g._event(call("empty", " "))
    g._event(call("long", "a" * 2001))
    g._event({"type": "computer.safety.started"})
    g._event(call("blocked"))
    g.ask("Read my latest chat")
    assert not g.worker and not g.peer.text.called
    assert g.peer.tool_result.call_count == 5
    assert all(c.kwargs["failed"] for c in g.peer.tool_result.call_args_list)


@pytest.mark.parametrize(
    "text", ["Read my latest T3 chat.", "Read my last chat", "List T three projects"]
)
async def test_typed_requests_route_directly_only_with_consent(glasses, text):
    g, events = glasses
    g._event({"type": "input.accepted"})
    g.ask(text)
    assert not g.worker and not g.peer.text.called
    g.use_t3 = True
    g.agent = Mock(stopped=False, ask=AsyncMock(return_value="Done"))
    g.ask(text)
    await g.worker
    g.agent.ask.assert_awaited_once_with("Use T3 Code MCP for this wearer request. " + text, None)
    assert not g.peer.tool_result.called
    g.ask("What color is this?")
    g.peer.text.assert_called_once()
    assert {"type": "answer", "text": "Done"} in events


async def test_history_only_for_explicit_recall_and_without_t3(glasses, monkeypatch):
    g, events = glasses
    g.use_t3 = True
    agent = AsyncMock()
    agent.ask.return_value = "On the table."
    factory = Mock(return_value=agent)
    monkeypatch.setattr(skydive, "ToolAgent", factory)
    g._event({"type": "input.accepted"})
    g._event(batch("Red."))
    g.recent.assert_not_called()
    g._event(batch("RECALL: Where is my phone?", number=2))
    factory.assert_not_called()
    g.recent.return_value = [(2.0, b"image")]
    g._event(batch("RECALL: Where did I leave my phone?", number=3))
    await g.worker
    assert not factory.call_args.args[0]
    agent.close.assert_awaited_once()
    assert {"type": "answer", "text": "On the table."} in events


async def test_t3_failure_never_starts_media(glasses, monkeypatch):
    g, _ = glasses
    g.use_t3 = True
    g.peer = g.video = None
    agent = AsyncMock()
    agent.start.side_effect = RuntimeError("No T3 access")
    monkeypatch.setattr(skydive, "ToolAgent", Mock(return_value=agent))
    peer = Mock(side_effect=AssertionError)
    monkeypatch.setattr(skydive, "SkydivePeer", peer)
    with pytest.raises(RuntimeError, match="No T3"):
        await g.run(Mock(), Mock())
    peer.assert_not_called()
    agent.close.assert_awaited_once()
