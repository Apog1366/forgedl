"""Integration tests: concurrent downloads, pause isolation, resume.

Uses a deterministic local HTTP server with delayed responses and
server-side active-request instrumentation. Max concurrency is
configured to FOUR and six independent downloads are submitted.
"""

import asyncio
import hashlib
from pathlib import Path

import pytest
from aiohttp import web

from forgedl.models import DownloadStatus
from forgedl.service.lifecycle import ServiceLifecycle
from forgedl.service.download_handler import DownloadService

DELAY = 0.4
TOTAL = 2 * 1024 * 1024
N = 6

PAYLOAD = bytes((i * 7 + 3) % 256 for i in range(TOTAL))
PAYLOAD_SHA256 = hashlib.sha256(PAYLOAD).hexdigest()


class ServerState:
    def __init__(self):
        self.active = 0
        self.max_concurrent = 0


@pytest.fixture
async def delayed_server():
    """Local HTTP server with a fixed delay per request."""
    state = ServerState()

    async def handle(request):
        state.active += 1
        state.max_concurrent = max(state.max_concurrent, state.active)
        try:
            await asyncio.sleep(DELAY)
            rng = request.headers.get("Range")
            if request.method == "HEAD":
                return web.Response(
                    status=200,
                    headers={"Content-Length": str(TOTAL), "ETag": '"e"'}
                )
            if rng:
                spec = rng.split("=", 1)[1].split("-", 1)
                start = int(spec[0])
                end = int(spec[1]) if spec[1] else TOTAL - 1
                status = 206
                headers = {
                    "Content-Range": f"bytes {start}-{end}/{TOTAL}",
                    "ETag": '"e"',
                    "Content-Length": str(end - start + 1),
                }
                body = PAYLOAD[start:end + 1]
            else:
                status = 200
                headers = {"ETag": '"e"', "Content-Length": str(TOTAL)}
                body = PAYLOAD
            return web.Response(status=status, headers=headers, body=body)
        finally:
            state.active -= 1

    app = web.Application()
    app.router.add_route("*", "/{p:.*}", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    yield f"http://127.0.0.1:{port}", state

    await runner.cleanup()


@pytest.fixture
async def isolated_service(tmp_path):
    runtime = tmp_path / "rt"
    runtime.mkdir(parents=True, exist_ok=True)
    lifecycle = ServiceLifecycle(str(runtime))
    assert lifecycle.acquire_singleton_lock()
    svc = DownloadService(lifecycle, runtime)
    await svc.initialize()
    try:
        yield svc
    finally:
        try:
            await svc.shutdown()
        except Exception:
            pass
        lifecycle.release_singleton_lock()


def _status(svc, download_id):
    d = svc.database.get_download(download_id)
    return None if d is None else d.status.value


async def _wait_for(predicate, timeout=5.0):
    async def _run():
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            if predicate():
                return True
            await asyncio.sleep(0.05)
        return predicate()

    return await _run()


async def test_six_downloads_with_max_concurrency_four(delayed_server, isolated_service, tmp_path):
    """Four downloads run simultaneously; the rest stay PENDING."""
    url_base, server_state = delayed_server
    svc = isolated_service
    outdir = tmp_path / "out"
    outdir.mkdir(parents=True, exist_ok=True)

    for i in range(N):
        svc.add_download({
            "url": f"{url_base}/f{i}.bin",
            "output_path": outdir / f"f{i}.bin",
        })

    # Wait until four downloads are DOWNLOADING and two are still PENDING.
    await _wait_for(lambda: (
        sum(1 for i in range(1, N + 1) if _status(svc, i) == "downloading") >= 4
        and sum(1 for i in range(1, N + 1) if _status(svc, i) == "pending") >= 2
    ))

    statuses = [_status(svc, i) for i in range(1, N + 1)]
    assert statuses.count("downloading") == 4, statuses
    assert statuses.count("pending") == 2, statuses

    # Server-side instrumentation: four requests in flight at once.
    assert server_state.max_concurrent == 4, server_state.max_concurrent

    # Pause the first downloading download.
    target = next(i for i in range(1, N + 1) if _status(svc, i) == "downloading")
    res = svc.pause_download({"download_id": target})
    assert res == {"status": "paused"}, res

    # The paused download is PAUSED; the other active downloads are
    # unaffected (still DOWNLOADING) and none becomes PAUSED.
    await asyncio.sleep(0.1)
    for i in range(1, N + 1):
        st = _status(svc, i)
        if i == target:
            assert st == "paused", (i, st)
        elif st in ("downloading", "pending"):
            assert st != "paused", (i, st)

    # Resume the paused download; it becomes eligible for scheduling.
    res = svc.resume_download({"download_id": target})
    assert res == {"status": "resumed"}, res

    # Let all downloads finish: every download reaches VERIFIED.
    await _wait_for(
        lambda: all(_status(svc, i) == "verified" for i in range(1, N + 1)),
        timeout=15.0,
    )

    # Every output file matches the expected payload (SHA256).
    for i in range(1, N + 1):
        path = outdir / f"f{i-1}.bin"
        assert path.exists(), path
        data = path.read_bytes()
        assert hashlib.sha256(data).hexdigest() == PAYLOAD_SHA256, i

    # Chunk accounting: one chunk per download, completed.
    for i in range(1, N + 1):
        d = svc.database.get_download(i)
        assert d.total_chunks == 1, (i, d.total_chunks)
        assert d.completed_chunks == 1, (i, d.completed_chunks)

    # No tasks remain tracked.
    assert not svc.download_tasks


async def test_pause_of_pending_download_is_noop(delayed_server, isolated_service, tmp_path):
    """Pausing a download that is only waiting for a concurrency slot
    must not request a pause or cancel its task."""
    url_base, _ = delayed_server
    svc = isolated_service
    outdir = tmp_path / "out"
    outdir.mkdir(parents=True, exist_ok=True)

    for i in range(N):
        svc.add_download({
            "url": f"{url_base}/f{i}.bin",
            "output_path": outdir / f"f{i}.bin",
        })

    # Wait until two downloads are DOWNLOADING (max concurrency four,
    # so with six submissions the first four start immediately).
    await _wait_for(lambda: (
        sum(1 for i in range(1, N + 1) if _status(svc, i) == "downloading") >= 2
    ))

    # Cancel one PENDING download (it is only slot-waiting because
    # capacity is already used by the four DOWNLOADING ones).
    pending_ids = [i for i in range(1, N + 1) if _status(svc, i) == "pending"]
    assert pending_ids, "expected pending downloads"

    res = svc.pause_download({"download_id": pending_ids[0]})
    assert res == {"status": "pending"}, res

    d = svc.database.get_download(pending_ids[0])
    assert d.status == DownloadStatus.PENDING
    assert pending_ids[0] in svc.download_tasks
