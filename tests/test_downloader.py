
"""Tests for Forge-DL HTTP downloader."""

import asyncio
from pathlib import Path

import pytest
from aiohttp import web

from forgedl.downloader import DownloadManager
from forgedl.models import Download, DownloadConfig, DownloadStatus


@pytest.fixture
async def local_server():
    """Start a temporary local HTTP server."""

    payload = b"Forge-DL test download content"

    async def serve_file(request: web.Request) -> web.Response:
        return web.Response(body=payload)

    async def not_found(request: web.Request) -> web.Response:
        return web.Response(status=404)

    app = web.Application()
    app.router.add_get("/file", serve_file)
    app.router.add_get("/missing", not_found)

    runner = web.AppRunner(app)
    await runner.setup()

    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()

    port = site._server.sockets[0].getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"

    yield base_url, payload

    await runner.cleanup()


@pytest.fixture
async def range_server():
    """Start a local server that supports and ignores Range requests."""

    payload = b"Forge-DL resume test payload"
    received_headers = []

    async def serve_range(request: web.Request) -> web.Response:
        received_headers.append(dict(request.headers))
        range_header = request.headers.get("Range")

        if range_header:
            start = int(
                range_header.removeprefix("bytes=").removesuffix("-")
            )

            return web.Response(
                status=206,
                body=payload[start:],
                headers={
                    "Content-Range": (
                        f"bytes {start}-{len(payload) - 1}/{len(payload)}"
                    ),
                    "ETag": '"test-etag"',
                },
            )

        return web.Response(
            body=payload,
            headers={"ETag": '"test-etag"'},
        )

    async def ignore_range(request: web.Request) -> web.Response:
        received_headers.append(dict(request.headers))

        return web.Response(
            body=payload,
            headers={"ETag": '"test-etag"'},
        )

    app = web.Application()
    app.router.add_get("/range", serve_range)
    app.router.add_get("/ignore-range", ignore_range)

    runner = web.AppRunner(app)
    await runner.setup()

    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()

    port = site._server.sockets[0].getsockname()[1]

    yield (
        f"http://127.0.0.1:{port}",
        payload,
        received_headers,
    )

    await runner.cleanup()


def make_download(url: str, output_path: Path) -> Download:
    """Create a download object for testing."""

    return Download(
        id=1,
        url=url,
        output_path=output_path,
        total_bytes=None,
    )


@pytest.mark.asyncio
async def test_successful_download(
    local_server,
    tmp_path: Path,
) -> None:
    base_url, payload = local_server
    output_path = tmp_path / "download.bin"

    download = make_download(
        f"{base_url}/file",
        output_path,
    )

    manager = DownloadManager()
    config = DownloadConfig(retry_attempts=0)

    await manager.download(download, config)

    assert download.status == DownloadStatus.COMPLETED
    assert output_path.is_file()
    assert output_path.read_bytes() == payload
    assert download.downloaded_bytes == len(payload)
    assert download.total_bytes == len(payload)


@pytest.mark.asyncio
async def test_http_404_marks_download_failed(
    local_server,
    tmp_path: Path,
) -> None:
    base_url, _ = local_server
    output_path = tmp_path / "missing.bin"

    download = make_download(
        f"{base_url}/missing",
        output_path,
    )

    manager = DownloadManager()
    config = DownloadConfig(retry_attempts=0)

    await manager.download(download, config)

    assert download.status == DownloadStatus.FAILED
    assert download.error is not None
    assert "404" in download.error
    assert not output_path.exists()


@pytest.mark.asyncio
async def test_existing_file_is_not_overwritten(
    local_server,
    tmp_path: Path,
) -> None:
    base_url, _ = local_server
    output_path = tmp_path / "important.bin"
    original_content = b"Do not overwrite this file"

    output_path.write_bytes(original_content)

    download = make_download(
        f"{base_url}/file",
        output_path,
    )

    manager = DownloadManager()
    config = DownloadConfig(retry_attempts=0)

    with pytest.raises(FileExistsError):
        await manager.download(download, config)

    assert output_path.read_bytes() == original_content


@pytest.mark.asyncio
async def test_invalid_url_is_rejected(
    tmp_path: Path,
) -> None:
    download = make_download(
        "ftp://example.com/file.zip",
        tmp_path / "file.zip",
    )

    manager = DownloadManager()
    config = DownloadConfig()

    with pytest.raises(
        ValueError,
        match="Only HTTP and HTTPS",
    ):
        await manager.download(download, config)


@pytest.mark.asyncio
async def test_resume_download_with_http_206(
    range_server,
    tmp_path: Path,
) -> None:
    base_url, payload, received_headers = range_server
    output_path = tmp_path / "partial.bin"

    partial_size = 10
    output_path.write_bytes(payload[:partial_size])

    download = make_download(
        f"{base_url}/range",
        output_path,
    )
    download.etag = '"test-etag"'

    manager = DownloadManager()
    config = DownloadConfig(retry_attempts=0)

    await manager.download(download, config)

    assert download.status == DownloadStatus.COMPLETED
    assert output_path.read_bytes() == payload
    assert download.downloaded_bytes == len(payload)

    assert received_headers[0]["Range"] == f"bytes={partial_size}-"
    assert received_headers[0]["If-Range"] == '"test-etag"'


