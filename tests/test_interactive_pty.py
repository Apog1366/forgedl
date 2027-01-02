"""PTY-based integration tests for the interactive CLI layer.

These tests exercise the full single-terminal-owner stack end-to-end using real
pseudo-terminals. Mock input is insufficient: bracketed paste, escape sequences,
cursor positioning, and input-during-render behavior can only be validated
against an actual terminal device.

Test strategy:

* A real background service is started (via :class:`ServiceLifecycle`) so the
  IPC and telemetry sockets exist.
* The interactive dashboard (``python -m forgedl``) runs in a child process
  whose stdin/stdout/stderr are a PTY slave. The parent drives the master side
  of the PTY: writing input (typing, pastes, escape sequences) and reading
  rendered output.
* Tests assert that input stays responsive while the dashboard refreshes, that
  bracketed paste produces downloads, that large pastes don't lose data, and
  that slow IPC commands don't freeze typing.
"""

from __future__ import annotations

import dataclasses
import os
import pty
import re
import select
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest

from forgedl.api import DownloadInfo, ServiceAPI
from forgedl.service.lifecycle import ServiceLifecycle

from .browser_server import FileServer

# The files the local server gives: no download here leaves the machine.
ONE = bytes(range(256)) * 40
TWO = bytes(reversed(range(256))) * 60

# The service's refusal of a URL that is not HTTP or HTTPS.
NOT_HTTP = "Invalid URL: only HTTP and HTTPS URLs are supported"


@pytest.fixture(scope="module")
def nowhere():
    """Where the downloads a session starts point: a local server with no
    file, so each fails at once (a 404 is not retried, so the service stops
    without waiting for it) and no test fetches from another site."""
    server = FileServer({}).start()
    yield server.url("")
    server.stop()


# ---------------------------------------------------------------------------
# PTY harness
# ---------------------------------------------------------------------------


