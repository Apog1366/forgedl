"""Stage 1 tests: web server integration into the service lifecycle."""

import asyncio
import socket

from aiohttp import ClientSession, web

from forgedl.service.__main__ import run_service
from forgedl.service.lifecycle import ServiceLifecycle
from forgedl.web.app import create_web_app, resolve_web_host_port


class _StubWebService:
    """Minimal stand-in for DownloadService used by run_service."""

    _telemetry_collector = None

    def set_ipc_server(self, ipc_server) -> None:
        pass

    def set_state_provider(self, provider) -> None:
        pass

    def get_snapshot(self, client_id: int = 0) -> dict:
        return {"downloads": [], "active": {}, "timestamp": 0.0, "dirty_downloads": {}}

    async def shutdown(self) -> None:
        pass


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_resolve_web_host_port_defaults(monkeypatch):
    monkeypatch.delenv("FORGEDL_WEB_HOST", raising=False)
    monkeypatch.delenv("FORGEDL_WEB_PORT", raising=False)
    host, port = resolve_web_host_port()
    assert host == "127.0.0.1"
    assert port == 8090


def test_resolve_web_host_port_env(monkeypatch):
    monkeypatch.setenv("FORGEDL_WEB_HOST", "localhost")
    monkeypatch.setenv("FORGEDL_WEB_PORT", "9999")
    host, port = resolve_web_host_port()
    assert host == "localhost"
    assert port == 9999


async def _probe_healthz(port: int) -> dict:
    async with ClientSession() as session:
        async with session.get(f"http://127.0.0.1:{port}/healthz") as resp:
            assert resp.status == 200
            return await resp.json()


def test_create_web_app_healthz():
    app = create_web_app()
    port = _free_port()

    async def scenario():
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner=runner, host="127.0.0.1", port=port)
        await site.start()
        try:
            return await _probe_healthz(port)
        finally:
            await runner.cleanup()

    result = asyncio.run(scenario())
    assert result == {"status": "ok"}


def test_run_service_starts_web_server(tmp_path):
    """run_service must start the aiohttp web server alongside IPC/telemetry."""
    lifecycle = ServiceLifecycle(str(tmp_path))
    stub = _StubWebService()
    port = _free_port()
    ev = asyncio.Event()

    async def scenario():
        task = asyncio.create_task(
            run_service(lifecycle, stub, ev, web_host="127.0.0.1", web_port=port)
        )
        # Wait for the web server to come up, then query /healthz.
        result = None
        for _ in range(50):
            await asyncio.sleep(0.1)
            try:
                result = await _probe_healthz(port)
                break
            except Exception:
                continue
        assert result is not None and result == {"status": "ok"}
        ev.set()
        await asyncio.wait_for(task, timeout=5.0)

    asyncio.run(scenario())
