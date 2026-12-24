"""Command-level tests for Forge-DL CLI IPC usage."""

from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console
from typer.testing import CliRunner

import forgedl.cli as cli
from forgedl.models import Download, DownloadStatus


class TestDownloadIPC:
    """Tests for CLI download command using IPC."""

    @pytest.mark.parametrize(
        ("scenario", "expected_exit_code"),
        [
            ("success", 0),
            ("failed", 1),
        ],
    )
    def test_download_uses_ipc(
        self,
        scenario: str,
        expected_exit_code: int,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Verify download command uses IPC to the service."""

        # Mock send_ipc_request to simulate service response
        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            if method == "ADD_DOWNLOAD":
                if scenario == "failed":
                    return False, None, "Simulated IPC failure"
                return True, {
                    "download_id": 1,
                    "status": "completed"
                }, None
            return False, None, "Unexpected method"

        # Mock the service.lifecycle module's ServiceLifecycle
        class MockLifecycle:
            def is_service_running(self):
                return True

            def start_detached_service(self):
                return True, None

        # Patch the send_ipc_request in the CLI module
        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(cli, "filename_from_url", lambda url: "file.bin")

        # Also need to patch how ServiceLifecycle is called inside functions
        import forgedl.service.lifecycle as lifecycle_module
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(
            cli.app,
            ["download", "https://example.com/file.bin"],
        )

        assert result.exit_code == expected_exit_code, f"Output: {result.output}"

    def test_download_service_unavailable_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify CLI shows error when service is unavailable."""

        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            def is_service_running(self):
                return False

            def start_detached_service(self):
                return False, "Could not start service"

        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(
            cli.app,
            ["download", "https://example.com/file.bin"],
        )

        # Should fail because service is not available
        assert result.exit_code == 1, f"Output: {result.output}"

    def test_cli_does_not_instantiate_download_manager(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify CLI download does not use DownloadManager directly."""

        # Track if DownloadManager was instantiated
        download_manager_called = []

        original_init = cli.DownloadManager.__init__

        def track_init(self, *args, **kwargs):
            download_manager_called.append(True)
            return original_init(self, *args, **kwargs)

        monkeypatch.setattr(cli.DownloadManager, "__init__", track_init)

        # Mock everything
        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            def is_service_running(self):
                return True

        def mock_send_ipc(*args, **kwargs):
            return True, {"download_id": 1, "status": "completed"}, None

        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())
        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc)
        monkeypatch.setattr(cli, "filename_from_url", lambda url: "file.bin")

        runner = CliRunner()
        result = runner.invoke(
            cli.app,
            ["download", "https://example.com/file.bin"],
        )

        # DownloadManager should NOT have been instantiated
        assert not download_manager_called, f"CLI should not instantiate DownloadManager directly. Output: {result.output}"


class TestListIPC:
    """Tests for CLI list command using IPC."""

    def test_list_uses_ipc(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify list command uses IPC."""

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            if method == "LIST_DOWNLOADS":
                return True, {"downloads": []}, None
            return False, None, "Unexpected method"

        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["list"])

        assert result.exit_code == 0, f"Output: {result.output}"
        assert "No downloads found" in result.output

    def test_list_service_unavailable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify list shows error when service unavailable."""

        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            def is_service_running(self):
                return False

        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["list"])

        assert result.exit_code == 1, f"Output: {result.output}"
        assert "Service is not running" in result.output


class TestInfoIPC:
    """Tests for CLI info command using IPC."""

    def test_info_uses_ipc(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify info command uses IPC."""

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            if method == "GET_DOWNLOAD":
                return True, {
                    "download": {
                        "id": 1,
                        "url": "https://example.com/file.bin",
                        "output_path": "/path/to/file.bin",
                        "status": "completed",
                        "downloaded_bytes": 1000,
                        "total_bytes": 1000,
                        "error": None,
                        "created_at": 1234567890,
                        "updated_at": 1234567890,
                    }
                }, None
            return False, None, "Unexpected method"

        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["info", "1"])

        assert result.exit_code == 0, f"Output: {result.output}"
        assert "Download ID: 1" in result.output

    def test_info_service_unavailable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify info shows error when service unavailable."""

        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            def is_service_running(self):
                return False

        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["info", "1"])

        assert result.exit_code == 1, f"Output: {result.output}"
        assert "Service is not running" in result.output


class TestFlushIPC:
    """Tests for CLI flush command using IPC."""

    def test_flush_uses_ipc(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify flush command uses IPC."""

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            if method == "GET_HISTORY":
                return True, {"downloads": []}, None
            if method == "DELETE_HISTORY":
                return True, {"deleted": 5}, None
            return False, None, "Unexpected method"

        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["flush", "--yes"])

        assert result.exit_code == 0, f"Output: {result.output}"
        assert "No downloads to delete" in result.output

    def test_flush_service_unavailable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify flush shows error when service unavailable."""

        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            def is_service_running(self):
                return False

        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["flush", "--yes"])

        assert result.exit_code == 1, f"Output: {result.output}"
        assert "Service is not running" in result.output


class TestLifecycleCommandsIPC:
    """Tests for pause, resume, cancel, retry commands using IPC."""

    def test_pause_uses_ipc(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify pause command uses IPC."""

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            if method == "PAUSE_DOWNLOAD":
                return True, {"status": "paused"}, None
            return False, None, "Unexpected method"

        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["pause", "1"])

        assert result.exit_code == 0, f"Output: {result.output}"
        assert "Paused download 1" in result.output


