"""``pause --all`` pauses every running download, and ``resume --all`` resumes
them (#45).

``pause --all`` skipped each running download as ``already paused or not
active``: it took a download that had a task as one to skip, and every running
download has one. None was paused, and the summary counted them all Skipped.

With more downloads than ``max_concurrent_files``, ``pause --all`` paused the
downloading ones only, and the pending ones that waited for their turn started
as the paused ones freed their slots (#143).

The first test is the service on a real database, with a stand-in for the
downloader. The others are the real service as its own process, with the real
downloader, against a local server that sends the files slowly, and the CLI's
commands as a user gives them.
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter

import pytest
from rich.console import Console
from typer.testing import CliRunner

import forgedl.cli as cli
from forgedl import api
from forgedl.database import DownloadDatabase
from forgedl.models import Download, DownloadStatus
from forgedl.service.download_handler import DownloadService
from forgedl.service.lifecycle import ServiceLifecycle

from .browser_server import FileServer

# -- the service, in process -------------------------------------------------


class _Downloader:
    """Stands in for the DownloadManager: a download is recorded downloading,
    as the real one records it, and runs until its task is cancelled. It
    records each download it started and each one cancelled."""

    def __init__(self, database: DownloadDatabase) -> None:
        self.database = database
        self.started: list[int] = []
        self.cancelled: list[int] = []

    async def download(
        self, download: Download, config, site=None, owns_partial_file=False
    ) -> None:
        self.started.append(download.id)
        download.status = DownloadStatus.DOWNLOADING
        self.database.update_download(download)
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled.append(download.id)
            raise


@pytest.fixture
async def service(tmp_path, monkeypatch):
    database = DownloadDatabase(tmp_path / "forgedl.db")
    database.connect()
    service = DownloadService(ServiceLifecycle(str(tmp_path / "run")))
    service.database = database
    service.download_manager = _Downloader(database)
    monkeypatch.setattr(service.stream, "publish", lambda event_type, body: None)
    yield service
    tasks = list(service.download_tasks.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    database.close()


async def test_pause_all_stops_both_running_downloads_and_resume_all_resumes_them(
    service, tmp_path
) -> None:
    for name in ("a.bin", "b.bin"):
        service.add_download(
            {"url": f"http://127.0.0.1:9/{name}", "output_path": str(tmp_path / name)}
        )
    await asyncio.sleep(0)
    running = dict(service.download_tasks)
    assert sorted(running) == [1, 2]
    assert [service.database.get_download(i).status for i in (1, 2)] == [
        DownloadStatus.DOWNLOADING
    ] * 2

    paused = service.bulk_pause_downloads({})
    await asyncio.gather(*running.values(), return_exceptions=True)

    assert sorted(paused["results"], key=lambda r: r["download_id"]) == [
        {"download_id": 1, "status": "paused"},
        {"download_id": 2, "status": "paused"},
    ]
    assert paused["summary"] == {"eligible": 2, "paused": 2, "skipped": 0, "failed": 0}
    assert sorted(service.download_manager.cancelled) == [1, 2]
    assert all(task.done() for task in running.values())
    assert service.download_tasks == {}
    assert [service.database.get_download(i).status for i in (1, 2)] == [
        DownloadStatus.PAUSED
    ] * 2

    resumed = service.bulk_resume_downloads({})
    await asyncio.sleep(0)

    assert resumed["summary"] == {
        "eligible": 2,
        "resumed": 2,
        "skipped": 0,
        "failed": 0,
    }
    assert sorted(service.download_tasks) == [1, 2]
    assert sorted(service.download_manager.started[2:]) == [1, 2]
    assert [service.database.get_download(i).status for i in (1, 2)] == [
        DownloadStatus.DOWNLOADING
    ] * 2


# -- the real service, through the CLI ---------------------------------------

# 1 MiB at 256 KiB a second: four seconds each, time enough to pause both.
DATA = bytes(i % 251 for i in range(1024 * 1024))
FILES = ("/a.bin", "/b.bin")


@pytest.fixture
def slow_server():
    files = FileServer(dict.fromkeys(FILES, DATA), rate=256 * 1024).start()
    yield files
    files.stop()


def _until(condition, what: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError(f"not {what} after {timeout} s")


def _transferring(server: FileServer, path: str) -> bool:
    """Whether the download of ``path`` has asked for the file's bytes, past
    the range probe."""
    return any(
        r.method == "GET" and r.headers.get("Range") != "bytes=0-0"
        for r in server.requests_for(path)
    )


def _listed(output: str) -> dict[int, str]:
    """Each download's status in ``forgedl list``'s table, by its ID."""
    rows = {}
    for line in output.splitlines():
        cells = [cell.strip() for cell in line.split("│")]
        if len(cells) > 2 and cells[1].isdigit():
            rows[int(cells[1])] = cells[2]
    return rows


def test_pause_all_pauses_two_running_downloads_and_resume_all_finishes_them(
    slow_server, tmp_path, monkeypatch
):
    monkeypatch.setattr(cli, "console", Console(width=200, color_system=None))
    api.start_service(timeout=15)
    service = api.ServiceAPI()
    ids = [
        service.add(slow_server.url(path), tmp_path / path.lstrip("/")).download_id
        for path in FILES
    ]
    for path in FILES:
        _until(lambda path=path: _transferring(slow_server, path), "downloading")
    assert service.health().active_downloads == 2

    paused = CliRunner().invoke(cli.app, ["pause", "--all", "--yes"])
    _until(lambda: service.health().active_downloads == 0, "stopped")
    listed = CliRunner().invoke(cli.app, ["list"])

    assert paused.exit_code == 0, paused.output
    for download_id in ids:
        assert f"ID {download_id}: Paused" in paused.output
    assert "Paused: 2" in paused.output
    assert "Skipped: 0" in paused.output
    assert listed.exit_code == 0, listed.output
    assert _listed(listed.output) == dict.fromkeys(ids, "paused"), listed.output

    resumed = CliRunner().invoke(cli.app, ["resume", "--all", "--yes"])

    assert resumed.exit_code == 0, resumed.output
    for download_id in ids:
        assert f"ID {download_id}: Resumed" in resumed.output
    assert "Resumed: 2" in resumed.output
    for download_id in ids:
        _until(
            lambda download_id=download_id: (
                service.info(download_id).status == "completed"
            ),
            "completed",
            timeout=40,
        )
    for path in FILES:
        assert (tmp_path / path.lstrip("/")).read_bytes() == DATA


# -- more downloads than max_concurrent_files (#143) -------------------------

# Nine files, past the four downloads that run at once (max_concurrent_files's
# default), sent as slowly as the two above: four run, five wait.
LIMIT = 4
MANY = tuple(f"/{number}.bin" for number in range(1, 10))


@pytest.fixture
def slow_many():
    files = FileServer(dict.fromkeys(MANY, DATA), rate=256 * 1024).start()
    yield files
    files.stop()


def _list() -> dict[int, str]:
    """Each download's status, as ``forgedl list`` shows it."""
    listed = CliRunner().invoke(cli.app, ["list"])
    assert listed.exit_code == 0, listed.output
    return _listed(listed.output)


