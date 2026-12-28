"""A change of a download's status moves its ``updated_at`` (#176).

``info`` showed Updated equal to Created for a download that ran for 40
seconds and completed: no save of a status moved ``updated_at``, which
``list`` orders by. The service here is the real one, with the real
downloader, against a local server; its database reads a clock the test sets,
so each change is seen at a time of its own. The records reach ``info`` and
``list`` as they would over the socket. The last test takes the report's own
steps on the service's own process, with the system's clock.
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

import forgedl.api as api
import forgedl.cli as cli
from forgedl.database import DownloadDatabase
from forgedl.models import Download, DownloadStatus
from forgedl.service import download_handler
from forgedl.service.download_handler import DownloadService
from forgedl.service.lifecycle import ServiceLifecycle
from forgedl.utils import format_time

from .browser_server import FileServer
from .test_stream_downloads import OneStreamServer

S = DownloadStatus

# 400 KB at 200 KB a second, in one stream: two seconds to download.
SLOW = bytes(i % 251 for i in range(400 * 1000))


class Clock:
    """The service database's clock: the Unix time :attr:`now`, which the test
    sets. It starts ten minutes ahead of the system's, so a time the system's
    clock gives (a record's ``created_at``) is earlier than any it gives."""

    def __init__(self) -> None:
        self.now = float(int(time.time()) + 600)

    def __call__(self) -> float:
        return self.now


class Server(OneStreamServer):
    """The one-stream server, which calls :attr:`on_request` with each request
    before it answers."""

    def __init__(self) -> None:
        super().__init__()
        self.on_request = lambda request: None

    async def handle(self, request):
        self.on_request(request)
        return await super().handle(request)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
async def server():
    files = await Server().start()
    yield files
    await files.stop()


@pytest.fixture
async def service(tmp_path, monkeypatch, clock):
    """The service as it starts, its database on the test's clock."""
    monkeypatch.setattr(
        download_handler,
        "DownloadDatabase",
        lambda path: DownloadDatabase(path, clock=clock),
    )
    runtime = tmp_path / "rt"
    runtime.mkdir()
    lifecycle = ServiceLifecycle(str(runtime))
    assert lifecycle.acquire_singleton_lock()
    svc = DownloadService(lifecycle, runtime)
    await svc.initialize()
    yield svc
    try:
        await svc.shutdown(timeout=1.0)
    finally:
        lifecycle.release_singleton_lock()


@pytest.fixture
def commands(service, monkeypatch):
    """Run a CLI command against the service, its replies as the socket gives
    them; returns its output."""

    def send(method: str, params: dict):
        return True, getattr(service, method.lower())(params), None

    monkeypatch.setattr(cli, "client", api.ServiceAPI(send))
    monkeypatch.setattr(api, "is_running", lambda: True)
    monkeypatch.setattr(cli, "console", Console(width=200, color_system=None))

    def run(*args: str) -> str:
        result = CliRunner().invoke(cli.app, list(args))
        assert result.exit_code == 0, result.output
        return result.output

    return run


def _record(service: DownloadService, download_id: int) -> Download:
    return service.database.get_download(download_id)


async def _until(condition, what: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f"not {what} after {timeout} s")
        await asyncio.sleep(0.02)


async def _status(service, download_id: int, status: DownloadStatus) -> Download:
    """The record once it is in ``status``, with no task left running for it."""
    await _until(
        lambda: _record(service, download_id).status is status
        and download_id not in service.download_tasks,
        status.value,
    )
    return _record(service, download_id)


def _add(service, server, tmp_path, kind: str) -> int:
    reply = service.add_download(
        {"url": server.url(kind), "output_path": str(tmp_path / f"{kind}.bin")}
    )
    return reply["download_id"]


async def _running(service, server, tmp_path, clock) -> tuple[int, int]:
    """A download of ``held`` added and running, its file growing: its id and
    the time it started. The one stream writes its bytes to the record only
    when it stops, so its file shows them."""
    started = int(clock.now)
    download_id = _add(service, server, tmp_path, "held")
    written = tmp_path / "held.bin"
    await _until(
        lambda: _record(service, download_id).status is S.DOWNLOADING
        and written.exists()
        and written.stat().st_size > 0,
        "transferring",
    )
    return download_id, started


async def test_a_download_that_completes_is_updated_at_its_completion(
    service, server, clock, tmp_path, commands
) -> None:
    """The download starts, runs for 45 seconds and completes: its record
    says running from its start, and Updated is its completion, later than
    Created, in the record and in ``info``."""
    download_id, started = await _running(service, server, tmp_path, clock)
    running = _record(service, download_id)

    clock.now += 45
    server.released.set()
    completed = await _status(service, download_id, S.COMPLETED)
    shown = commands("info", str(download_id))

    assert running.status is S.DOWNLOADING
    assert running.updated_at == started
    assert completed.updated_at == started + 45
    assert completed.created_at < started
    assert completed.created_at == running.created_at
    assert f"Created: {format_time(completed.created_at)}" in shown
    assert f"Updated: {format_time(started + 45)}" in shown


async def test_a_pause_of_a_running_download_is_its_last_change(
    service, server, clock, tmp_path
) -> None:
    """A pause 30 seconds into the download moves its time; the download's
    task, which records the bytes it holds once it stops, keeps it."""
    download_id, started = await _running(service, server, tmp_path, clock)

    clock.now += 30
    assert service.pause_download({"download_id": download_id}) == {
        "status": "paused"
    }
    clock.now += 30
    paused = await _status(service, download_id, S.PAUSED)

    assert paused.updated_at == started + 30
    assert paused.downloaded_bytes > 0


async def test_a_failure_is_its_last_change(service, server, clock, tmp_path) -> None:
    """The server answers 404 20 seconds after the download started: the
    failure moves its time to then."""
    server.gone.add("plain")
    started = int(clock.now)
    server.on_request = lambda request: setattr(clock, "now", started + 20)

    download_id = _add(service, server, tmp_path, "plain")
    failed = await _status(service, download_id, S.FAILED)

    assert failed.updated_at == started + 20
    assert "404" in failed.error


async def test_retry_and_retry_all_move_it_back_to_pending_at_their_time(
    service, server, clock, tmp_path
) -> None:
    """A failed download retried is pending from the retry's time, and failed
    again from its failure's; then the same for retry-all."""
    server.gone.add("plain")
    download_id = _add(service, server, tmp_path, "plain")
    await _status(service, download_id, S.FAILED)
    base = int(clock.now)
    times = {}

    for name, retry, offset in (
        ("retry", lambda: service.retry_download({"download_id": download_id}), 100),
        ("retry-all", lambda: service.bulk_retry_downloads({}), 200),
    ):
        clock.now = base + offset
        failed_at = base + offset + 50
        server.on_request = lambda request, when=failed_at: setattr(clock, "now", when)
        retry()
        # The retry's own record, before its task first runs.
        times[name] = _record(service, download_id)
        times[f"{name} failed"] = await _status(service, download_id, S.FAILED)

    assert times["retry"].status is S.PENDING
    assert times["retry"].updated_at == base + 100
    assert times["retry failed"].updated_at == base + 150
    assert times["retry-all"].status is S.PENDING
    assert times["retry-all"].updated_at == base + 200
    assert times["retry-all failed"].updated_at == base + 250


async def test_list_shows_the_download_changed_last_first(
    service, server, clock, tmp_path, commands
) -> None:
    """Of three downloads added at once, the one changed last is listed
    first, then the one changed before it."""
    for download_id in (1, 2, 3):
        service.database.add_download(
            Download(
                id=download_id,
                url=server.url("plain", f"{download_id}.bin"),
                output_path=tmp_path / f"{download_id}.bin",
                status=S.PAUSED,
                created_at=1000,
                updated_at=1000,
            )
        )

    clock.now += 10
    service.cancel_download({"download_id": 2})
    clock.now += 10
    service.cancel_download({"download_id": 1})
    listed = service.list_downloads({})["downloads"]
    shown = commands("list")

    assert [(d["id"], d["status"]) for d in listed] == [
        (1, "cancelled"),
        (2, "cancelled"),
        (3, "paused"),
    ]
    rows = [line for line in shown.splitlines() if ".bin" in line]
    assert [row.replace("│", " ").split()[0] for row in rows] == ["1", "2", "3"]


def test_info_shows_a_download_that_ran_updated_at_its_end(
    tmp_path, monkeypatch
) -> None:
    """The report's own steps, on the service's own process and the system's
    clock: a download that runs for two seconds and completes, then ``info``,
    which shows Updated at its end, later than Created."""
    config = Path(os.environ["XDG_CONFIG_HOME"]) / "forgedl" / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text("max_concurrent_chunks_per_file = 1\n")
    monkeypatch.setattr(cli, "console", Console(width=200, color_system=None))
    files = FileServer({"/slow.bin": SLOW}, rate=200 * 1000).start()
    try:
        api.start_service(timeout=15)
        client = api.ServiceAPI()
        added = client.add(files.url("/slow.bin"), tmp_path / "slow.bin")
        deadline = time.monotonic() + 30
        while client.info(added.download_id).status != "completed":
            assert time.monotonic() < deadline, "not completed after 30 s"
            time.sleep(0.05)
        ended = int(time.time())
        record = client.info(added.download_id)
        shown = CliRunner().invoke(cli.app, ["info", str(added.download_id)])
    finally:
        files.stop()

    assert shown.exit_code == 0, shown.output
    assert record.created_at + 1 <= record.updated_at <= ended
    assert f"Created: {format_time(record.created_at)}" in shown.output
    assert f"Updated: {format_time(record.updated_at)}" in shown.output