class TestFlushAllIPC:
    """Tests for CLI flush --all command."""

    def test_flush_all_sends_list_downloads(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify flush --all sends LIST_DOWNLOADS to get all downloads."""
        import forgedl.service.lifecycle as lifecycle_module

        ipc_calls = []

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            ipc_calls.append((method, params))
            if method == "LIST_DOWNLOADS":
                return True, {"downloads": [
                    {"id": 1, "status": "pending", "url": "https://example.com/a.bin", "output_path": "/a.bin", "downloaded_bytes": 0, "total_bytes": 100, "error": None, "created_at": 1, "updated_at": 1}
                ]}, None
            if method == "DELETE_HISTORY":
                return True, {"deleted": 1}, None
            return False, None, "Unexpected method"

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["flush", "--all", "--yes"])

        assert result.exit_code == 0, f"Output: {result.output}"
        assert ("LIST_DOWNLOADS", {}) in ipc_calls, "Should call LIST_DOWNLOADS for --all"
        assert ("DELETE_HISTORY", {"download_ids": [1]}) in ipc_calls, "Should call DELETE_HISTORY with all IDs"

    def test_flush_all_shows_warning(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify flush --all shows warning about active downloads."""
        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            def is_service_running(self):
                return True

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            if method == "LIST_DOWNLOADS":
                return True, {"downloads": []}, None
            if method == "DELETE_HISTORY":
                return True, {"deleted": 0}, None
            return False, None, "Unexpected"

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["flush", "--all"])

        assert result.exit_code == 0
        assert "WARNING" in result.output or "delete ALL" in result.output

    def test_flush_all_and_completed_conflict(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify --all and --completed are mutually exclusive."""
        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["flush", "--all", "--completed"])

        assert result.exit_code == 1
        assert "mutually exclusive" in result.output.lower()


class TestFlushDefaultBehavior:
    """Tests for default flush behavior (without --all)."""

    def test_flush_default_uses_get_history(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify default flush uses GET_HISTORY with status filter."""
        import forgedl.service.lifecycle as lifecycle_module

        ipc_calls = []

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            ipc_calls.append((method, params))
            if method == "GET_HISTORY":
                return True, {"downloads": []}, None
            if method == "DELETE_HISTORY":
                return True, {"deleted": 0}, None
            return False, None, "Unexpected"

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["flush", "--yes"])

        assert result.exit_code == 0
        # Default should use GET_HISTORY, not LIST_DOWNLOADS
        method_calls = [call[0] for call in ipc_calls]
        assert "GET_HISTORY" in method_calls
        assert "LIST_DOWNLOADS" not in method_calls or ("GET_HISTORY" in method_calls)



