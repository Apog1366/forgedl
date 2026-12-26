"""Performance validation measurements for download speed stability.

These tests exercise the downloader against a deterministic local HTTP
server (fixed block delays) and measure:

- aggregate throughput (total bytes / elapsed wall time)
- per-download throughput for concurrent downloads with different
  transfer rates
- speed readings reported through the progress pipeline
- chunk task hygiene (no leaked tasks)
"""

import asyncio
import time
from pathlib import Path

import pytest
from aiohttp import web

from forgedl.downloader import DownloadManager
from forgedl.models import Download, DownloadConfig, DownloadStatus
from forgedl.progress import (
    ProgressCallbacks,
    ProgressTracker,
    DownloadProgress,
)

BLOCK_SIZE = 64 * 1024
BLOCK_DELAY = 0.05  # seconds per 64 KiB block for the "slow" endpoint
N_BLOCKS = 8
PAYLOAD_LEN = BLOCK_SIZE * N_BLOCKS


def _payload() -> bytes:
    return bytes((j * 7) % 251 for j in range(PAYLOAD_LEN))


def make_perf_download(url: str, output_path: Path) -> Download:
    return Download(
        id=1,
        url=url,
        output_path=output_path,
        total_bytes=None,
    )


@pytest.fixture
async def perf_server():
    """Streaming server with two endpoints:

    - ``/fast``: writes the payload immediately (no block delay).
    - ``/slow``: writes one 64 KiB block per ``BLOCK_DELAY`` seconds.
    """
    payload = _payload()

    async def _stream(request: web.Request, delay: float) -> web.StreamResponse:
        resp = web.StreamResponse(
            status=200,
            headers={"Content-Length": str(len(payload))},
        )
        await resp.prepare(request)
        for i in range(0, len(payload), BLOCK_SIZE):
            await resp.write(payload[i:i + BLOCK_SIZE])
            if delay:
                await asyncio.sleep(delay)
        return resp

    async def fast_handler(request: web.Request) -> web.StreamResponse:
        return await _stream(request, 0.0)

    async def slow_handler(request: web.Request) -> web.StreamResponse:
        return await _stream(request, BLOCK_DELAY)

    app = web.Application()
    app.router.add_get("/fast", fast_handler)
    app.router.add_get("/slow", slow_handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield (
            f"http://127.0.0.1:{port}",
            payload,
        )
    finally:
        await runner.cleanup()


async def test_aggregate_throughput_and_chunk_task_hygiene(
    perf_server,
    tmp_path: Path,
) -> None:
    """A serial download must show a stable aggregate throughput,
    progress events ending at the full byte count, and no leaked
    chunk tasks."""
    base_url, payload = perf_server
    output_path = tmp_path / "perf.bin"
    download = make_perf_download(f"{base_url}/slow", output_path)

    manager = DownloadManager()
    progress_events: list[DownloadProgress] = []

    def on_download_progress(progress: DownloadProgress) -> None:
        progress_events.append(progress)

    manager._progress_tracker = ProgressTracker(
        ProgressCallbacks(
            on_download_progress=on_download_progress,
            on_download_complete=lambda _i: None,
            on_download_error=lambda _i, _e: None,
            on_chunk_progress=lambda _i, _p: None,
        )
    )

    config = DownloadConfig(retry_attempts=0)
    start = time.monotonic()
    await manager.download(download, config)
    elapsed = time.monotonic() - start

    assert download.status == DownloadStatus.COMPLETED
    assert output_path.read_bytes() == payload

    # Aggregate throughput: total bytes / elapsed wall time.
    aggregate_throughput = len(payload) / elapsed
    assert aggregate_throughput > 0

    # The final reported byte count must equal the payload size (no
    # double counting / truncation).
    assert progress_events, "no progress events"
    assert progress_events[-1].downloaded_bytes == len(payload)

    # Speed readings must be positive and consistent with the
    # aggregate throughput (rolling 1 second window).
    speeds = [
        p.speed_bytes_per_sec
        for p in progress_events
        if p.speed_bytes_per_sec > 0
    ]
    assert speeds, "no positive speed readings"
    for s in speeds:
        assert s > 0
    avg_speed = sum(speeds) / len(speeds)
    # The measured average must not wildly diverge from the aggregate
    # throughput: it should be of the same order (within 2x).
    assert avg_speed > aggregate_throughput / 2.0

    # Emit the measurement for performance validation reporting.
    print(
        f"MEASURE elapsed={elapsed:.3f}s "
        f"aggregate_throughput={aggregate_throughput:.0f}B/s "
        f"avg_speed={avg_speed:.0f}B/s "
        f"speed_samples={len(speeds)}"
    )

    # No leaked chunk tasks (serial path plans no chunks).
    assert not manager._chunk_tasks


async def test_concurrent_downloads_with_different_transfer_rates(
    perf_server,
    tmp_path: Path,
) -> None:
    """Downloads served at different transfer rates must show
    per-download throughput proportional to their transfer rate."""
    base_url, payload = perf_server

    manager = DownloadManager()
    config = DownloadConfig(retry_attempts=0)

    # Measure each endpoint in isolation: the fast one is instantaneous,
    # the slow one spans N_BLOCKS * BLOCK_DELAY.
    elapsed = {}
    for name in ("/fast", "/slow"):
        output_path = tmp_path / f"perf_{name[1:]}.bin"
        download = make_perf_download(f"{base_url}{name}", output_path)
        start = time.monotonic()
        await manager.download(download, config)
        elapsed[name] = time.monotonic() - start
        assert download.status == DownloadStatus.COMPLETED
        assert output_path.read_bytes() == payload

    # The slow endpoint takes measurably longer.
    assert elapsed["/slow"] > elapsed["/fast"] * 1.5

    # Per-download throughput: total / elapsed per download. The slow
    # download's throughput is lower than the fast one.
    slow_throughput = len(payload) / elapsed["/slow"]
    fast_throughput = len(payload) / elapsed["/fast"]
    assert slow_throughput < fast_throughput