@pytest.mark.asyncio
async def test_server_ignoring_range_restarts_download(
    range_server,
    tmp_path: Path,
) -> None:
    base_url, payload, received_headers = range_server
    output_path = tmp_path / "partial.bin"

    output_path.write_bytes(payload[:10])

    download = make_download(
        f"{base_url}/ignore-range",
        output_path,
    )
    download.etag = '"test-etag"'

    manager = DownloadManager()
    config = DownloadConfig(retry_attempts=0)

    await manager.download(download, config)

    assert download.status == DownloadStatus.COMPLETED
    assert output_path.read_bytes() == payload
    assert download.downloaded_bytes == len(payload)

    assert received_headers[0]["Range"] == "bytes=10-"
    assert received_headers[0]["If-Range"] == '"test-etag"'


@pytest.mark.asyncio
async def test_download_many_respects_concurrency_limit(
    tmp_path: Path,
    monkeypatch,
) -> None:
    downloads = [
        make_download(
            f"https://example.com/file{i}.bin",
            tmp_path / f"file{i}.bin",
        )
        for i in range(5)
    ]

    manager = DownloadManager()
    config = DownloadConfig(max_concurrent=2)

    active = 0
    maximum_active = 0

    async def fake_download(
        download: Download,
        config: DownloadConfig,
    ) -> None:
        nonlocal active, maximum_active

        active += 1
        maximum_active = max(maximum_active, active)

        try:
            await asyncio.sleep(0.02)
            download.status = DownloadStatus.COMPLETED
        finally:
            active -= 1

    monkeypatch.setattr(manager, "download", fake_download)

    await manager.download_many(downloads, config)

    assert maximum_active == 2
    assert all(
        item.status == DownloadStatus.COMPLETED
        for item in downloads
    )


@pytest.mark.asyncio
async def test_download_many_rejects_duplicate_destinations(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "same.bin"

    downloads = [
        make_download("https://example.com/first", destination),
        make_download("https://example.com/second", destination),
    ]

    manager = DownloadManager()
    config = DownloadConfig(max_concurrent=2)

    with pytest.raises(ValueError, match="same destination"):
        await manager.download_many(downloads, config)


# ---------------------------------------------------------------------------
# Phase 6: pause/resume/cancel manager contract
# ---------------------------------------------------------------------------

async def test_manager_request_pause_marks_paused_and_is_idempotent() -> None:
    """request_pause/clear_pause/is_paused contract on DownloadManager."""
    from forgedl.downloader import DownloadManager

    mgr = DownloadManager()
    mgr.request_pause(1)
    assert mgr.is_paused(1)
    # Idempotent: a second request must not raise.
    mgr.request_pause(1)
    assert mgr.is_paused(1)
    mgr.clear_pause(1)
    assert not mgr.is_paused(1)
    # Clearing again is a no-op.
    mgr.clear_pause(1)


async def test_manager_request_pause_cancels_tracked_chunk_tasks() -> None:
    """request_pause cancels in-flight chunk tasks registered for the
    download, and only for that download."""
    from forgedl.downloader import DownloadManager

    mgr = DownloadManager()

    async def _sleep():
        await asyncio.sleep(30)

    t1 = asyncio.create_task(_sleep())
    t2 = asyncio.create_task(_sleep())
    mgr._chunk_tasks.setdefault(1, set()).update({t1, t2})

    mgr.request_pause(1)
    assert mgr.is_paused(1)
    await asyncio.sleep(0)
    assert t1.cancelled()
    assert t2.cancelled()


async def test_manager_request_pause_leaves_other_download_tasks_running() -> None:
    """request_pause only cancels tasks belonging to the target download."""
    from forgedl.downloader import DownloadManager

    mgr = DownloadManager()

    async def _sleep():
        await asyncio.sleep(30)

    t1 = asyncio.create_task(_sleep())
    t2 = asyncio.create_task(_sleep())
    mgr._chunk_tasks.setdefault(1, set()).add(t1)
    mgr._chunk_tasks.setdefault(2, set()).add(t2)

    mgr.request_pause(1)
    await asyncio.sleep(0)
    assert t1.cancelled()
    assert not t2.cancelled()
    t2.cancel()


async def test_download_chunks_skips_paused_download() -> None:
    """While a download is paused, no new chunk tasks are scheduled."""
    from forgedl.downloader import DownloadManager
    from forgedl.models import Chunk, ChunkStatus, DownloadConfig

    mgr = DownloadManager()
    chunk = Chunk(
        download_id=1,
        id=1,
        start_byte=0,
        end_byte=10,
        status=ChunkStatus.PENDING,
    )
    mgr._paused_download_ids.add(1)

    await mgr._download_chunks(None, None, [chunk], DownloadConfig(), "/tmp")

    # No chunk tasks were created for the paused download.
    assert mgr._chunk_tasks == {}
