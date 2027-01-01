"""Async REST client for Narwal cloud APIs."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from .const import (
    CLEAN_MODE_MOP,
    CLEAN_MODE_SWEEP,
    DEFAULT_APP_VERSION,
    DEFAULT_AREA_CODE,
    DEFAULT_REGION,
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
from .exceptions import NarwalAuthError, NarwalConnectionError, NarwalError
from .models import (
    NarwalCleanScheme,
    NarwalDevice,
    normalize_robot_version,
    parse_int_csv,
)

_LOGGER = logging.getLogger(__name__)
_AUTH_ERROR_CODES = frozenset({401, 130105, 130109})


def _is_response_ok(path: str, data: dict[str, Any]) -> bool:
    """Evaluate response status indicators with proper precedence."""
    err_code = data.get("err_code")
    if err_code is not None:
        return err_code in (0, 20000)
    code = data.get("code")
    success = data.get("success")
    if code is not None:
        return code == 0 and success is not False
    if success is not None:
        return success is True
    status_code = data.get("status")
    return status_code == 0 or (path.startswith("/robot/") and status_code == 400)


class NarwalCloudClient:
    """Async REST client for Narwal cloud authentication and device metadata."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        region: str = DEFAULT_REGION,
        mobile: str | None = None,
        area_code: str = DEFAULT_AREA_CODE,
        email: str | None = None,
        password: str | None = None,
        app_version: str = DEFAULT_APP_VERSION,
    ) -> None:
        self._session = session
        self.region = region
        self.base_url = f"https://{region}-app.narwaltech.com"
        self.mobile = mobile
        self.area_code = area_code
        self.email = email
        self.password = password
        self.app_version = app_version
        self.access_token: str | None = None
        self.refresh_token: str | None = None
        self.user_uuid: str | None = None
        self._auth_lock = asyncio.Lock()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        authenticated: bool = True,
        retry_auth: bool = True,
        allow_error_response: bool = False,
    ) -> dict[str, Any]:
        if authenticated and not self.access_token:
            async with self._auth_lock:
                if not self.access_token:
                    await self._login_unlocked()

        used_token = self.access_token if authenticated else None
        is_mainland = self.region == "cn"
        headers: dict[str, str] = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "APP-VERSION": self.app_version,
            "app_version": self.app_version,
            "APP-LANGUAGE": "zh_CN",
            "language_code": "zh_CN",
            "country_code": "CN" if is_mainland else "US",
            "is_app": "true",
            "isMainland": "1" if is_mainland else "0",
            "Aiot-Application-Id": "uSPzJhar1H" if is_mainland else "2E3t5It3Dr",
            "app_type": "normal",
            "platform": "android",
        }
        if authenticated and used_token:
            headers["Auth-Token"] = used_token
        if self.user_uuid:
            headers["UUID"] = self.user_uuid

        url = f"{self.base_url}{path}"
        try:
            async with self._session.request(
                method,
                url,
                json=json_body,
                params=params,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                if resp.status in (401, 403):
                    if authenticated and retry_auth:
                        await self.refresh_or_relogin(failed_token=used_token)
                        return await self._request(
                            method,
                            path,
                            json_body=json_body,
                            params=params,
                            authenticated=authenticated,
                            retry_auth=False,
                            allow_error_response=allow_error_response,
                        )
                    raise NarwalAuthError(f"HTTP {resp.status} for {path}")
                if resp.status != 200:
                    raise NarwalConnectionError(f"HTTP {resp.status} for {path}")
                try:
                    data = await resp.json(content_type=None)
                except ValueError as err:
                    raise NarwalConnectionError(f"Invalid JSON response for {path}") from err
        except aiohttp.ClientError as err:
            raise NarwalConnectionError(f"Request failed for {path}: {err}") from err
        except (TimeoutError, asyncio.TimeoutError) as err:
            raise NarwalConnectionError(f"Request timed out for {path}") from err

        if not isinstance(data, dict):
            raise NarwalError(f"Unexpected response format for {path}")

        status_code = data.get("status")
        code = data.get("code")
        err_code = data.get("err_code")
        msg = str(data.get("msg") or data.get("message") or data.get("errorMsg") or "")
        if not _is_response_ok(path, data):
            is_auth_error = (
                err_code in _AUTH_ERROR_CODES or code in _AUTH_ERROR_CODES or "token" in msg.lower()
            )
            if authenticated and is_auth_error:
                if retry_auth:
                    await self.refresh_or_relogin(failed_token=used_token)
                    return await self._request(
                        method,
                        path,
                        json_body=json_body,
                        params=params,
                        authenticated=authenticated,
                        retry_auth=False,
                        allow_error_response=allow_error_response,
                    )
                raise NarwalAuthError(
                    f"Authentication failed on {path} ({err_code or code or status_code}): {msg}"
                )
            if allow_error_response:
                return data
            if path in (PATH_LOGIN_PHONE_PW, PATH_LOGIN_EMAIL_PW):
                raise NarwalAuthError(f"Login failed ({err_code or code or status_code}): {msg}")
            raise NarwalError(f"API error on {path} ({err_code or code or status_code}): {msg}")

        return data

    async def _login_unlocked(self) -> str:
        """Execute login request; caller must hold self._auth_lock."""
        if self.mobile and self.password:
            payload: dict[str, Any] = {
                "area_code": self.area_code,
                "mobile": self.mobile,
                "password": self.password,
                "last_login_system": 3,
                "last_login_app_version": self.app_version,
                "terminal_system_name": "Android",
                "terminal_system_language": "zh_CN",
                "app_version": self.app_version,
                "app_language": "zh_CN",
                "source": 1,
                "user_agent": "",
            }
            data = await self._request(
                "POST",
                PATH_LOGIN_PHONE_PW,
                json_body=payload,
                authenticated=False,
                retry_auth=False,
            )
        elif self.email and self.password:
            payload = {
                "email": self.email,
                "password": self.password,
            }
            data = await self._request(
                "POST",
                PATH_LOGIN_EMAIL_PW,
                json_body=payload,
                authenticated=False,
                retry_auth=False,
            )
        else:
            raise NarwalAuthError("Phone/email and password are required")

        result = data.get("result") or data.get("data") or {}
        token = result.get("token") or result.get("access_token")
        if not isinstance(token, str) or not token:
            raise NarwalAuthError("Login succeeded but no token was returned")
        self.access_token = token
        self.refresh_token = result.get("refresh_token") or result.get("refreshToken")
        self.user_uuid = result.get("uuid")
        return token

    async def login(self) -> str:
        """Authenticate using phone+password or email+password and store tokens."""
        async with self._auth_lock:
            return await self._login_unlocked()

    async def refresh_or_relogin(self, *, failed_token: str | None = None) -> str:
        """Attempt token refresh first; fall back to full login."""
        async with self._auth_lock:
            if failed_token is not None and self.access_token and self.access_token != failed_token:
                return self.access_token
            if self.refresh_token:
                try:
                    data = await self._request(
                        "POST",
                        PATH_TOKEN_REFRESH,
                        json_body={"refreshToken": self.refresh_token},
                        authenticated=False,
                        retry_auth=False,
                    )
                    result = data.get("result") or data.get("data") or {}
                    token = (
                        result.get("token")
                        or result.get("accessToken")
                        or result.get("access_token")
                    )
                    if isinstance(token, str) and token:
                        self.access_token = token
                        new_rt = result.get("refreshToken") or result.get("refresh_token")
                        if isinstance(new_rt, str) and new_rt:
                            self.refresh_token = new_rt
                        return token
                except NarwalError as err:
                    _LOGGER.debug("Token refresh failed, falling back to full login: %s", err)
            return await self._login_unlocked()

    async def get_devices(self) -> list[NarwalDevice]:
        """Fetch and merge bound devices from Narwal cloud and legacy /robot/ metadata."""
        data = await self._request("GET", PATH_DEVICE_LIST)
        result = data.get("result") or {}
        device_infos = result.get("deviceInfoList") or []
        bindings = {
            b.get("deviceId"): b
            for b in (result.get("userBindingInfoList") or [])
            if isinstance(b, dict) and b.get("deviceId")
        }
        products = {
            p.get("productId"): p
            for p in (result.get("productInfoList") or [])
            if isinstance(p, dict) and p.get("productId")
        }

        legacy_by_device: dict[str, dict[str, Any]] = {}
        try:
            legacy_list = await self.get_legacy_robot_list()
            for item in legacy_list:
                did = str(item.get("device_id") or item.get("machine_id") or "")
                if did:
                    legacy_by_device[did] = item
        except NarwalError as err:
            _LOGGER.debug("Legacy /robot/ list lookup skipped: %s", err)

        devices: list[NarwalDevice] = []
        for item in device_infos:
            if not isinstance(item, dict):
                continue
            device_id = str(item.get("deviceId") or item.get("device_id") or "")
            if not device_id:
                continue
            merged: dict[str, Any] = {}
            if device_id in bindings:
                merged.update(bindings[device_id])
            product_id = str(item.get("productId") or item.get("product_id") or "")
            if product_id in products:
                merged.update(products[product_id])
            merged.update(item)

            legacy = legacy_by_device.get(device_id)
            if legacy is None:
                try:
                    legacy = (
                        await self.get_legacy_robot_info(device_id, product_id=product_id) or None
                    )
                except NarwalError as err:
                    _LOGGER.debug("Legacy /robot/info/ lookup skipped for %s: %s", device_id, err)

            if legacy:
                merged["legacy_info"] = legacy

            robot_id = str(
                (legacy or {}).get("robot_id")
                or (legacy or {}).get("robot_uuid")
                or merged.get("robot_id")
                or merged.get("robot_uuid")
                or merged.get("robotUuid")
                or merged.get("robotId")
                or device_id
            )
            name = str(
                (legacy or {}).get("robot_name")
                or merged.get("deviceName")
                or merged.get("robot_name")
                or merged.get("robotName")
                or merged.get("nickName")
                or merged.get("productName")
                or "Narwal Robot"
            )
            model = str(
                (legacy or {}).get("robot_model")
                or merged.get("robot_model")
                or merged.get("productModel")
                or merged.get("model")
                or "J1"
            )
            fw = str(
                (legacy or {}).get("firmware_version")
                or merged.get("firmware_version")
                or merged.get("firmwareVersion")
                or merged.get("version")
                or ""
            )
            inner_fw = str(
                (legacy or {}).get("inner_firmware_version")
                or merged.get("inner_firmware_version")
                or merged.get("innerFirmwareVersion")
                or ""
            )
            sn = str(
                (legacy or {}).get("sn_number")
                or merged.get("sn_number")
                or merged.get("snNumber")
                or merged.get("sn")
                or ""
            )

            devices.append(
                NarwalDevice(
                    device_id=device_id,
                    robot_id=robot_id,
                    name=name,
                    model=model,
                    product_id=product_id,
                    firmware_version=fw,
                    inner_firmware_version=inner_fw,
                    sn_number=sn,
                    raw=merged,
                )
            )
        return devices

    async def get_legacy_robot_list(self) -> list[dict[str, Any]]:
        """Query legacy /robot/ endpoint for J1/J2 robot_id and firmware metadata."""
        data = await self._request("GET", PATH_ROBOT_LIST)
        res = data.get("result") or data.get("data")
        if isinstance(res, list):
            return [x for x in res if isinstance(x, dict)]
        return []

    async def get_legacy_robot_info(
        self, machine_id: str, *, product_id: str = ""
    ) -> dict[str, Any]:
        """Query legacy /robot/info/ metadata for a single J1/J2 device."""
        params: dict[str, Any] = {"machine_id": machine_id}
        if product_id:
            params["product_id"] = product_id
        data = await self._request("GET", PATH_ROBOT_INFO, params=params)
        res = data.get("result") or data.get("data")
        return res if isinstance(res, dict) else {}

    async def get_websocket_url(
        self,
        robot_id: str,
        robot_version: str = "",
        app_version: str | None = None,
    ) -> str:
        """Query /robot/version_checking/ to retrieve the J1 WebSocket URL."""
        params = {
            "robot_id": robot_id,
            "robot_version": normalize_robot_version(robot_version),
            "app_version": app_version or self.app_version,
        }
        data = await self._request(
            "GET",
            PATH_VERSION_CHECK,
            params=params,
            allow_error_response=True,
        )
        result = data.get("result") or data.get("data") or {}
        ws_url = result.get("websocket_url") if isinstance(result, dict) else None
        if isinstance(ws_url, str) and ws_url:
            return ws_url
        err_code = data.get("err_code") or data.get("code") or data.get("status")
        msg = str(data.get("msg") or data.get("message") or "")
        raise NarwalError(f"No websocket_url returned by {PATH_VERSION_CHECK} ({err_code}): {msg}")

    async def get_clean_schemes(
        self,
        robot_id: str,
        scheme_type: int | None = None,
    ) -> list[NarwalCleanScheme]:
        """Fetch saved cleaning plans for a J1 robot from /robot/scheme."""
        params: dict[str, Any] = {"robot_id": robot_id}
        if scheme_type is not None:
            params["scheme_type"] = scheme_type
        data = await self._request("GET", PATH_ROBOT_SCHEME, params=params)
        result = data.get("result") or data.get("data") or {}
        schemes: list[NarwalCleanScheme] = []
        raw_lists: list[tuple[int, list[Any]]] = []
        if isinstance(result, dict):
            if isinstance(result.get("sweep_scheme"), list):
                raw_lists.append((CLEAN_MODE_SWEEP, result["sweep_scheme"]))
            if isinstance(result.get("mop_scheme"), list):
                raw_lists.append((CLEAN_MODE_MOP, result["mop_scheme"]))
        elif isinstance(result, list):
            raw_lists.append((scheme_type or 0, result))

        for default_mode, items in raw_lists:
            for item in items:
                if not isinstance(item, dict):
                    continue
                schemes.append(
                    NarwalCleanScheme(
                        scheme_id=str(item.get("scheme_id") or ""),
                        name=str(item.get("scheme_name") or "Default Plan"),
                        clean_mode=int(
                            item["clean_model"]
                            if item.get("clean_model") is not None
                            else default_mode
                        ),
                        clean_order=parse_int_csv(item.get("scheme_detail")),
                        humidity=parse_int_csv(item.get("humidity")),
                        is_default=bool(item.get("is_default")),
                        is_current=bool(item.get("is_current_scheme")),
                        raw=item,
                    )
                )
        return schemes

    async def get_map_info(self, robot_id: str) -> dict[str, Any]:
        """Fetch J1 map metadata from /robot/pita/map."""
        data = await self._request("GET", PATH_ROBOT_MAP, params={"robot_id": robot_id})
        res = data.get("result") or data.get("data")
        return res if isinstance(res, dict) else {}
