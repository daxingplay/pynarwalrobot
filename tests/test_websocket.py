"""Unit tests for NarwalJ1WebSocketClient framing, push updates, and commands."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock

import aiohttp
import pytest

from pynarwalrobot import (
    CLEAN_MODE_MOP,
    CMD_BUILD_MAP,
    CMD_FORCE_STOP,
    CMD_PAUSE_RESUME_OR_START_PLAN,
    CMD_RETURN_BASE,
    CMD_START_QUICK_CLEAN,
    CMD_WASH_MOP,
    SVC_COMMAND,
    SVC_INFO_ALL,
    SVC_INFO_PUSH,
    SVC_LOCATE,
    SVC_REBOOT,
    SVC_SET_LANGUAGE,
    SVC_SET_VOLUME,
    NarwalAuthError,
    NarwalCleanScheme,
    NarwalCloudClient,
    NarwalCommandError,
    NarwalDevice,
    NarwalJ1WebSocketClient,
    NarwalRobotState,
    aes_ecb_decode_json,
    aes_ecb_encode,
)


class _FakeWSMsg:
    def __init__(self, msg_type: aiohttp.WSMsgType, data: str = "") -> None:
        self.type = msg_type
        self.data = data


class _FakeWS:
    def __init__(self, responder: Any) -> None:
        self._responder = responder
        self._queue: asyncio.Queue[_FakeWSMsg] = asyncio.Queue()
        self.closed = False
        self.sent: list[dict[str, Any]] = []

    async def send_str(self, data: str) -> None:
        decoded = aes_ecb_decode_json(data)
        self.sent.append(decoded)
        resp = self._responder(decoded)
        if resp is not None:
            enc = aes_ecb_encode(json.dumps(resp, separators=(",", ":")))
            await self._queue.put(_FakeWSMsg(aiohttp.WSMsgType.TEXT, enc))

    async def push(self, payload: dict[str, Any]) -> None:
        enc = aes_ecb_encode(json.dumps(payload, separators=(",", ":")))
        await self._queue.put(_FakeWSMsg(aiohttp.WSMsgType.TEXT, enc))

    async def close(self) -> None:
        self.closed = True
        await self._queue.put(_FakeWSMsg(aiohttp.WSMsgType.CLOSE))

    def __aiter__(self) -> _FakeWS:
        return self

    async def __anext__(self) -> _FakeWSMsg:
        msg = await self._queue.get()
        if msg.type == aiohttp.WSMsgType.CLOSE:
            raise StopAsyncIteration
        return msg


class _FakeSession:
    def __init__(self, ws: _FakeWS) -> None:
        self._ws = ws
        self.connect_calls: list[tuple[str, dict[str, Any]]] = []

    async def ws_connect(self, url: str, **kwargs: Any) -> _FakeWS:
        self.connect_calls.append((url, kwargs))
        return self._ws


@pytest.mark.asyncio
async def test_websocket_commands_and_push_updates():
    def responder(req: dict[str, Any]) -> dict[str, Any]:
        svc = req["service"]
        if svc == SVC_INFO_ALL:
            return {
                "request_id": req["request_id"],
                "machine_id": req["machine_id"],
                "service": svc,
                "code": 0,
                "result": {
                    "robot_status": 100,
                    "clean_mode": 3,
                    "battery_per": 100,
                    "station_contact": True,
                },
            }
        return {
            "request_id": req["request_id"],
            "machine_id": req["machine_id"],
            "service": svc,
            "code": 0,
            "result": {},
        }

    fake_ws = _FakeWS(responder)
    fake_session = _FakeSession(fake_ws)
    cloud = NarwalCloudClient(fake_session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "tok123"
    cloud.get_websocket_url = AsyncMock(return_value="wss://ws.zhinengtuodi.com/app_websocket")  # type: ignore[method-assign]
    cloud.get_clean_schemes = AsyncMock(  # type: ignore[method-assign]
        return_value=[
            NarwalCleanScheme(
                scheme_id="m1",
                name="Mop Default",
                clean_mode=CLEAN_MODE_MOP,
                clean_order=[2, 1],
                humidity=[0, 0],
                is_default=True,
                is_current=True,
            )
        ]
    )

    device = NarwalDevice(device_id="11-04-fa-1f", robot_id="rid-1", name="narwal")
    pushed: list[NarwalRobotState] = []
    ws = NarwalJ1WebSocketClient(
        fake_session,  # type: ignore[arg-type]
        cloud,
        device,
        on_state=pushed.append,
    )

    # Verify build_command_payload
    req_id, enc = ws.build_command_payload(
        SVC_COMMAND, {"cmd": CMD_RETURN_BASE}, request_id="fixed"
    )
    assert req_id == "fixed"
    assert aes_ecb_decode_json(enc)["params"] == {"cmd": CMD_RETURN_BASE}

    await ws.connect()
    assert ws.connected
    auth_header = fake_session.connect_calls[0][1]["headers"]["APP-AUTH"]
    assert aes_ecb_decode_json(auth_header) == {
        "machine_id": "11-04-fa-1f",
        "token": "tok123",
        "version": "Av2",
    }

    state = await ws.poll_status()
    assert state.battery_per == 100
    assert state.clean_mode_name == "mop"

    await ws.start_clean()
    assert fake_ws.sent[-1]["params"] == {
        "cmd": CMD_PAUSE_RESUME_OR_START_PLAN,
        "clean_order": [2, 1],
        "floor_type": [0, 0],
    }

    await ws.start_clean(clean_order=[3], floor_type=[1], quick=True)
    assert fake_ws.sent[-1]["params"] == {
        "cmd": CMD_START_QUICK_CLEAN,
        "clean_order": [3],
        "floor_type": [1],
    }

    await ws.pause_or_resume()
    assert fake_ws.sent[-1]["params"] == {"cmd": CMD_PAUSE_RESUME_OR_START_PLAN}

    await ws.stop_clean()
    assert fake_ws.sent[-1]["params"] == {"cmd": CMD_FORCE_STOP}

    await ws.return_to_base()
    assert fake_ws.sent[-1]["params"] == {"cmd": CMD_RETURN_BASE}

    await ws.wash_mop()
    assert fake_ws.sent[-1]["params"] == {"cmd": CMD_WASH_MOP}

    await ws.build_map()
    assert fake_ws.sent[-1]["params"] == {"cmd": CMD_BUILD_MAP}

    await ws.locate()
    assert fake_ws.sent[-1]["service"] == SVC_LOCATE

    await ws.reboot()
    assert fake_ws.sent[-1]["service"] == SVC_REBOOT

    await ws.set_volume(2)
    assert fake_ws.sent[-1]["service"] == SVC_SET_VOLUME
    assert fake_ws.sent[-1]["params"] == {"volume_mode": 2}

    await ws.set_language(1)
    assert fake_ws.sent[-1]["service"] == SVC_SET_LANGUAGE
    assert fake_ws.sent[-1]["params"] == {"language_type": 1}

    # Unsolicited push update
    await fake_ws.push(
        {
            "machine_id": "11-04-fa-1f",
            "service": SVC_INFO_PUSH,
            "result": {"robot_status": 300, "clean_mode": 3, "battery_per": 92},
        }
    )
    await asyncio.sleep(0.05)
    assert pushed[-1].status_name == "mopping"
    assert pushed[-1].battery_per == 92

    await ws.disconnect()
    assert not ws.connected


@pytest.mark.asyncio
async def test_websocket_command_error_and_missing_token():
    def responder(req: dict[str, Any]) -> dict[str, Any]:
        return {"request_id": req["request_id"], "service": req["service"], "code": 500}

    fake_ws = _FakeWS(responder)
    fake_session = _FakeSession(fake_ws)
    cloud = NarwalCloudClient(fake_session, mobile="138", password="pw")  # type: ignore[arg-type]
    device = NarwalDevice(device_id="11-04-fa-1f", robot_id="rid-1", name="narwal")
    ws = NarwalJ1WebSocketClient(fake_session, cloud, device)  # type: ignore[arg-type]

    with pytest.raises(NarwalAuthError):
        ws._build_auth_header()

    cloud.access_token = "tok"
    cloud.get_websocket_url = AsyncMock(return_value="wss://ws.zhinengtuodi.com/app_websocket")  # type: ignore[method-assign]
    await ws.connect()
    with pytest.raises(NarwalCommandError):
        await ws.locate()
    await ws.disconnect()


@pytest.mark.asyncio
async def test_websocket_edge_cases_and_fallback_clean():
    received_messages: list[dict[str, Any]] = []

    def responder(req: dict[str, Any]) -> dict[str, Any] | None:
        if req["service"] == SVC_LOCATE:
            return None  # trigger timeout
        return {
            "request_id": req["request_id"],
            "machine_id": req["machine_id"],
            "service": req["service"],
            "code": 0,
            "result": {},
        }

    fake_ws = _FakeWS(responder)
    fake_session = _FakeSession(fake_ws)
    cloud = NarwalCloudClient(fake_session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "tok"
    cloud.get_websocket_url = AsyncMock(return_value="wss://ws.zhinengtuodi.com/app_websocket")  # type: ignore[method-assign]
    cloud.get_clean_schemes = AsyncMock(return_value=[])  # type: ignore[method-assign]

    device = NarwalDevice(device_id="11-04-fa-1f", robot_id="rid-1", name="narwal")
    ws = NarwalJ1WebSocketClient(
        fake_session,  # type: ignore[arg-type]
        cloud,
        device,
        on_message=received_messages.append,
    )
    await ws.connect()
    # Calling connect again while connected is a no-op
    await ws.connect()
    assert len(fake_session.connect_calls) == 1

    # Corrupt frame and mismatched machine_id should be ignored gracefully
    ws._handle_raw_text("not-valid-base64!!!")
    ws._handle_raw_text(
        aes_ecb_encode(
            json.dumps({"machine_id": "other-dev", "service": SVC_INFO_PUSH, "result": {}})
        )
    )
    assert received_messages == []

    # Fallback to latest_state clean_order & humidity when schemes are empty
    ws.latest_state = NarwalRobotState.from_payload(
        {"robot_status": 100, "clean_mode": 3, "clean_order": [5, 6], "humidity": [1, 2]}
    )
    await ws.start_clean()
    assert fake_ws.sent[-1]["params"] == {
        "cmd": CMD_PAUSE_RESUME_OR_START_PLAN,
        "clean_order": [5, 6],
        "floor_type": [1, 2],
    }

    # Timeout raises NarwalCommandError
    with pytest.raises(NarwalCommandError):
        await ws.send_command(SVC_LOCATE, {}, timeout=0.05)

    await ws.disconnect()


@pytest.mark.asyncio
async def test_partial_push_merges_state_and_solicited_poll_does_not_duplicate_callback():
    def responder(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "request_id": req["request_id"],
            "machine_id": req["machine_id"],
            "service": req["service"],
            "code": 0,
            "result": {
                "robot_status": 100,
                "clean_mode": 3,
                "battery_per": 100,
                "station_contact": True,
                "volume": 2,
                "language": 0,
                "clean_bucket": 0,
            },
        }

    fake_ws = _FakeWS(responder)
    fake_session = _FakeSession(fake_ws)
    cloud = NarwalCloudClient(fake_session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "tok"
    cloud.get_websocket_url = AsyncMock(return_value="wss://ws.zhinengtuodi.com/app_websocket")  # type: ignore[method-assign]
    device = NarwalDevice(device_id="11-04-fa-1f", robot_id="rid-1", name="narwal")

    pushed: list[NarwalRobotState] = []
    ws = NarwalJ1WebSocketClient(
        fake_session,  # type: ignore[arg-type]
        cloud,
        device,
        on_state=pushed.append,
    )
    await ws.connect()

    # Solicited poll_status should NOT fire on_state callback
    full_state = await ws.poll_status()
    assert full_state.volume == 2
    assert full_state.station_contact is True
    assert pushed == []

    # Partial unsolicited push should merge onto latest_state without losing omitted fields
    await fake_ws.push(
        {
            "machine_id": "11-04-fa-1f",
            "service": SVC_INFO_PUSH,
            "result": {"robot_status": 300, "battery_per": 88},
        }
    )
    await asyncio.sleep(0.05)
    assert len(pushed) == 1
    assert pushed[0].robot_status == 300
    assert pushed[0].battery_per == 88
    assert pushed[0].clean_mode == 3
    assert pushed[0].status_name == "mopping"
    assert pushed[0].volume == 2
    assert pushed[0].station_contact is True
    assert pushed[0].clean_bucket == 0

    await ws.disconnect()


@pytest.mark.asyncio
async def test_start_clean_mode_matching_floor_type_and_quick():
    def responder(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "request_id": req["request_id"],
            "machine_id": req["machine_id"],
            "service": req["service"],
            "code": 0,
            "result": {},
        }

    fake_ws = _FakeWS(responder)
    fake_session = _FakeSession(fake_ws)
    cloud = NarwalCloudClient(fake_session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "tok"
    cloud.get_websocket_url = AsyncMock(return_value="wss://ws.zhinengtuodi.com/app_websocket")  # type: ignore[method-assign]
    cloud.get_clean_schemes = AsyncMock(  # type: ignore[method-assign]
        return_value=[
            NarwalCleanScheme(
                scheme_id="m1",
                name="Mop Only",
                clean_mode=CLEAN_MODE_MOP,
                clean_order=[2, 1],
                humidity=[1, 2],
                is_default=True,
                is_current=True,
            )
        ]
    )
    device = NarwalDevice(device_id="11-04-fa-1f", robot_id="rid-1", name="narwal")
    ws = NarwalJ1WebSocketClient(fake_session, cloud, device)  # type: ignore[arg-type]
    await ws.connect()

    # Sweep module installed with only mop schemes saved -> must NOT fall back to mop scheme
    ws.latest_state = NarwalRobotState.from_payload({"robot_status": 100, "clean_mode": 2})
    await ws.start_clean()
    assert fake_ws.sent[-1]["params"] == {
        "cmd": CMD_PAUSE_RESUME_OR_START_PLAN,
        "clean_order": [],
        "floor_type": [],
    }
    assert cloud.get_clean_schemes.await_count == 1

    # Mop module installed with explicit clean_order and omitted floor_type -> defaults to [0, 0]
    ws.latest_state = NarwalRobotState.from_payload({"robot_status": 100, "clean_mode": 3})
    await ws.start_clean(clean_order=[4, 5])
    assert fake_ws.sent[-1]["params"] == {
        "cmd": CMD_PAUSE_RESUME_OR_START_PLAN,
        "clean_order": [4, 5],
        "floor_type": [0, 0],
    }

    # quick=True with no clean_order -> skips /robot/scheme HTTP call
    await ws.start_clean(quick=True)
    assert fake_ws.sent[-1]["params"] == {
        "cmd": CMD_START_QUICK_CLEAN,
        "clean_order": [],
        "floor_type": [],
    }
    assert cloud.get_clean_schemes.await_count == 1

    await ws.disconnect()


@pytest.mark.asyncio
async def test_websocket_callback_exception_and_retry_error_wrapping():
    from pynarwalrobot import NarwalConnectionError

    def responder(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "request_id": req["request_id"],
            "machine_id": req["machine_id"],
            "service": req["service"],
            "code": 0,
            "result": {},
        }

    fake_ws = _FakeWS(responder)
    fake_session = _FakeSession(fake_ws)
    cloud = NarwalCloudClient(fake_session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "tok"
    cloud.get_websocket_url = AsyncMock(return_value="wss://ws.zhinengtuodi.com/app_websocket")  # type: ignore[method-assign]
    device = NarwalDevice(device_id="11-04-fa-1f", robot_id="rid-1", name="narwal")

    def bad_callback(_state: NarwalRobotState) -> None:
        raise RuntimeError("boom in callback")

    ws = NarwalJ1WebSocketClient(
        fake_session,  # type: ignore[arg-type]
        cloud,
        device,
        on_state=bad_callback,
    )
    await ws.connect()

    # Callback exception must NOT kill receive loop or leave zombie state
    await fake_ws.push(
        {
            "machine_id": "11-04-fa-1f",
            "service": SVC_INFO_PUSH,
            "result": {"robot_status": 100},
        }
    )
    await asyncio.sleep(0.05)
    assert ws.connected
    await ws.locate()
    await ws.disconnect()

    # Handshake 401 retry failing with 401 must raise NarwalAuthError (not raw ClientResponseError)
    req_info = aiohttp.RequestInfo(
        url=aiohttp.client.URL("wss://ws.zhinengtuodi.com/app_websocket"),
        method="GET",
        headers={},
        real_url=aiohttp.client.URL("wss://ws.zhinengtuodi.com/app_websocket"),
    )

    class _FailingSession:
        def __init__(self, exc: Exception) -> None:
            self.exc = exc

        async def ws_connect(self, url: str, **kwargs: Any) -> Any:
            raise self.exc

    cloud.refresh_or_relogin = AsyncMock(return_value="new-tok")  # type: ignore[method-assign]
    ws_auth_fail = NarwalJ1WebSocketClient(
        _FailingSession(aiohttp.ClientResponseError(req_info, (), status=401)),  # type: ignore[arg-type]
        cloud,
        device,
    )
    with pytest.raises(NarwalAuthError):
        await ws_auth_fail.connect()

    # Handshake 401 retry failing with timeout must raise NarwalConnectionError
    class _AuthThenTimeoutSession:
        def __init__(self) -> None:
            self.calls = 0

        async def ws_connect(self, url: str, **kwargs: Any) -> Any:
            self.calls += 1
            if self.calls == 1:
                raise aiohttp.ClientResponseError(req_info, (), status=401)
            raise TimeoutError("timed out")

    ws_timeout_fail = NarwalJ1WebSocketClient(
        _AuthThenTimeoutSession(),  # type: ignore[arg-type]
        cloud,
        device,
    )
    with pytest.raises(NarwalConnectionError):
        await ws_timeout_fail.connect()


def test_build_command_payload_uses_uuid4():
    import uuid

    cloud = NarwalCloudClient(None, mobile="138", password="pw")  # type: ignore[arg-type]
    device = NarwalDevice(device_id="11-04-fa-1f", robot_id="rid-1", name="narwal")
    ws = NarwalJ1WebSocketClient(None, cloud, device)  # type: ignore[arg-type]
    req_id, _ = ws.build_command_payload(SVC_LOCATE)
    assert uuid.UUID(req_id).version == 4


@pytest.mark.asyncio
async def test_receive_loop_exit_closes_ws_and_refreshes_url_on_reconnect():
    class _CrashingWS(_FakeWS):
        async def __anext__(self) -> _FakeWSMsg:
            raise RuntimeError("socket read boom")

    crashing_ws = _CrashingWS(lambda _req: None)
    healthy_ws = _FakeWS(
        lambda req: {
            "request_id": req["request_id"],
            "machine_id": req["machine_id"],
            "service": req["service"],
            "code": 0,
            "result": {},
        }
    )
    sockets = [crashing_ws, healthy_ws]

    class _MultiSession:
        def __init__(self) -> None:
            self.urls: list[str] = []

        async def ws_connect(self, url: str, **kwargs: Any) -> _FakeWS:
            self.urls.append(url)
            return sockets.pop(0)

    session = _MultiSession()
    cloud = NarwalCloudClient(session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "tok"
    cloud.get_websocket_url = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            "wss://ws1.zhinengtuodi.com/app_websocket",
            "wss://ws2.zhinengtuodi.com/app_websocket",
        ]
    )
    device = NarwalDevice(device_id="11-04-fa-1f", robot_id="rid-1", name="narwal")
    ws = NarwalJ1WebSocketClient(session, cloud, device)  # type: ignore[arg-type]

    await ws.connect()
    await asyncio.sleep(0.05)

    # Receive loop crash must close underlying ws, mark disconnected, and clear cached URL
    assert crashing_ws.closed is True
    assert ws.connected is False

    # Reconnect must fetch a fresh URL from cloud.get_websocket_url
    await ws.connect()
    assert ws.connected is True
    assert session.urls == [
        "wss://ws1.zhinengtuodi.com/app_websocket",
        "wss://ws2.zhinengtuodi.com/app_websocket",
    ]
    await ws.disconnect()


@pytest.mark.asyncio
async def test_poll_status_preserves_newer_push_and_ignores_rejected_frames():
    class _RacyPushWS(_FakeWS):
        def __init__(self) -> None:
            super().__init__(lambda _req: None)
            self.poll_count = 0

        async def send_str(self, data: str) -> None:
            decoded = aes_ecb_decode_json(data)
            self.sent.append(decoded)
            self.poll_count += 1
            if self.poll_count == 1:
                # Queue /pita/info/all reply (status=100) immediately followed by push (status=300)
                reply = {
                    "request_id": decoded["request_id"],
                    "machine_id": decoded["machine_id"],
                    "service": SVC_INFO_ALL,
                    "code": 0,
                    "result": {
                        "robot_status": 100,
                        "clean_mode": 3,
                        "battery_per": 100,
                        "station_contact": True,
                    },
                }
                push = {
                    "machine_id": decoded["machine_id"],
                    "service": SVC_INFO_PUSH,
                    "result": {"robot_status": 300, "battery_per": 99},
                }
                await self._queue.put(
                    _FakeWSMsg(
                        aiohttp.WSMsgType.TEXT,
                        aes_ecb_encode(json.dumps(reply, separators=(",", ":"))),
                    )
                )
                await self._queue.put(
                    _FakeWSMsg(
                        aiohttp.WSMsgType.TEXT,
                        aes_ecb_encode(json.dumps(push, separators=(",", ":"))),
                    )
                )
            else:
                # Rejected frame (code=7) must NOT mutate latest_state
                rejected = {
                    "request_id": decoded["request_id"],
                    "machine_id": decoded["machine_id"],
                    "service": SVC_INFO_ALL,
                    "code": 7,
                    "result": {"robot_status": 601},
                }
                await self._queue.put(
                    _FakeWSMsg(
                        aiohttp.WSMsgType.TEXT,
                        aes_ecb_encode(json.dumps(rejected, separators=(",", ":"))),
                    )
                )

    fake_ws = _RacyPushWS()
    fake_session = _FakeSession(fake_ws)
    cloud = NarwalCloudClient(fake_session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "tok"
    cloud.get_websocket_url = AsyncMock(return_value="wss://ws.zhinengtuodi.com/app_websocket")  # type: ignore[method-assign]
    device = NarwalDevice(device_id="11-04-fa-1f", robot_id="rid-1", name="narwal")
    pushed: list[NarwalRobotState] = []
    ws = NarwalJ1WebSocketClient(
        fake_session,  # type: ignore[arg-type]
        cloud,
        device,
        on_state=pushed.append,
    )
    await ws.connect()

    # First poll: queued push (300) supersedes reply (100) before poll_status resumes
    state = await ws.poll_status()
    assert len(pushed) == 1
    assert pushed[0].robot_status == 300
    assert state.robot_status == 300
    assert state.station_contact is True
    assert ws.latest_state is not None
    assert ws.latest_state.robot_status == 300

    # Second poll: rejected frame (code=7, robot_status=601) raises and does not mutate latest_state
    with pytest.raises(NarwalCommandError):
        await ws.poll_status()
    assert ws.latest_state.robot_status == 300
    assert len(pushed) == 1

    await ws.disconnect()


@pytest.mark.asyncio
async def test_push_before_serviceless_poll_reply_returns_full_reply():
    class _PushBeforeServicelessReplyWS(_FakeWS):
        def __init__(self) -> None:
            super().__init__(lambda _req: None)

        async def send_str(self, data: str) -> None:
            decoded = aes_ecb_decode_json(data)
            self.sent.append(decoded)
            push = {
                "machine_id": decoded["machine_id"],
                "service": SVC_INFO_PUSH,
                "result": {"battery_per": 40},
            }
            # Matching request_id reply omitting "service"
            reply = {
                "request_id": decoded["request_id"],
                "machine_id": decoded["machine_id"],
                "code": 0,
                "result": {"robot_status": 300, "battery_per": 39},
            }
            await self._queue.put(
                _FakeWSMsg(
                    aiohttp.WSMsgType.TEXT,
                    aes_ecb_encode(json.dumps(push, separators=(",", ":"))),
                )
            )
            await self._queue.put(
                _FakeWSMsg(
                    aiohttp.WSMsgType.TEXT,
                    aes_ecb_encode(json.dumps(reply, separators=(",", ":"))),
                )
            )

    fake_ws = _PushBeforeServicelessReplyWS()
    fake_session = _FakeSession(fake_ws)
    cloud = NarwalCloudClient(fake_session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "tok"
    cloud.get_websocket_url = AsyncMock(return_value="wss://ws.zhinengtuodi.com/app_websocket")  # type: ignore[method-assign]
    device = NarwalDevice(device_id="11-04-fa-1f", robot_id="rid-1", name="narwal")
    pushed: list[NarwalRobotState] = []
    ws = NarwalJ1WebSocketClient(
        fake_session,  # type: ignore[arg-type]
        cloud,
        device,
        on_state=pushed.append,
    )
    await ws.connect()

    state = await ws.poll_status()
    assert len(pushed) == 1
    assert pushed[0].battery_per == 40
    assert state.robot_status == 300
    assert state.battery_per == 39
    assert ws.latest_state is not None
    assert ws.latest_state.robot_status == 300
    assert ws.latest_state.battery_per == 39
    assert len(ws._pending_services) == 0

    await ws.disconnect()


@pytest.mark.asyncio
async def test_cancelled_command_cleans_up_pending_during_send_and_wait():
    send_started = asyncio.Event()
    allow_send = asyncio.Event()

    class _ControllableWS(_FakeWS):
        def __init__(self) -> None:
            super().__init__(lambda _req: None)
            self.block_send = False

        async def send_str(self, data: str) -> None:
            decoded = aes_ecb_decode_json(data)
            self.sent.append(decoded)
            if self.block_send:
                send_started.set()
                await allow_send.wait()
                return
            if decoded["service"] == SVC_LOCATE:
                resp = {
                    "request_id": decoded["request_id"],
                    "machine_id": decoded["machine_id"],
                    "service": SVC_LOCATE,
                    "code": 0,
                    "result": {},
                }
                await self._queue.put(
                    _FakeWSMsg(
                        aiohttp.WSMsgType.TEXT,
                        aes_ecb_encode(json.dumps(resp, separators=(",", ":"))),
                    )
                )

    fake_ws = _ControllableWS()
    fake_session = _FakeSession(fake_ws)
    cloud = NarwalCloudClient(fake_session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "tok"
    cloud.get_websocket_url = AsyncMock(return_value="wss://ws.zhinengtuodi.com/app_websocket")  # type: ignore[method-assign]
    device = NarwalDevice(device_id="11-04-fa-1f", robot_id="rid-1", name="narwal")
    ws = NarwalJ1WebSocketClient(fake_session, cloud, device)  # type: ignore[arg-type]
    await ws.connect()

    # Start an active background command that will stay pending while another is cancelled
    keep_alive_task = asyncio.create_task(ws.send_command("/pita/keep", {}, timeout=5.0))
    await asyncio.sleep(0)
    assert len(ws._pending) == 1

    # 1. Cancel during wait_for
    wait_task = asyncio.create_task(ws.poll_status(timeout=5.0))
    await asyncio.sleep(0)
    assert len(ws._pending) == 2
    wait_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await wait_task
    assert len(ws._pending) == 1

    # 2. Cancel during send_str
    fake_ws.block_send = True
    send_task = asyncio.create_task(ws.poll_status(timeout=5.0))
    await send_started.wait()
    assert len(ws._pending) == 2
    send_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await send_task
    assert len(ws._pending) == 1

    # Clean up keep_alive_task and verify normal commands still work
    fake_ws.block_send = False
    keep_alive_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await keep_alive_task
    assert len(ws._pending) == 0

    resp = await ws.locate()
    assert resp["code"] == 0
    assert len(ws._pending) == 0

    await ws.disconnect()


@pytest.mark.asyncio
async def test_connect_auto_login_cached_url_retries_and_errors():
    from pynarwalrobot import NarwalConnectionError

    req_info = aiohttp.RequestInfo(
        url=aiohttp.client.URL("wss://ws.zhinengtuodi.com/app_websocket"),
        method="GET",
        headers={},
        real_url=aiohttp.client.URL("wss://ws.zhinengtuodi.com/app_websocket"),
    )
    device = NarwalDevice(device_id="11-04-fa-1f", robot_id="rid-1", name="narwal")

    def _ok_ws() -> _FakeWS:
        return _FakeWS(
            lambda req: {
                "request_id": req["request_id"],
                "machine_id": req["machine_id"],
                "service": req["service"],
                "code": 0,
                "result": {},
            }
        )

    class _SequenceSession:
        def __init__(self, actions: list[Any]) -> None:
            self._actions = list(actions)
            self.urls: list[str] = []

        async def ws_connect(self, url: str, **kwargs: Any) -> _FakeWS:
            self.urls.append(url)
            action = self._actions.pop(0)
            if isinstance(action, Exception):
                raise action
            return action

    # 1. Auto-login on connect when access_token is None, and auto-connect in send_command
    s1 = _SequenceSession([_ok_ws()])
    cloud1 = NarwalCloudClient(s1, mobile="138", password="pw")  # type: ignore[arg-type]

    async def _fake_login() -> str:
        cloud1.access_token = "auto-tok"
        return "auto-tok"

    cloud1.login = AsyncMock(side_effect=_fake_login)  # type: ignore[method-assign]
    cloud1.get_websocket_url = AsyncMock(return_value="wss://ws1.example/ws")  # type: ignore[method-assign]
    ws1 = NarwalJ1WebSocketClient(s1, cloud1, device)  # type: ignore[arg-type]
    await ws1.locate()
    cloud1.login.assert_awaited_once()
    await ws1.disconnect()

    # 2. Cached URL fails with 401 -> refreshes token + URL and connects
    s2 = _SequenceSession([aiohttp.ClientResponseError(req_info, (), status=401), _ok_ws()])
    cloud2 = NarwalCloudClient(s2, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud2.access_token = "tok"
    cloud2.refresh_or_relogin = AsyncMock(return_value="new-tok")  # type: ignore[method-assign]
    cloud2.get_websocket_url = AsyncMock(return_value="wss://ws-fresh.example/ws")  # type: ignore[method-assign]
    ws2 = NarwalJ1WebSocketClient(s2, cloud2, device)  # type: ignore[arg-type]
    ws2._ws_url = "wss://ws-stale.example/ws"
    await ws2.connect()
    assert s2.urls == ["wss://ws-stale.example/ws", "wss://ws-fresh.example/ws"]
    await ws2.disconnect()

    # 3. Cached URL fails with 500 -> refreshes URL and connects; retry 500 -> NarwalConnectionError
    s3 = _SequenceSession(
        [
            aiohttp.ClientResponseError(req_info, (), status=500),
            _ok_ws(),
            aiohttp.ClientResponseError(req_info, (), status=500),
            aiohttp.ClientResponseError(req_info, (), status=502),
        ]
    )
    cloud3 = NarwalCloudClient(s3, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud3.access_token = "tok"
    cloud3.get_websocket_url = AsyncMock(return_value="wss://ws-new.example/ws")  # type: ignore[method-assign]
    ws3 = NarwalJ1WebSocketClient(s3, cloud3, device)  # type: ignore[arg-type]
    ws3._ws_url = "wss://ws-old.example/ws"
    await ws3.connect()
    await ws3.disconnect()

    ws3._ws_url = "wss://ws-old2.example/ws"
    with pytest.raises(NarwalConnectionError):
        await ws3.connect()

    # 4. Fresh URL fails with 500 or ClientError -> NarwalConnectionError
    s4 = _SequenceSession(
        [
            aiohttp.ClientResponseError(req_info, (), status=500),
            aiohttp.ClientError("net down"),
        ]
    )
    cloud4 = NarwalCloudClient(s4, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud4.access_token = "tok"
    cloud4.get_websocket_url = AsyncMock(return_value="wss://ws-fresh.example/ws")  # type: ignore[method-assign]
    ws4 = NarwalJ1WebSocketClient(s4, cloud4, device)  # type: ignore[arg-type]
    with pytest.raises(NarwalConnectionError):
        await ws4.connect()
    with pytest.raises(NarwalConnectionError):
        await ws4.connect()

    # 5. Cached URL fails with ClientError -> refreshes URL and succeeds
    s5 = _SequenceSession([aiohttp.ClientError("stale host"), _ok_ws()])
    cloud5 = NarwalCloudClient(s5, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud5.access_token = "tok"
    cloud5.get_websocket_url = AsyncMock(return_value="wss://ws-recovered.example/ws")  # type: ignore[method-assign]
    ws5 = NarwalJ1WebSocketClient(s5, cloud5, device)  # type: ignore[arg-type]
    ws5._ws_url = "wss://ws-stale.example/ws"
    await ws5.connect()
    assert s5.urls == ["wss://ws-stale.example/ws", "wss://ws-recovered.example/ws"]
    await ws5.disconnect()


@pytest.mark.asyncio
async def test_receive_loop_error_frame_close_failure_send_error_and_poll_fallbacks():
    from pynarwalrobot import NarwalConnectionError

    device = NarwalDevice(device_id="11-04-fa-1f", robot_id="rid-1", name="narwal")

    class _ErrorFrameWS(_FakeWS):
        def exception(self) -> Exception:
            return RuntimeError("ws frame error")

        async def close(self) -> None:
            raise RuntimeError("close failed")

    err_ws = _ErrorFrameWS(lambda _req: None)
    session = _FakeSession(err_ws)
    cloud = NarwalCloudClient(session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "tok"
    cloud.get_websocket_url = AsyncMock(return_value="wss://ws.example/ws")  # type: ignore[method-assign]

    def bad_on_message(_msg: dict[str, Any]) -> None:
        raise RuntimeError("bad on_message")

    ws = NarwalJ1WebSocketClient(
        session,  # type: ignore[arg-type]
        cloud,
        device,
        on_message=bad_on_message,
    )
    await ws.connect()

    # on_message callback exception is isolated
    await err_ws.push({"machine_id": "11-04-fa-1f", "service": SVC_LOCATE, "result": {}})
    await asyncio.sleep(0.02)
    assert ws.connected

    # ERROR frame exits receive loop, fails pending future, and tolerates close() error
    pending_task = asyncio.create_task(ws.send_command("/pita/hang", {}, timeout=5.0))
    await asyncio.sleep(0.02)
    await err_ws._queue.put(_FakeWSMsg(aiohttp.WSMsgType.ERROR))
    with pytest.raises(NarwalConnectionError):
        await pending_task
    await asyncio.sleep(0.02)
    assert not ws.connected

    # CLOSED frame also exits receive loop cleanly
    closed_ws = _FakeWS(lambda _req: None)
    ws_closed = NarwalJ1WebSocketClient(_FakeSession(closed_ws), cloud, device)  # type: ignore[arg-type]
    await ws_closed.connect()
    await closed_ws._queue.put(_FakeWSMsg(aiohttp.WSMsgType.CLOSED))
    await asyncio.sleep(0.02)
    assert not ws_closed.connected

    # send_str raising ClientError wraps into NarwalConnectionError
    class _SendFailWS(_FakeWS):
        async def send_str(self, data: str) -> None:
            raise aiohttp.ClientError("broken pipe")

    fail_ws = _SendFailWS(lambda _req: None)
    ws_send_fail = NarwalJ1WebSocketClient(_FakeSession(fail_ws), cloud, device)  # type: ignore[arg-type]
    await ws_send_fail.connect()
    with pytest.raises(NarwalConnectionError):
        await ws_send_fail.locate()
    await ws_send_fail.disconnect()

    # poll_status fallbacks when send_command is mocked directly
    ws_mocked = NarwalJ1WebSocketClient(session, cloud, device)  # type: ignore[arg-type]
    ws_mocked.send_command = AsyncMock(  # type: ignore[method-assign]
        return_value={"code": 0, "result": {"robot_status": 100, "battery_per": 85}}
    )
    st = await ws_mocked.poll_status()
    assert st.battery_per == 85

    ws_mocked.send_command = AsyncMock(return_value={"code": 0, "result": None})  # type: ignore[method-assign]
    st2 = await ws_mocked.poll_status()
    assert st2.battery_per == 85

    ws_mocked.latest_state = None
    with pytest.raises(NarwalCommandError):
        await ws_mocked.poll_status()


@pytest.mark.asyncio
async def test_start_clean_scheme_priority_and_cloud_error_fallback():
    from pynarwalrobot import NarwalConnectionError

    fake_ws = _FakeWS(
        lambda req: {
            "request_id": req["request_id"],
            "machine_id": req["machine_id"],
            "service": req["service"],
            "code": 0,
            "result": {},
        }
    )
    session = _FakeSession(fake_ws)
    cloud = NarwalCloudClient(session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "tok"
    cloud.get_websocket_url = AsyncMock(return_value="wss://ws.example/ws")  # type: ignore[method-assign]
    device = NarwalDevice(device_id="11-04-fa-1f", robot_id="rid-1", name="narwal")
    ws = NarwalJ1WebSocketClient(session, cloud, device)  # type: ignore[arg-type]
    await ws.connect()

    # 1. Default scheme (non-current) with empty humidity defaults floor_type to [0, 0]
    ws.latest_state = NarwalRobotState.from_payload({"robot_status": 100, "clean_mode": 3})
    cloud.get_clean_schemes = AsyncMock(  # type: ignore[method-assign]
        return_value=[
            NarwalCleanScheme(
                scheme_id="m_def",
                name="Default Mop",
                clean_mode=CLEAN_MODE_MOP,
                clean_order=[7, 8],
                humidity=[],
                is_default=True,
                is_current=False,
            )
        ]
    )
    await ws.start_clean()
    assert fake_ws.sent[-1]["params"] == {
        "cmd": CMD_PAUSE_RESUME_OR_START_PLAN,
        "clean_order": [7, 8],
        "floor_type": [0, 0],
    }

    # 2. First non-empty scheme when neither current nor default is flagged
    cloud.get_clean_schemes = AsyncMock(  # type: ignore[method-assign]
        return_value=[
            NarwalCleanScheme(
                scheme_id="m_any",
                name="Any Mop",
                clean_mode=CLEAN_MODE_MOP,
                clean_order=[9],
                humidity=[2],
                is_default=False,
                is_current=False,
            )
        ]
    )
    await ws.start_clean()
    assert fake_ws.sent[-1]["params"] == {
        "cmd": CMD_PAUSE_RESUME_OR_START_PLAN,
        "clean_order": [9],
        "floor_type": [2],
    }

    # 3. Cloud error during get_clean_schemes falls back to latest_state clean_order
    cloud.get_clean_schemes = AsyncMock(side_effect=NarwalConnectionError("timeout"))  # type: ignore[method-assign]
    ws.latest_state = NarwalRobotState.from_payload(
        {"robot_status": 100, "clean_mode": 3, "clean_order": [1, 3], "humidity": []}
    )
    await ws.start_clean()
    assert fake_ws.sent[-1]["params"] == {
        "cmd": CMD_PAUSE_RESUME_OR_START_PLAN,
        "clean_order": [1, 3],
        "floor_type": [0, 0],
    }

    await ws.disconnect()
