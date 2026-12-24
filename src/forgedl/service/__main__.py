"""Main entry point for the Forge-DL background service."""

import argparse
import asyncio
import json
import os
import signal
import struct
import sys
import time
from pathlib import Path
from typing import Optional

from aiohttp import web as aiohttp_web

from .ipc import IPCServer
from .lifecycle import ServiceLifecycle
from .download_handler import DownloadService
from .telemetry import TelemetryServer

from ..web.app import create_web_app
from ..web.routes import register_api_routes
from ..web.ws import WebSocketHub, setup_web_socket_routes


class ServiceHandler:
    """IPC request handler that delegates to DownloadService."""

    # Sync request methods that may block for a long time (they hash
    # entire files). The IPC server offloads these to a worker thread so
    # the service's event loop stays responsive to other connections.
    BLOCKING_SYNC_METHODS = frozenset({"verify_download", "bulk_verify_downloads"})

    def __init__(self, download_service: DownloadService, shutdown_event: asyncio.Event) -> None:
        self.download_service = download_service
        self._shutdown_event = shutdown_event

    def health(self, params: dict) -> dict:
        return self.download_service.health(params)

    def list_downloads(self, params: dict) -> dict:
        return self.download_service.list_downloads(params)

    def get_download(self, params: dict) -> dict:
        return self.download_service.get_download(params)

    def add_download(self, params: dict) -> dict:
        return self.download_service.add_download(params)

    def pause_download(self, params: dict) -> dict:
        return self.download_service.pause_download(params)

    def resume_download(self, params: dict) -> dict:
        return self.download_service.resume_download(params)

    def cancel_download(self, params: dict) -> dict:
        return self.download_service.cancel_download(params)

    def retry_download(self, params: dict) -> dict:
        return self.download_service.retry_download(params)

    def get_progress(self, params: dict) -> dict:
        return self.download_service.get_progress(params)

    def get_config(self, params: dict) -> dict:
        return self.download_service.get_config(params)

    def set_config(self, params: dict) -> dict:
        return self.download_service.set_config(params)

    def get_history(self, params: dict) -> dict:
        return self.download_service.get_history(params)

    def delete_history(self, params: dict) -> dict:
        return self.download_service.delete_history(params)

    def verify_download(self, params: dict) -> dict:
        return self.download_service.verify_download(params)

    def bulk_retry_downloads(self, params: dict) -> dict:
        return self.download_service.bulk_retry_downloads(params)

    def bulk_resume_downloads(self, params: dict) -> dict:
        return self.download_service.bulk_resume_downloads(params)

    def bulk_verify_downloads(self, params: dict) -> dict:
        return self.download_service.bulk_verify_downloads(params)

    def bulk_pause_downloads(self, params: dict) -> dict:
        return self.download_service.bulk_pause_downloads(params)

    def shutdown(self, params: dict) -> dict:
        print("[Service] SHUTDOWN request received")
        self._shutdown_event.set()
        return {"status": "shutdown_initiated"}


