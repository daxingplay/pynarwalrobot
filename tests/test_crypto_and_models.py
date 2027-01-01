"""Unit tests for pynarwalrobot crypto helpers and data models."""

from __future__ import annotations

import json

import pytest

from pynarwalrobot import (
    CLEAN_MODE_MOP,
    CLEAN_MODE_SWEEP,
    NarwalDevice,
    NarwalError,
    NarwalRobotState,
    aes_ecb_decode,
    aes_ecb_decode_json,
    aes_ecb_encode,
    normalize_robot_version,
)
from pynarwalrobot.models import parse_int_csv


def test_aes_ecb_roundtrip():
    samples = [
        "",
        '{"machine_id":"dev123","token":"tok456","version":"Av2"}',
        "0123456789abcdef",  # exact 16-byte multiple
        '{"request_id":"req-1","service":"/pita/info/all","params":{}}',
        '{"name":"云鲸机器人"}',
    ]
    for sample in samples:
        encoded = aes_ecb_encode(sample)
        assert aes_ecb_decode(encoded) == sample


def test_aes_ecb_decode_json_and_errors():
    payload = {"request_id": "abc", "service": "/pita/info/all", "code": 0}
    encoded = aes_ecb_encode(json.dumps(payload, separators=(",", ":")))
    assert aes_ecb_decode_json(encoded) == payload

    # Interior NUL bytes should be preserved; only trailing zero padding is stripped
    with_interior_nul = aes_ecb_encode("a\x00b")
    assert aes_ecb_decode(with_interior_nul) == "a\x00b"

    # Invalid base64, invalid block length, invalid UTF-8, and invalid JSON raise NarwalError
    with pytest.raises(NarwalError):
        aes_ecb_decode("not-valid-base64!!!")

    with pytest.raises(NarwalError):
        aes_ecb_decode("YWJj")  # 3 bytes, not a multiple of 16

    list_encoded = aes_ecb_encode("[1, 2, 3]")
    with pytest.raises(NarwalError):
        aes_ecb_decode_json(list_encoded)

    not_json_encoded = aes_ecb_encode("not json at all")
    with pytest.raises(NarwalError):
        aes_ecb_decode_json(not_json_encoded)


def test_normalize_robot_version():
    assert normalize_robot_version("v4.2.0") == "4.2.0"
    assert normalize_robot_version("V1.2.3-beta") == "1.2.3"
    assert normalize_robot_version("4.2.0") == "4.2.0"
    assert normalize_robot_version("vcustom") == "custom"
    assert normalize_robot_version("") == "0.0.0"

    dev = NarwalDevice(
        device_id="11-04-fa-1f",
        robot_id="uuid-123",
        name="narwal",
        firmware_version="v4.2.0",
        inner_firmware_version="v01.02.03",
    )
    assert dev.version_for_check == "01.02.03"


def test_parse_int_csv():
    assert parse_int_csv("1,2, 3") == [1, 2, 3]
    assert parse_int_csv("[4, 5]") == [4, 5]
    assert parse_int_csv([{"room_id": 7}, {"room_id": 8}, "bad"]) == [7, 8]
    assert parse_int_csv("[invalid") == []
    assert parse_int_csv("1,bad,,2") == [1, 2]
    assert parse_int_csv("") == []
    assert parse_int_csv(None) == []


def test_robot_state_parsing():
    mop_state = NarwalRobotState.from_payload(
        {
            "robot_status": 300,
            "clean_mode": 3,
            "battery_per": 87,
            "charge_status": False,
            "station_contact": False,
            "working_progress": 42.5,
            "cleaned_area": 18.5,
            "duration": 620,
            "error_code": 0,
            "clean_order": [1, 2, 3],
            "humidity": [1, 1, 2],
            "volume": 2,
            "language": 0,
        }
    )
    assert mop_state.status_name == "mopping"
    assert mop_state.scheme_clean_mode == CLEAN_MODE_MOP
    assert mop_state.clean_mode_name == "mop"
    assert mop_state.error_name == "none"
    assert mop_state.battery_per == 87
    assert mop_state.working_progress == 42.5

    sweep_state = NarwalRobotState.from_payload({"robot_status": 300, "clean_mode": 2})
    assert sweep_state.status_name == "sweeping"
    assert sweep_state.scheme_clean_mode == CLEAN_MODE_SWEEP
    assert sweep_state.clean_mode_name == "sweep"

    generic_clean = NarwalRobotState.from_payload({"robot_status": 300})
    assert generic_clean.status_name == "cleaning"
    assert generic_clean.scheme_clean_mode is None
    assert generic_clean.clean_mode_name == "unknown"

    err_state = NarwalRobotState.from_payload({"robot_status": 100, "error_code": 3018})
    assert err_state.status_name == "idle"
    assert err_state.error_name == "clean_water_tank_check"

    # Malformed numeric fields should not raise ValueError/TypeError
    malformed = NarwalRobotState.from_payload(
        {
            "robot_status": "bad",
            "battery_per": "nan",
            "clean_mode": {"unexpected": True},
            "error_code": "oops",
            "working_progress": "fifty",
            "cleaned_area": True,
            "duration": "long",
            "volume": "loud",
        }
    )
    assert malformed.robot_status == 0
    assert malformed.battery_per is None
    assert malformed.clean_mode is None
    assert malformed.error_code == 0
    assert malformed.working_progress is None
    assert malformed.cleaned_area is None
    assert malformed.duration is None
    assert malformed.volume is None
