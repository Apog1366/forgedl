"""The limit on downloads at once, ``max_concurrent_files`` (#124).

Upstream's tests of its global download limit, adapted to this service: a
download past the limit waits as it was recorded (pending, for one added),
first come first served; a pause or a cancel stops it as it stops any pending
download (#15); a raised limit starts it; a stop leaves it paused and never
started (#69). The service, the downloader and the database are the real
ones, and the files come from a local server whose ``/hold/`` requests wait
for the test.
"""

import asyncio
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from forgedl.database import DownloadDatabase
from forgedl.downloader import DownloadManager
from forgedl.models import Download, DownloadConfig, DownloadStatus
from forgedl.service.download_handler import DownloadService
from forgedl.service.lifecycle import ServiceLifecycle
from forgedl.service.slots import DownloadSlots

from .browser_server import FileServer

PAYLOAD = bytes(range(256)) * 40
NAMES = ("a.bin", "b.bin", "c.bin")


async def _until(check, timeout: float = 10.0) -> None:
    """Wait until ``check()`` is true, at most ``timeout`` seconds."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not check():
        assert loop.time() < deadline, "timed out"
        await asyncio.sleep(0.02)


# -- the slots ----------------------------------------------------------------


class TestDownloadSlots:
    @staticmethod
    def _holder(slots: DownloadSlots, entered: list[int], number: int):
        """A task that takes a slot, notes it in ``entered``, and holds it until
        its event is set."""
        release = asyncio.Event()

        async def hold() -> None:
            async with slots:
                entered.append(number)
                await release.wait()

        return asyncio.create_task(hold()), release

    async def test_at_most_the_limit_run_first_come_first_served(self) -> None:
        slots = DownloadSlots(lambda: 2)
        entered: list[int] = []
        holders = [self._holder(slots, entered, n) for n in range(4)]
        await asyncio.sleep(0.01)
        assert entered == [0, 1]

        holders[1][1].set()
        await _until(lambda: entered == [0, 1, 2])
        holders[0][1].set()
        await _until(lambda: entered == [0, 1, 2, 3])
        assert slots.taken == 2

        for _, release in holders:
            release.set()
        await asyncio.gather(*(task for task, _ in holders))
        assert slots.taken == 0

    async def test_a_task_cancelled_while_it_waits_takes_no_slot(self) -> None:
        slots = DownloadSlots(lambda: 1)
        entered: list[int] = []
        first, release_first = self._holder(slots, entered, 0)
        second, _ = self._holder(slots, entered, 1)
        third, release_third = self._holder(slots, entered, 2)
        await asyncio.sleep(0.01)

        second.cancel()
        await asyncio.sleep(0.01)
        release_first.set()
        await _until(lambda: entered == [0, 2])

        assert second.cancelled()
        assert slots.taken == 1
        release_third.set()
        await asyncio.gather(first, third)
        assert slots.taken == 0

    async def test_a_raised_limit_starts_those_that_wait(self) -> None:
        limit = 1
        slots = DownloadSlots(lambda: limit)
        entered: list[int] = []
        holders = [self._holder(slots, entered, n) for n in range(3)]
        await asyncio.sleep(0.01)
        assert entered == [0]

        limit = 3
        slots.wake()
        await _until(lambda: entered == [0, 1, 2])

        for _, release in holders:
            release.set()
        await asyncio.gather(*(task for task, _ in holders))

    async def test_close_ends_every_wait_and_refuses_the_next(self) -> None:
        slots = DownloadSlots(lambda: 1)
        entered: list[int] = []
        first, release_first = self._holder(slots, entered, 0)
        second, _ = self._holder(slots, entered, 1)
        await asyncio.sleep(0.01)

        slots.close()
        with pytest.raises(asyncio.CancelledError):
            await second
        with pytest.raises(asyncio.CancelledError):
            async with slots:
                pass

        # The one that runs runs on, and gives its slot back.
        release_first.set()
        await first
        assert entered == [0]
        assert slots.taken == 0


# -- the service ----------------------------------------------------------------


@pytest.fixture
def files():
    server = FileServer({f"/{name}": PAYLOAD for name in NAMES}).start()
    yield server
    server.stop()


@pytest.fixture
def make_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A service with the real downloader and database, ``limit`` downloads at
    once, saving into ``tmp_path / "out"``."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "run").mkdir()
    (tmp_path / "out").mkdir()
    made: list[DownloadService] = []

    def make(limit: int) -> DownloadService:
        service = DownloadService(ServiceLifecycle(str(tmp_path / "run")))
        service.database = DownloadDatabase(tmp_path / "forgedl.db")
        service.database.connect()
        service.config = DownloadConfig(retry_attempts=0, max_concurrent_files=limit)
        service.download_manager = DownloadManager(
            progress_callback=service._create_progress_callbacks(),
            database=service.database,
        )
        service._configure_download_manager()
        made.append(service)
        return service

    yield make
    for service in made:
        for task in service.download_tasks.values():
            task.cancel()
        service.database.close()


def _add(service: DownloadService, files: FileServer, tmp_path: Path) -> list[int]:
    """Add a download of each file, through ``/hold/``; their ids in order."""
    return [
        service.add_download(
            {
                "url": files.url(f"/hold/{name}"),
                "output_path": str(tmp_path / "out" / name),
            }
        )["download_id"]
        for name in NAMES
    ]


def _fetched(files: FileServer) -> set[str]:
    """The files the server was asked for."""
    return {Path(urlsplit(seen.path).path).name for seen in list(files.seen)}


def _status(service: DownloadService, download_id: int) -> DownloadStatus:
    return service.database.get_download(download_id).status


async def _finish(service: DownloadService) -> None:
    """Wait for every download task the service holds to end."""
    while service.download_tasks:
        await asyncio.wait_for(
            asyncio.gather(*list(service.download_tasks.values())), 10
        )


async def test_a_download_past_the_limit_waits_pending_for_a_slot(
    make_service, files: FileServer, tmp_path: Path
) -> None:
    service = make_service(limit=2)
    a, b, c = _add(service, files, tmp_path)

    await _until(lambda: _fetched(files) == {"a.bin", "b.bin"})
    await asyncio.sleep(0.2)
    assert _fetched(files) == {"a.bin", "b.bin"}
    assert _status(service, c) == DownloadStatus.PENDING
    assert c in service.download_tasks

    files.release()
    await _finish(service)

    for download_id, name in zip((a, b, c), NAMES, strict=True):
        record = service.database.get_download(download_id)
        assert record.status == DownloadStatus.COMPLETED, record.error
        assert (tmp_path / "out" / name).read_bytes() == PAYLOAD
    assert service.download_slots.taken == 0


async def test_a_waiting_download_paused_is_never_fetched_until_resumed(
    make_service, files: FileServer, tmp_path: Path
) -> None:
    """A pause of a download that waits for a slot pauses it (#15): it leaves
    the line, and a resume puts it back in."""
    service = make_service(limit=1)
    a, b, c = _add(service, files, tmp_path)
    await _until(lambda: _fetched(files) == {"a.bin"})

    assert service.pause_download({"download_id": b}) == {"status": "paused"}
    assert service.cancel_download({"download_id": c}) == {"status": "cancelled"}
    files.release()
    await _finish(service)

    assert _status(service, a) == DownloadStatus.COMPLETED
    assert _status(service, b) == DownloadStatus.PAUSED
    assert _status(service, c) == DownloadStatus.CANCELLED
    assert _fetched(files) == {"a.bin"}
    assert not (tmp_path / "out" / "b.bin").exists()

    assert service.resume_download({"download_id": b}) == {"status": "resumed"}
    await _finish(service)
    assert _status(service, b) == DownloadStatus.COMPLETED
    assert (tmp_path / "out" / "b.bin").read_bytes() == PAYLOAD


async def test_resume_all_past_the_limit_leaves_those_that_wait_pending(
    make_service, files: FileServer, tmp_path: Path
) -> None:
    """#140: a resumed download that waits for a slot is pending, as an added
    one, not downloading with no byte moving; it is downloading once it
    starts."""
    service = make_service(limit=1)
    for download_id, name in enumerate(NAMES, start=1):
        service.database.add_download(
            Download(
                id=download_id,
                url=files.url(f"/hold/{name}"),
                output_path=tmp_path / "out" / name,
                status=DownloadStatus.PAUSED,
            )
        )
    ids = (1, 2, 3)

    reply = service.bulk_resume_downloads({})

    assert reply["summary"]["resumed"] == 3

    def downloading() -> list[int]:
        return [i for i in ids if _status(service, i) == DownloadStatus.DOWNLOADING]

    await _until(lambda: len(downloading()) == 1)
    await asyncio.sleep(0.2)
    [running] = downloading()
    waiting = [i for i in ids if i != running]
    assert _fetched(files) == {NAMES[running - 1]}
    assert [_status(service, i) for i in waiting] == [DownloadStatus.PENDING] * 2
    for download_id in waiting:
        info = service.get_download({"download_id": download_id})["download"]
        assert info["status"] == "pending"
    shown = {s.id: s.status for s in service.stream_snapshot().downloads}
    assert shown == {
        i: "downloading" if i == running else "pending" for i in ids
    }

    files.release()
    await _finish(service)
    for download_id, name in zip(ids, NAMES, strict=True):
        record = service.database.get_download(download_id)
        assert record.status == DownloadStatus.COMPLETED, record.error
        assert (tmp_path / "out" / name).read_bytes() == PAYLOAD


async def test_a_raised_limit_starts_the_downloads_that_wait(
    make_service, files: FileServer, tmp_path: Path
) -> None:
    service = make_service(limit=1)
    _add(service, files, tmp_path)
    await _until(lambda: _fetched(files) == {"a.bin"})

    reply = service.set_config({"max_concurrent_files": 3})

    assert reply["status"] == "updated"
    await _until(lambda: _fetched(files) == set(NAMES))
    files.release()
    await _finish(service)


async def test_a_download_that_waits_takes_the_settings_as_it_starts(
    make_service, files: FileServer, tmp_path: Path
) -> None:
    """#140: a download that waits for its slot while a SET_CONFIG changes
    max_http_requests starts under the new limit. It held the settings of when
    it was added, and failed as it started: 'HTTP concurrency limit changed
    from 2 to 8'."""
    service = make_service(limit=1)
    ids = _add(service, files, tmp_path)
    await _until(lambda: _fetched(files) == {"a.bin"})

    reply = service.set_config({"max_http_requests": 2})

    assert reply["status"] == "updated"
    files.release()
    await _finish(service)
    for download_id, name in zip(ids, NAMES, strict=True):
        record = service.database.get_download(download_id)
        assert record.status == DownloadStatus.COMPLETED, record.error
        assert (tmp_path / "out" / name).read_bytes() == PAYLOAD
    assert _fetched(files) == set(NAMES)


async def test_a_stop_leaves_a_waiting_download_paused_and_never_started(
    make_service, files: FileServer, tmp_path: Path
) -> None:
    """No download starts while a stop waits (#69): one that waits for a slot
    is stopped at once and left paused, as the stop leaves those it stops."""
    service = make_service(limit=1)
    a, b, c = _add(service, files, tmp_path)
    await _until(lambda: _fetched(files) == {"a.bin"})

    stopping = asyncio.create_task(service.shutdown(timeout=10))
    await _until(
        lambda: _status(service, b) == _status(service, c) == DownloadStatus.PAUSED
    )
    files.release()
    await stopping

    assert _status(service, a) == DownloadStatus.COMPLETED
    assert _fetched(files) == {"a.bin"}
