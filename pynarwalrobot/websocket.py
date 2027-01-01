"""Async encrypted WebSocket client for Narwal J1 robots."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import Callable
from typing import Any, cast

import aiohttp

from .cloud import NarwalCloudClient
from .const import (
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
    WS_PROTOCOL_VERSION,
)
from .crypto import aes_ecb_decode_json, aes_ecb_encode
from .exceptions import (
    NarwalAuthError,
    NarwalCommandError,
    NarwalConnectionError,
    NarwalError,
)
from .models import NarwalDevice, NarwalRobotState

_LOGGER = logging.getLogger(__name__)


class NarwalJ1WebSocketClient:
    """Async AES-128-ECB encrypted WebSocket client for Narwal J1."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        cloud: NarwalCloudClient,
        device: NarwalDevice,
        *,
        on_state: Callable[[NarwalRobotState], None] | None = None,
        on_message: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._session = session
        self._cloud = cloud
        self.device = device
        self._on_state = on_state
        self._on_message = on_message
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._ws_url: str | None = None
        self._recv_task: asyncio.Task[None] | None = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._pending_services: dict[str, str] = {}
        self._connect_lock = asyncio.Lock()
        self.latest_state: NarwalRobotState | None = None
        self._state_seq = 0

    @property
    def connected(self) -> bool:
        """Return True when the underlying WebSocket and receive loop are active."""
        return (
            self._ws is not None
            and not self._ws.closed
            and self._recv_task is not None
            and not self._recv_task.done()
        )

    def _build_auth_header(self) -> str:
        if not self._cloud.access_token:
            raise NarwalAuthError("Missing access_token for WebSocket handshake")
        auth_obj = {
            "machine_id": self.device.device_id,
            "token": self._cloud.access_token,
            "version": WS_PROTOCOL_VERSION,
        }
        return aes_ecb_encode(json.dumps(auth_obj, separators=(",", ":")))

    def build_command_payload(
        self,
        service: str,
        params: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> tuple[str, str]:
        """Build (request_id, encrypted_payload) for a J1 WebSocket command."""
        req_id = request_id or str(uuid.uuid4())
        envelope = {
            "request_id": req_id,
            "machine_id": self.device.device_id,
            "service": service,
            "params": params if params is not None else {},
        }
        encoded = aes_ecb_encode(json.dumps(envelope, separators=(",", ":")))
        return req_id, encoded

    async def _ws_connect_once(
        self, url: str, ws_timeout: aiohttp.ClientWSTimeout | float
    ) -> aiohttp.ClientWebSocketResponse:
        """Perform a single WebSocket handshake attempt."""
        headers = {"APP-AUTH": self._build_auth_header()}
        ws = await self._session.ws_connect(
            url,
            headers=headers,
            heartbeat=30.0,
            timeout=ws_timeout,  # type: ignore[arg-type]
        )
        return cast(aiohttp.ClientWebSocketResponse, ws)

    async def _ws_connect_wrapped(
        self, url: str, ws_timeout: aiohttp.ClientWSTimeout | float
    ) -> aiohttp.ClientWebSocketResponse:
        """Perform a WebSocket handshake attempt, wrapping aiohttp/timeout errors."""
        try:
            return await self._ws_connect_once(url, ws_timeout)
        except aiohttp.ClientResponseError as err:
            self._ws_url = None
            if err.status in (401, 403):
                raise NarwalAuthError(f"WebSocket authentication failed: {err}") from err
            raise NarwalConnectionError(f"WebSocket handshake failed: {err}") from err
        except (aiohttp.ClientError, TimeoutError, asyncio.TimeoutError) as err:
            self._ws_url = None
            raise NarwalConnectionError(f"WebSocket connection failed: {err}") from err

    async def connect(self, *, refresh_url: bool = False) -> None:
        """Connect to the J1 WebSocket server with an encrypted APP-AUTH header."""
        async with self._connect_lock:
            if self.connected and not refresh_url:
                return
            await self._close_ws()
            if not self._cloud.access_token:
                await self._cloud.login()
            fetched_url = refresh_url or not self._ws_url
            if fetched_url:
                self._ws_url = await self._cloud.get_websocket_url(
                    self.device.robot_id,
                    self.device.version_for_check,
                )
            ws_timeout: Any = (
                aiohttp.ClientWSTimeout(ws_close=10.0)
                if hasattr(aiohttp, "ClientWSTimeout")
                else 10.0
            )
            assert self._ws_url is not None
            try:
                self._ws = await self._ws_connect_once(self._ws_url, ws_timeout)
            except aiohttp.ClientResponseError as err:
                if err.status in (401, 403):
                    await self._cloud.refresh_or_relogin(failed_token=self._cloud.access_token)
                    if not fetched_url:
                        self._ws_url = await self._cloud.get_websocket_url(
                            self.device.robot_id,
                            self.device.version_for_check,
                        )
                    assert self._ws_url is not None
                    self._ws = await self._ws_connect_wrapped(self._ws_url, ws_timeout)
                elif not fetched_url:
                    self._ws_url = await self._cloud.get_websocket_url(
                        self.device.robot_id,
                        self.device.version_for_check,
                    )
                    assert self._ws_url is not None
                    self._ws = await self._ws_connect_wrapped(self._ws_url, ws_timeout)
                else:
                    self._ws_url = None
                    raise NarwalConnectionError(f"WebSocket handshake failed: {err}") from err
            except (aiohttp.ClientError, TimeoutError, asyncio.TimeoutError) as err:
                if not fetched_url:
                    self._ws_url = await self._cloud.get_websocket_url(
                        self.device.robot_id,
                        self.device.version_for_check,
                    )
                    assert self._ws_url is not None
                    self._ws = await self._ws_connect_wrapped(self._ws_url, ws_timeout)
                else:
                    self._ws_url = None
                    raise NarwalConnectionError(f"WebSocket connection failed: {err}") from err

            self._recv_task = asyncio.create_task(self._receive_loop())
            _LOGGER.debug("Connected to Narwal J1 WebSocket: %s", self._ws_url)

    async def _close_ws(self) -> None:
        if self._recv_task is not None:
            self._recv_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._recv_task
            self._recv_task = None
        if self._ws is not None:
            if not self._ws.closed:
                await self._ws.close()
            self._ws = None
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(NarwalConnectionError("WebSocket closed"))
        self._pending.clear()
        self._pending_services.clear()

    async def disconnect(self) -> None:
        """Close the WebSocket connection cleanly."""
        async with self._connect_lock:
            await self._close_ws()
            self._ws_url = None

    async def _receive_loop(self) -> None:
        ws = self._ws
        assert ws is not None
        try:
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    self._handle_raw_text(msg.data)
                elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED):
                    break
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    _LOGGER.warning("Narwal J1 WebSocket error: %s", ws.exception())
                    break
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Narwal J1 WebSocket receive loop ended: %s", err)
        finally:
            if not ws.closed:
                try:
                    await ws.close()
                except Exception as close_err:  # noqa: BLE001
                    _LOGGER.debug("Error closing WebSocket after receive loop: %s", close_err)
            if self._ws is ws:
                self._ws = None
                self._ws_url = None
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(NarwalConnectionError("WebSocket disconnected"))
            self._pending.clear()
            self._pending_services.clear()

    def _handle_raw_text(self, text: str) -> None:
        try:
            payload = aes_ecb_decode_json(text)
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Failed to decrypt WebSocket message: %s", err)
            return

        machine_id = payload.get("machine_id")
        if machine_id and machine_id != self.device.device_id:
            return

        service = payload.get("service")
        result = payload.get("result")
        request_id = payload.get("request_id")
        code = payload.get("code")
        is_solicited = isinstance(request_id, str) and request_id in self._pending
        effective_service = service
        if is_solicited and not effective_service:
            assert isinstance(request_id, str)
            effective_service = self._pending_services.get(request_id)
        is_ok = code is None or code == 0

        if (
            is_ok
            and effective_service in (SVC_INFO_ALL, SVC_INFO_PUSH)
            and isinstance(result, dict)
        ):
            if effective_service == SVC_INFO_PUSH and self.latest_state is not None:
                merged_result = {**self.latest_state.raw, **result}
            else:
                merged_result = result
            try:
                state = NarwalRobotState.from_payload(merged_result)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Failed to parse Narwal robot state payload: %s", err)
            else:
                self.latest_state = state
                self._state_seq += 1
                if self._on_state is not None and not is_solicited:
                    try:
                        self._on_state(state)
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.warning("Error in on_state callback: %s", err)

        if self._on_message is not None:
            try:
                self._on_message(payload)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Error in on_message callback: %s", err)

        if is_solicited:
            assert isinstance(request_id, str)
            self._pending_services.pop(request_id, None)
            fut = self._pending.pop(request_id)
            if not fut.done():
                fut.set_result(payload)

    async def send_command(
        self,
        service: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        """Send an encrypted command over WebSocket and await its correlated response."""
        if not self.connected:
            await self.connect()
        assert self._ws is not None

        req_id, encoded = self.build_command_payload(service, params)
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        self._pending_services[req_id] = service

        try:
            await self._ws.send_str(encoded)
            response = await asyncio.wait_for(fut, timeout=timeout)
        except (TimeoutError, asyncio.TimeoutError) as err:
            raise NarwalCommandError(f"Command {service} timed out after {timeout}s") from err
        except (aiohttp.ClientError, NarwalConnectionError) as err:
            raise NarwalConnectionError(f"Failed to send {service}: {err}") from err
        finally:
            self._pending.pop(req_id, None)
            self._pending_services.pop(req_id, None)

        code = response.get("code")
        if code is not None and code != 0:
            raise NarwalCommandError(f"Command {service} failed with code={code}: {response}")
        return response

    async def poll_status(self, *, timeout: float = 15.0) -> NarwalRobotState:
        """Request full J1 robot status via /pita/info/all."""
        seq_before = self._state_seq
        resp = await self.send_command(SVC_INFO_ALL, {}, timeout=timeout)
        if self._state_seq > seq_before and self.latest_state is not None:
            return self.latest_state
        result = resp.get("result")
        if isinstance(result, dict):
            state = NarwalRobotState.from_payload(result)
            self.latest_state = state
            self._state_seq += 1
            return state
        if self.latest_state is not None:
            return self.latest_state
        raise NarwalCommandError(f"Unexpected /pita/info/all response: {resp}")

    async def start_clean(
        self,
        *,
        clean_order: list[int] | None = None,
        floor_type: list[int] | None = None,
        quick: bool = False,
    ) -> dict[str, Any]:
        """Start J1 planned clean (cmd=3) or quick clean (cmd=5)."""
        order = list(clean_order) if clean_order is not None else None
        humidity = list(floor_type) if floor_type is not None else None
        scheme_mode = self.latest_state.scheme_clean_mode if self.latest_state else None

        if order is None and not quick:
            try:
                all_schemes = await self._cloud.get_clean_schemes(self.device.robot_id)
                candidates = (
                    [s for s in all_schemes if s.clean_mode == scheme_mode]
                    if scheme_mode is not None
                    else all_schemes
                )
                selected = next((s for s in candidates if s.is_current and s.clean_order), None)
                if selected is None:
                    selected = next((s for s in candidates if s.is_default and s.clean_order), None)
                if selected is None:
                    selected = next((s for s in candidates if s.clean_order), None)
                if selected is not None:
                    order = list(selected.clean_order)
                    if humidity is None and selected.clean_mode == CLEAN_MODE_MOP:
                        humidity = (
                            list(selected.humidity) if selected.humidity else [0] * len(order)
                        )
            except NarwalError as err:
                _LOGGER.debug("Could not load schemes before start_clean: %s", err)

            if order is None and self.latest_state and self.latest_state.clean_order:
                order = list(self.latest_state.clean_order)
                if (
                    humidity is None
                    and self.latest_state.scheme_clean_mode == CLEAN_MODE_MOP
                    and self.latest_state.humidity
                ):
                    humidity = list(self.latest_state.humidity)

        if humidity is None and order and scheme_mode == CLEAN_MODE_MOP:
            humidity = [0] * len(order)

        params: dict[str, Any] = {
            "cmd": CMD_START_QUICK_CLEAN if quick else CMD_PAUSE_RESUME_OR_START_PLAN,
            "clean_order": order if order is not None else [],
            "floor_type": humidity if humidity is not None else [],
        }
        return await self.send_command(SVC_COMMAND, params)

    async def pause_or_resume(self) -> dict[str, Any]:
        """Toggle pause/resume on the J1 (cmd=3)."""
        return await self.send_command(SVC_COMMAND, {"cmd": CMD_PAUSE_RESUME_OR_START_PLAN})

    async def stop_clean(self) -> dict[str, Any]:
        """Force-stop/cancel the active task on the J1 (cmd=4)."""
        return await self.send_command(SVC_COMMAND, {"cmd": CMD_FORCE_STOP})

    async def return_to_base(self) -> dict[str, Any]:
        """Recall the J1 back to the base station (cmd=1)."""
        return await self.send_command(SVC_COMMAND, {"cmd": CMD_RETURN_BASE})

    async def wash_mop(self) -> dict[str, Any]:
        """Start or stop mop washing on the J1 (cmd=10)."""
        return await self.send_command(SVC_COMMAND, {"cmd": CMD_WASH_MOP})

    async def build_map(self) -> dict[str, Any]:
        """Start map building on the J1 (cmd=2)."""
        return await self.send_command(SVC_COMMAND, {"cmd": CMD_BUILD_MAP})

    async def locate(self) -> dict[str, Any]:
        """Trigger robot location chime (/pita/other/pos_info)."""
        return await self.send_command(SVC_LOCATE, {})

    async def reboot(self) -> dict[str, Any]:
        """Reboot the J1 robot (/pita/other/reboot)."""
        return await self.send_command(SVC_REBOOT, {})

    async def set_volume(self, volume_mode: int) -> dict[str, Any]:
        """Set J1 voice volume mode (/pita/info/volume/set)."""
        return await self.send_command(SVC_SET_VOLUME, {"volume_mode": int(volume_mode)})

    async def set_language(self, language_type: int) -> dict[str, Any]:
        """Set J1 voice language (/pita/info/language/set)."""
        return await self.send_command(SVC_SET_LANGUAGE, {"language_type": int(language_type)})
