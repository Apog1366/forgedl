"""aiohttp-based web interface for the Forge-DL background service.

This package hosts the HTTP REST API under ``/api/v1/`` and the WebSocket
endpoint ``/api/v1/ws``. It reuses the existing service layer (DownloadService,
IPC server, telemetry) and does not create competing managers or databases.
"""
