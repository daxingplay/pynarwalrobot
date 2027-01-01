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
