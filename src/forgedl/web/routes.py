"""Read-only REST API routes under /api/v1/ (stage 2).

These handlers delegate to the existing DownloadService instance. They never
create a second manager or database connection.
"""

from __future__ import annotations

import asyncio
from functools import partial

from aiohttp import web

_ERROR_STATUS = {"400": 400, "404": 404, "500": 500}


def _error_response(payload: dict) -> web.Response:
    """Map a DownloadService error envelope to an HTTP error response."""
    err = payload.get("error")
    if isinstance(err, dict) and str(err.get("code")) in _ERROR_STATUS:
        return web.json_response(payload, status=_ERROR_STATUS[str(err["code"])])
    return web.json_response(payload, status=500)


async def handle_list_downloads(request: web.Request, service) -> web.Response:
    params = {}
    statuses = request.query.get("statuses")
    if statuses:
        params["statuses"] = [s for s in statuses.split(",") if s]
    result = service.list_downloads(params)
    return web.json_response(result)


async def handle_get_download(request: web.Request, service) -> web.Response:
    download_id = request.match_info["download_id"]
    result = service.get_download({"download_id": download_id})
    if isinstance(result, dict) and "error" in result:
        return _error_response(result)
    return web.json_response(result)


async def handle_system_status(request: web.Request, service) -> web.Response:
    result = service.health({})
    return web.json_response(result)


async def handle_system_statistics(request: web.Request, service) -> web.Response:
    result = await service.get_snapshot_async()
    return web.json_response(result)


async def handle_get_settings(request: web.Request, service) -> web.Response:
    result = service.get_config({})
    return web.json_response(result)


async def handle_put_settings(request: web.Request, service) -> web.Response:
    params = await request.json()
    if not isinstance(params, dict):
        return web.json_response(
            {"error": {"code": 400, "message": "Body must be a JSON object"}}, status=400
        )
    result = service.set_config(params)
    if isinstance(result, dict) and "error" in result:
        return _error_response(result)
    return web.json_response(result)


def register_api_routes(app: web.Application, download_service) -> None:
    """Register the stage 2 read-only API routes."""
    app.router.add_get("/api/v1/downloads", partial(handle_list_downloads, service=download_service))
    app.router.add_get("/api/v1/downloads/{download_id}", partial(handle_get_download, service=download_service))
    app.router.add_get("/api/v1/system/status", partial(handle_system_status, service=download_service))
    app.router.add_get("/api/v1/system/statistics", partial(handle_system_statistics, service=download_service))
    app.router.add_get("/api/v1/settings", partial(handle_get_settings, service=download_service))
    app.router.add_put("/api/v1/settings", partial(handle_put_settings, service=download_service))


async def handle_create_download(request: web.Request, service) -> web.Response:
    params = {k: v for k, v in request.query.items() if v}
    if not params.get("url"):
        return _error_response({"error": {"code": 400, "message": "Missing URL"}})
    result = service.add_download(params)
    if isinstance(result, dict) and "error" in result:
        return _error_response(result)
    return web.json_response(result)


async def handle_batch(request: web.Request, service) -> web.Response:
    """Batch add is not supported by DownloadService.

    Documented capability gap: the service exposes bulk_retry_downloads,
    bulk_resume_downloads, bulk_verify_downloads and bulk_pause_downloads,
    but no batch-add operation. Do not invent behavior.
    """
    return web.json_response(
        {
            "error": {
                "code": 501,
                "message": "Batch add is not supported: DownloadService has no batch-add operation",
            }
        },
        status=501,
    )


def _action_handler(method_name: str):
    """Build a handler for pause/resume/retry/cancel by download id."""

    async def handler(request: web.Request, service) -> web.Response:
        download_id = request.match_info["download_id"]
        result = getattr(service, method_name)({"download_id": download_id})
        if isinstance(result, dict) and "error" in result:
            return _error_response(result)
        return web.json_response(result)

    return handler


async def handle_delete_download(request: web.Request, service) -> web.Response:
    download_id = request.match_info["download_id"]
    result = service.delete_history({"download_ids": [download_id]})
    if isinstance(result, dict) and "error" in result:
        return _error_response(result)
    return web.json_response(result)


async def handle_verify_download(request: web.Request, service) -> web.Response:
    """Verification is a blocking operation (BLOCKING_SYNC_METHODS)."""
    download_id = request.match_info["download_id"]
    loop = asyncio.get_running_loop()

    def _call():
        return service.verify_download({"download_id": download_id})

    result = await loop.run_in_executor(None, _call)
    if isinstance(result, dict) and "error" in result:
        return _error_response(result)
    return web.json_response(result)


def register_api_routes(app: web.Application, download_service) -> None:
    """Register the stage 2/3 API routes."""
    app.router.add_get("/api/v1/downloads", partial(handle_list_downloads, service=download_service))
    app.router.add_get("/api/v1/downloads/{download_id}", partial(handle_get_download, service=download_service))
    app.router.add_get("/api/v1/system/status", partial(handle_system_status, service=download_service))
    app.router.add_get("/api/v1/system/statistics", partial(handle_system_statistics, service=download_service))
    app.router.add_get("/api/v1/settings", partial(handle_get_settings, service=download_service))
    app.router.add_put("/api/v1/settings", partial(handle_put_settings, service=download_service))
    app.router.add_post("/api/v1/downloads", partial(handle_create_download, service=download_service))
    app.router.add_post("/api/v1/downloads/batch", partial(handle_batch, service=download_service))
    app.router.add_post("/api/v1/downloads/{download_id}/pause", partial(_action_handler("pause_download"), service=download_service))
    app.router.add_post("/api/v1/downloads/{download_id}/resume", partial(_action_handler("resume_download"), service=download_service))
    app.router.add_post("/api/v1/downloads/{download_id}/retry", partial(_action_handler("retry_download"), service=download_service))
    app.router.add_post("/api/v1/downloads/{download_id}/cancel", partial(_action_handler("cancel_download"), service=download_service))
    app.router.add_delete("/api/v1/downloads/{download_id}", partial(handle_delete_download, service=download_service))
    app.router.add_get("/api/v1/downloads/{download_id}/verification", partial(handle_verify_download, service=download_service))
