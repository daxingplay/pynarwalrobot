"""Unit tests for NarwalCloudClient REST calls."""

from __future__ import annotations

from typing import Any

import aiohttp
import pytest

from pynarwalrobot import (
    CLEAN_MODE_MOP,
    CLEAN_MODE_SWEEP,
    DEFAULT_APP_VERSION,
    NarwalAuthError,
    NarwalCloudClient,
    NarwalConnectionError,
    NarwalError,
)
from pynarwalrobot.const import (
    PATH_DEVICE_LIST,
    PATH_LOGIN_EMAIL_PW,
    PATH_LOGIN_PHONE_PW,
    PATH_ROBOT_INFO,
    PATH_ROBOT_LIST,
    PATH_ROBOT_MAP,
    PATH_ROBOT_SCHEME,
    PATH_TOKEN_REFRESH,
    PATH_VERSION_CHECK,
)


class _FakeResp:
    def __init__(self, payload: Any, status: int = 200) -> None:
        self.status = status
        self._payload = payload

    async def json(self, content_type: str | None = None) -> Any:
        return self._payload

    async def __aenter__(self) -> _FakeResp:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


class _FakeSession:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> _FakeResp:
        self.calls.append((method, url, kwargs))
        return self._handler(method, url, kwargs)


@pytest.mark.asyncio
async def test_login_phone_and_email_and_errors():
    def handler(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResp:
        if url.endswith(PATH_LOGIN_PHONE_PW):
            return _FakeResp(
                {
                    "code": 0,
                    "result": {
                        "token": "phone-tok",
                        "refresh_token": "phone-rt",
                        "uuid": "user-uuid-1",
                    },
                }
            )
        if url.endswith(PATH_LOGIN_EMAIL_PW):
            return _FakeResp({"code": 0, "result": {"access_token": "email-tok"}})
        raise AssertionError(url)

    session = _FakeSession(handler)
    cloud = NarwalCloudClient(session, mobile="13800000000", password="pw")  # type: ignore[arg-type]
    assert await cloud.login() == "phone-tok"
    assert cloud.refresh_token == "phone-rt"
    assert cloud.user_uuid == "user-uuid-1"

    cloud_email = NarwalCloudClient(session, email="a@b.com", password="pw")  # type: ignore[arg-type]
    assert await cloud_email.login() == "email-tok"

    cloud_missing = NarwalCloudClient(session)  # type: ignore[arg-type]
    with pytest.raises(NarwalAuthError):
        await cloud_missing.login()


@pytest.mark.asyncio
async def test_refresh_and_relogin_on_401():
    attempts = {"devices": 0}

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResp:
        if url.endswith(PATH_TOKEN_REFRESH):
            return _FakeResp(
                {"code": 0, "result": {"token": "refreshed-tok", "refreshToken": "rt2"}}
            )
        if url.endswith(PATH_DEVICE_LIST):
            attempts["devices"] += 1
            if attempts["devices"] == 1:
                return _FakeResp({}, status=401)
            return _FakeResp({"code": 0, "result": {"deviceInfoList": []}})
        if url.endswith(PATH_ROBOT_LIST):
            return _FakeResp({"status": 400, "err_code": 20000, "result": []})
        raise AssertionError(url)

    session = _FakeSession(handler)
    cloud = NarwalCloudClient(session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "old-tok"
    cloud.refresh_token = "rt1"

    devices = await cloud.get_devices()
    assert devices == []
    assert cloud.access_token == "refreshed-tok"
    assert cloud.refresh_token == "rt2"


@pytest.mark.asyncio
async def test_get_devices_schemes_map_and_ws_url():
    def handler(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResp:
        if url.endswith(PATH_DEVICE_LIST):
            return _FakeResp(
                {
                    "code": 0,
                    "result": {
                        "deviceInfoList": [
                            {
                                "deviceId": "11-04-fa-1f",
                                "productId": "p1",
                                "deviceName": "narwal",
                                "version": "v4.2.0",
                            },
                            {
                                "deviceId": "22-04-fa-2f",
                                "productId": "p1",
                                "deviceName": "second",
                                "version": "v4.1.0",
                            },
                        ],
                        "userBindingInfoList": [{"deviceId": "11-04-fa-1f", "isMaster": 1}],
                        "productInfoList": [{"productId": "p1", "productModel": "J1"}],
                    },
                }
            )
        if url.endswith(PATH_ROBOT_LIST):
            return _FakeResp(
                {
                    "status": 400,
                    "err_code": 20000,
                    "result": [
                        {
                            "machine_id": "11-04-fa-1f",
                            "robot_id": "real-j1-robot-id",
                            "robot_name": "narwal",
                            "robot_model": "J1",
                            "firmware_version": "v4.2.0",
                            "inner_firmware_version": "v01.15.20",
                            "sn_number": "SN001",
                        }
                    ],
                }
            )
        if url.endswith(PATH_ROBOT_INFO):
            return _FakeResp(
                {
                    "status": 400,
                    "err_code": 20000,
                    "result": {
                        "machine_id": "22-04-fa-2f",
                        "robot_id": "second-robot-id",
                        "firmware_version": "v4.1.0",
                    },
                }
            )
        if url.endswith(PATH_VERSION_CHECK):
            return _FakeResp(
                {
                    "status": 400,
                    "err_code": 20000,
                    "result": {"websocket_url": "wss://ws.zhinengtuodi.com/app_websocket"},
                }
            )
        if url.endswith(PATH_ROBOT_SCHEME):
            return _FakeResp(
                {
                    "status": 400,
                    "err_code": 20000,
                    "result": {
                        "sweep_scheme": [
                            {
                                "scheme_id": "s1",
                                "scheme_name": "Sweep Default",
                                "clean_model": 0,
                                "scheme_detail": "6,0,4",
                                "humidity": "",
                                "is_default": True,
                                "is_current_scheme": False,
                            }
                        ],
                        "mop_scheme": [
                            {
                                "scheme_id": "m1",
                                "scheme_name": "Mop Default",
                                "clean_model": 1,
                                "scheme_detail": [2, 1],
                                "humidity": [0, 0],
                                "is_default": True,
                                "is_current_scheme": True,
                            }
                        ],
                    },
                }
            )
        if url.endswith(PATH_ROBOT_MAP):
            return _FakeResp({"status": 400, "err_code": 20000, "result": {"map_id": "m1"}})
        raise AssertionError(url)

    session = _FakeSession(handler)
    cloud = NarwalCloudClient(session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "tok"

    devices = await cloud.get_devices()
    assert len(devices) == 2
    assert devices[0].robot_id == "real-j1-robot-id"
    assert devices[0].version_for_check == "01.15.20"
    assert devices[1].robot_id == "second-robot-id"

    ws_url = await cloud.get_websocket_url(devices[0].robot_id, devices[0].version_for_check)
    assert ws_url == "wss://ws.zhinengtuodi.com/app_websocket"
    assert session.calls[-1][2]["params"] == {
        "robot_id": "real-j1-robot-id",
        "robot_version": "01.15.20",
        "app_version": DEFAULT_APP_VERSION,
    }

    schemes = await cloud.get_clean_schemes(devices[0].robot_id)
    assert len(schemes) == 2
    assert schemes[0].clean_mode == CLEAN_MODE_SWEEP
    assert schemes[0].clean_order == [6, 0, 4]
    assert schemes[1].clean_mode == CLEAN_MODE_MOP
    assert schemes[1].is_current is True

    map_info = await cloud.get_map_info(devices[0].robot_id)
    assert map_info == {"map_id": "m1"}


@pytest.mark.asyncio
async def test_error_handling():
    def handler(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResp:
        if url.endswith(PATH_LOGIN_PHONE_PW):
            return _FakeResp({"code": 1001, "msg": "bad password"})
        if url.endswith(PATH_VERSION_CHECK):
            return _FakeResp({"err_code": 101802, "msg": "version error", "result": {}})
        if url.endswith(PATH_ROBOT_MAP):
            return _FakeResp({}, status=500)
        raise aiohttp.ClientError("boom")

    session = _FakeSession(handler)
    cloud = NarwalCloudClient(session, mobile="138", password="bad")  # type: ignore[arg-type]
    with pytest.raises(NarwalAuthError):
        await cloud.login()

    cloud.access_token = "tok"
    with pytest.raises(NarwalError):
        await cloud.get_websocket_url("rid", "4.2.0")

    with pytest.raises(NarwalConnectionError):
        await cloud.get_map_info("rid")

    with pytest.raises(NarwalConnectionError):
        await cloud.get_legacy_robot_list()


@pytest.mark.asyncio
async def test_token_err_code_retry_and_refresh_fallback():
    calls = {"map": 0}

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResp:
        if url.endswith(PATH_TOKEN_REFRESH):
            return _FakeResp({"code": 999, "msg": "refresh expired"})
        if url.endswith(PATH_LOGIN_PHONE_PW):
            return _FakeResp({"code": 0, "result": {"token": "fresh-tok", "uuid": "u1"}})
        if url.endswith(PATH_ROBOT_MAP):
            calls["map"] += 1
            if calls["map"] == 1:
                return _FakeResp({"err_code": 130105, "msg": "token expired"})
            return _FakeResp({"status": 400, "err_code": 20000, "result": {"ok": True}})
        raise AssertionError(url)

    session = _FakeSession(handler)
    cloud = NarwalCloudClient(session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "expired"
    cloud.refresh_token = "expired-rt"

    res = await cloud.get_map_info("rid")
    assert res == {"ok": True}
    assert cloud.access_token == "fresh-tok"
    assert cloud.user_uuid == "u1"


@pytest.mark.asyncio
async def test_legacy_status_400_does_not_mask_errors_and_token_expiry():
    calls = {"map": 0}

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResp:
        if url.endswith(PATH_TOKEN_REFRESH):
            return _FakeResp({"code": 0, "result": {"token": "refreshed-tok"}})
        if url.endswith(PATH_ROBOT_MAP):
            calls["map"] += 1
            if calls["map"] == 1:
                return _FakeResp({"status": 400, "err_code": 130105, "msg": "token expired"})
            return _FakeResp({"status": 400, "err_code": 20000, "result": {"map_id": "m2"}})
        if url.endswith(PATH_DEVICE_LIST):
            return _FakeResp({"code": 400, "msg": "bad request"})
        raise AssertionError(url)

    session = _FakeSession(handler)
    cloud = NarwalCloudClient(session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "old-tok"
    cloud.refresh_token = "rt1"

    # Legacy status=400 + err_code=130105 must trigger token refresh retry
    res = await cloud.get_map_info("rid")
    assert res == {"map_id": "m2"}
    assert cloud.access_token == "refreshed-tok"

    # Modern REST code=400 must raise NarwalError, not succeed
    with pytest.raises(NarwalError):
        await cloud.get_devices()


@pytest.mark.asyncio
async def test_persistent_auth_errors_raise_narwal_auth_error():
    def handler(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResp:
        if url.endswith(PATH_TOKEN_REFRESH):
            return _FakeResp({"code": 0, "result": {"token": "still-bad"}})
        if url.endswith(PATH_DEVICE_LIST):
            return _FakeResp({}, status=401)
        if url.endswith(PATH_ROBOT_MAP):
            return _FakeResp({"status": 400, "err_code": 130105, "msg": "token expired"})
        raise AssertionError(url)

    session = _FakeSession(handler)
    cloud = NarwalCloudClient(session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "old"
    cloud.refresh_token = "rt1"

    with pytest.raises(NarwalAuthError):
        await cloud.get_devices()

    with pytest.raises(NarwalAuthError):
        await cloud.get_map_info("rid")


@pytest.mark.asyncio
async def test_concurrent_initial_login_and_refresh_deduplicated():
    import asyncio

    counts = {"login": 0, "refresh": 0, "map": 0}

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResp:
        if url.endswith(PATH_LOGIN_PHONE_PW):
            counts["login"] += 1
            return _FakeResp({"code": 0, "result": {"token": "tok-1", "refreshToken": "rt-1"}})
        if url.endswith(PATH_TOKEN_REFRESH):
            counts["refresh"] += 1
            return _FakeResp({"code": 0, "result": {"token": "tok-2", "refreshToken": "rt-2"}})
        if url.endswith(PATH_ROBOT_MAP):
            counts["map"] += 1
            auth = kwargs["headers"].get("Auth-Token")
            if auth == "tok-1":
                return _FakeResp({"status": 400, "err_code": 130105, "msg": "expired"})
            return _FakeResp({"status": 400, "err_code": 20000, "result": {"ok": True}})
        raise AssertionError(url)

    session = _FakeSession(handler)
    cloud = NarwalCloudClient(session, mobile="138", password="pw")  # type: ignore[arg-type]

    # Two concurrent calls with no initial token should login only once,
    # and when both hit 130105 on tok-1, refresh_or_relogin should refresh only once.
    res1, res2 = await asyncio.gather(
        cloud.get_map_info("rid"),
        cloud.get_map_info("rid"),
    )
    assert res1 == {"ok": True}
    assert res2 == {"ok": True}
    assert counts["login"] == 1
    assert counts["refresh"] == 1


@pytest.mark.asyncio
async def test_invalid_json_http_200_wraps_as_connection_error_and_falls_back():
    import json

    class _HtmlResp(_FakeResp):
        def __init__(self, body: str) -> None:
            super().__init__(None, status=200)
            self._body = body

        async def json(self, content_type: str | None = None) -> Any:
            return json.loads(self._body)

    html_body = "<html><body>SECRET-GATEWAY-ERROR</body></html>"

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResp:
        if url.endswith(PATH_LOGIN_PHONE_PW):
            return _HtmlResp(html_body)
        if url.endswith(PATH_DEVICE_LIST):
            return _FakeResp(
                {
                    "code": 0,
                    "result": {
                        "deviceInfoList": [
                            {
                                "deviceId": "11-04-fa-1f",
                                "productId": "p1",
                                "deviceName": "Narwal J1",
                                "version": "v4.2.0",
                            }
                        ],
                        "productInfoList": [{"productId": "p1", "productModel": "J1"}],
                    },
                }
            )
        if url.endswith(PATH_ROBOT_LIST) or url.endswith(PATH_ROBOT_INFO):
            return _HtmlResp(html_body)
        raise AssertionError(url)

    session = _FakeSession(handler)
    cloud = NarwalCloudClient(session, mobile="138", password="pw")  # type: ignore[arg-type]

    # Malformed JSON on login raises NarwalConnectionError with endpoint context and no body leak
    with pytest.raises(NarwalConnectionError) as exc_info:
        await cloud.login()
    assert PATH_LOGIN_PHONE_PW in str(exc_info.value)
    assert "SECRET-GATEWAY-ERROR" not in str(exc_info.value)

    # Malformed JSON on optional legacy lookups falls back cleanly to modern device data
    cloud.access_token = "tok"
    devices = await cloud.get_devices()
    assert len(devices) == 1
    assert devices[0].device_id == "11-04-fa-1f"
    assert devices[0].name == "Narwal J1"
    assert devices[0].firmware_version == "v4.2.0"


@pytest.mark.asyncio
async def test_request_edge_cases_timeouts_response_shapes_and_schemes():
    from pynarwalrobot.cloud import _is_response_ok

    # Cover all branches of _is_response_ok
    assert _is_response_ok("/any", {"success": True}) is True
    assert _is_response_ok("/any", {"success": False}) is False
    assert _is_response_ok("/any", {"status": 0}) is True
    assert _is_response_ok("/robot/info/", {"status": 400}) is True
    assert _is_response_ok("/user/info", {"status": 400}) is False

    mode = {"case": "timeout"}

    def handler(method: str, url: str, kwargs: dict[str, Any]) -> _FakeResp:
        if mode["case"] == "timeout":
            raise TimeoutError("timed out")
        if mode["case"] == "non_dict":
            return _FakeResp([1, 2, 3])
        if mode["case"] == "login_no_token":
            return _FakeResp({"code": 0, "result": {}})
        if mode["case"] == "refresh_empty_then_login":
            if url.endswith(PATH_TOKEN_REFRESH):
                return _FakeResp({"code": 0, "result": {}})
            if url.endswith(PATH_LOGIN_PHONE_PW):
                return _FakeResp({"code": 0, "result": {"token": "relogged-tok"}})
        if mode["case"] == "devices_and_schemes":
            if url.endswith(PATH_DEVICE_LIST):
                return _FakeResp(
                    {
                        "code": 0,
                        "result": {
                            "deviceInfoList": [
                                "not-a-dict",
                                {"deviceName": "missing-id"},
                                {"deviceId": "dev-1"},
                            ]
                        },
                    }
                )
            if url.endswith(PATH_ROBOT_LIST):
                return _FakeResp({"status": 400, "err_code": 20000, "result": "not-a-list"})
            if url.endswith(PATH_ROBOT_INFO):
                return _FakeResp({"status": 400, "err_code": 20000, "result": {"robot_id": "r1"}})
            if url.endswith(PATH_ROBOT_SCHEME):
                return _FakeResp(
                    {
                        "status": 400,
                        "err_code": 20000,
                        "result": [
                            "not-a-dict",
                            {
                                "scheme_id": "s1",
                                "scheme_name": "List Scheme",
                                "scheme_detail": "1,2",
                                "humidity": "0,1",
                            },
                        ],
                    }
                )
        raise AssertionError((mode["case"], url))

    session = _FakeSession(handler)
    cloud = NarwalCloudClient(session, mobile="138", password="pw")  # type: ignore[arg-type]
    cloud.access_token = "tok"

    # Timeout raises NarwalConnectionError
    with pytest.raises(NarwalConnectionError):
        await cloud.get_map_info("rid")

    # Non-dict JSON body raises NarwalError
    mode["case"] = "non_dict"
    with pytest.raises(NarwalError):
        await cloud.get_map_info("rid")

    # Login returning empty token raises NarwalAuthError
    mode["case"] = "login_no_token"
    with pytest.raises(NarwalAuthError):
        await cloud.login()

    # Refresh returning no token falls back to full login; also works with refresh_token=None
    mode["case"] = "refresh_empty_then_login"
    cloud.refresh_token = "rt"
    assert await cloud.refresh_or_relogin() == "relogged-tok"
    cloud.refresh_token = None
    assert await cloud.refresh_or_relogin() == "relogged-tok"

    # Non-dict/missing-id device items skipped; non-list legacy list -> []; list-shaped schemes
    mode["case"] = "devices_and_schemes"
    devices = await cloud.get_devices()
    assert len(devices) == 1
    assert devices[0].device_id == "dev-1"
    assert devices[0].robot_id == "r1"

    schemes = await cloud.get_clean_schemes("r1", scheme_type=CLEAN_MODE_MOP)
    assert len(schemes) == 1
    assert schemes[0].clean_mode == CLEAN_MODE_MOP
    assert schemes[0].clean_order == [1, 2]
    assert schemes[0].humidity == [0, 1]
