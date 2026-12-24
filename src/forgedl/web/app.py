"""aiohttp application factory for the Forge-DL web interface.

Stage 1 only exposes a ``/healthz`` probe. Later stages add the
``/api/v1/...`` routes and the WebSocket endpoint.

This module also serves the built frontend (``frontend/dist`` by
default, or ``FORGEDL_WEB_DIST``) so that a single service command
launches the web interface with the browser UI.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Tuple

from aiohttp import web

DEFAULT_WEB_HOST = "127.0.0.1"
DEFAULT_WEB_PORT = 8090
DEFAULT_DIST_DIR = Path("frontend/dist")


def resolve_web_host_port() -> Tuple[str, int]:
    """Resolve the web host/port.

    Priority: explicit argument (handled by the caller), then the
    FORGEDL_WEB_HOST / FORGEDL_WEB_PORT environment variables, then the
    defaults (127.0.0.1:8090). Existing defaults are unchanged.
    """
    host = os.environ.get("FORGEDL_WEB_HOST", DEFAULT_WEB_HOST)
    try:
        port = int(os.environ.get("FORGEDL_WEB_PORT", str(DEFAULT_WEB_PORT)))
    except ValueError:
        port = DEFAULT_WEB_PORT
    return host, port


def create_web_app(dist_dir: Optional[Path] = None) -> web.Application:
    """Create the aiohttp application (health probe + optional static frontend)."""
    app = web.Application()

    async def health(request: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    app.router.add_get("/healthz", health)

    if dist_dir is None:
        dist_dir = Path(os.environ.get("FORGEDL_WEB_DIST", str(DEFAULT_DIST_DIR)))

    dist_path = Path(dist_dir)
    if dist_path.is_dir():
        index_path = dist_path / "index.html"

        async def serve_index(request: web.Request) -> web.Response:
            return web.FileResponse(index_path)

        app.router.add_get("/", serve_index)
        assets_dir = dist_path / "assets"
        if assets_dir.is_dir():
            app.router.add_static("/assets", assets_dir)

    return app