class PTYSession:
    """Drive the interactive dashboard inside a real PTY.

    Spawns ``python -m forgedl`` (no args -> ``run_interactive()``) with a
    PTY slave as its controlling terminal. The parent owns the master side and
    can write keystrokes/pastes and read rendered output.
    """

    def __init__(
        self, runtime_dir: Path, timeout: float = 10.0, cwd: Path | None = None
    ) -> None:
        self.runtime_dir = runtime_dir
        self.timeout = timeout
        self.master: int | None = None
        self.slave: int | None = None
        self.proc: subprocess.Popen | None = None

        # Create a PTY pair.
        self.master, self.slave = pty.openpty()
        self.slave_name = os.ttyname(self.slave)

        # Set a wide window size so help text and output aren't truncated.
        try:
            import fcntl  # noqa: PLC0415
            import struct  # noqa: PLC0415
            winsize = struct.pack("HHHH", 50, 120, 0, 0)
            fcntl.ioctl(self.slave, termios.TIOCSWINSZ, winsize)  # noqa: PLC0415
        except (ImportError, OSError):
            pass  # the default size will do

        # Set master to non-blocking.
        try:
            import fcntl  # noqa: PLC0415

            fl = fcntl.fcntl(self.master, fcntl.F_GETFL)
            fcntl.fcntl(self.master, fcntl.F_SETFL, fl | os.O_NONBLOCK)
        except (ImportError, OSError):
            pass  # reads then block, with their own timeouts

        env = dict(os.environ)
        env["XDG_RUNTIME_DIR"] = str(runtime_dir)
        env["XDG_DATA_HOME"] = str(runtime_dir / "data")
        env["XDG_CONFIG_HOME"] = str(runtime_dir / "config")

        # The app saves a download in the folder it runs in: ``cwd``, or the
        # test's runtime folder, never the checkout the tests run from.
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "forgedl"],
            cwd=cwd if cwd is not None else runtime_dir,
            env=env,
            stdin=self.slave,
            stdout=self.slave,
            stderr=self.slave,
            close_fds=True,
            start_new_session=True,
        )
        # Close the slave in the parent; the child holds it.
        try:
            os.close(self.slave)
        except OSError:
            pass
        self.slave = None

    def _read(self, timeout: float | None = None) -> str:
        """Read available output from the PTY master without blocking."""
        deadline = time.monotonic() + (timeout if timeout is not None else 0.25)
        chunks: list[bytes] = []
        while time.monotonic() < deadline:
            try:
                r, _, _ = select.select([self.master], [], [], 0.05)
            except (OSError, ValueError):
                break
            if not r:
                if chunks and time.monotonic() > deadline:
                    break
                continue
            try:
                data = os.read(self.master, 4096)
            except OSError:
                break
            if not data:
                break
            chunks.append(data)
            # Small extra read to drain bursty output.
            try:
                r2, _, _ = select.select([self.master], [], [], 0.02)
                if r2:
                    chunks.append(os.read(self.master, 4096))
            except (OSError, ValueError):
                pass
        return b"".join(chunks).decode("utf-8", errors="replace")

    def write(self, data: str | bytes) -> None:
        """Write raw bytes to the PTY master (as if typed/pasted)."""
        if isinstance(data, str):
            data = data.encode("utf-8")
        os.write(self.master, data)

    def send_line(self, text: str) -> None:
        """Type a line and press Enter."""
        self.write(text + "\r")

    def send_command(self, text: str) -> None:
        """Open the command line with :, type a command and press Enter: the
        list has the keyboard again after it (#174)."""
        self.send_line(":" + text)

    def send_bracketed_paste(self, content: str) -> None:
        """Paste ``content`` as a terminal does in bracketed paste mode,
        between ESC [ 200 ~ and ESC [ 201 ~: at the list, it opens the command
        line with it (#174)."""
        self.write("\x1b[200~" + content + "\x1b[201~")

    def send_ctrl_c(self) -> None:
        self.write("\x03")

    def close(self, timeout: float = 5.0) -> None:
        """Terminate the child process and close the PTY."""
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.master is not None:
            try:
                os.close(self.master)
            except OSError:
                pass

    def wait_for(self, needle: str, timeout: float = 5.0) -> str:
        """Block until ``needle`` appears in PTY output, then return output."""
        deadline = time.monotonic() + timeout
        accumulated = ""
        while time.monotonic() < deadline:
            accumulated += self._read(timeout=0.1)
            if needle in accumulated:
                return accumulated
        raise AssertionError(
            f"Timed out waiting for {needle!r} in PTY output.\n"
            f"Output so far:\n{accumulated}"
        )

    def wait_for_drawn(self, needle: str, timeout: float = 5.0) -> str:
        """Block until ``needle`` is drawn on the screen, then return output.

        prompt_toolkit redraws only the cells that change: a cell that already
        holds the same character is skipped with a cursor move, so a word on a
        changed line can arrive with holes ("DISCO" + skip + "NECTED" over
        "RUNNING"). A skipped cell counts as a match here, up to three.
        """
        deadline = time.monotonic() + timeout
        accumulated = ""
        while time.monotonic() < deadline:
            accumulated += self._read(timeout=0.1)
            if _drawn_contains(accumulated, needle):
                return accumulated
        raise AssertionError(
            f"Timed out waiting for {needle!r} to be drawn.\n"
            f"Output so far:\n{accumulated}"
        )

    def wait_for_drawn_all(self, *needles: str, timeout: float = 5.0) -> str:
        """Block until each of ``needles`` is drawn, in any order, as
        :meth:`wait_for_drawn` finds one."""
        deadline = time.monotonic() + timeout
        accumulated = ""
        while time.monotonic() < deadline:
            accumulated += self._read(timeout=0.1)
            if all(_drawn_contains(accumulated, needle) for needle in needles):
                return accumulated
        raise AssertionError(
            f"Timed out waiting for {needles!r} to be drawn.\n"
            f"Output so far:\n{accumulated}"
        )

    def wait_for_not(self, needle: str, timeout: float = 5.0) -> str:
        """Block until ``needle`` disappears from PTY output."""
        deadline = time.monotonic() + timeout
        accumulated = ""
        while time.monotonic() < deadline:
            accumulated += self._read(timeout=0.1)
            if needle not in accumulated:
                return accumulated
        raise AssertionError(
            f"Timed out waiting for {needle!r} to disappear.\nOutput: {accumulated}"
        )


_CURSOR_FORWARD = re.compile(r"\x1b\[(\d*)C")
_OTHER_ESCAPES = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b[()][A-Za-z0-9]|\x1b[=>]")
_SKIPPED = "\0"


