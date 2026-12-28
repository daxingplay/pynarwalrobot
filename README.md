# pynarwalrobot

Async Python client library for controlling **Narwal (云鲸)** robot vacuums via Narwal's cloud REST API and encrypted J1 WebSocket protocol.

Designed primarily to power the [home-assistant-narwal-robot](https://github.com/daxingplay/home-assistant-narwal-robot) Home Assistant integration.

## Supported Devices

- **Narwal J1** (CN mainland cloud `cn-app.narwaltech.com` + AES-128-ECB encrypted WebSocket `ws.zhinengtuodi.com`)

## Installation

```bash
pip install pynarwalrobot
```

## Quick Start

```python
import asyncio
import aiohttp
from pynarwalrobot import NarwalCloudClient, NarwalJ1WebSocketClient


async def main() -> None:
    async with aiohttp.ClientSession() as session:
        cloud = NarwalCloudClient(
            session,
            region="cn",
            area_code="86",
            mobile="13800000000",
            password="your-password",
        )
        await cloud.login()
        devices = await cloud.get_devices()
        device = devices[0]

        ws = NarwalJ1WebSocketClient(session, cloud, device)
        try:
            await ws.connect()
            state = await ws.poll_status()
            print(state.status_name, state.battery_per, state.clean_mode_name)
        finally:
            await ws.disconnect()


asyncio.run(main())
```

## Development

```bash
poetry install
poetry run pytest --cov
```

## Publishing to PyPI

Releases are published automatically via GitHub Actions using **PyPI Trusted Publishing (OIDC)** in `.github/workflows/publish.yaml`:

1. Configure a Trusted Publisher on PyPI for project `pynarwalrobot`:
   - Owner: `daxingplay`
   - Repository: `pynarwalrobot`
   - Workflow: `publish.yaml`
   - Environment: `pypi`
2. Bump `version` in `pyproject.toml`, push to `main`, and publish a GitHub Release with tag `v<version>` (e.g., `v0.1.0`).
