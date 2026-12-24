"""Progress tracking infrastructure for Forge-DL."""

from collections import deque
from dataclasses import dataclass
from typing import Callable, Optional
import time


@dataclass(frozen=True)
class DownloadProgress:
    """Immutable snapshot of download progress."""

    download_id: int
    url: str
    filename: str
    downloaded_bytes: int
    total_bytes: Optional[int]
    status: str
    percentage: float
    speed_bytes_per_sec: float

    def __post_init__(self) -> None:
        """Validate progress values."""
        if self.downloaded_bytes < 0:
            raise ValueError("downloaded_bytes cannot be negative")
        if self.total_bytes is not None and self.total_bytes < 0:
            raise ValueError("total_bytes cannot be negative")
        if self.downloaded_bytes > 0 and self.total_bytes is not None:
            if self.downloaded_bytes > self.total_bytes:
                raise ValueError("downloaded_bytes cannot exceed total_bytes")


@dataclass(frozen=True)
class ChunkProgress:
    """Immutable snapshot of chunk progress."""

    chunk_id: int
    start_byte: int
    end_byte: int
    downloaded_bytes: int
    status: str
    retries: int
    error: Optional[str]
    percentage: float

    def __post_init__(self) -> None:
        """Validate chunk progress values."""
        if self.start_byte < 0:
            raise ValueError("start_byte cannot be negative")
        if self.end_byte < self.start_byte:
            raise ValueError("end_byte must be >= start_byte")
        if self.downloaded_bytes < 0:
            raise ValueError("downloaded_bytes cannot be negative")
        if self.retries < 0:
            raise ValueError("retries cannot be negative")
        chunk_size = self.end_byte - self.start_byte
        if self.downloaded_bytes > chunk_size:
            raise ValueError("downloaded_bytes cannot exceed chunk size")


class ProgressCallbacks:
    """Callbacks for progress notifications."""

    def __init__(
        self,
        on_download_progress: Optional[Callable[[DownloadProgress], None]] = None,
        on_download_complete: Optional[Callable[[int], None]] = None,
        on_download_error: Optional[Callable[[int, str], None]] = None,
        on_chunk_progress: Optional[Callable[[int, ChunkProgress], None]] = None,
    ) -> None:
        self._on_download_progress = on_download_progress
        self._on_download_complete = on_download_complete
        self._on_download_error = on_download_error
        self._on_chunk_progress = on_chunk_progress

    def on_download_progress(self, progress: DownloadProgress) -> None:
        """Called when download progress updates."""
        if self._on_download_progress is not None:
            try:
                self._on_download_progress(progress)
            except Exception:
                pass  # Don't propagate callback exceptions

    def on_download_complete(self, download_id: int) -> None:
        """Called when download completes."""
        if self._on_download_complete is not None:
            try:
                self._on_download_complete(download_id)
            except Exception:
                pass  # Don't propagate callback exceptions

    def on_download_error(self, download_id: int, error: str) -> None:
        """Called when download errors."""
        if self._on_download_error is not None:
            try:
                self._on_download_error(download_id, error)
            except Exception:
                pass  # Don't propagate callback exceptions

    def on_chunk_progress(self, download_id: int, progress: ChunkProgress) -> None:
        """Called when chunk progress updates."""
        if self._on_chunk_progress is not None:
            try:
                self._on_chunk_progress(download_id, progress)
            except Exception:
                pass  # Don't propagate callback exceptions


class SpeedCalculator:
    """Calculates download speed using a rolling time window.

    Instead of reporting an instantaneous rate that is highly sensitive to
    momentary network jitter, the calculator keeps a rolling window of
    (timestamp, cumulative_bytes) samples and reports the average throughput
    over the window. This smooths short-term fluctuations while still
    reflecting actual transfer speed.
    """

    def __init__(self, window_size: float = 1.0):
        """
        Initialize speed calculator.

        Args:
            window_size: Rolling window duration in seconds for the speed
                calculation. Defaults to 1.0 second.
        """
        self._window_size = window_size
        self._history: dict[int, deque[tuple[float, int]]] = {}  # download_id -> deque of (time, bytes)

    def record(self, download_id: int, downloaded_bytes: int) -> float:
        """
        Record a measurement and return the current average speed.

        The speed is computed as the average bytes-per-second over the rolling
        window: (current_bytes - oldest_bytes) / (current_time - oldest_time),
        where only samples within the window are considered.

        Args:
            download_id: The download identifier.
            downloaded_bytes: Current total downloaded bytes.

        Returns:
            Average speed in bytes/sec over the rolling window.
        """
        now = time.monotonic()

        if download_id not in self._history:
            self._history[download_id] = deque()

        history = self._history[download_id]
        history.append((now, downloaded_bytes))

        # Evict samples that fell outside the window. A sample exactly at
        # ``now - window_size`` is still within the window.
        cutoff = now - self._window_size
        while history and history[0][0] < cutoff:
            history.popleft()

        if len(history) < 2:
            return 0.0

        oldest_time, oldest_bytes = history[0]
        time_delta = now - oldest_time
        if time_delta <= 0:
            return 0.0

        bytes_delta = downloaded_bytes - oldest_bytes
        if bytes_delta < 0:
            # Bytes regressed (e.g. resume from a smaller file); do not
            # report negative speed.
            bytes_delta = 0

        return bytes_delta / time_delta