def test_pause_all_past_the_limit_pauses_those_that_wait_and_resume_all_keeps_it(
    slow_many, tmp_path, monkeypatch
):
    monkeypatch.setattr(cli, "console", Console(width=200, color_system=None))
    api.start_service(timeout=15)
    service = api.ServiceAPI()
    ids = [
        service.add(slow_many.url(path), tmp_path / path.lstrip("/")).download_id
        for path in MANY
    ]
    _until(
        lambda: Counter(_list().values()) == {"downloading": LIMIT, "pending": 5},
        "4 downloading and 5 pending",
    )

    paused = CliRunner().invoke(cli.app, ["pause", "--all", "-y"])
    time.sleep(3)
    listed = _list()

    assert paused.exit_code == 0, paused.output
    assert listed == dict.fromkeys(ids, "paused"), listed
    for download_id in ids:
        assert f"ID {download_id}: Paused" in paused.output
    assert "Paused: 9" in paused.output
    assert service.health().active_downloads == 0
    # Those that waited never started: only the four that ran asked for a byte.
    assert len([path for path in MANY if slow_many.requests_for(path)]) == LIMIT

    resumed = CliRunner().invoke(cli.app, ["resume", "--all", "-y"])

    assert resumed.exit_code == 0, resumed.output
    assert "Resumed: 9" in resumed.output
    _until(
        lambda: Counter(_list().values()) == {"downloading": LIMIT, "pending": 5},
        "4 downloading and 5 pending again",
    )
    # Each that waits starts as a running one ends, never past the limit.
    seen: list[Counter] = []

    def every_one_completed() -> bool:
        seen.append(Counter(d.status for d in service.list_downloads()))
        return seen[-1]["completed"] == len(ids)

    _until(every_one_completed, "completed", timeout=60)
    assert max(counted["downloading"] for counted in seen) == LIMIT, seen
    assert any(
        counted["completed"] and counted["downloading"] == LIMIT
        for counted in seen
    ), seen
    for path in MANY:
        assert (tmp_path / path.lstrip("/")).read_bytes() == DATA
