"""End-to-end live telemetry integration tests for the full pipeline.

These tests stand up an *isolated* DownloadService + IPC server pointed at a
temp DB, submit a download through the real IPC contract, and verify that live
progress, chunk telemetry, and lifecycle events flow all the way to the client
while a real transfer is in flight.

Fixture hygiene:
- The slow_stream_server fixture now shuts the aiohttp runner down in a
  ``finally`` so its sockets/payloads do not outlive the test.
- The isolated_service fixture tears the IPC listener and the service down
  (IPC task, service shutdown, singleton lock) in a well-defined order.
- All request/response IPC traffic goes through the async
  :func:`_ipc_request` helper, so no test blocks the event loop with a
  synchronous ``socket.recv``.
"""
import asyncio
import json
import struct
import time
from pathlib import Path

import pytest
from aiohttp import web

from forgedl.service.lifecycle import ServiceLifecycle
from forgedl.service.download_handler import DownloadService
from forgedl.service.ipc import IPCServer, IPC_TYPE_REQUEST

@pytest.fixture
async def slow_stream_server():
    payload = bytes((j) % 251 for j in range(6 * 1024 * 1024))

    async def handler(request):
        cl = len(payload)

        # Metadata probe (HEAD). Return headers only so the service can read
        # the total size without transferring the body.
        if request.method == "HEAD":
            resp = web.StreamResponse(
                status=200,
                headers={
                    "Content-Length": str(cl),
                    "ETag": "slow",
                },
            )
            await resp.prepare(request)
            return resp

        # Body transfer. A client that sends a ``Range`` header must receive
        # ``206 Partial Content`` with a matching ``Content-Range`` (see the
        # comment in the original test for why this matters).
        start, end = 0, cl - 1
        if rng := request.headers.get("Range"):
            if rng.startswith("bytes="):
                spec = rng[len("bytes="):].split("-", 1)
                start = int(spec[0])
                end = int(spec[1]) if spec[1] else cl - 1

        body = payload[start:end + 1]
        status = 206 if request.headers.get("Range") else 200
        resp = web.StreamResponse(
            status=status,
            headers={
                "Content-Length": str(len(body)),
                "Content-Range": f"bytes {start}-{end}/{cl}",
                "ETag": "slow",
            },
        )
        await resp.prepare(request)
        bs = 64 * 1024
        for i in range(0, len(body), bs):
            await resp.write(body[i:i + bs])
            await asyncio.sleep(0.02)
        return resp

    app = web.Application()
    app.router.add_get("/{p:.*}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    try:
        yield url
    finally:
        # Shut the HTTP server down so the payload and sockets are released
        # before the next test runs.
        try:
            await runner.cleanup()
        except Exception:
            pass


@pytest.fixture
async def isolated_service(tmp_path):
    runtime = tmp_path / "rt"
    runtime.mkdir(parents=True, exist_ok=True)
    lifecycle = ServiceLifecycle(str(runtime))
    assert lifecycle.acquire_singleton_lock()
    svc = DownloadService(lifecycle, runtime)
    await svc.initialize()
    ipc = IPCServer(lifecycle.get_socket_path(), lambda: svc)
    svc.set_ipc_server(ipc)
    ipc.set_state_provider(svc.get_snapshot)
    await ipc.start()
    ipc_task = asyncio.ensure_future(ipc.run())
    await asyncio.sleep(0.3)  # let server settle
    yield lifecycle
    # Cleanup order matters:
    # 1. Stop the IPC listener (server.close() + unlink the socket path).
    ipc.stop()
    # 2. Cancel and await the IPC task so no task outlives the fixture.
    ipc_task.cancel()
    try:
        await ipc_task
    except asyncio.CancelledError:
        pass
    # 3. Shut the service down: this cancels the broadcast task and the
    #    download tasks (cancelling any transfer still in flight).
    try:
        await svc.shutdown()
    except Exception:
        pass
    lifecycle.release_singleton_lock()


# ---------------------------------------------------------------------------
# Low-level IPC frame helpers
# ---------------------------------------------------------------------------

async def _read_frame(reader: asyncio.StreamReader, timeout: float = 5.0):
    """Read one IPC frame from ``reader``.

    Returns ``(msg_type, payload_dict)`` or ``None`` if the frame could not
    be read before ``timeout`` elapsed.
    """
    try:
        header = await asyncio.wait_for(
            reader.readexactly(8), timeout=timeout
        )
    except (asyncio.IncompleteReadError, asyncio.TimeoutError):
        return None
    length = struct.unpack(">I", header[:4])[0]
    mtype = struct.unpack("<I", header[4:8])[0]
    payload = b""
    if length:
        try:
            payload = await asyncio.wait_for(
                reader.readexactly(length), timeout=timeout
            )
        except (asyncio.IncompleteReadError, asyncio.TimeoutError):
            return None
    if not payload:
        return mtype, {}
    try:
        return mtype, json.loads(payload.decode("utf-8"))
    except json.JSONDecodeError:
        return None


async def _ipc_request(lifecycle, method: str, params: dict, request_id: str = "req"):
    """Open a connection to the IPC socket, send one request, return the response.

    The INITIAL_SYNC event the server pushes on connect is drained first,
    because frames on a single connection are ordered.
    """
    reader, writer = await asyncio.open_unix_connection(
        str(lifecycle.get_socket_path())
    )
    try:
        # Drain the INITIAL_SYNC event pushed on connect.
        await _read_frame(reader, timeout=2.0)
        payload = json.dumps({"id": request_id, "method": method, "params": params}).encode()
        writer.write(
            struct.pack(">I", len(payload))
            + struct.pack("<I", IPC_TYPE_REQUEST)
            + payload
        )
        await writer.drain()
        while True:
            frame = await _read_frame(reader, timeout=5.0)
            if frame is None:
                raise TimeoutError(f"no response for request {request_id}")
            mtype, msg = frame
            if msg.get("id") == request_id and "result" in msg:
                return msg
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass


async def _add_download(lifecycle, url: str, tmp_path: Path) -> int:
    """Send ADD_DOWNLOAD and return the download_id."""
    out_dir = tmp_path / "downloads"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "f.bin"
    msg = await _ipc_request(
        lifecycle,
        "ADD_DOWNLOAD",
        {"url": url, "output_path": str(out_file)},
    )
    if msg is None or "result" not in msg or "download_id" not in msg["result"]:
        raise RuntimeError(f"ADD_DOWNLOAD failed: {msg}")
    return msg["result"]["download_id"]


async def _read_one_event(reader: asyncio.StreamReader, timeout: float = 1.0):
    """Read a single event frame from ``reader``.

    Returns ``(mtype, msg)`` or ``None`` if no complete frame arrived within
    ``timeout``.
    """
    try:
        header = await asyncio.wait_for(reader.readexactly(8), timeout=timeout)
    except (asyncio.IncompleteReadError, asyncio.TimeoutError):
        return None
    length = struct.unpack(">I", header[:4])[0]
    mtype = struct.unpack("<I", header[4:8])[0]
    payload = b""
    if length:
        try:
            payload = await asyncio.wait_for(reader.readexactly(length), timeout=timeout)
        except (asyncio.IncompleteReadError, asyncio.TimeoutError):
            return None
    if not payload:
        return mtype, {}
    try:
        return mtype, json.loads(payload.decode("utf-8"))
    except json.JSONDecodeError:
        return None


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

async def test_cli_watch_flows(isolated_service, slow_stream_server, tmp_path):
    """Test that progress events flow to a client connected via raw socket."""
    lifecycle = isolated_service
    dl_id = await _add_download(lifecycle, f"{slow_stream_server}/f.bin", tmp_path)

    reader, writer = await asyncio.open_unix_connection(str(lifecycle.get_socket_path()))
    await _read_one_event(reader, timeout=1.0)  # INITIAL_SYNC

    seen_bytes = []
    deadline = time.monotonic() + 40
    completed = False
    while time.monotonic() < deadline and not completed:
        ev = await _read_one_event(reader, timeout=1.0)
        if ev is None:
            continue
        mtype, msg = ev
        if mtype != 3:
            continue
        event = msg.get("event")
        data = msg.get("data", {})
        if event == "DOWNLOAD_COMPLETE" and data.get("download_id") == dl_id:
            # The transfer is done; stop reading instead of idling until
            # the deadline.
            completed = True
            break
        if (event == "DOWNLOAD_PROGRESS"
                and data.get("download_id") == dl_id):
            seen_bytes.append(data["downloaded_bytes"])
            if data["status"] == "completed":
                completed = True
                break

    writer.close()
    try:
        await writer.wait_closed()
    except Exception:
        pass

    increases = sum(
        1 for a, b in zip(seen_bytes, seen_bytes[1:]) if b > a
    )
    assert len(seen_bytes) >= 2, f"too few progress events: {len(seen_bytes)}"
    assert increases >= 1, f"bytes never increased: {seen_bytes[:10]}"
    assert seen_bytes[-1] == 6 * 1024 * 1024, f"final bytes {seen_bytes[-1]} != 6MiB"


async def test_chunk_events_flows(isolated_service, slow_stream_server, tmp_path):
    """Test that chunk-level events are delivered."""
    lifecycle = isolated_service
    dl_id = await _add_download(lifecycle, f"{slow_stream_server}/g.bin", tmp_path)

    # Use async socket to connect and read events
    reader, writer = await asyncio.open_unix_connection(str(lifecycle.get_socket_path()))

    # Read INITIAL_SYNC
    await _read_one_event(reader, timeout=2.0)

    chunk_events = []
    progress_events = []
    start_time = time.monotonic()

    while time.monotonic() - start_time < 30:
        ev = await _read_one_event(reader, timeout=2.0)
        if ev is None:
            continue
        mtype, msg = ev
        if mtype != 3:  # IPC_TYPE_EVENT
            continue

        if msg.get("event") == "DOWNLOAD_PROGRESS":
            progress_events.append(msg)
        elif msg.get("event") == "CHUNK_PROGRESS":
            if msg.get("data", {}).get("download_id") == dl_id:
                chunk_events.append(msg["data"])
        elif msg.get("event") in ("DOWNLOAD_COMPLETE", "DOWNLOAD_ERROR"):
            break

    writer.close()
    try:
        await writer.wait_closed()
    except Exception:
        pass

    assert progress_events, f"no progress events received (got {len(progress_events)})"
    assert chunk_events, f"expected chunk events, got {len(chunk_events)}"


async def test_list_downloads_request(isolated_service):
    """LIST_DOWNLOADS request-response."""
    lifecycle = isolated_service
    msg = await _ipc_request(lifecycle, "LIST_DOWNLOADS", {})
    assert msg is not None and "result" in msg
    assert "downloads" in msg["result"]


async def test_get_download_request(isolated_service, slow_stream_server, tmp_path):
    """GET_DOWNLOAD request-response."""
    lifecycle = isolated_service
    dl_id = await _add_download(lifecycle, f"{slow_stream_server}/test.bin", tmp_path)

    msg = await _ipc_request(lifecycle, "GET_DOWNLOAD", {"download_id": dl_id})
    assert msg is not None and "result" in msg
    assert "download" in msg["result"]
    dl = msg["result"]["download"]
    assert dl["id"] == dl_id


async def test_add_download_without_output_path_completes_local_http(
    isolated_service, tmp_path, monkeypatch
):
    """Submit a URL without output_path through IPC; the output path must be
    derived from the URL filename, the download must run against a local
    HTTP server, and the file must match the payload (SHA-256 in DB)."""
    import hashlib

    from aiohttp import web

    monkeypatch.chdir(tmp_path)

    payload = b"phase8-local-payload"

    async def handler(request):
        return web.Response(body=payload)

    app = web.Application()
    app.router.add_get("/file.bin", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    url = f"http://127.0.0.1:{port}/file.bin"

    lifecycle = isolated_service
    msg = await _ipc_request(lifecycle, "ADD_DOWNLOAD", {"url": url})
    assert msg is not None and "result" in msg
    download_id = msg["result"]["download_id"]

    # Poll LIST_DOWNLOADS until the download reaches VERIFIED.
    import asyncio as _aio

    deadline = time.monotonic() + 10
    download = None
    while time.monotonic() < deadline:
        msg = await _ipc_request(lifecycle, "LIST_DOWNLOADS", {})
        entries = msg["result"]["downloads"]
        download = next((d for d in entries if d["id"] == download_id), None)
        if download is not None and download["status"] == "verified":
            break
        await _aio.sleep(0.2)
    assert download is not None and download["status"] == "verified", download

    # Output path was derived from the URL filename (relative to cwd).
    assert download["output_path"] == "file.bin"

    # The downloaded file exists with the exact payload.
    target = tmp_path / "file.bin"
    assert target.read_bytes() == payload

    # The record carries the correct SHA-256.
    assert download["sha256"] == hashlib.sha256(payload).hexdigest()

    await runner.cleanup()