# Minimum interval between progress events for the same download. Throttling
# prevents a flood of 64 KB chunk reports from overwhelming the event bus and
# keeps the rolling speed window fed with meaningful samples rather than
# tiny, jitter-prone deltas.
_PROGRESS_MIN_INTERVAL = 0.1


class ProgressTracker:
    """Tracks download and chunk progress."""

    def __init__(self, callbacks: Optional[ProgressCallbacks] = None) -> None:
        self._callbacks = callbacks or ProgressCallbacks()
        self._downloads: dict[int, dict] = {}
        self._chunks: dict[int, dict] = {}
        self._start_times: dict[int, float] = {}
        self._last_updates: dict[int, float] = {}
        # Last time a progress event was dispatched per download, used for
        # throttling.
        self._last_report_time: dict[int, float] = {}
        # Last time a chunk progress event was dispatched per
        # (download_id, chunk_id), used for throttling chunk reports.
        self._last_chunk_report_time: dict[tuple[int, int], float] = {}
        self._speed_calculator = SpeedCalculator()

    def start(self) -> None:
        """Start tracking."""
        pass  # No-op for now, but could initialize timing

    def update_download(
        self,
        download_id: int,
        url: str,
        filename: str,
        downloaded_bytes: int,
        total_bytes: Optional[int],
        status: str,
        force: bool = False,
    ) -> None:
        """Update download progress with rolling window speed calculation.

        Progress events are throttled to ``_PROGRESS_MIN_INTERVAL`` seconds per
        download unless ``force`` is ``True``, which is used for the final
        report when a download completes or pauses.
        """
        now = time.monotonic()

        # Store or update download state
        if download_id not in self._downloads:
            self._downloads[download_id] = {
                "url": url,
                "filename": filename,
                "downloaded_bytes": downloaded_bytes,
                "total_bytes": total_bytes,
                "status": status,
            }
            self._start_times[download_id] = now
        else:
            self._downloads[download_id]["downloaded_bytes"] = downloaded_bytes
            self._downloads[download_id]["total_bytes"] = total_bytes
            self._downloads[download_id]["status"] = status

        self._last_updates[download_id] = now

        # Throttle progress reports unless forced. The first report for a
        # download is always dispatched (last_report == 0.0 means "never
        # reported yet").
        if not force:
            last_report = self._last_report_time.get(download_id, 0.0)
            if last_report > 0.0 and now - last_report < _PROGRESS_MIN_INTERVAL:
                return
        self._last_report_time[download_id] = now

        # Calculate percentage
        download_state = self._downloads[download_id]
        if download_state["total_bytes"] is not None and download_state["total_bytes"] > 0:
            percentage = (download_state["downloaded_bytes"] / download_state["total_bytes"]) * 100.0
        else:
            percentage = 0.0

        # Calculate smoothed speed using rolling window
        speed = self._speed_calculator.record(download_id, downloaded_bytes)

        # Create progress snapshot
        progress = DownloadProgress(
            download_id=download_id,
            url=url,
            filename=filename,
            downloaded_bytes=downloaded_bytes,
            total_bytes=total_bytes,
            status=status,
            percentage=percentage,
            speed_bytes_per_sec=speed,
        )

        # Dispatch callback
        self._callbacks.on_download_progress(progress)

    def update_chunk(
        self,
        download_id: int,
        chunk_id: int,
        start_byte: int,
        end_byte: int,
        downloaded_bytes: int,
        status: str,
        retries: int,
        error: Optional[str],
        force: bool = False,
    ) -> None:
        """Update chunk progress.

        Progress events are throttled to ``_PROGRESS_MIN_INTERVAL``
        seconds per (download, chunk) unless ``force`` is ``True``,
        which is used for terminal chunk states.
        """
        now = time.monotonic()

        # Throttle chunk progress reports unless forced.
        key = (download_id, chunk_id)
        if not force:
            last_report = self._last_chunk_report_time.get(key, 0.0)
            if last_report > 0.0 and now - last_report < _PROGRESS_MIN_INTERVAL:
                return
        self._last_chunk_report_time[key] = now

        # Calculate percentage
        chunk_size = end_byte - start_byte
        if chunk_size > 0:
            percentage = (downloaded_bytes / chunk_size) * 100.0
        else:
            percentage = 0.0

        # Create chunk progress snapshot
        chunk_progress = ChunkProgress(
            chunk_id=chunk_id,
            start_byte=start_byte,
            end_byte=end_byte,
            downloaded_bytes=downloaded_bytes,
            status=status,
            retries=retries,
            error=error,
            percentage=percentage,
        )

        # Dispatch callback
        self._callbacks.on_chunk_progress(download_id, chunk_progress)

    def complete(self, download_id: int) -> None:
        """Mark download as complete."""
        self._callbacks.on_download_complete(download_id)

    def error(self, download_id: int, error_message: str) -> None:
        """Mark download as errored."""
        self._callbacks.on_download_error(download_id, error_message)
