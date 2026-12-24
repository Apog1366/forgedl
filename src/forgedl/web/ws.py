"""WebSocket support for /api/v1/ws.

Reuses the existing event pipeline: DownloadService broadcasts events by
calling ``ipc_server.broadcast_event``. This module wraps that method so the
same events are fanned out to connected web clients in addition to any IPC
socket clients. Each web client gets a bounded queue (slow clients cannot
block the download engine), an initial snapshot is sent on connect, and
clients are removed on disconnect.
"""

from __future__ import annotations

import asyncio
from functools import partial

from aiohttp import web

DEFAULT_QUEUE_MAXSIZE = 64


class WebSocketHub:
    """Registry of connected web clients with bounded per-client queues."""

    def __init__(self, maxsize: int = DEFAULT_QUEUE_MAXSIZE):
        self.maxsize = maxsize
        self._queues: dict = {}

    def add(self, ws) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=self.maxsize)
        self._queues[ws] = q
        return q

    def remove(self, ws) -> None:
        self._queues.pop(ws, None)

    def enqueue(self, event: dict) -> None:
        """Enqueue an event for every connected client.

        Slow clients (queue full) have the event dropped; the download
        engine is never blocked.
        """
        for q in list(self._queues.values()):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass


def install_event_forwarding(ipc_server, hub: WebSocketHub) -> None:
    """Wrap ipc_server.broadcast_event to also fan out to web clients."""
    original = ipc_server.broadcast_event

    async def broadcast_event(event: dict) -> None:
        await original(event)
        hub.enqueue(event)

    ipc_server.broadcast_event = broadcast_event


async def _pump(ws, q: asyncio.Queue) -> None:
    """Send queued events to a web client until the queue is drained or ws closes."""
    try:
        while True:
            item = await q.get()
            if item is None:
                break
            await ws.send_json(item)
    except Exception:
        pass


async def websocket_handler(request: web.Request, service, hub: WebSocketHub) -> web.WebSocketResponse:
    ws = web.WebSocketResponse()
    await ws.prepare(request)

    # Initial state snapshot for the newly connected client.
    snapshot = await service.get_snapshot_async()
    await ws.send_json({"event": "INITIAL_SYNC", "data": snapshot})

    q = hub.add(ws)
    pump = asyncio.create_task(_pump(ws, q))
    try:
        async for msg in ws:
            if msg.type in (
                web.WSMsgType.ERROR,
                web.WSMsgType.CLOSE,
                web.WSMsgType.CLOSING,
            ):
                break
    finally:
        hub.remove(ws)
        pump.cancel()
        try:
            await pump
        except (asyncio.CancelledError, Exception):
            pass
    return ws


def setup_web_socket_routes(
    app: web.Application,
    download_service,
    ipc_server,
    hub: WebSocketHub,
) -> None:
    """Register the /api/v1/ws route and start forwarding IPC events."""
    install_event_forwarding(ipc_server, hub)
    app.router.add_get(
        "/api/v1/ws",
        partial(websocket_handler, service=download_service, hub=hub),
    )
