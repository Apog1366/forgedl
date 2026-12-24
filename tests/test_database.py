
"""Tests for Forge-DL SQLite database."""

from pathlib import Path

import pytest

from forgedl.database import DownloadDatabase
from forgedl.models import Download, DownloadStatus


def make_download(download_id: int = 1) -> Download:
    return Download(
        id=download_id,
        url="https://example.com/file.zip",
        output_path=Path("/tmp/file.zip"),
        total_bytes=1024,
        downloaded_bytes=512,
        status=DownloadStatus.DOWNLOADING,
        etag='"abc123"',
        last_modified="Wed, 01 Jan 2025 12:00:00 GMT",
        created_at=1000,
        updated_at=2000,
    )


def test_database_creates_file_and_table(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "downloads.db"
    database = DownloadDatabase(db_path)

    database.connect()

    assert db_path.is_file()
    assert database.connection is not None

    database.close()


def test_add_and_get_download(tmp_path: Path) -> None:
    database = DownloadDatabase(tmp_path / "downloads.db")
    database.connect()

    download = make_download()
    database.add_download(download)

    retrieved = database.get_download(1)

    assert retrieved == download

    database.close()


def test_list_downloads(tmp_path: Path) -> None:
    database = DownloadDatabase(tmp_path / "downloads.db")
    database.connect()

    first = make_download(1)
    second = make_download(2)

    database.add_download(first)
    database.add_download(second)

    downloads = database.list_downloads()

    assert len(downloads) == 2
    assert {item.id for item in downloads} == {1, 2}

    database.close()


def test_update_download(tmp_path: Path) -> None:
    database = DownloadDatabase(tmp_path / "downloads.db")
    database.connect()

    download = make_download()
    database.add_download(download)

    download.downloaded_bytes = 1024
    download.status = DownloadStatus.COMPLETED
    download.updated_at = 3000

    database.update_download(download)

    retrieved = database.get_download(1)

    assert retrieved is not None
    assert retrieved.downloaded_bytes == 1024
    assert retrieved.status == DownloadStatus.COMPLETED
    assert retrieved.updated_at == 3000

    database.close()


def test_get_nonexistent_download_returns_none(tmp_path: Path) -> None:
    database = DownloadDatabase(tmp_path / "downloads.db")
    database.connect()

    assert database.get_download(999) is None

    database.close()


def test_update_nonexistent_download_raises_error(tmp_path: Path) -> None:
    database = DownloadDatabase(tmp_path / "downloads.db")
    database.connect()

    with pytest.raises(ValueError):
        database.update_download(make_download(999))

    database.close()


def test_database_persists_after_reconnection(tmp_path: Path) -> None:
    db_path = tmp_path / "downloads.db"

    first_connection = DownloadDatabase(db_path)
    first_connection.connect()
    first_connection.add_download(make_download())
    first_connection.close()

    second_connection = DownloadDatabase(db_path)
    second_connection.connect()

    retrieved = second_connection.get_download(1)

    assert retrieved is not None
    assert retrieved.url == "https://example.com/file.zip"
    assert retrieved.downloaded_bytes == 512

    second_connection.close()


def test_database_rejects_operations_when_disconnected(
    tmp_path: Path,
) -> None:
    database = DownloadDatabase(tmp_path / "downloads.db")

    with pytest.raises(RuntimeError, match="Database is not connected"):
        database.list_downloads()


def test_database_shared_connection_usable_from_multiple_threads(
    tmp_path: Path,
) -> None:
    """The shared connection (check_same_thread=False) must tolerate
    concurrent access from the event loop thread and executor threads.

    The service offloads snapshot reads to executor threads
    (run_in_executor), while event-loop handlers call the database
    directly. With sqlite3 built in serialized mode (threadsafety >= 1)
    these concurrent accesses are safe.
    """
    import threading

    database = DownloadDatabase(tmp_path / "downloads.db")
    database.connect()
    database.add_download(make_download())

    barrier = threading.Barrier(4)
    errors: list = []

    def worker() -> None:
        try:
            # Wait until all threads (3 workers + main) are ready,
            # then hammer the shared connection concurrently.
            barrier.wait(timeout=5)
            for _ in range(50):
                assert database.get_download(1) is not None
                database.list_downloads()
        except Exception as exc:  # pragma: no cover - only on failure
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(3)]
    for thread in threads:
        thread.start()
    try:
        barrier.wait(timeout=5)
        for _ in range(20):
            assert database.get_download(1) is not None
    finally:
        for thread in threads:
            thread.join(timeout=5)

    assert not errors, errors
    database.close()


def test_update_download_preserves_unlisted_chunk_rows(tmp_path: Path) -> None:
    """update_download must not delete chunk rows that are not in the
    passed chunk list (chunk tasks may update rows via update_chunk)."""
    from forgedl.models import Chunk, ChunkStatus

    database = DownloadDatabase(tmp_path / "downloads.db")
    database.connect()

    download = make_download()
    database.add_download(download)

    chunk = Chunk(
        download_id=1,
        id=1,
        start_byte=0,
        end_byte=10,
        status=ChunkStatus.COMPLETED,
    )
    database.replace_chunks(1, [chunk])

    # A stale update whose chunk list is empty must not delete the row.
    database.update_download(make_download())

    chunks = database.get_chunks(1)
    assert len(chunks) == 1
    assert chunks[0].id == 1

    database.close()
