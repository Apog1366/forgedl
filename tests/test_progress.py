"""Tests for Forge-DL progress tracking."""

import time
from dataclasses import FrozenInstanceError

import pytest

from forgedl.progress import (
    ChunkProgress,
    DownloadProgress,
    ProgressCallbacks,
    ProgressTracker,
)


class TestDownloadProgress:
    """Tests for DownloadProgress snapshot."""

    def test_snapshot_construction(self) -> None:
        """Test creating a valid download progress snapshot."""
        progress = DownloadProgress(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=1024,
            total_bytes=4096,
            status="downloading",
            percentage=25.0,
            speed_bytes_per_sec=1024.0,
        )
        assert progress.download_id == 1
        assert progress.url == "https://example.com/file.bin"
        assert progress.filename == "file.bin"
        assert progress.downloaded_bytes == 1024
        assert progress.total_bytes == 4096
        assert progress.status == "downloading"
        assert progress.percentage == 25.0
        assert progress.speed_bytes_per_sec == 1024.0

    def test_snapshot_immutability(self) -> None:
        """Test that DownloadProgress is immutable."""
        progress = DownloadProgress(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=1024,
            total_bytes=4096,
            status="downloading",
            percentage=25.0,
            speed_bytes_per_sec=1024.0,
        )
        with pytest.raises(FrozenInstanceError):
            progress.downloaded_bytes = 2048

    def test_percentage_calculation(self) -> None:
        """Test percentage calculation in tracker."""
        callbacks = ProgressCallbacks()
        tracker = ProgressTracker(callbacks)

        received_progress = []

        def capture(progress: DownloadProgress) -> None:
            received_progress.append(progress)

        callbacks._on_download_progress = capture

        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=256,
            total_bytes=1024,
            status="downloading",
        )

        assert len(received_progress) == 1
        assert received_progress[0].percentage == 25.0

    def test_unknown_total_size(self) -> None:
        """Test handling of unknown total size."""
        callbacks = ProgressCallbacks()
        tracker = ProgressTracker(callbacks)

        received_progress = []

        def capture(progress: DownloadProgress) -> None:
            received_progress.append(progress)

        callbacks._on_download_progress = capture

        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=1024,
            total_bytes=None,
            status="downloading",
        )

        assert len(received_progress) == 1
        assert received_progress[0].percentage == 0.0
        assert received_progress[0].total_bytes is None

    def test_zero_byte_file(self) -> None:
        """Test handling of zero-byte files."""
        callbacks = ProgressCallbacks()
        tracker = ProgressTracker(callbacks)

        received_progress = []

        def capture(progress: DownloadProgress) -> None:
            received_progress.append(progress)

        callbacks._on_download_progress = capture

        tracker.update_download(
            download_id=1,
            url="https://example.com/empty.bin",
            filename="empty.bin",
            downloaded_bytes=0,
            total_bytes=0,
            status="completed",
        )

        assert len(received_progress) == 1
        assert received_progress[0].percentage == 0.0


class TestChunkProgress:
    """Tests for ChunkProgress snapshot."""

    def test_snapshot_construction(self) -> None:
        """Test creating a valid chunk progress snapshot."""
        progress = ChunkProgress(
            chunk_id=1,
            start_byte=0,
            end_byte=1024,
            downloaded_bytes=512,
            status="downloading",
            retries=0,
            error=None,
            percentage=50.0,
        )
        assert progress.chunk_id == 1
        assert progress.start_byte == 0
        assert progress.end_byte == 1024
        assert progress.downloaded_bytes == 512
        assert progress.status == "downloading"
        assert progress.retries == 0
        assert progress.error is None
        assert progress.percentage == 50.0

    def test_snapshot_immutability(self) -> None:
        """Test that ChunkProgress is immutable."""
        progress = ChunkProgress(
            chunk_id=1,
            start_byte=0,
            end_byte=1024,
            downloaded_bytes=512,
            status="downloading",
            retries=0,
            error=None,
            percentage=50.0,
        )
        with pytest.raises(FrozenInstanceError):
            progress.downloaded_bytes = 256

    def test_percentage_calculation(self) -> None:
        """Test percentage calculation for chunks."""
        progress = ChunkProgress(
            chunk_id=1,
            start_byte=100,
            end_byte=200,
            downloaded_bytes=50,
            status="downloading",
            retries=0,
            error=None,
            percentage=50.0,
        )
        assert progress.percentage == 50.0

    def test_zero_size_chunk(self) -> None:
        """Test handling of zero-size chunks."""
        progress = ChunkProgress(
            chunk_id=1,
            start_byte=0,
            end_byte=0,
            downloaded_bytes=0,
            status="completed",
            retries=0,
            error=None,
            percentage=0.0,
        )
        assert progress.percentage == 0.0


