"""Stage 3 tests: download-management API endpoints (batch add documented as unsupported)."""

import asyncio
import socket
import threading

from aiohttp import ClientSession, web

from forgedl.web.app import create_web_app
from forgedl.web.routes import register_api_routes


class _StubService:
    def __init__(self):
        self.calls = []

    def add_download(self, params: dict) -> dict:
        self.calls.append(("add_download", params))
        return {"download_id": 1, "status": "queued"}

    def pause_download(self, params: dict) -> dict:
        self.calls.append(("pause_download", params))
        return {"status": "paused"}

    def resume_download(self, params: dict) -> dict:
        self.calls.append(("resume_download", params))
        return {"status": "resumed"}

    def cancel_download(self, params: dict) -> dict:
        self.calls.append(("cancel_download", params))
        return {"status": "cancelled"}

    def retry_download(self, params: dict) -> dict:
        self.calls.append(("retry_download", params))
        return {"status": "retry_requested"}

    def delete_history(self, params: dict) -> dict:
        self.calls.append(("delete_history", params))
        return {"deleted": [params["download_ids"][0]]}

    def verify_download(self, params: dict) -> dict:
        # Record the thread so we can prove blocking calls run off-loop.
        self.calls.append(("verify_download", params, threading.current_thread()))
        return {"download_id": params["download_id"], "verified": True}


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


def test_management_endpoints():
    service = _StubService()
    app = create_web_app()
    register_api_routes(app, service)

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()

    async def scenario():
        status, body = await _probe(app, port, "/api/v1/downloads", method="POST", params={"url": "http://x/y"})
        assert status == 200 and body["download_id"] == 1
        status, body = await _probe(app, port, "/api/v1/downloads/batch", method="POST")
        assert status == 501
        status, body = await _probe(app, port, "/api/v1/downloads/7/pause", method="POST")
        assert status == 200 and body["status"] == "paused"
        status, body = await _probe(app, port, "/api/v1/downloads/7/resume", method="POST")
        assert status == 200
        status, body = await _probe(app, port, "/api/v1/downloads/7/retry", method="POST")
        assert status == 200
        status, body = await _probe(app, port, "/api/v1/downloads/7/cancel", method="POST")
        assert status == 200
        status, body = await _probe(app, port, "/api/v1/downloads/7", method="DELETE")
        assert status == 200 and body["deleted"] == ["7"]
        status, body = await _probe(app, port, "/api/v1/downloads/7/verification")
        assert status == 200 and body["verified"] is True
        for call in service.calls:
            if call[0] == "verify_download":
                assert call[2] is not threading.main_thread()

    asyncio.run(scenario())


class _FailingCreateService:
    """Stub service whose add_download rejects the request."""

    def add_download(self, params: dict) -> dict:
        return {"error": {"code": 400, "message": "Invalid URL: only HTTP and HTTPS URLs are supported"}}


def test_create_download_maps_service_error_to_http_status():
    """A service error envelope from add_download must surface as an HTTP error status."""
    service = _FailingCreateService()
    app = create_web_app()
    register_api_routes(app, service)

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()

    async def scenario():
        status, body = await _probe(app, port, "/api/v1/downloads", method="POST", params={"url": "notaurl"})
        assert status == 400
        assert body["error"]["code"] == 400
        assert body["error"]["message"] == "Invalid URL: only HTTP and HTTPS URLs are supported"

        # Missing URL also yields HTTP 400.
        status, body = await _probe(app, port, "/api/v1/downloads", method="POST")
        assert status == 400
        assert body["error"]["message"] == "Missing URL"

    asyncio.run(scenario())


class _RecordingCreateService:
    """Stub service that records the params passed to add_download."""

    def __init__(self):
        self.params = None

    def add_download(self, params: dict) -> dict:
        self.params = params
        return {"download_id": 1, "status": "pending"}


def test_create_download_forwards_query_params():
    """Query params reach the service unchanged (including an explicit output_path)."""
    service = _RecordingCreateService()
    app = create_web_app()
    register_api_routes(app, service)

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()

    async def scenario():
        # No output_path: only the url param is forwarded.
        status, body = await _probe(app, port, "/api/v1/downloads", method="POST", params={"url": "http://x/y"})
        assert status == 200
        assert service.params == {"url": "http://x/y"}
        # With an explicit output_path: forwarded as well.
        status, body = await _probe(app, port, "/api/v1/downloads", method="POST", params={"url": "http://x/y", "output_path": "/tmp/o.bin"})
        assert status == 200
        assert service.params == {"url": "http://x/y", "output_path": "/tmp/o.bin"}

    asyncio.run(scenario())
