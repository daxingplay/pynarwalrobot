"""Data models for Narwal devices, cleaning schemes, and live robot status."""

from __future__ import annotations

import contextlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from .const import (
    CLEAN_MODE_MOP,
    CLEAN_MODE_NAMES,
    CLEAN_MODE_SWEEP,
    J1_ERROR_MAP,
    J1_STATUS_MAP,
    ROBOT_CLEAN_MODE_MOP,
    ROBOT_CLEAN_MODE_SWEEP,
)


def normalize_robot_version(version: str) -> str:
    """Normalize firmware version (e.g. 'v4.2.0' -> '4.2.0') for /robot/version_checking/."""
    if not version:
        return "0.0.0"
    cleaned = version.strip()
    match = re.match(r"^[vV]?(\d{1,2}\.\d{1,2}\.\d+)", cleaned)
    if match:
        return match.group(1)
    return cleaned.lstrip("vV") or "0.0.0"


def _safe_int(value: Any) -> int | None:
    """Coerce value to int, returning None for missing, bool, or non-numeric values."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_int_or(value: Any, default: int) -> int:
    """Coerce value to int, falling back to default on missing or invalid values."""
    parsed = _safe_int(value)
    return default if parsed is None else parsed


def _safe_float(value: Any) -> float | None:
    """Coerce value to float, returning None for missing, bool, or non-numeric values."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_int_csv(value: Any) -> list[int]:
    """Parse a comma-separated string, JSON array, or list of room/humidity ints."""
    if isinstance(value, list):
        result: list[int] = []
        for item in value:
            candidate = item["room_id"] if isinstance(item, dict) and "room_id" in item else item
            with contextlib.suppress(TypeError, ValueError):
                result.append(int(candidate))
        return result
    if isinstance(value, str) and value.strip():
        stripped = value.strip()
        if stripped.startswith("["):
            try:
                return parse_int_csv(json.loads(stripped))
            except ValueError:
                pass
        out: list[int] = []
        for part in stripped.split(","):
            part = part.strip()
            if part:
                with contextlib.suppress(ValueError):
                    out.append(int(part))
        return out
    return []


@dataclass
class NarwalDevice:
    """Discovered Narwal robot device metadata."""

    device_id: str  # machine_id used by WebSocket (e.g. 11-04-fa-1f)
    robot_id: str  # legacy robot_id used by /robot/version_checking/ and /robot/scheme
    name: str
    model: str = "J1"
    product_id: str = ""
    firmware_version: str = ""
    inner_firmware_version: str = ""
    sn_number: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def version_for_check(self) -> str:
        """Return normalized firmware version expected by /robot/version_checking/."""
        return normalize_robot_version(self.inner_firmware_version or self.firmware_version)


@dataclass
class NarwalCleanScheme:
    """Saved J1 cleaning plan/scheme from /robot/scheme."""

    scheme_id: str
    name: str
    clean_mode: int  # 0=sweep, 1=mop
    clean_order: list[int]
    humidity: list[int]
    is_default: bool = False
    is_current: bool = False
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class NarwalRobotState:
    """Normalized J1 status parsed from /pita/info/all and /pita/info."""

    robot_status: int = 0
    work_status: int | None = None
    battery_per: int | None = None
    charge_status: bool | None = None
    station_contact: bool | None = None
    clean_mode: int | None = None  # 2=sweep, 3=mop on live J1 (0/1 in /robot/scheme)
    robot_mode: str | None = None
    mode_strength: str | None = None
    working_progress: float | None = None
    cleaned_area: float | None = None
    duration: int | None = None
    task_name: str | None = None
    error_code: int = 0
    dust_box: int | None = None
    clean_bucket: int | None = None
    slop_bucket: int | None = None
    flume_status: int | None = None
    ovf_status: int | None = None
    volume: int | None = None
    language: int | None = None
    childlock: bool | None = None
    detergent: bool | None = None
    silent: bool | None = None
    clean_order: list[int] = field(default_factory=list)
    humidity: list[int] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def scheme_clean_mode(self) -> int | None:
        """Convert live J1 clean_mode (2=sweep, 3=mop) to /robot/scheme mode (0/1)."""
        if self.clean_mode in (CLEAN_MODE_SWEEP, ROBOT_CLEAN_MODE_SWEEP):
            return CLEAN_MODE_SWEEP
        if self.clean_mode in (CLEAN_MODE_MOP, ROBOT_CLEAN_MODE_MOP):
            return CLEAN_MODE_MOP
        return None

    @property
    def clean_mode_name(self) -> str:
        """Return human-readable clean mode ('sweep', 'mop', or 'unknown')."""
        if self.clean_mode is None:
            return "unknown"
        return CLEAN_MODE_NAMES.get(self.clean_mode, "unknown")

    @property
    def status_name(self) -> str:
        """Human-readable status name derived from J1 status codes."""
        code = self.robot_status
        if code in (300, 302):
            if self.scheme_clean_mode == CLEAN_MODE_SWEEP:
                return "sweeping"
            if self.scheme_clean_mode == CLEAN_MODE_MOP:
                return "mopping"
            return "cleaning"
        return J1_STATUS_MAP.get(code, f"unknown_{code}")

    @property
    def error_name(self) -> str:
        """Human-readable error name derived from J1 error codes."""
        return J1_ERROR_MAP.get(self.error_code, f"error_{self.error_code}")

    @classmethod
    def from_payload(cls, data: dict[str, Any]) -> NarwalRobotState:
        """Parse a /pita/info or /pita/info/all result dict."""
        return cls(
            robot_status=_safe_int_or(data.get("robot_status"), 0),
            work_status=_safe_int(data.get("work_status")),
            battery_per=_safe_int(data.get("battery_per")),
            charge_status=data.get("charge_status"),
            station_contact=data.get("station_contact"),
            clean_mode=_safe_int(data.get("clean_mode")),
            robot_mode=data.get("robot_mode"),
            mode_strength=data.get("mode_strength"),
            working_progress=_safe_float(data.get("working_progress")),
            cleaned_area=_safe_float(data.get("cleaned_area")),
            duration=_safe_int(data.get("duration")),
            task_name=data.get("task_name"),
            error_code=_safe_int_or(data.get("error_code"), 0),
            dust_box=_safe_int(data.get("dust_box")),
            clean_bucket=_safe_int(data.get("clean_bucket")),
            slop_bucket=_safe_int(data.get("slop_bucket")),
            flume_status=_safe_int(data.get("flume_status")),
            ovf_status=_safe_int(data.get("ovf_status")),
            volume=_safe_int(data.get("volume")),
            language=_safe_int(data.get("language")),
            childlock=data.get("childlock"),
            detergent=data.get("detergent"),
            silent=data.get("silent"),
            clean_order=parse_int_csv(data.get("clean_order")),
            humidity=parse_int_csv(data.get("humidity")),
            raw=dict(data),
        )