def _drawn_contains(output: str, needle: str, holes: int = 3) -> bool:
    """Whether ``needle`` was drawn in ``output``, a cell skipped by the
    renderer (a cursor move forward) matching any character."""
    text = _CURSOR_FORWARD.sub(lambda m: _SKIPPED * int(m.group(1) or 1), output)
    text = _OTHER_ESCAPES.sub("", text)
    pattern = "".join(f"(?:{re.escape(c)}|{_SKIPPED})" for c in needle)
    return any(
        match.group(0).count(_SKIPPED) <= holes
        for match in re.finditer(pattern, text)
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def runtime_env(tmp_path: Path) -> Path:
    """Private runtime dir with XDG vars set for the test process."""
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    os.environ["XDG_RUNTIME_DIR"] = str(runtime_dir)
    os.environ["XDG_DATA_HOME"] = str(tmp_path / "data")
    os.environ["XDG_CONFIG_HOME"] = str(tmp_path / "config")
    return runtime_dir


@pytest.fixture
def service_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder the service is started from: no download the app adds is
    saved there (#37)."""
    folder = tmp_path / "work"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder


@pytest.fixture
def app_folder(tmp_path: Path) -> Path:
    """The folder the dashboard runs in, other than the service's: a download
    is saved there, under the URL's file name without ``-o`` (#37)."""
    folder = tmp_path / "app"
    folder.mkdir()
    return folder


@pytest.fixture
def files():
    """A local server with two files."""
    server = FileServer({"/files/one.bin": ONE, "/files/two.bin": TWO}).start()
    yield server
    server.stop()


def _ended(lifecycle: ServiceLifecycle, count: int, timeout: float = 15.0):
    """Each of the service's downloads by its URL, as ``forgedl list`` reads
    them, once ``count`` of them have ended (or ``timeout`` passed)."""
    client = ServiceAPI(lifecycle.send_ipc_request)
    deadline = time.monotonic() + timeout
    while True:
        downloads = client.list_downloads()
        ended = [d for d in downloads if d.status in ("completed", "failed")]
        if len(ended) >= count or time.monotonic() > deadline:
            return {d.url: d for d in downloads}
        time.sleep(0.1)


def _saved(downloads: dict[str, DownloadInfo]) -> dict[str, tuple]:
    """Each download's destination, status and error, by its URL."""
    return {url: (d.output_path, d.status, d.error) for url, d in downloads.items()}


@pytest.fixture
def started_service(runtime_env: Path, service_folder: Path):
    """Start the background service in ``service_folder`` and yield its
    lifecycle manager."""
    lifecycle = ServiceLifecycle(str(runtime_env))
    success, error = lifecycle.start_detached_service()
    assert success, f"Service should start: {error}"
    # Wait for sockets to be ready.
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if lifecycle.is_service_running():
            break
        time.sleep(0.05)
    assert lifecycle.is_service_running(), "Service did not become ready"
    yield lifecycle
    try:
        lifecycle.send_shutdown(timeout=5.0)
    except OSError:
        pass  # gone already: the conftest stops what is left


# ---------------------------------------------------------------------------
# Unit tests: CommandInterface (no PTY needed)
# ---------------------------------------------------------------------------


class TestCommandInterfaceParsing:
    """Pure unit tests for command parsing/validation (no terminal)."""

    def test_bare_url_recognized(self):
        from forgedl.interactive.command_interface import CommandInterface

        ci = CommandInterface()
        parsed = ci.parse("https://example.com/file.zip")
        assert parsed.command == "download"
        assert parsed.args == ["https://example.com/file.zip"]
        assert parsed.is_bare_url is True

    def test_bare_url_with_query_params(self):
        from forgedl.interactive.command_interface import CommandInterface

        ci = CommandInterface()
        parsed = ci.parse(
            "https://example.com/file.zip?token=abc&x=1#frag"
        )
        assert parsed.command == "download"
        assert parsed.args[0].startswith("https://example.com/file.zip")

    def test_download_command(self):
        from forgedl.interactive.command_interface import CommandInterface

        ci = CommandInterface()
        parsed = ci.parse("download https://example.com/file.zip")
        assert parsed.command == "download"
        assert parsed.args == ["https://example.com/file.zip"]

    def test_download_minus_i(self):
        from forgedl.interactive.command_interface import CommandInterface

        ci = CommandInterface()
        parsed = ci.parse("download -i urls.txt")
        assert parsed.command == "download"
        assert parsed.args == ["-i", "urls.txt"]

    def test_aliases(self):
        from forgedl.interactive.command_interface import CommandInterface

        ci = CommandInterface()
        assert ci.parse("quit").command == "exit"
        assert ci.parse("q").command == "exit"

    def test_validation_unknown_command(self):
        from forgedl.interactive.command_interface import CommandInterface

        ci = CommandInterface()
        parsed = ci.parse("frobnicate thing")
        assert ci.validate(parsed) is not None

    def test_validation_missing_arg(self):
        from forgedl.interactive.command_interface import CommandInterface

        ci = CommandInterface()
        parsed = ci.parse("info")
        assert ci.validate(parsed) is not None
        parsed = ci.parse("pause")
        assert ci.validate(parsed) is not None

    def test_history_up_down(self):
        from forgedl.interactive.command_interface import CommandInterface

        ci = CommandInterface()
        ci.set_text("list")
        ci.submit()
        ci.set_text("download https://example.com/a")
        ci.submit()
        assert ci.history_prev() is True
        assert ci.text == "download https://example.com/a"
        assert ci.history_prev() is True
        assert ci.text == "list"
        assert ci.history_next() is True
        assert ci.text == "download https://example.com/a"
        assert ci.history_next() is False  # at end

    def test_history_puts_the_cursor_at_the_commands_end(self):
        """Up and Down leave the cursor after the command they recall, so what
        is typed next follows it: 'info 1', Enter, Up, 'X' is 'info 1X' (#117)."""
        from forgedl.interactive.command_interface import CommandInterface

        ci = CommandInterface()
        for command in ("list", "download https://example.com/a", "info 1"):
            ci.set_text(command)
            ci.submit()
        assert ci.buffer.cursor_position == 0  # the empty line Enter leaves

        assert ci.history_prev() is True
        assert ci.buffer.cursor_position == len("info 1")
        ci.buffer.insert_text("X")
        assert ci.text == "info 1X"

        assert ci.history_prev() is True  # a longer command
        assert ci.buffer.cursor_position == len("download https://example.com/a")
        assert ci.history_prev() is True  # a shorter one
        assert ci.buffer.cursor_position == len("list")
        assert ci.history_next() is True  # a longer one again
        assert ci.buffer.cursor_position == len("download https://example.com/a")

    def test_tab_completes_command(self):
        from forgedl.interactive.command_interface import CommandInterface

        ci = CommandInterface()
        ci.set_text("li")
        assert ci.complete_command("li") == "list"
        assert ci.text == "list"

    def test_tab_completes_url(self):
        from forgedl.interactive.command_interface import CommandInterface

        ci = CommandInterface()
        ci.set_text("https://example.com/a")
        ci.submit()
        ci.set_text("https://example.")
        assert ci.complete_url("https://example.") is not None


class TestAppState:
    """Pure unit tests for immutable snapshot + pub/sub."""

    def test_publish_notifies_subscriber(self):
        from forgedl.interactive.app_state import AppSnapshot, AppState

        state = AppState()
        received: list = []
        state.subscribe(received.append)
        # subscribe() delivers the latest snapshot immediately.
        assert len(received) == 1
        snap = AppSnapshot()
        state.publish(snap)
        assert snap in received

    def test_snapshot_immutable(self):
        from forgedl.interactive.app_state import DownloadView

        dl = DownloadView(
            id=1,
            url="https://example.com/a",
            output_path="/tmp/a",
            status="downloading",
            downloaded_bytes=100,
            total_bytes=1000,
            error=None,
            progress=10.0,
        )
        with pytest.raises(dataclasses.FrozenInstanceError):
            dl.status = "completed"  # frozen dataclass


# ---------------------------------------------------------------------------
# PTY integration tests
# ---------------------------------------------------------------------------


class TestInteractivePTY:
    """Full-stack PTY integration tests."""

    def _start_session(self, runtime_dir: Path, cwd: Path | None = None) -> PTYSession:
        return PTYSession(runtime_dir, cwd=cwd)

    def test_dashboard_starts_and_shows_service_status(self, started_service, runtime_env):
        """Dashboard starts, connects, and shows RUNNING service status."""
        session = self._start_session(runtime_env)
        try:
            output = session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            assert "Service:" in output
            assert "RUNNING" in output or "STOPPED" in output
        finally:
            session.send_ctrl_c()
            session.close()

    @pytest.mark.parametrize(
        ("given", "saved"),
        [([], "one.bin"), (["-o", "named.bin"], "named.bin")],
        ids=["without-o", "with-o"],
    )
    def test_download_url_saves_the_file(
        self,
        started_service,
        runtime_env,
        service_folder,
        app_folder,
        files,
        given,
        saved,
    ):
        """'download URL' without -o saves under the URL's file name: the
        service named the file '.', its own folder, and the download failed at
        once (#53). With -o it saves under the name given, as before. Either
        is saved in the folder the app runs in, recorded as its absolute path,
        and a file of that name in the service's folder plays no part (#37)."""
        (service_folder / saved).write_bytes(b"the service's own")
        url = files.url("/files/one.bin")
        session = self._start_session(runtime_env, app_folder)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.send_command(" ".join(["download", url, *given]))
            session.wait_for_drawn("Added 1 download(s).", timeout=8.0)
            downloads = _ended(started_service, 1)
        finally:
            session.send_ctrl_c()
            session.close()
        assert _saved(downloads) == {url: (str(app_folder / saved), "completed", None)}
        assert (app_folder / saved).read_bytes() == ONE
        assert (service_folder / saved).read_bytes() == b"the service's own"

    def test_bare_url_input_starts_download(
        self, started_service, runtime_env, service_folder, app_folder, files
    ):
        """Typing a bare URL in the command line and pressing Enter downloads
        it under the URL's file name (#53), in the folder the app runs in
        (#37)."""
        url = files.url("/files/one.bin")
        session = self._start_session(runtime_env, app_folder)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.write(":" + url + "\n")
            session.wait_for_drawn("Added 1 download(s).", timeout=8.0)
            downloads = _ended(started_service, 1)
        finally:
            session.send_ctrl_c()
            session.close()
        saved = app_folder / "one.bin"
        assert _saved(downloads) == {url: (str(saved), "completed", None)}
        assert saved.read_bytes() == ONE
        assert not (service_folder / "one.bin").exists()

    def test_bare_url_paste_starts_download(
        self, started_service, runtime_env, service_folder, app_folder, files
    ):
        """Pasting a bare URL as bracketed paste, its line's end with it, opens
        the command line with download and the URL, and Enter downloads it
        under the URL's file name (#53), in the folder the app runs in (#37).
        The paste runs nothing by itself (#174)."""
        url = files.url("/files/two.bin")
        session = self._start_session(runtime_env, app_folder)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.send_bracketed_paste(url + "\n")
            session.wait_for_drawn("download " + url, timeout=8.0)
            session.write("\r")
            session.wait_for_drawn("Added 1 download(s).", timeout=8.0)
            downloads = _ended(started_service, 1)
        finally:
            session.send_ctrl_c()
            session.close()
        saved = app_folder / "two.bin"
        assert _saved(downloads) == {url: (str(saved), "completed", None)}
        assert saved.read_bytes() == TWO
        assert not (service_folder / "two.bin").exists()

    def test_list_command_shows_downloads(self, started_service, runtime_env, nowhere):
        """After adding a download, 'list' shows it."""
        session = self._start_session(runtime_env)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.send_bracketed_paste(f"{nowhere}/file.zip")
            session.write("\r")
            session.wait_for("Added", timeout=8.0)
            session.send_command("list")
            output = session.wait_for("Downloads:", timeout=8.0)
            assert "Downloads:" in output
        finally:
            session.send_ctrl_c()
            session.close()

    def test_the_keys_in_a_terminal(self, started_service, runtime_env, app_folder):
        """#174, in a real terminal: a pasted URL opens the command line with
        download and the URL, and Enter adds it; its row is selected, Space
        pauses it and Space again resumes it; q leaves the app at once, and
        the service goes on downloading it to its end."""
        slow = FileServer({"/files/slow.bin": ONE * 4}, rate=4096).start()
        url = slow.url("/files/slow.bin")
        session = self._start_session(runtime_env, app_folder)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.send_bracketed_paste(url)
            session.wait_for_drawn("download " + url, timeout=8.0)
            session.write("\r")
            session.wait_for_drawn("downloading", timeout=8.0)
            session.write(" ")
            # The answer, and the row once the stream brings the change.
            session.wait_for_drawn_all("Pause download #1", "paused", timeout=8.0)
            session.write(" ")
            session.wait_for_drawn("Resume download #1", timeout=8.0)
            session.write("q")
            try:
                session.proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                pytest.fail("the dashboard did not exit within 5 s of q")
            assert started_service.is_service_running()
            downloads = _ended(started_service, 1)
        finally:
            session.close()
            slow.stop()
        saved = app_folder / "slow.bin"
        assert _saved(downloads) == {url: (str(saved), "completed", None)}
        assert saved.read_bytes() == ONE * 4

    @pytest.mark.parametrize("typed", ["exit", "q", "Quit"])
    def test_exit_command_terminates(self, started_service, runtime_env, typed):
        """'exit', 'quit' and 'q', in any case, end the dashboard cleanly (#80)."""
        session = self._start_session(runtime_env)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.send_command(typed)
            # Shutting down cancels the app's tasks and closes its connection; a
            # fixed one-second sleep made the test flaky when it also stopped a
            # producer thread. Wait for the process instead, with a bound.
            try:
                session.proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                pytest.fail(f"the dashboard did not exit within 5 s of {typed!r}")
        finally:
            session.close()

    def test_large_paste_not_lost(self, started_service, runtime_env, nowhere):
        """A large paste of many URLs, one a line, is accepted without data
        loss: Enter adds a download of each (#174)."""
        session = self._start_session(runtime_env)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            urls = "\n".join(f"{nowhere}/file{i}.zip" for i in range(20))
            session.send_bracketed_paste(urls + "\r")
            session.write("\r")
            output = session.wait_for_drawn("Added 20 download(s)", timeout=15.0)
            assert _drawn_contains(output, "Added 20 download(s)")
        finally:
            session.send_ctrl_c()
            session.close()

    def test_crlf_handled(self, started_service, runtime_env, nowhere):
        """A URL typed in the command line with CRLF line endings works: the
        LF after Enter does nothing at the list."""
        session = self._start_session(runtime_env)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.write(f":{nowhere}/crlf.zip\r\n")
            output = session.wait_for("Added", timeout=8.0)
            assert "Added" in output
        finally:
            session.send_ctrl_c()
            session.close()

    def test_input_responsive_during_refresh(self, started_service, runtime_env):
        """Typing works while the dashboard is refreshing (no freeze)."""
        session = self._start_session(runtime_env)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            # Type a partial command while dashboard refreshes in background.
            session.write(":list")
            # The dashboard keeps publishing telemetry snapshots; input must not
            # be swallowed. After a moment, submit.
            time.sleep(0.5)
            session.write("\r")
            output = session.wait_for("downloads", timeout=8.0)
            assert "downloads" in output.lower()
        finally:
            session.send_ctrl_c()
            session.close()

    def test_the_app_runs_no_thread_beside_its_loop(self, started_service, runtime_env):
        """#7: while the app is connected, and after a command went to the
        service, its process has one thread: the loop that reads input,
        redraws and does the service I/O (it had a producer thread and a
        command pool beside it)."""
        session = self._start_session(runtime_env)
        try:
            session.wait_for("RUNNING", timeout=8.0)
            session.send_command("list")
            session.wait_for("No downloads found", timeout=8.0)
            task_dir = Path(f"/proc/{session.proc.pid}/task")
            names = [(task / "comm").read_text().strip() for task in task_dir.iterdir()]
            assert len(names) == 1, f"threads: {names}"
        finally:
            session.send_ctrl_c()
            session.close()

    def test_download_minus_i_from_file(
        self, started_service, runtime_env, service_folder, app_folder, files, tmp_path
    ):
        """'download -i urls.txt' reads URLs from a file and saves each under
        its URL's file name (#53), in the folder the app runs in (#37)."""
        urls = [files.url("/files/one.bin"), files.url("/files/two.bin")]
        url_file = tmp_path / "urls.txt"
        url_file.write_text("\n".join(urls) + "\n")
        session = self._start_session(runtime_env, app_folder)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.send_command(f"download -i {url_file}")
            session.wait_for_drawn("Added 2 download(s)", timeout=10.0)
            downloads = _ended(started_service, 2)
        finally:
            session.send_ctrl_c()
            session.close()
        assert _saved(downloads) == {
            urls[0]: (str(app_folder / "one.bin"), "completed", None),
            urls[1]: (str(app_folder / "two.bin"), "completed", None),
        }
        assert (app_folder / "one.bin").read_bytes() == ONE
        assert (app_folder / "two.bin").read_bytes() == TWO
        assert list(service_folder.iterdir()) == []

    def test_info_command(self, started_service, runtime_env, nowhere):
        """'info <ID>' shows download details."""
        session = self._start_session(runtime_env)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.send_bracketed_paste(f"{nowhere}/info.zip")
            session.write("\r")
            session.wait_for("Added", timeout=8.0)
            session.send_command("info 1")
            output = session.wait_for("Download #", timeout=8.0)
            assert "Download #" in output or "not found" in output.lower()
        finally:
            session.send_ctrl_c()
            session.close()

    def test_help_command(self, started_service, runtime_env):
        """'help' shows the command list, then the keys (#174): taller than the
        window, its start shows once the Output area is scrolled to its first
        line, with Tab then Home."""
        session = self._start_session(runtime_env)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.send_command("help")
            session.wait_for("Keys anywhere:", timeout=8.0)
            session.write("\t")
            session.write("\x1b[H")  # Home
            output = session.wait_for("Forge-DL Dashboard Commands", timeout=8.0)
            assert "Forge-DL Dashboard Commands" in output
            assert "download" in output
            assert "list" in output
            assert "exit" in output.lower()
        finally:
            session.send_ctrl_c()
            session.close()

    def test_clear_command(self, started_service, runtime_env):
        """'clear' empties the output area; it added 'Output cleared.' under
        the answers it left (#66)."""
        session = self._start_session(runtime_env)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.send_command("list")
            session.wait_for_drawn("No downloads found.", timeout=8.0)
            session.send_command("clear")
            drawn = session._read(timeout=1.0)
            assert not _drawn_contains(drawn, "Output cleared.")
        finally:
            session.send_ctrl_c()
            session.close()

    def test_no_config_command(self, started_service, runtime_env):
        """'config' is not a valid command (per requirements)."""
        session = self._start_session(runtime_env)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.send_command("config")
            output = session.wait_for("Unknown command", timeout=5.0)
            assert "Unknown command" in output
        finally:
            session.send_ctrl_c()
            session.close()

    def test_dashboard_follows_the_stream_across_a_service_restart(
        self, started_service, runtime_env
    ):
        """The dashboard reads the service's event stream: a download added
        shows as a row; when the service stops the dashboard shows it is
        disconnected; when it starts again the dashboard reconnects and
        rebuilds the list from the new snapshot, with a record written while
        the service was down."""
        from forgedl.database import DownloadDatabase
        from forgedl.models import Download, DownloadStatus
        from forgedl.utils import get_database_path

        session = self._start_session(runtime_env)
        try:
            session.wait_for("RUNNING", timeout=8.0)
            # Nothing listens on port 9 here: the download fails at once,
            # and no request leaves the machine.
            session.send_command(
                f"download http://127.0.0.1:9/first-row.bin -o {runtime_env / 'first-row.bin'}"
            )
            session.wait_for_drawn("first-row.bin", timeout=10.0)

            assert started_service.send_shutdown(timeout=5.0)
            session.wait_for_drawn("DISCONNECTED", timeout=10.0)

            database = DownloadDatabase(get_database_path())
            database.connect()
            try:
                database.add_download(
                    Download(
                        id=99,
                        url="http://127.0.0.1:9/while-down.bin",
                        output_path=runtime_env / "while-down.bin",
                        status=DownloadStatus.FAILED,
                    )
                )
            finally:
                database.close()

            ok, error = started_service.start_detached_service()
            assert ok, error
            output = session.wait_for_drawn("while-down.bin", timeout=15.0)
            assert _drawn_contains(output, "RUNNING")
        finally:
            session.send_ctrl_c()
            session.close()

    def test_multiple_urls_paste(self, started_service, runtime_env, nowhere):
        """Pasting multiple URLs, then Enter, creates multiple downloads."""
        session = self._start_session(runtime_env)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.send_bracketed_paste(
                f"{nowhere}/a.zip\n{nowhere}/b.zip\r"
            )
            session.write("\r")
            output = session.wait_for_drawn("Added 2 download(s)", timeout=10.0)
            assert _drawn_contains(output, "Added 2 download(s)")
        finally:
            session.send_ctrl_c()
            session.close()

    def test_a_typed_file_path_downloads_its_urls(
        self, started_service, runtime_env, nowhere, tmp_path
    ):
        """The path of a file of URLs, typed alone, adds a download of each
        (#124, from upstream)."""
        url_file = tmp_path / "urls.txt"
        url_file.write_text(f"{nowhere}/one.zip\n{nowhere}/two.zip\n")
        session = self._start_session(runtime_env)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.send_command(str(url_file))
            output = session.wait_for("Added 2 download(s)", timeout=10.0)
            assert "Added 2 download(s)" in output
        finally:
            session.send_ctrl_c()
            session.close()

    @pytest.mark.parametrize(
        "typed",
        [
            "download ftp://host/file.bin",
            "ftp://host/file.bin",
            "download example.com/file.bin",
        ],
    )
    def test_a_url_not_http_is_refused_by_the_service(
        self, started_service, runtime_env, typed
    ):
        """A URL of another scheme, given to download or typed alone, or one
        with no scheme given to download, goes to the service, which says why
        it refuses it: it is not read as a file's path (#141)."""
        session = self._start_session(runtime_env)
        try:
            session.wait_for("Forge-DL - CLI Dashboard", timeout=8.0)
            session.send_command(typed)
            output = session.wait_for(NOT_HTTP, timeout=10.0)
            assert "Error reading URL file" not in output
        finally:
            session.send_ctrl_c()
            session.close()


class TestUrlFileInput:
    """A file of URLs given by its path, not with ``-i`` (#124, from upstream):
    typed alone, or as ``download``'s argument."""

    @staticmethod
    def _executor():
        """The app's executor, and the ADD_DOWNLOAD requests it sends. A URL
        that is not HTTP or HTTPS is refused, as the service refuses it."""
        import forgedl.api as api
        from forgedl.interactive.app import CommandExecutor
        from forgedl.utils import is_http_url

        sent: list[dict] = []

        async def send(method: str, params: dict):
            assert method == "ADD_DOWNLOAD", method
            sent.append(params)
            if not is_http_url(params["url"]):
                return False, None, NOT_HTTP
            return True, {"download_id": len(sent), "status": "pending"}, None

        class Producer:
            pass

        Producer.api = api.AsyncServiceAPI(send)
        return CommandExecutor(Producer()), sent

    @staticmethod
    def _shown(result) -> str:
        """The executor's reply as the app shows it: its markup read."""
        from rich.text import Text

        return Text.from_markup(result.plain).plain

    @staticmethod
    def _parse(text: str):
        from forgedl.interactive.command_interface import CommandInterface

        interface = CommandInterface()
        return interface, interface.parse(text)

    @pytest.mark.parametrize("folder", ["", "dir with space"])
    def test_a_typed_file_path_is_a_download(self, tmp_path, folder):
        url_file = tmp_path / folder / "urls.txt"
        url_file.parent.mkdir(exist_ok=True)
        url_file.write_text("https://example.com/a\n")

        interface, parsed = self._parse(str(url_file))

        assert parsed.command == "download"
        assert parsed.args == [str(url_file)]
        assert interface.validate(parsed) is None

    def test_a_missing_txt_file_is_read_as_a_file_too(self):
        _, parsed = self._parse("missing.txt")
        assert (parsed.command, parsed.args) == ("download", ["missing.txt"])

    def test_an_unknown_word_is_still_an_unknown_command(self):
        interface, parsed = self._parse("config")
        assert parsed.command == "config"
        assert interface.validate(parsed).startswith("Unknown command")

    @pytest.mark.parametrize(
        ("typed", "a_path"),
        [
            # A URL of any scheme, or with none, that names no file (#141).
            ("ftp://host/file.bin", False),
            ("ftp://host/urls.txt", False),
            ("s3://bucket/key", False),
            ("http://host/a b", False),
            ("host/file.bin", False),
            ("example.com/file.bin", False),
            ("example.com/", False),
            ("missing", False),
            # Text that names a file, or is written as a path.
            ("named.com/urls", True),
            ("lists/missing", True),
            ("lists/", True),
            ("./missing", True),
            ("../missing", True),
            ("/missing/urls", True),
            ("~/missing", True),
            ("lists\\missing", True),
            ("missing.txt", True),
        ],
    )
    def test_what_is_read_as_a_path(self, tmp_path, monkeypatch, typed, a_path):
        """Text is a file's path when it names a file or is written as one: a
        URL, of another scheme or with none, is not (#141)."""
        from forgedl.interactive.command_interface import is_file_input

        monkeypatch.chdir(tmp_path)
        (tmp_path / "lists").mkdir()
        (tmp_path / "named.com").mkdir()
        (tmp_path / "named.com" / "urls").write_text("https://example.com/a\n")

        assert is_file_input(typed) is a_path

    @pytest.mark.parametrize(
        ("typed", "url"),
        [
            ("ftp://host/file.bin", "ftp://host/file.bin"),
            ("download ftp://host/file.bin", "ftp://host/file.bin"),
            ("download ftp://host/urls.txt", "ftp://host/urls.txt"),
            ("download example.com/file.bin", "example.com/file.bin"),
            ("download host/file.bin", "host/file.bin"),
        ],
    )
    async def test_a_url_not_http_is_sent_and_refused(
        self, tmp_path, monkeypatch, typed, url
    ):
        """A URL of another scheme, typed alone or given to download, or one
        with no scheme given to download, is sent as a URL, and the service's
        refusal is shown; it is not read as a file's path (#141)."""
        monkeypatch.chdir(tmp_path)
        executor, sent = self._executor()
        interface, parsed = self._parse(typed)

        result = await executor.execute(parsed, interface)

        assert [params["url"] for params in sent] == [url]
        assert self._shown(result) == f"Added 0 download(s).\nError: {NOT_HTTP}"

    def test_a_url_with_no_scheme_typed_alone_is_an_unknown_command(
        self, tmp_path, monkeypatch
    ):
        """Typed alone, text with no scheme that is no path is no command."""
        monkeypatch.chdir(tmp_path)
        interface, parsed = self._parse("example.com/file.bin")
        assert parsed.command == "example.com/file.bin"
        assert interface.validate(parsed).startswith("Unknown command")

    @pytest.mark.parametrize("typed", ["{file}", "download {file}", "download -i {file}"])
    async def test_each_url_in_the_file_is_added(self, tmp_path, monkeypatch, typed):
        monkeypatch.chdir(tmp_path)
        url_file = tmp_path / "urls.txt"
        url_file.write_text(
            "https://example.com/a\nhttps://example.com/b\n\n# a comment\n"
        )
        executor, sent = self._executor()
        interface, parsed = self._parse(typed.format(file=url_file))

        result = await executor.execute(parsed, interface)

        assert [params["url"] for params in sent] == [
            "https://example.com/a",
            "https://example.com/b",
        ]
        assert self._shown(result) == f"Added 2 download(s) from {url_file}."

    async def test_urls_and_a_file_together(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        url_file = tmp_path / "urls.txt"
        url_file.write_text("https://example.com/b\n")
        executor, sent = self._executor()
        interface, parsed = self._parse(
            f"download https://example.com/a {url_file}"
        )

        result = await executor.execute(parsed, interface)

        assert [params["url"] for params in sent] == [
            "https://example.com/a",
            "https://example.com/b",
        ]
        assert self._shown(result) == "Added 2 download(s)."

    @pytest.mark.parametrize(
        ("contents", "error"),
        [
            (None, "Error reading URL file: Cannot read input file"),
            ("https://example.com/a\nnotaurl\n", "Invalid URL on line(s): 2"),
        ],
        ids=["missing", "a-bad-line"],
    )
    async def test_a_file_that_cannot_be_read_sends_nothing(
        self, tmp_path, contents, error
    ):
        url_file = tmp_path / "urls.txt"
        if contents is not None:
            url_file.write_text(contents)
        executor, sent = self._executor()
        interface, parsed = self._parse(str(url_file))

        result = await executor.execute(parsed, interface)

        assert error in self._shown(result)
        assert sent == []
