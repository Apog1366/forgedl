"""Stage 2 tests: read-only API endpoints under /api/v1/."""

import asyncio
import socket

from aiohttp import ClientSession, web

from forgedl.web.app import create_web_app
from forgedl.web.routes import register_api_routes


class _StubService:
    """Stub DownloadService for read-only endpoint tests."""

    def list_downloads(self, params: dict) -> dict:
        return {"downloads": [{"id": 1, "url": "http://x/y"}]}

    def get_download(self, params: dict) -> dict:
        return {"download": {"id": params.get("download_id")}}

    def health(self, params: dict) -> dict:
        return {"running": True, "pid": 1, "lock_fd": False, "active_downloads": 0}

    def get_config(self, params: dict) -> dict:
        return {"config": {"chunk_size": 1}}

    def set_config(self, params: dict) -> dict:
        return {"status": "updated", "config": params}

    async def get_snapshot_async(self) -> dict:
        return {"downloads": [], "active": {}, "timestamp": 0.0, "dirty_downloads": {}}


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


async def _probe(app: web.Application, port: int, path: str, method: str = "GET", **kwargs):
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner=runner, host="127.0.0.1", port=port)
    await site.start()
    try:
        async with ClientSession() as session:
            async with getattr(session, method.lower())(f"http://127.0.0.1:{port}{path}", **kwargs) as resp:
                return resp.status, await resp.json()
    finally:
        await runner.cleanup()


def test_readonly_endpoints():
    app = create_web_app()
    register_api_routes(app, _StubService())
    port = _free_port()

    async def scenario():
        status, body = await _probe(app, port, "/api/v1/downloads")
        assert status == 200
        assert body["downloads"][0]["id"] == 1
        status, body = await _probe(app, port, "/api/v1/downloads/5")
        assert status == 200 and body["download"]["id"] == "5"
        status, body = await _probe(app, port, "/api/v1/system/status")
        assert status == 200 and body["running"] is True
        status, body = await _probe(app, port, "/api/v1/system/statistics")
        assert status == 200 and "downloads" in body
        status, body = await _probe(app, port, "/api/v1/settings")
        assert status == 200 and body["config"]["chunk_size"] == 1
        status, body = await _probe(app, port, "/api/v1/settings", method="PUT", json={"chunk_size": 2})
        assert status == 200 and body["status"] == "updated"

    asyncio.run(scenario())