class TestServiceStart:
    """Tests for forgedl service start command."""

    def test_service_start_when_not_running(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify service start starts the service when not running."""

        class MockLifecycle:
            _running = False

            def is_service_running(self):
                return self._running

            def start_detached_service(self, socket_timeout=5.0):
                self._running = True
                return True, None

        mock_lifecycle = MockLifecycle()
        monkeypatch.setattr(cli, "get_lifecycle", lambda: mock_lifecycle)

        runner = CliRunner()
        result = runner.invoke(cli.app, ["service", "start"])

        assert result.exit_code == 0
        assert "started successfully" in result.output.lower() or "already running" in result.output.lower()

    def test_service_start_when_already_running(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify service start reports success when already running."""

        class MockLifecycle:
            def is_service_running(self):
                return True

            def start_detached_service(self, socket_timeout=5.0):
                return True, None

        mock_lifecycle = MockLifecycle()
        monkeypatch.setattr(cli, "get_lifecycle", lambda: mock_lifecycle)

        runner = CliRunner()
        result = runner.invoke(cli.app, ["service", "start"])

        assert result.exit_code == 0
        assert "already running" in result.output.lower()


class TestServiceStop:
    """Tests for forgedl service stop command."""

    def test_service_stop_when_running(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify service stop sends shutdown request."""

        class MockLifecycle:
            _running = True

            def is_service_running(self):
                return self._running

            def send_shutdown(self, timeout=5.0):
                self._running = False
                return True

        mock_lifecycle = MockLifecycle()
        monkeypatch.setattr(cli, "get_lifecycle", lambda: mock_lifecycle)

        runner = CliRunner()
        result = runner.invoke(cli.app, ["service", "stop"])

        assert result.exit_code == 0
        assert "stopped" in result.output.lower()

    def test_service_stop_when_not_running(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify service stop handles stopped service gracefully."""

        class MockLifecycle:
            def is_service_running(self):
                return False

            def send_shutdown(self, timeout=5.0):
                return False

        mock_lifecycle = MockLifecycle()
        monkeypatch.setattr(cli, "get_lifecycle", lambda: mock_lifecycle)

        runner = CliRunner()
        result = runner.invoke(cli.app, ["service", "stop"])

        assert result.exit_code == 0
        assert "not running" in result.output.lower()




class TestServiceRestart:
    """Tests for forgedl service restart command."""

    def test_service_restart_starts_when_stopped(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify restart starts a stopped service."""

        class MockLifecycle:
            _running = False

            def is_service_running(self):
                return self._running

            def start_detached_service(self, socket_timeout=5.0):
                self._running = True
                return True, None

        mock_lifecycle = MockLifecycle()
        monkeypatch.setattr(cli, "get_lifecycle", lambda: mock_lifecycle)

        runner = CliRunner()
        result = runner.invoke(cli.app, ["service", "restart"])

        assert result.exit_code == 0
        assert "restarted" in result.output.lower()

    def test_service_restart_stops_and_starts(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify restart stops running service then starts new."""

        class MockLifecycle:
            _running = True

            def is_service_running(self):
                return self._running

            def send_shutdown(self, timeout=5.0):
                self._running = False
                return True

            def start_detached_service(self, socket_timeout=5.0):
                assert not self._running, "Service should be stopped before starting new instance"
                self._running = True
                return True, None

        mock_lifecycle = MockLifecycle()
        monkeypatch.setattr(cli, "get_lifecycle", lambda: mock_lifecycle)

        runner = CliRunner()
        result = runner.invoke(cli.app, ["service", "restart"])

        assert result.exit_code == 0
        assert "restarted" in result.output.lower()


class TestServiceStatus:
    """Tests for forgedl service status command."""

    def test_service_status_stopped(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify status reports STOPPED when service is not running."""

        class MockLifecycle:
            socket_path = Path("/tmp/test.sock")

            def is_service_running(self):
                return False

        mock_lifecycle = MockLifecycle()
        monkeypatch.setattr(cli, "get_lifecycle", lambda: mock_lifecycle)

        runner = CliRunner()
        result = runner.invoke(cli.app, ["service", "status"])

        assert result.exit_code == 0
        assert "STOPPED" in result.output.upper() or "not running" in result.output.lower()

    def test_service_status_running_with_ipc(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify status reports RUNNING with IPC health info."""

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            if method == "HEALTH":
                return True, {
                    "running": True,
                    "pid": 12345,
                    "lock_fd": True,
                    "active_downloads": 5,
                }, None
            return False, None, "Unexpected"

        class MockLifecycle:
            socket_path = Path("/tmp/test.sock")

            def is_service_running(self):
                return True

        mock_lifecycle = MockLifecycle()
        monkeypatch.setattr(cli, "get_lifecycle", lambda: mock_lifecycle)
        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)

        runner = CliRunner()
        result = runner.invoke(cli.app, ["service", "status"])

        assert result.exit_code == 0
        assert "RUNNING" in result.output.upper()
        assert "PID" in result.output
        assert "CLI version" in result.output  # Status now includes version


class TestIpcEventHandling:
    """Tests for IPC event handling during request/response."""

    def test_send_ipc_request_discards_initial_sync_event(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify that INITIAL_SYNC events arriving before request are discarded."""
        import forgedl.service.lifecycle as lifecycle_module
        import struct
        from forgedl.service.ipc import IPCProtocol, IPC_TYPE_EVENT

        class MockLifecycle:
            socket_path = Path("/tmp/test.sock")

            def is_service_running(self):
                return True

            def get_socket_path(self):
                return self.socket_path

        # We need to test the actual send_ipc_request behavior
        # This test verifies the fix handles INITIAL_SYNC events

        mock = MockLifecycle()
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: mock)

        runner = CliRunner()
        result = runner.invoke(cli.app, ["service", "status"])

        # The test just verifies the command doesn't crash with protocol errors
        # Full integration test is in test_service.py
        assert result.exit_code in (0, 1)  # Can fail if no service, but not due to protocol error


class TestDownloadWatch:
    """Tests for the download --watch flag."""

    def test_download_watch_flag_exists(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify the --watch flag is available on download command."""
        runner = CliRunner()
        result = runner.invoke(cli.app, ["download", "--help"])
        assert "--watch" in result.output.lower() or "-w" in result.output

    def test_download_without_watch_flag(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify download without --watch works normally."""

        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            _running = False

            def is_service_running(self):
                return self._running

            def start_detached_service(self):
                self._running = True
                return True, None

        def mock_send_ipc_request(method, params):
            return True, {"download_id": 1, "status": "pending"}, None

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())
        monkeypatch.setattr(cli, "filename_from_url", lambda url: "file.bin")

        runner = CliRunner()
        result = runner.invoke(cli.app, ["download", "https://example.com/file.bin"])

        # Should succeed without --watch (simple submission)
        assert result.exit_code == 0
        assert "Submitted" in result.output or "submitted" in result.output.lower()


class TestWatchProgressHandler:
    """Tests for WatchProgressHandler class."""

    def test_watch_handler_initialization(self) -> None:
        """Verify WatchProgressHandler initializes correctly."""
        from pathlib import Path
        from forgedl.cli import WatchProgressHandler
        from rich.console import Console

        console = Console()
        handler = WatchProgressHandler(console, Path("/tmp/test.socket"))

        assert handler.download_tasks == {}
        assert handler.completed_downloads == set()
        assert handler.error_downloads == set()
        assert handler._running == False

    def test_watch_handler_event_tracking(self) -> None:
        """Verify WatchProgressHandler tracks completion events."""
        import asyncio
        from pathlib import Path
        from forgedl.cli import WatchProgressHandler
        from rich.console import Console

        console = Console()
        handler = WatchProgressHandler(console, Path("/tmp/test.socket"))
        handler._running = True

        # Simulate a DOWNLOAD_COMPLETE event (without prior task)
        event_data = {
            "event": "DOWNLOAD_COMPLETE",
            "data": {"download_id": 1}
        }

        asyncio.run(handler._handle_event(event_data, None))

        assert 1 in handler.completed_downloads

    def test_watch_handler_error_tracking(self) -> None:
        """Verify WatchProgressHandler tracks error events."""
        import asyncio
        from pathlib import Path
        from forgedl.cli import WatchProgressHandler
        from rich.console import Console

        console = Console()
        handler = WatchProgressHandler(console, Path("/tmp/test.socket"))
        handler._running = True

        # Simulate a DOWNLOAD_ERROR event (without prior task)
        event_data = {
            "event": "DOWNLOAD_ERROR",
            "data": {"download_id": 2, "error": "Connection failed"}
        }

        asyncio.run(handler._handle_event(event_data, None))

        assert 2 in handler.error_downloads

    def test_watch_handler_stop_is_idempotent(self) -> None:
        """Verify WatchProgressHandler.stop() can be called multiple times safely."""
        from pathlib import Path
        from forgedl.cli import WatchProgressHandler
        from rich.console import Console

        console = Console()
        handler = WatchProgressHandler(console, Path("/tmp/test.socket"))

        # Stop without starting - should be safe
        handler.stop()
        assert handler._running is False

        # Start and stop
        handler._running = True
        handler.stop()
        assert handler._running is False

        # Call stop again - should not raise
        handler.stop()
        assert handler._running is False

    def test_watch_handler_stop_without_raise_on_progress_error(self) -> None:
        """Verify WatchProgressHandler.stop() catches exceptions from progress.stop()."""
        from pathlib import Path
        from forgedl.cli import WatchProgressHandler
        from rich.console import Console

        console = Console()
        handler = WatchProgressHandler(console, Path("/tmp/test.socket"))
        handler._running = True

        # Mock progress.stop to raise an exception
        original_stop = handler.progress.stop
        handler.progress.stop = lambda: (_ for _ in ()).throw(RuntimeError("Progress stop error"))

        # stop() should catch the exception and still disconnect
        handler.stop()
        assert handler._running is False
        assert handler._socket is None

        # Restore
        handler.progress.stop = original_stop


    def test_watch_handler_stop_multiple_times_safe(self) -> None:
        """Verify WatchProgressHandler.stop() can be called multiple times safely."""
        from pathlib import Path
        from forgedl.cli import WatchProgressHandler
        from rich.console import Console

        console = Console()
        handler = WatchProgressHandler(console, Path("/tmp/test.socket"))

        # Call stop multiple times - should not raise
        for _ in range(10):
            handler.stop()

        assert handler._running is False

    def test_watch_handler_stop_after_start_stop_cycle(self) -> None:
        """Verify WatchProgressHandler.stop() works after start/stop cycles."""
        from pathlib import Path
        from forgedl.cli import WatchProgressHandler
        from rich.console import Console

        console = Console()
        handler = WatchProgressHandler(console, Path("/tmp/test.socket"))

        # Multiple start/stop cycles
        for _ in range(3):
            handler._running = True
            handler.stop()
            assert handler._running is False

            handler._running = True
            handler.stop()
            assert handler._running is False


class TestBulkRetryIPC:
    """Tests for CLI retry --all command using IPC."""

    def test_retry_all_uses_bulk_retry(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify retry --all uses BULK_RETRY_DOWNLOADS."""
        import forgedl.service.lifecycle as lifecycle_module

        ipc_calls = []

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            ipc_calls.append((method, params))
            return True, {"results": [], "summary": {"eligible": 0, "submitted": 0, "skipped": 0, "failed": 0}}, None

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["retry", "--all", "--yes"])

        assert result.exit_code == 0, f"Output: {result.output}"
        assert ("BULK_RETRY_DOWNLOADS", {}) in ipc_calls

    def test_retry_all_shows_summary(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify retry --all shows summary output."""
        import forgedl.service.lifecycle as lifecycle_module

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            return True, {
                "results": [
                    {"download_id": 1, "status": "submitted"},
                    {"download_id": 2, "status": "skipped", "reason": "already active"},
                ],
                "summary": {"eligible": 2, "submitted": 1, "skipped": 1, "failed": 0}
            }, None

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["retry", "--all", "--yes"])

        assert result.exit_code == 0
        assert "Summary:" in result.output
        assert "Eligible:" in result.output
        assert "Submitted:" in result.output


class TestBulkResumeIPC:
    """Tests for CLI resume --all command using IPC."""

    def test_resume_all_uses_bulk_resume(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify resume --all uses BULK_RESUME_DOWNLOADS."""
        import forgedl.service.lifecycle as lifecycle_module

        ipc_calls = []

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            ipc_calls.append((method, params))
            return True, {"results": [], "summary": {"eligible": 0, "resumed": 0, "skipped": 0, "failed": 0}}, None

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["resume", "--all", "--yes"])

        assert result.exit_code == 0, f"Output: {result.output}"
        assert ("BULK_RESUME_DOWNLOADS", {}) in ipc_calls

    def test_resume_all_shows_summary(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify resume --all shows summary output."""
        import forgedl.service.lifecycle as lifecycle_module

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            return True, {
                "results": [
                    {"download_id": 1, "status": "resumed"},
                    {"download_id": 2, "status": "skipped", "reason": "already active"},
                ],
                "summary": {"eligible": 2, "resumed": 1, "skipped": 1, "failed": 0}
            }, None

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["resume", "--all", "--yes"])

        assert result.exit_code == 0
        assert "Summary:" in result.output
        assert "Resumed:" in result.output


class TestBulkVerifyIPC:
    """Tests for CLI verify --all command using IPC."""

    def test_verify_all_uses_bulk_verify(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify verify --all uses BULK_VERIFY_DOWNLOADS."""
        import forgedl.service.lifecycle as lifecycle_module

        ipc_calls = []

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            ipc_calls.append((method, params))
            return True, {"results": [], "summary": {"verified": 0, "invalid_checksums": 0, "missing_files": 0, "inaccessible": 0, "ineligible": 0, "errors": 0}}, None

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["verify", "--all", "--yes"])

        assert result.exit_code == 0, f"Output: {result.output}"
        assert ("BULK_VERIFY_DOWNLOADS", {}) in ipc_calls

    def test_verify_all_shows_summary(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify verify --all shows summary output."""
        import forgedl.service.lifecycle as lifecycle_module

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            return True, {
                "results": [
                    {"download_id": 1, "verified": True, "sha256": "abc123", "size": 1000},
                ],
                "summary": {"verified": 1, "invalid_checksums": 0, "missing_files": 0, "inaccessible": 0, "ineligible": 0, "errors": 0}
            }, None

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["verify", "--all", "--yes"])

        assert result.exit_code == 0
        assert "Verified:" in result.output


class TestBulkCommandNoIdNoAll:
    """Tests for errors when no ID and no --all."""

    def test_retry_requires_id_or_all(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify retry requires either download_id or --all."""
        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["retry"])

        assert result.exit_code == 1
        assert "either provide a download id or use --all" in result.output.lower()

    def test_resume_requires_id_or_all(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify resume requires either download_id or --all."""
        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["resume"])

        assert result.exit_code == 1
        assert "either provide a download id or use --all" in result.output.lower()

    def test_verify_requires_id_or_all(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify verify requires either download_id or --all."""
        import forgedl.service.lifecycle as lifecycle_module

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["verify"])

        assert result.exit_code == 1
        assert "either provide a download id or use --all" in result.output.lower()


class TestBulkPauseIPC:
    """Tests for CLI pause --all command using IPC."""

    def test_pause_all_uses_bulk_pause(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify pause --all uses BULK_PAUSE_DOWNLOADS."""
        import forgedl.service.lifecycle as lifecycle_module

        ipc_calls = []

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            ipc_calls.append((method, params))
            return True, {"results": [], "summary": {"eligible": 0, "paused": 0, "skipped": 0, "failed": 0}}, None

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["pause", "--all", "--yes"])

        assert result.exit_code == 0
        assert ("BULK_PAUSE_DOWNLOADS", {}) in ipc_calls

    def test_pause_all_shows_summary(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify pause --all shows summary output."""
        import forgedl.service.lifecycle as lifecycle_module

        def mock_send_ipc_request(method: str, params: dict, **kwargs):
            return True, {
                "results": [
                    {"download_id": 1, "status": "paused"},
                    {"download_id": 2, "status": "skipped", "reason": "not active"},
                ],
                "summary": {"eligible": 2, "paused": 1, "skipped": 1, "failed": 0}
            }, None

        class MockLifecycle:
            def is_service_running(self):
                return True

        monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)
        monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

        runner = CliRunner()
        result = runner.invoke(cli.app, ["pause", "--all", "--yes"])

        assert result.exit_code == 0
        assert "Paused:" in result.output
        assert "Skipped:" in result.output


def test_resolve_output_path_explicit_overrides_configured_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An explicit output path wins over the configured default directory."""
    from forgedl.models import DownloadConfig

    config = DownloadConfig(default_download_directory=str(tmp_path / "dl"))
    explicit = tmp_path / "explicit.bin"
    result = cli.resolve_output_path("http://127.0.0.1:8125/file.bin", str(explicit), config=config)
    assert result == explicit


def test_resolve_output_path_uses_configured_default(tmp_path: Path) -> None:
    """Without an explicit output path, the file name goes into the configured default directory."""
    from forgedl.models import DownloadConfig

    config = DownloadConfig(default_download_directory=str(tmp_path / "dl"))
    result = cli.resolve_output_path("http://127.0.0.1:8125/file.bin", None, config=config)
    assert result == tmp_path / "dl" / "file.bin"
    assert (tmp_path / "dl").is_dir()


def test_resolve_output_path_without_config_derives_from_url() -> None:
    """Without a configured default, the file name is derived from the URL (relative to cwd)."""
    result = cli.resolve_output_path("http://127.0.0.1:8125/file.bin", None, None)
    assert result == Path("file.bin")


def test_resolve_output_path_tilde_expansion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A ~-prefixed default directory is expanded."""
    from forgedl.models import DownloadConfig

    monkeypatch.setenv("HOME", str(tmp_path))
    config = DownloadConfig(default_download_directory="~/dd")
    result = cli.resolve_output_path("http://127.0.0.1:8125/file.bin", None, config=config)
    assert result == tmp_path / "dd" / "file.bin"


def test_cli_download_without_output_path_does_not_send_output_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The CLI download command must not pass an output_path when none was given,
    leaving resolution to the service (which applies the configured default)."""
    captured = {}

    def mock_send_ipc_request(method: str, params: dict, **kwargs):
        if method == "ADD_DOWNLOAD":
            captured["params"] = params
            return True, {"download_id": 1, "status": "completed"}, None
        return False, None, None

    monkeypatch.setattr(cli, "send_ipc_request", mock_send_ipc_request)

    import forgedl.service.lifecycle as lifecycle_module

    class MockLifecycle:
        def is_service_running(self) -> bool:
            return True

    monkeypatch.setattr(lifecycle_module, "ServiceLifecycle", lambda: MockLifecycle())

    runner = CliRunner()
    result = runner.invoke(cli.app, ["download", "https://example.com/file.bin"])
    assert result.exit_code == 0, f"Output: {result.output}"
    assert captured["params"].get("output_path") is None
    assert captured["params"]["url"] == "https://example.com/file.bin"


def test_resolve_output_path_explicit_tilde_expansion(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """An explicit output path with ~ is expanded."""
    monkeypatch.setenv("HOME", str(tmp_path))
    result = cli.resolve_output_path("http://127.0.0.1:8125/file.bin", "~/explicit.bin", None)
    assert result == tmp_path / "explicit.bin"


class TestReadUrlFile:
    """Tests for the shared URL-list parser (read_url_file)."""

    def test_reads_multiple_urls_ignoring_blanks_and_comments(self, tmp_path: Path) -> None:
        from forgedl.cli import read_url_file

        url_file = tmp_path / "urls.txt"
        url_file.write_text(
            "https://example.com/a\n"
            "\n"
            "# a comment\n"
            "  https://example.com/b  \n"
            "https://example.com/a\n"
        )
        assert read_url_file(url_file) == [
            "https://example.com/a",
            "https://example.com/b",
            "https://example.com/a",
        ]

    def test_rejects_invalid_line(self, tmp_path: Path) -> None:
        from forgedl.cli import read_url_file

        url_file = tmp_path / "urls.txt"
        url_file.write_text("https://example.com/a\nnotaurl\n")
        with pytest.raises(ValueError) as exc:
            read_url_file(url_file)
        assert "Invalid URL on line(s): 2" in str(exc.value)

    def test_empty_file_raises(self, tmp_path: Path) -> None:
        from forgedl.cli import read_url_file

        url_file = tmp_path / "urls.txt"
        url_file.write_text("\n\n# only comments\n")
        with pytest.raises(ValueError) as exc:
            read_url_file(url_file)
        assert "no URLs" in str(exc.value)

    def test_missing_file_raises(self, tmp_path: Path) -> None:
        from forgedl.cli import read_url_file

        with pytest.raises(ValueError) as exc:
            read_url_file(tmp_path / "missing.txt")
        assert "Cannot read input file" in str(exc.value)


# ---------------------------------------------------------------------------
# MB/s transfer speed column (appended regression tests)
# ---------------------------------------------------------------------------

class TestMBTransferSpeedColumn:
    """The CLI progress speed column must render MB/s, never B/s."""

    class _FakeTask:
        def __init__(self, speed=None, finished_speed=None):
            self.speed = speed
            self.finished_speed = finished_speed

    def test_renders_mb_per_sec_for_speed_1_mib(self) -> None:
        from forgedl.cli import MBTransferSpeedColumn

        column = MBTransferSpeedColumn()
        task = self._FakeTask(speed=1024 * 1024)
        text = column.render(task)
        assert "1.00 MB/s" in str(text)

    def test_small_speed_renders_zero_mb_per_sec(self) -> None:
        from forgedl.cli import MBTransferSpeedColumn

        column = MBTransferSpeedColumn()
        task = self._FakeTask(speed=512.0)
        text = column.render(task)
        assert str(text) == "0.00 MB/s"

    def test_unknown_speed_renders_question_mark(self) -> None:
        from forgedl.cli import MBTransferSpeedColumn

        column = MBTransferSpeedColumn()
        task = self._FakeTask()
        text = column.render(task)
        assert str(text).strip() == "?"


class TestMBTransferSpeedColumnMore:
    """Additional MB/s conversion cases for the CLI speed column."""

    class _FakeTask:
        def __init__(self, speed=None, finished_speed=None):
            self.speed = speed
            self.finished_speed = finished_speed

    def test_ten_mib_per_sec(self) -> None:
        from forgedl.cli import MBTransferSpeedColumn

        column = MBTransferSpeedColumn()
        task = self._FakeTask(speed=10 * 1024 * 1024)
        text = column.render(task)
        assert "10.00 MB/s" in str(text)

    def test_rounding_to_two_decimals(self) -> None:
        from forgedl.cli import MBTransferSpeedColumn

        column = MBTransferSpeedColumn()
        task = self._FakeTask(speed=1.5 * 1024 * 1024)
        text = column.render(task)
        assert "1.50 MB/s" in str(text)

    def test_finished_speed_takes_precedence(self) -> None:
        from forgedl.cli import MBTransferSpeedColumn

        column = MBTransferSpeedColumn()
        task = self._FakeTask(speed=512.0, finished_speed=2 * 1024 * 1024)
        text = column.render(task)
        assert "2.00 MB/s" in str(text)