async def run_service(
    lifecycle: ServiceLifecycle,
    download_service: DownloadService,
    shutdown_event: asyncio.Event,
    web_host: Optional[str] = None,
    web_port: Optional[int] = None,
) -> None:
    """Run the main service loop."""
    socket_path = lifecycle.get_socket_path()

    # Create IPC server
    handler_factory = lambda: ServiceHandler(download_service, shutdown_event)
    ipc_server = IPCServer(socket_path, handler_factory)

    # Set IPC server reference in download service for broadcasting
    download_service.set_ipc_server(ipc_server)

    # Connect state provider for reconnection synchronization
    # This enables INITIAL_SYNC to be sent to new clients
    # Use synchronous version for initial sync (database is already open)
    ipc_server.set_state_provider(download_service.get_snapshot)

    # Start the IPC server
    await ipc_server.start()

    # Create and start the telemetry server (DEDICATED SOCKET)
    telemetry_socket_path = lifecycle.get_telemetry_socket_path()
    telemetry_server = TelemetryServer(
        telemetry_socket_path,
        download_service._telemetry_collector,
        update_interval=1.0,  # Send updates every second
    )
    await telemetry_server.start()

    print(f"[Service] Download service running on {socket_path}")
    print(f"[Service] Telemetry server running on {telemetry_socket_path}")

    # Start the HTTP web interface (aiohttp) on the same event loop,
    # reusing the same download_service instance.
    # The web interface is optional: if it cannot start (e.g. the port
    # is already in use), the service must keep running with the IPC
    # and telemetry sockets so downloads, health checks, and the
    # interactive CLI continue to work.
    web_runner: Optional[aiohttp_web.AppRunner] = None
    try:
        if web_host is None:
            web_host = os.environ.get("FORGEDL_WEB_HOST", "127.0.0.1")
        if web_port is None:
            web_port = int(os.environ.get("FORGEDL_WEB_PORT", "8090"))
        web_app = create_web_app()
        register_api_routes(web_app, download_service)

        # WebSocket hub: web clients receive the same events that are
        # broadcast to IPC socket clients.
        web_socket_hub = WebSocketHub()
        setup_web_socket_routes(web_app, download_service, ipc_server, web_socket_hub)

        web_runner = aiohttp_web.AppRunner(web_app)
        await web_runner.setup()
        web_site = aiohttp_web.TCPSite(runner=web_runner, host=web_host, port=web_port)
        await web_site.start()
    except Exception as e:
        print(f"[Service] Web interface unavailable: {e}")

    # Wait for shutdown signal
    await shutdown_event.wait()
    print("[Service] Shutdown initiated")

    # Cancel telemetry server task
    telemetry_server.stop()

    # Shut down the web (aiohttp) server. Bound this so that open
    # websocket connections cannot block shutdown forever.
    if web_runner is not None:
        try:
            await asyncio.wait_for(web_runner.cleanup(), timeout=5.0)
        except asyncio.TimeoutError:
            print("[Service] Web server cleanup timed out; continuing")

    # Shutdown download service gracefully
    try:
        await download_service.shutdown()
    except Exception as e:
        print(f"[Service] Error during shutdown: {e}")

    # Stop servers
    ipc_server.stop()

    # Cleanup runtime files (NOT lock file)
    lifecycle.cleanup_runtime_files()

    print("[Service] Shutdown complete")


def main() -> None:
    """Main entry point for the service."""
    parser = argparse.ArgumentParser(description="Forge-DL background download service")
    parser.add_argument("--runtime-dir", type=str, help="Runtime directory for socket and lock files")
    parser.add_argument("--web-host", type=str, default=None, help="Host for the web interface (default: 127.0.0.1 or FORGEDL_WEB_HOST)")
    parser.add_argument("--web-port", type=int, default=None, help="Port for the web interface (default: 8090 or FORGEDL_WEB_PORT)")
    args = parser.parse_args()

    runtime_dir = args.runtime_dir or os.environ.get(
        "XDG_RUNTIME_DIR",
        str(Path.home() / ".cache" / "forgedl")
    )
    lifecycle = ServiceLifecycle(runtime_dir)

    Path(runtime_dir).mkdir(parents=True, exist_ok=True)

    if not lifecycle.acquire_singleton_lock():
        print("[Service] Another instance is already running, exiting")
        sys.exit(0)

    try:
        lifecycle.pid_path.write_text(str(os.getpid()))
    except OSError as e:
        print(f"[Service] Warning: Could not write PID file: {e}")

    socket_path = lifecycle.get_socket_path()
    shutdown_event = asyncio.Event()

    def handle_signal():
        print("[Service] Signal received")
        shutdown_event.set()

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    try:
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, handle_signal)
            except (NotImplementedError, ValueError, OSError):
                pass

        download_service = DownloadService(lifecycle, Path(runtime_dir))

        loop.run_until_complete(download_service.initialize())

        loop.run_until_complete(
            run_service(lifecycle, download_service, shutdown_event,
                         web_host=args.web_host, web_port=args.web_port)
        )

    except KeyboardInterrupt:
        print("[Service] Interrupted")
    except Exception as e:
        print(f"[Service] Error: {e}")
        import traceback
        traceback.print_exc()
    finally:
        try:
            lifecycle.release_singleton_lock()
        except OSError:
            pass

        try:
            # Bound async generator finalization so a stuck finalizer
            # cannot hang loop shutdown (and process exit).
            loop.run_until_complete(
                asyncio.wait_for(loop.shutdown_asyncgens(), timeout=5.0)
            )
            loop.close()
        except asyncio.TimeoutError:
            # Timed out: close the loop anyway to guarantee exit.
            try:
                loop.close()
            except Exception:
                pass
        except Exception:
            pass


if __name__ == "__main__":
    main()
