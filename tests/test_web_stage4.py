"""Stage 4 tests: WebSocket /api/v1/ws with initial snapshot and event forwarding."""

import asyncio
import json
import socket

from aiohttp import ClientSession, web

from forgedl.web.app import create_web_app
from forgedl.web.routes import register_api_routes
from forgedl.web.ws import WebSocketHub, setup_web_socket_routes


class _StubService:
    async def get_snapshot_async(self) -> dict:
        return {"downloads": [], "active": {}, "timestamp": 0.0, "dirty_downloads": {}}


class _StubIPCServer:
    def __init__(self):
        self.events = []

    async def broadcast_event(self, event: dict) -> None:
        self.events.append(event)


def test_websocket_endpoint():
    service = _StubService()
    ipc_server = _StubIPCServer()
    hub = WebSocketHub()
    app = create_web_app()
    register_api_routes(app, service)
    setup_web_socket_routes(app, service, ipc_server, hub)

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()

    async def scenario():
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner=runner, host="127.0.0.1", port=port)
        await site.start()
        try:
            async with ClientSession() as session:
                ws = await session.ws_connect(f"http://127.0.0.1:{port}/api/v1/ws")
                msg = await ws.receive()
                data = msg.data
                if isinstance(data, str):
                    data = json.loads(data)
                assert data["event"] == "INITIAL_SYNC"
                assert "downloads" in data["data"]

                # A broadcast event (as the IPC pipeline would produce)
                # must reach the web client.
                hub.enqueue({"event": "DOWNLOAD_COMPLETE", "data": {"id": 1, "status": "completed"}})
                msg = await ws.receive()
                data = msg.data
                if isinstance(data, str):
                    data = json.loads(data)
                assert data["event"] == "DOWNLOAD_COMPLETE"
                assert data["data"]["id"] == 1
                await ws.close()

                # Disconnect cleanup: hub no longer holds the client.
                await asyncio.sleep(0.2)
                assert hub._queues == {}
        finally:
            await runner.cleanup()

    asyncio.run(scenario())