class TestProgressTracker:
    """Tests for ProgressTracker."""

    def test_independent_download_identities(self) -> None:
        """Test that downloads don't mix progress."""
        callbacks = ProgressCallbacks()
        tracker = ProgressTracker(callbacks)

        received = []

        def capture(progress: DownloadProgress) -> None:
            received.append(progress)

        callbacks._on_download_progress = capture

        tracker.update_download(
            download_id=1,
            url="https://example.com/file1.bin",
            filename="file1.bin",
            downloaded_bytes=100,
            total_bytes=200,
            status="downloading",
        )

        tracker.update_download(
            download_id=2,
            url="https://example.com/file2.bin",
            filename="file2.bin",
            downloaded_bytes=50,
            total_bytes=100,
            status="downloading",
        )

        assert len(received) == 2
        assert received[0].download_id == 1
        assert received[1].download_id == 2

    def test_interleaved_updates(self) -> None:
        """Test interleaved download and chunk updates."""
        callbacks = ProgressCallbacks()
        tracker = ProgressTracker(callbacks)

        download_progress = []
        chunk_progress = []

        def capture_download(progress: DownloadProgress) -> None:
            download_progress.append(progress)

        def capture_chunk(download_id: int, progress: ChunkProgress) -> None:
            chunk_progress.append((download_id, progress))

        callbacks._on_download_progress = capture_download
        callbacks._on_chunk_progress = capture_chunk

        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=100,
            total_bytes=1000,
            status="downloading",
        )

        tracker.update_chunk(
            download_id=1,
            chunk_id=1,
            start_byte=0,
            end_byte=500,
            downloaded_bytes=100,
            status="downloading",
            retries=0,
            error=None,
        )

        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=200,
            total_bytes=1000,
            status="downloading",
        )

        tracker.update_chunk(
            download_id=1,
            chunk_id=1,
            start_byte=0,
            end_byte=500,
            downloaded_bytes=200,
            status="completed",
            retries=0,
            error=None,
            force=True,
        )

        assert len(download_progress) == 2
        assert len(chunk_progress) == 2

    def test_speed_calculation(self) -> None:
        """Test speed calculation using time control."""
        callbacks = ProgressCallbacks()
        tracker = ProgressTracker(callbacks)

        received_progress = []

        def capture(progress: DownloadProgress) -> None:
            received_progress.append(progress)

        callbacks._on_download_progress = capture

        # Mock time to control speed calculation
        original_monotonic = time.monotonic
        time.monotonic = lambda: 0.0

        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=100,
            total_bytes=1000,
            status="downloading",
        )

        # Move time forward by 1 second
        time.monotonic = lambda: 1.0

        # Force the second report to bypass throttling so we can observe
        # the rolling-window speed over the 1 second interval.
        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=200,
            total_bytes=1000,
            status="downloading",
            force=True,
        )

        time.monotonic = original_monotonic

        assert len(received_progress) == 2
        # First update at t=0 with 100 bytes: no prior sample -> speed 0.
        # Second update at t=1 with 200 bytes: rolling window covers
        # (t=0, 100B) to (t=1, 200B) -> (200-100) / (1-0) = 100 B/s.
        assert received_progress[0].speed_bytes_per_sec == 0.0
        assert received_progress[1].speed_bytes_per_sec == 100.0

    def test_speed_rolling_window_smooths_jitter(self) -> None:
        """Speed should be a rolling average over a 1 second window."""
        callbacks = ProgressCallbacks()
        tracker = ProgressTracker(callbacks)

        received_progress = []

        def capture(progress: DownloadProgress) -> None:
            received_progress.append(progress)

        callbacks._on_download_progress = capture

        original_monotonic = time.monotonic
        # t=0: 100 bytes
        time.monotonic = lambda: 0.0
        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=100,
            total_bytes=1000,
            status="downloading",
            force=True,
        )
        # t=0.5: 150 bytes -> window has (0,100) and (0.5,150)
        time.monotonic = lambda: 0.5
        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=150,
            total_bytes=1000,
            status="downloading",
            force=True,
        )
        # t=1.5: 250 bytes -> sample at t=0 is outside the 1s window
        # (1.5 - 1.0 = 0.5 > 0), so window is (0.5,150) to (1.5,250)
        time.monotonic = lambda: 1.5
        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=250,
            total_bytes=1000,
            status="downloading",
            force=True,
        )

        time.monotonic = original_monotonic

        assert len(received_progress) == 3
        # t=0.5: (150-100)/(0.5-0) = 100 B/s
        assert received_progress[1].speed_bytes_per_sec == 100.0
        # t=1.5: (250-150)/(1.5-0.5) = 100 B/s (old t=0 sample evicted)
        assert received_progress[2].speed_bytes_per_sec == 100.0

    def test_speed_window_evicts_stale_samples(self) -> None:
        """Samples older than the window must not contribute to speed."""
        callbacks = ProgressCallbacks()
        tracker = ProgressTracker(callbacks)

        received_progress = []

        def capture(progress: DownloadProgress) -> None:
            received_progress.append(progress)

        callbacks._on_download_progress = capture

        original_monotonic = time.monotonic
        # t=0: 1000 bytes
        time.monotonic = lambda: 0.0
        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=1000,
            total_bytes=10000,
            status="downloading",
            force=True,
        )
        # t=2.0: 1100 bytes -> the t=0 sample is 2s old, outside the 1s window
        time.monotonic = lambda: 2.0
        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=1100,
            total_bytes=10000,
            status="downloading",
            force=True,
        )

        time.monotonic = original_monotonic

        assert len(received_progress) == 2
        # Only one sample in the window -> speed 0.0
        assert received_progress[1].speed_bytes_per_sec == 0.0

    def test_speed_resume_does_not_double_count(self) -> None:
        """A resume that reports fewer bytes must not produce negative speed."""
        callbacks = ProgressCallbacks()
        tracker = ProgressTracker(callbacks)

        received_progress = []

        def capture(progress: DownloadProgress) -> None:
            received_progress.append(progress)

        callbacks._on_download_progress = capture

        original_monotonic = time.monotonic
        # t=0: 500 bytes
        time.monotonic = lambda: 0.0
        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=500,
            total_bytes=1000,
            status="downloading",
            force=True,
        )
        # t=1.0: resume from 250 bytes (file truncated on server) -> bytes
        # regressed, speed must be clamped to 0, not negative.
        time.monotonic = lambda: 1.0
        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=250,
            total_bytes=1000,
            status="downloading",
            force=True,
        )

        time.monotonic = original_monotonic

        assert len(received_progress) == 2
        assert received_progress[1].speed_bytes_per_sec == 0.0

    def test_interleaved_updates(self) -> None:
        """Test interleaved download and chunk updates."""
        callbacks = ProgressCallbacks()
        tracker = ProgressTracker(callbacks)

        download_progress = []
        chunk_progress = []

        def capture_download(progress: DownloadProgress) -> None:
            download_progress.append(progress)

        def capture_chunk(download_id: int, progress: ChunkProgress) -> None:
            chunk_progress.append((download_id, progress))

        callbacks._on_download_progress = capture_download
        callbacks._on_chunk_progress = capture_chunk

        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=100,
            total_bytes=1000,
            status="downloading",
        )

        tracker.update_chunk(
            download_id=1,
            chunk_id=1,
            start_byte=0,
            end_byte=500,
            downloaded_bytes=100,
            status="downloading",
            retries=0,
            error=None,
        )

        # Force the second download report to bypass throttling.
        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=200,
            total_bytes=1000,
            status="downloading",
            force=True,
        )

        tracker.update_chunk(
            download_id=1,
            chunk_id=1,
            start_byte=0,
            end_byte=500,
            downloaded_bytes=200,
            status="completed",
            retries=0,
            error=None,
            force=True,
        )

        assert len(download_progress) == 2
        assert len(chunk_progress) == 2
        """Test completion callback dispatch."""
        completed_ids = []

        def on_complete(download_id: int) -> None:
            completed_ids.append(download_id)

        callbacks = ProgressCallbacks(on_download_complete=on_complete)
        tracker = ProgressTracker(callbacks)

        tracker.complete(1)
        tracker.complete(2)

        assert completed_ids == [1, 2]

    def test_error_callback(self) -> None:
        """Test error callback dispatch."""
        errors = []

        def on_error(download_id: int, error: str) -> None:
            errors.append((download_id, error))

        callbacks = ProgressCallbacks(on_download_error=on_error)
        tracker = ProgressTracker(callbacks)

        tracker.error(1, "Connection failed")
        tracker.error(2, "Timeout")

        assert errors == [(1, "Connection failed"), (2, "Timeout")]

    def test_callback_exceptions_not_propagated(self) -> None:
        """Test that callback exceptions don't propagate."""
        def failing_callback(progress: DownloadProgress) -> None:
            raise RuntimeError("Callback failed")

        callbacks = ProgressCallbacks(on_download_progress=failing_callback)
        tracker = ProgressTracker(callbacks)

        # Should not raise
        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=100,
            total_bytes=1000,
            status="downloading",
        )

    def test_invalid_progress_values(self) -> None:
        """Test validation of invalid progress values."""
        with pytest.raises(ValueError):
            DownloadProgress(
                download_id=1,
                url="https://example.com/file.bin",
                filename="file.bin",
                downloaded_bytes=-1,
                total_bytes=1000,
                status="downloading",
                percentage=0.0,
                speed_bytes_per_sec=0.0,
            )

        with pytest.raises(ValueError):
            DownloadProgress(
                download_id=1,
                url="https://example.com/file.bin",
                filename="file.bin",
                downloaded_bytes=101,
                total_bytes=100,
                status="downloading",
                percentage=0.0,
                speed_bytes_per_sec=0.0,
            )

        with pytest.raises(ValueError):
            ChunkProgress(
                chunk_id=1,
                start_byte=100,
                end_byte=50,
                downloaded_bytes=0,
                status="pending",
                retries=0,
                error=None,
                percentage=0.0,
            )

        with pytest.raises(ValueError):
            ChunkProgress(
                chunk_id=1,
                start_byte=0,
                end_byte=100,
                downloaded_bytes=200,
                status="downloading",
                retries=0,
                error=None,
                percentage=0.0,
            )


