#!/usr/bin/env python3
"""Standalone CLI to verify Narwal J1 CN cloud login, device discovery, and WebSocket commands."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import pathlib

import aiohttp

from pynarwalrobot import NarwalCloudClient, NarwalJ1WebSocketClient

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load_dotenv(env_file: pathlib.Path | None = None) -> None:
    """Load KEY=VALUE pairs from .env into os.environ without overwriting existing vars."""
    path = env_file or (ROOT / ".env")
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


async def main() -> int:
    parser = argparse.ArgumentParser(description="Test Narwal J1 CN Cloud + WebSocket client")
    parser.add_argument("--env-file", type=pathlib.Path, help="Optional path to .env file")
    parser.add_argument("--region", default="cn", help="Narwal cloud region (default: cn)")
    parser.add_argument("--area-code", default="86", help="Phone country code (default: 86)")
    parser.add_argument("--mobile", help="Phone number (or set NARWAL_MOBILE)")
    parser.add_argument("--email", help="Email address (or set NARWAL_EMAIL)")
    parser.add_argument("--password", help="Account password (or set NARWAL_PASSWORD)")
    parser.add_argument(
        "--action",
        default="status",
        choices=["status", "schemes", "start", "pause", "stop", "dock", "wash", "locate"],
        help="Action to perform (default: status)",
    )
    parser.add_argument("--rooms", help="Comma-separated room IDs for --action start")
    parser.add_argument("--humidity", help="Comma-separated humidity values for mopping")
    parser.add_argument("--quick", action="store_true", help="Use quick clean (cmd=5)")
    args = parser.parse_args()

    _load_dotenv(args.env_file)
    mobile = args.mobile or os.environ.get("NARWAL_MOBILE")
    email = args.email or os.environ.get("NARWAL_EMAIL")
    password = args.password or os.environ.get("NARWAL_PASSWORD")

    if not mobile and not email:
        mobile = input("Narwal CN phone number: ").strip()
    if not password:
        password = getpass.getpass("Narwal password: ")

    async with aiohttp.ClientSession() as session:
        cloud = NarwalCloudClient(
            session,
            region=args.region,
            mobile=mobile,
            area_code=args.area_code,
            email=email,
            password=password,
        )
        print("1. Logging in to", cloud.base_url, "...")
        await cloud.login()
        print("   Login succeeded!")

        print("2. Fetching bound devices...")
        devices = await cloud.get_devices()
        if not devices:
            print("   No devices found on this account.")
            return 1
        for i, d in enumerate(devices):
            print(
                f"   [{i}] name={d.name!r} model={d.model!r} device_id={d.device_id} "
                f"robot_id={d.robot_id} fw={d.firmware_version!r} "
                f"inner_fw={d.inner_firmware_version!r}"
            )
        device = devices[0]

        if args.action == "schemes":
            schemes = await cloud.get_clean_schemes(device.robot_id)
            print("Saved schemes:")
            for s in schemes:
                print(
                    f"   id={s.scheme_id} name={s.name!r} mode={s.clean_mode} "
                    f"order={s.clean_order} humidity={s.humidity} "
                    f"current={s.is_current} default={s.is_default}"
                )
            return 0

        print("3. Fetching J1 WebSocket URL...")
        ws_url = await cloud.get_websocket_url(device.robot_id, device.version_for_check)
        print("   websocket_url =", ws_url)

        ws = NarwalJ1WebSocketClient(session, cloud, device)
        try:
            print("4. Connecting encrypted WebSocket...")
            await ws.connect()
            print("   Connected!")

            if args.action == "status":
                state = await ws.poll_status()
                print("5. Live J1 Status:")
                print(
                    json.dumps(
                        {
                            "status": state.status_name,
                            "robot_status": state.robot_status,
                            "battery_per": state.battery_per,
                            "charge_status": state.charge_status,
                            "station_contact": state.station_contact,
                            "clean_mode": state.clean_mode,
                            "clean_mode_name": state.clean_mode_name,
                            "error": state.error_name,
                            "error_code": state.error_code,
                            "working_progress": state.working_progress,
                            "cleaned_area": state.cleaned_area,
                            "duration": state.duration,
                            "dust_box": state.dust_box,
                            "clean_bucket": state.clean_bucket,
                            "slop_bucket": state.slop_bucket,
                            "volume": state.volume,
                            "language": state.language,
                            "clean_order": state.clean_order,
                            "humidity": state.humidity,
                        },
                        indent=2,
                        ensure_ascii=False,
                    )
                )
            elif args.action == "start":
                rooms = [int(x) for x in args.rooms.split(",") if x.strip()] if args.rooms else None
                hum = (
                    [int(x) for x in args.humidity.split(",") if x.strip()]
                    if args.humidity
                    else None
                )
                resp = await ws.start_clean(clean_order=rooms, floor_type=hum, quick=args.quick)
                print("Start response:", json.dumps(resp, ensure_ascii=False))
            elif args.action == "pause":
                print(
                    "Pause/Resume response:",
                    json.dumps(await ws.pause_or_resume(), ensure_ascii=False),
                )
            elif args.action == "stop":
                print("Stop response:", json.dumps(await ws.stop_clean(), ensure_ascii=False))
            elif args.action == "dock":
                print("Dock response:", json.dumps(await ws.return_to_base(), ensure_ascii=False))
            elif args.action == "wash":
                print("Wash mop response:", json.dumps(await ws.wash_mop(), ensure_ascii=False))
            elif args.action == "locate":
                print("Locate response:", json.dumps(await ws.locate(), ensure_ascii=False))
        finally:
            await ws.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