class TestProgressCallbacks:
    """Tests for ProgressCallbacks."""

    def test_none_callbacks(self) -> None:
        """Test ProgressCallbacks with no callbacks."""
        callbacks = ProgressCallbacks()
        # Should not raise
        callbacks.on_download_progress(
            DownloadProgress(
                download_id=1,
                url="https://example.com/file.bin",
                filename="file.bin",
                downloaded_bytes=100,
                total_bytes=1000,
                status="downloading",
                percentage=10.0,
                speed_bytes_per_sec=100.0,
            )
        )
        callbacks.on_download_complete(1)
        callbacks.on_download_error(1, "error")
        callbacks.on_chunk_progress(1, ChunkProgress(
            chunk_id=1,
            start_byte=0,
            end_byte=100,
            downloaded_bytes=50,
            status="downloading",
            retries=0,
            error=None,
            percentage=50.0,
        ))

    def test_callback_with_all_handlers(self) -> None:
        """Test ProgressCallbacks with all handlers."""
        events = []

        def on_download_progress(progress: DownloadProgress) -> None:
            events.append(("download_progress", progress.download_id))

        def on_download_complete(download_id: int) -> None:
            events.append(("download_complete", download_id))

        def on_download_error(download_id: int, error: str) -> None:
            events.append(("download_error", download_id, error))

        def on_chunk_progress(download_id: int, progress: ChunkProgress) -> None:
            events.append(("chunk_progress", download_id, progress.chunk_id))

        callbacks = ProgressCallbacks(
            on_download_progress=on_download_progress,
            on_download_complete=on_download_complete,
            on_download_error=on_download_error,
            on_chunk_progress=on_chunk_progress,
        )

        callbacks.on_download_progress(
            DownloadProgress(
                download_id=1,
                url="https://example.com/file.bin",
                filename="file.bin",
                downloaded_bytes=100,
                total_bytes=1000,
                status="downloading",
                percentage=10.0,
                speed_bytes_per_sec=100.0,
            )
        )
        callbacks.on_download_complete(1)
        callbacks.on_download_error(1, "test error")
        callbacks.on_chunk_progress(1, ChunkProgress(
            chunk_id=1,
            start_byte=0,
            end_byte=100,
            downloaded_bytes=50,
            status="downloading",
            retries=0,
            error=None,
            percentage=50.0,
        ))

        assert ("download_progress", 1) in events
        assert ("download_complete", 1) in events
        assert ("download_error", 1, "test error") in events
        assert ("chunk_progress", 1, 1) in events


class TestSpeedRegression:
    """Regression tests for rolling-window speed calculation.

    These tests use a mocked ``time.monotonic`` so speed readings are
    deterministic regardless of wall-clock time.
    """

    def _make_tracker(self, received: list) -> ProgressTracker:
        callbacks = ProgressCallbacks()

        def capture(progress: DownloadProgress) -> None:
            received.append(progress)

        callbacks._on_download_progress = capture
        tracker = ProgressTracker(callbacks)
        return tracker

    def test_speed_calculation_over_multiple_sampling_intervals(self) -> None:
        """Speed must be the rolling average over the 1 second window.

        With a constant transfer rate of 1000 bytes/sec, every sampling
        interval must report ~1000 B/s (previously an EMA smoothed the
        readings, hiding the actual rate).
        """
        received: list[DownloadProgress] = []
        tracker = self._make_tracker(received)

        original_monotonic = time.monotonic
        clock = {"t": 0.0}
        time.monotonic = lambda: clock["t"]

        try:
            tracker.update_download(
                download_id=1,
                url="https://example.com/file.bin",
                filename="file.bin",
                downloaded_bytes=0,
                total_bytes=4000,
                status="downloading",
                force=True,
            )
            clock["t"] = 0.5
            tracker.update_download(
                download_id=1,
                url="https://example.com/file.bin",
                filename="file.bin",
                downloaded_bytes=500,
                total_bytes=4000,
                status="downloading",
                force=True,
            )
            clock["t"] = 1.0
            tracker.update_download(
                download_id=1,
                url="https://example.com/file.bin",
                filename="file.bin",
                downloaded_bytes=1000,
                total_bytes=4000,
                status="downloading",
                force=True,
            )
            clock["t"] = 1.5
            tracker.update_download(
                download_id=1,
                url="https://example.com/file.bin",
                filename="file.bin",
                downloaded_bytes=1500,
                total_bytes=4000,
                status="downloading",
                force=True,
            )
        finally:
            time.monotonic = original_monotonic

        assert len(received) == 4
        # Constant rate of 1000 B/s over each 1 second rolling window.
        for progress in received[1:]:
            assert progress.speed_bytes_per_sec == pytest.approx(1000.0)

    def test_speed_uses_window_not_last_interval(self) -> None:
        """A burst followed by a pause must not produce a misleading
        instantaneous speed (the old EMA could report the burst rate)."""
        received: list[DownloadProgress] = []
        tracker = self._make_tracker(received)

        original_monotonic = time.monotonic
        clock = {"t": 0.0}
        time.monotonic = lambda: clock["t"]

        try:
            tracker.update_download(
                download_id=1,
                url="https://example.com/file.bin",
                filename="file.bin",
                downloaded_bytes=0,
                total_bytes=1000,
                status="downloading",
                force=True,
            )
            # Burst: 500 bytes in 0.5s (1000 B/s).
            clock["t"] = 0.5
            tracker.update_download(
                download_id=1,
                url="https://example.com/file.bin",
                filename="file.bin",
                downloaded_bytes=500,
                total_bytes=1000,
                status="downloading",
                force=True,
            )
            # Pause: no new bytes.
            clock["t"] = 1.5
            tracker.update_download(
                download_id=1,
                url="https://example.com/file.bin",
                filename="file.bin",
                downloaded_bytes=500,
                total_bytes=1000,
                status="downloading",
                force=True,
            )
        finally:
            time.monotonic = original_monotonic

        assert len(received) == 3
        # At t=1.5 the window covers (0.5, 500) -> (1.5, 500): zero
        # bytes over one second, so speed must be 0 (not the burst's
        # instantaneous 1000 B/s).
        assert received[-1].speed_bytes_per_sec == pytest.approx(0.0)

    def test_counter_reset_and_completed_chunks(self) -> None:
        """Counter resets (bytes going backwards) and completed chunks
        must be reported without double counting transferred bytes."""
        received: list[DownloadProgress] = []
        chunk_received: list[ChunkProgress] = []

        callbacks = ProgressCallbacks()

        def capture_download(progress: DownloadProgress) -> None:
            received.append(progress)

        def capture_chunk(_download_id: int, progress: ChunkProgress) -> None:
            chunk_received.append(progress)

        callbacks._on_download_progress = capture_download
        callbacks._on_chunk_progress = capture_chunk
        tracker = ProgressTracker(callbacks)

        # Chunk transition: downloading -> completed with final bytes.
        tracker.update_chunk(
            download_id=1,
            chunk_id=1,
            start_byte=0,
            end_byte=100,
            downloaded_bytes=50,
            status="downloading",
            retries=0,
            error=None,
        )
        tracker.update_chunk(
            download_id=1,
            chunk_id=1,
            start_byte=0,
            end_byte=100,
            downloaded_bytes=100,
            status="completed",
            retries=0,
            error=None,
            force=True,
        )

        # Download reaches completion with full byte count.
        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=1000,
            total_bytes=1000,
            status="completed",
            force=True,
        )
        # Counter reset: download reports fewer bytes than before (e.g.
        # a restart from scratch). Speed must not go negative.
        tracker.update_download(
            download_id=1,
            url="https://example.com/file.bin",
            filename="file.bin",
            downloaded_bytes=0,
            total_bytes=1000,
            status="reset",
            force=True,
        )

        # Chunk progress must reflect the completed transition, with the
        # final byte count and no inflation from repeated updates.
        completed_chunks = [
            c for c in chunk_received if c.status == "completed"
        ]
        assert len(completed_chunks) == 1
        assert completed_chunks[0].downloaded_bytes == 100
        assert completed_chunks[0].percentage == 100.0

        # The last reported download state must not double count bytes.
        assert received[-1].downloaded_bytes == 0
        # Speed for the reset must not be negative.
        assert received[-1].speed_bytes_per_sec >= 0.0

    def test_no_double_counting_of_transferred_bytes(self) -> None:
        """Repeated reports with the same byte count must not double count."""
        received: list[DownloadProgress] = []
        tracker = self._make_tracker(received)

        for _ in range(5):
            tracker.update_download(
                download_id=1,
                url="https://example.com/file.bin",
                filename="file.bin",
                downloaded_bytes=100,
                total_bytes=1000,
                status="downloading",
                force=True,
            )

        assert len(received) == 5
        for progress in received:
            assert progress.downloaded_bytes == 100
            assert progress.speed_bytes_per_sec == pytest.approx(0.0)
