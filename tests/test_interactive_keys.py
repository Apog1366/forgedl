"""The interactive app driven from the keyboard, as htop is (#174).

The app opens with the list of downloads in charge of the keyboard: the arrows
move a selected row, drawn in reverse video, one key acts on the selected
download, a key bar on the bottom line names the keys of what has the
keyboard, and the list and the Output area scroll. The command line is on the
screen only while it is open, after a, : or a paste.

The app runs here on the test's loop, as ``forgedl`` with no arguments runs
it: its keys come from a pipe, it draws on a terminal of a fixed size (100x30,
the issue's), and the screen read is the one prompt_toolkit last drew. Its
service is a stand-in that keeps each request it is sent.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from dataclasses import replace
from types import SimpleNamespace

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.text import Text

import forgedl.api as api
from forgedl.interactive.app import (
    _KEY_SECTIONS,
    _LIST_KEYS,
    CommandExecutor,
    InteractiveDashboard,
    _giving_order,
    _hidden_rows,
    _key_bar,
    _list_window,
    _pasted,
)
from forgedl.interactive.app_state import (
    AppSnapshot,
    AppState,
    ConnectionStatus,
    DownloadView,
)
from forgedl.interactive.command_interface import COMMANDS

SHA = "5576a58a474142a55f619be58eea2c14d7d7937cb99d5ef600a704fcde5ddbd8"
UP, DOWN, PAGE_UP, PAGE_DOWN = "\x1b[A", "\x1b[B", "\x1b[5~", "\x1b[6~"
HOME, END, TAB, ESC = "\x1b[H", "\x1b[F", "\t", "\x1b"
# Each request a key sends, by the command it runs.
CHANGED = {
    "PAUSE_DOWNLOAD": "paused",
    "RESUME_DOWNLOAD": "resumed",
    "CANCEL_DOWNLOAD": "cancelled",
    "RETRY_DOWNLOAD": "scheduled",
}
# The styles the app drew in before the key bar: no colour is new (#174). Black
# is not one of them: the parts drawn in black have no colour (#175).
STYLES = {"bold", "cyan", "green", "white", "yellow", "red", "reverse"}
# The key bars as text: each key and what it does, two spaces between them. At
# 100 columns the list's bar leaves out v and Tab; from 113, it has them.
LIST_BAR = (
    " ↑↓ select  Space pause/resume  c cancel  t retry  i info  a add  : command"
    "  ? help  q quit"
)
WHOLE_LIST_BAR = (
    " ↑↓ select  Space pause/resume  c cancel  t retry  v verify  i info  a add"
    "  : command  Tab output  ? help  q quit"
)
COMMAND_BAR = " Enter run  Esc back to the list  ↑↓ earlier commands  Tab complete"
OUTPUT_BAR = (
    " ↑↓ scroll  PgUp/PgDn page  Home/End first/newest  Tab/Esc back to the list"
)


def _view(download_id: int, status: str = "downloading") -> DownloadView:
    name = f"file-{download_id:02}.bin"
    return DownloadView(
        id=download_id,
        url=f"http://127.0.0.1:9/{name}",
        output_path=f"/downloads/{name}",
        status=status,
        downloaded_bytes=500,
        total_bytes=1000,
        error=None,
        progress=50.0,
    )


class _Service:
    """Stands in for the app's producer: its API answers as the service does
    and keeps each request, its method and download, in :attr:`requests`."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, int | str | None]] = []
        self.tasks: list[asyncio.Task] = []

        async def send(method: str, params: dict):
            self.requests.append((method, params.get("download_id", params.get("url"))))
            download_id = params.get("download_id")
            if method in CHANGED:
                return True, {"status": CHANGED[method]}, None
            if method == "VERIFY_DOWNLOAD":
                verified = {"download_id": download_id, "verified": True, "sha256": SHA}
                return True, verified, None
            if method == "GET_DOWNLOAD":
                view = _view(download_id)
                record = {
                    "id": download_id,
                    "url": view.url,
                    "output_path": view.output_path,
                    "status": view.status,
                    "downloaded_bytes": view.downloaded_bytes,
                    "total_bytes": view.total_bytes,
                }
                return True, {"download": record}, None
            if method == "ADD_DOWNLOAD":
                return True, {"download_id": 99, "status": "pending"}, None
            return True, {"downloads": []}, None

        self.api = api.AsyncServiceAPI(send)

    def spawn(self, coro) -> asyncio.Task:
        task = asyncio.ensure_future(coro)
        self.tasks.append(task)
        return task

    def methods(self) -> list[str]:
        return [method for method, _ in self.requests]


class _Terminal(DummyOutput):
    """A terminal ``columns`` by ``rows``."""

    def __init__(self, columns: int, rows: int) -> None:
        self.size = Size(rows=rows, columns=columns)

    def get_size(self) -> Size:
        return self.size


async def _until(predicate, timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


def _style(cell) -> str:
    """A cell's style, without the classes and prompt_toolkit's own marks."""
    return " ".join(
        part for part in cell.style.split() if not part.startswith(("class:", "["))
    )


class _App(SimpleNamespace):
    """The running app: its dashboard, its service, its keys' pipe and the
    screen it last drew."""

    def screen(self):
        app = self.dashboard.app
        return app.renderer._last_screen if app else None

    def lines(self) -> list[str]:
        screen = self.screen()
        if screen is None:
            return []
        columns, rows = self.size.columns, self.size.rows
        return [
            "".join(screen.data_buffer[y][x].char for x in range(columns)).rstrip()
            for y in range(rows)
        ]

    def styles(self, y: int) -> set[str]:
        """The styles of the cells of line ``y`` that hold text, without the
        classes and prompt_toolkit's own marks."""
        screen = self.screen()
        row = screen.data_buffer[y]
        return {_style(row[x]) for x in range(self.size.columns) if row[x].char.strip()}

    def cells(self, y: int, text: str) -> list[str]:
        """The style of each cell of ``text``, where it first is on line
        ``y``, as :meth:`styles` gives it: "" where the app set none, so the
        cell is in the terminal's own text colour."""
        start = self.lines()[y].index(text)
        row = self.screen().data_buffer[y]
        return [_style(row[x]) for x in range(start, start + len(text))]

    def selected(self) -> int | None:
        """The number of the download whose row is drawn in reverse video."""
        for y, line in enumerate(self.lines()):
            number = re.match(r"  #(\d+) ", line)
            if number and self.styles(y) == {"reverse"}:
                return int(number.group(1))
        return None

    def rows(self) -> list[int]:
        """The numbers of the downloads whose rows show, top to bottom."""
        return [
            int(found.group(1))
            for found in (re.match(r"  #(\d+) ", line) for line in self.lines())
            if found
        ]

    async def keys(self, text: str) -> None:
        """Press ``text``'s keys, and wait for the app to draw them."""
        self.pipe.send_text(text)
        await asyncio.sleep(0.15)

    async def drawn(self, predicate) -> list[str]:
        """Wait for a screen whose lines ``predicate`` holds for."""
        await _until(lambda: predicate(self.lines()))
        return self.lines()


@contextlib.asynccontextmanager
async def running(
    downloads: int | list[DownloadView] = 3, columns: int = 100, rows: int = 30
):
    """Run the app with ``downloads`` (running downloads #1 to #N, or the
    downloads given) in a terminal ``columns`` by ``rows``."""
    views = (
        tuple(map(_view, range(1, downloads + 1)))
        if isinstance(downloads, int)
        else tuple(downloads)
    )
    terminal = _Terminal(columns, rows)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=terminal):
        state = AppState()
        state.publish(AppSnapshot(downloads=views))
        state.set_connection(service_connected=True)
        service = _Service()
        dashboard = InteractiveDashboard(
            app_state=state, executor=CommandExecutor(service)
        )
        task = asyncio.ensure_future(dashboard.run_async())
        app = _App(
            dashboard=dashboard,
            service=service,
            pipe=pipe,
            task=task,
            state=state,
            size=terminal.size,
        )
        try:
            await _until(lambda: "Forge-DL - CLI Dashboard" in app.lines())
            yield app
        finally:
            if not task.done():
                dashboard._request_exit(None)
            await asyncio.wait_for(task, 5.0)
            for spawned in service.tasks:
                await spawned


def _feedback(app) -> str:
    return "\n".join(answer.plain for answer in app.dashboard._feedback)


def _command_line_shown(app) -> bool:
    return app.dashboard._input_window in app.dashboard.app.layout.visible_windows


# ---------------------------------------------------------------------------
# Criterion 1: the list has the keyboard, and the arrows move the selected row
# ---------------------------------------------------------------------------
class TestTheList:
    async def test_the_app_opens_with_the_list_in_charge(self) -> None:
        """The newest download is selected, drawn in reverse video; no
        command line shows, and the key bar names the list's keys."""
        async with running() as app:
            lines = app.lines()

            assert app.dashboard._keys == "list"
            assert app.selected() == 3
            assert not _command_line_shown(app)
            assert lines[-1] == LIST_BAR

    @pytest.mark.parametrize(
        ("keys", "selected"),
        [
            (UP, 2),
            ("k", 2),
            (UP * 2, 1),
            ("kk", 1),
            (UP * 5, 1),  # it stops at the first row
            (UP * 2 + DOWN, 2),
            ("kkj", 2),
            (DOWN, 3),  # it stops at the last row
            ("j", 3),
        ],
    )
    async def test_up_down_k_and_j_move_the_selected_row(
        self, keys: str, selected: int
    ) -> None:
        async with running() as app:
            await app.keys(keys)

            assert app.selected() == selected

    async def test_one_row_is_selected(self) -> None:
        async with running() as app:
            await app.keys(UP)

            reversed_rows = [
                y
                for y, line in enumerate(app.lines()[:-1])
                if "reverse" in " ".join(app.styles(y))
            ]
            assert len(reversed_rows) == 1

    async def test_the_selection_stays_on_its_download(self) -> None:
        """A download added after the newest takes no selection from the
        one selected: a key acts on the download the user sees selected."""
        async with running() as app:
            await app.keys(UP)
            downloads = app.state.snapshot.downloads + (_view(4),)
            app.state.publish(replace(app.state.snapshot, downloads=downloads))
            await app.drawn(lambda lines: "Downloads: 4" in lines)

            assert app.selected() == 2

    async def test_with_no_download(self) -> None:
        """The keys that act on the selected download do nothing."""
        async with running(0) as app:
            await app.keys(UP + DOWN + " tvi" + PAGE_DOWN + HOME + END)
            await app.keys("c")

            assert app.service.requests == []
            assert app.dashboard._keys == "list"
            assert "No downloads. Press a to add one, ? for the keys." in app.lines()


class TestTheListScrolls:
    """40 downloads at 100x30: 24 rows show, as the window holds."""

    async def test_the_newest_rows_show_at_first(self) -> None:
        async with running(40) as app:
            assert app.rows() == list(range(17, 41))
            assert "16 earlier downloads not shown" in app.lines()

    async def test_home_and_end(self) -> None:
        async with running(40) as app:
            await app.keys(HOME)
            home = app.lines()
            home_rows, home_selected = app.rows(), app.selected()
            await app.keys(END)

            assert (home_selected, home_rows) == (1, list(range(1, 25)))
            # The rows after the window are hidden, said under them.
            assert home[home.index("16 later downloads not shown") - 1].startswith(
                "  #24 "
            )
            assert (app.selected(), app.rows()) == (40, list(range(17, 41)))

    async def test_page_up_and_page_down_move_by_a_page(self) -> None:
        async with running(40) as app:
            await app.keys(PAGE_UP)
            up = app.selected(), app.rows()
            await app.keys(PAGE_UP)
            top = app.selected(), app.rows()
            await app.keys(PAGE_DOWN)

            assert up == (16, list(range(1, 25)))
            assert top == (1, list(range(1, 25)))
            assert (app.selected(), app.rows()) == (25, list(range(17, 41)))

    async def test_the_list_scrolls_to_keep_the_row_in_view(self) -> None:
        """Down from the first row moves the selected row down the window,
        which scrolls once it reaches its edge; Up likewise."""
        async with running(40) as app:
            await app.keys(HOME + DOWN * 23)
            at_edge = app.selected(), app.rows()
            await app.keys(DOWN)
            scrolled = app.selected(), app.rows(), app.lines()
            await app.keys(UP * 24)

            assert at_edge == (24, list(range(1, 25)))
            assert scrolled[:2] == (25, list(range(2, 26)))
            assert "1 earlier and 15 later downloads not shown" in scrolled[2]
            assert (app.selected(), app.rows()) == (1, list(range(1, 25)))

    async def test_a_new_download_shows_while_the_last_rows_show(self) -> None:
        async with running(40) as app:
            downloads = app.state.snapshot.downloads + (_view(41),)
            app.state.publish(replace(app.state.snapshot, downloads=downloads))
            await app.drawn(lambda lines: "Downloads: 41" in lines)

            assert app.rows() == list(range(18, 42))
            assert app.selected() == 40


# ---------------------------------------------------------------------------
# Criterion 2: one key acts on the selected download
# ---------------------------------------------------------------------------
class TestTheKeysOnTheSelectedDownload:
    @pytest.mark.parametrize(
        ("keys", "request_", "answer"),
        [
            (" ", ("PAUSE_DOWNLOAD", 3), "Pause download #3"),
            (UP + " ", ("PAUSE_DOWNLOAD", 2), "Pause download #2"),
            ("t", ("RETRY_DOWNLOAD", 3), "Retry download #3"),
            ("v", ("VERIFY_DOWNLOAD", 3), f"Verified download #3: SHA-256={SHA}"),
            ("ki", ("GET_DOWNLOAD", 2), "Download #2:"),
        ],
        ids=["space", "space on another", "t", "v", "i"],
    )
    async def test_each_key(self, keys: str, request_: tuple, answer: str) -> None:
        async with running() as app:
            await app.keys(keys)
            lines = await app.drawn(lambda lines: answer in "\n".join(lines))

            assert app.service.requests == [request_]
            assert answer in lines

    async def test_space_resumes_a_paused_download(self) -> None:
        downloads = [_view(1), _view(2, "paused")]
        async with running(downloads) as app:
            await app.keys(" ")
            await app.drawn(lambda lines: "Resume download #2" in lines)
            await app.keys(UP + " ")
            await app.drawn(lambda lines: "Pause download #1" in lines)

            assert app.service.requests == [
                ("RESUME_DOWNLOAD", 2),
                ("PAUSE_DOWNLOAD", 1),
            ]

    async def test_i_shows_the_details_in_output(self) -> None:
        async with running() as app:
            await app.keys("i")
            lines = await app.drawn(lambda lines: "Download #3:" in lines)

            start = lines.index("Download #3:")
            assert lines[start - 1] == "Output:"
            assert lines[start + 1] == "  URL: http://127.0.0.1:9/file-03.bin"

    @pytest.mark.parametrize("yes", ["y", "Y"])
    async def test_c_cancels_after_yes(self, yes: str) -> None:
        async with running() as app:
            await app.keys("kc")
            asked = app.lines()[-1]
            await app.keys(yes)
            await app.drawn(lambda lines: "Cancel download #2" in lines)

            assert asked == " Cancel download #2?  y yes  n no"
            assert app.service.requests == [("CANCEL_DOWNLOAD", 2)]
            assert app.dashboard._keys == "list"

    @pytest.mark.parametrize("no", ["n", ESC, "x", " ", "q"], ids=repr)
    async def test_c_does_not_cancel_after_another_key(self, no: str) -> None:
        async with running() as app:
            await app.keys("c")
            await app.keys(no)
            await app.drawn(lambda lines: lines[-1] == LIST_BAR)

            assert app.service.requests == []
            assert app.dashboard._keys == "list"
            assert not app.task.done()

    @pytest.mark.parametrize("pasted", ["http://127.0.0.1:9/a.bin", "y"])
    async def test_a_paste_at_c_opens_the_command_line(self, pasted: str) -> None:
        """It answers no and opens the command line, as at the list; it was
        dropped with no sign (#185). A pasted y is no yes."""
        async with running() as app:
            await app.keys("c")
            asked = app.lines()[-1]
            await app.keys("\x1b[200~" + pasted + "\x1b[201~")

            assert asked.startswith(" Cancel download #")
            assert app.lines()[-2:] == ["download " + pasted, COMMAND_BAR]
            assert app.service.requests == []

            await app.keys("\r")
            await app.drawn(lambda lines: lines[-1] == LIST_BAR)
            await _until(lambda: app.service.requests)
            assert app.service.requests == [("ADD_DOWNLOAD", pasted)]


# ---------------------------------------------------------------------------
# Criterion 3: the command line, opened by a, : or a paste
# ---------------------------------------------------------------------------
class TestTheCommandLine:
    async def test_a_opens_it_with_download(self) -> None:
        async with running() as app:
            await app.keys("a")
            lines = app.lines()
            await app.keys("http://127.0.0.1:9/new.bin\r")
            await app.drawn(lambda lines: "Added 1 download(s)." in lines)

            assert lines[-2:] == ["download", COMMAND_BAR]
            added = ("ADD_DOWNLOAD", "http://127.0.0.1:9/new.bin")
            assert app.service.requests == [added]
            # Enter gives the keyboard back to the list.
            assert app.dashboard._keys == "list"
            assert not _command_line_shown(app)

    async def test_colon_opens_it_empty(self) -> None:
        async with running() as app:
            await app.keys(":")

            assert app.dashboard.command.text == ""
            assert _command_line_shown(app)
            assert app.lines()[-1] == COMMAND_BAR

    @pytest.mark.parametrize(
        ("pasted", "line"),
        [
            ("http://127.0.0.1:9/a.bin", "download http://127.0.0.1:9/a.bin"),
            ("http://127.0.0.1:9/a.bin\n", "download http://127.0.0.1:9/a.bin"),
            (
                "http://127.0.0.1:9/a.bin\r\nhttp://127.0.0.1:9/b.bin\r\n",
                "download http://127.0.0.1:9/a.bin http://127.0.0.1:9/b.bin",
            ),
        ],
        ids=["a URL", "with its line's end", "two lines"],
    )
    async def test_a_paste_opens_it_with_download_and_the_url(
        self, pasted: str, line: str
    ) -> None:
        """A paste runs nothing by itself: Enter runs it."""
        async with running() as app:
            await app.keys("\x1b[200~" + pasted + "\x1b[201~")

            assert app.dashboard.command.text == line
            assert app.lines()[-2] == line
            assert app.service.requests == []

    async def test_enter_runs_and_up_down_recall(self) -> None:
        async with running() as app:
            await app.keys(":list\r")
            await app.keys(":info 1\r")
            await app.keys(":" + UP)
            last = app.dashboard.command.text
            await app.keys(UP)
            before = app.dashboard.command.text
            await app.keys(DOWN)

            assert app.service.methods()[:2] == ["LIST_DOWNLOADS", "GET_DOWNLOAD"]
            assert (last, before) == ("info 1", "list")
            assert app.dashboard.command.text == "info 1"

    async def test_tab_completes(self) -> None:
        async with running() as app:
            await app.keys(":li" + TAB)

            assert app.dashboard.command.text == "list"
            assert app.dashboard._keys == "command"

    async def test_esc_goes_back_to_the_list(self) -> None:
        """What was typed is dropped, and no command runs."""
        async with running() as app:
            await app.keys(":pause 1")
            await app.keys(ESC)
            await app.drawn(lambda lines: lines[-1] == LIST_BAR)

            assert app.dashboard._keys == "list"
            assert not _command_line_shown(app)
            assert app.service.requests == []
            await app.keys(":")
            assert app.dashboard.command.text == ""

    @pytest.mark.parametrize(
        ("typed", "method"),
        [
            ("download http://127.0.0.1:9/x.bin", "ADD_DOWNLOAD"),
            ("http://127.0.0.1:9/x.bin", "ADD_DOWNLOAD"),
            ("list", "LIST_DOWNLOADS"),
            ("info 1", "GET_DOWNLOAD"),
            ("pause 1", "PAUSE_DOWNLOAD"),
            ("resume 1", "RESUME_DOWNLOAD"),
            ("cancel 1", "CANCEL_DOWNLOAD"),
            ("retry 1", "RETRY_DOWNLOAD"),
            ("verify 1", "VERIFY_DOWNLOAD"),
            ("flush", "GET_HISTORY"),
            ("flush -a", "LIST_DOWNLOADS"),
        ],
    )
    async def test_every_command_that_needs_the_service_runs(
        self, typed: str, method: str
    ) -> None:
        async with running() as app:
            await app.keys(":" + typed + "\r")
            await _until(lambda: app.service.methods() == [method])

    async def test_help_and_clear_run(self) -> None:
        async with running() as app:
            await app.keys(":help\r")
            helped = _feedback(app)
            await app.keys(":clear\r")

            assert "Forge-DL Dashboard Commands:" in helped
            assert app.dashboard._feedback == []

    @pytest.mark.parametrize("typed", ["exit", "quit", "q", "Q"])
    async def test_exit_quit_and_q_run(self, typed: str) -> None:
        async with running() as app:
            await app.keys(":" + typed + "\r")
            assert await asyncio.wait_for(app.task, 5.0) == 0

    def test_each_command_is_tried(self) -> None:
        """The commands the tests above type are every command there is."""
        typed = {
            "download",
            "list",
            "info",
            "pause",
            "resume",
            "cancel",
            "retry",
            "verify",
            "flush",
            "help",
            "clear",
            "exit",
        }
        assert typed == COMMANDS


# ---------------------------------------------------------------------------
# Criterion 4: Tab gives the keyboard to the Output area, which scrolls
# ---------------------------------------------------------------------------
# 50 lines of output: at 100x30 with 3 downloads, the Output area shows 20.
FIFTY = "\n".join(f"line {i}" for i in range(1, 51))


def _output(app) -> list[str]:
    """The lines of the answers shown."""
    lines = app.lines()
    return lines[lines.index("Output:") + 1 : -1]


class TestTheOutputArea:
    @pytest.mark.parametrize(
        ("keys", "first"),
        [
            ((), 31),
            ((UP,), 30),
            (("k",), 30),
            ((UP, UP, UP, DOWN), 29),
            ((UP, UP, UP, "j"), 29),
            ((PAGE_UP,), 11),
            ((PAGE_UP, PAGE_UP), 1),  # it stops at the first line
            ((PAGE_UP, PAGE_UP, PAGE_DOWN), 21),
            ((HOME,), 1),
            ((HOME, END), 31),
            ((DOWN,), 31),  # it stops at the newest line
        ],
    )
    async def test_its_keys_scroll_it(self, keys: tuple[str, ...], first: int) -> None:
        """Each key pressed once the one before is drawn."""
        async with running() as app:
            app.dashboard._emit_feedback(Text(FIFTY))
            await app.drawn(lambda lines: "line 50" in lines)
            await app.keys(TAB)
            for key in keys:
                await app.keys(key)

            assert _output(app) == [f"line {i}" for i in range(first, first + 20)]
            assert app.dashboard._keys == "output"
            # The list's keys do nothing to it.
            assert app.selected() == 3

    async def test_it_has_the_keyboard(self) -> None:
        """The key bar names its keys, and its heading is drawn in reverse
        video; no command line shows."""
        async with running() as app:
            app.dashboard._emit_feedback(Text(FIFTY))
            await app.keys(TAB)
            lines = app.lines()
            heading = lines.index("Output:")

            assert lines[-1] == OUTPUT_BAR
            assert app.styles(heading) == {"bold reverse"}
            assert not _command_line_shown(app)

    @pytest.mark.parametrize("back", [TAB, ESC], ids=["tab", "esc"])
    async def test_tab_or_esc_goes_back_to_the_list(self, back: str) -> None:
        async with running() as app:
            app.dashboard._emit_feedback(Text(FIFTY))
            await app.keys(TAB + PAGE_UP)
            await app.keys(back)
            await app.drawn(lambda lines: lines[-1] == LIST_BAR)
            await app.keys(UP)

            assert app.dashboard._keys == "list"
            assert app.selected() == 2
            assert app.styles(app.lines().index("Output:")) == {"bold"}

    async def test_a_new_answer_shows_its_end(self) -> None:
        """i's answer shows, also after the Output area was scrolled back."""
        async with running() as app:
            app.dashboard._emit_feedback(Text(FIFTY))
            await app.keys(TAB + HOME + TAB + "i")
            lines = await app.drawn(lambda lines: "Download #3:" in lines)

            assert lines[-2] == "  Verification: Not performed"

    async def test_a_paste_opens_the_command_line(self) -> None:
        """As at the list; it was dropped with no sign (#182). Enter runs it
        and gives the keyboard back to the list."""
        url = "http://127.0.0.1:9/a.bin"
        async with running() as app:
            await app.keys(TAB)
            await app.keys("\x1b[200~" + url + "\n\x1b[201~")
            lines = app.lines()
            requests = list(app.service.requests)
            await app.keys("\r")
            await app.drawn(lambda lines: "Added 1 download(s)." in lines)

            assert lines[-2:] == ["download " + url, COMMAND_BAR]
            assert requests == []
            assert app.service.requests == [("ADD_DOWNLOAD", url)]
            assert app.dashboard._keys == "list"


# ---------------------------------------------------------------------------
# Criterion 5: the key bar, ? and q
# ---------------------------------------------------------------------------
class TestTheKeyBar:
    async def test_it_names_the_keys_of_what_has_the_keyboard(self) -> None:
        async with running() as app:
            listing = app.lines()[-1]
            await app.keys("a")
            typing = app.lines()[-1]
            await app.keys(ESC)
            back = await app.drawn(lambda lines: lines[-1] == listing)

            assert listing == LIST_BAR
            assert typing == COMMAND_BAR
            assert back[-1] == listing

    async def test_the_whole_bar_from_113_columns(self) -> None:
        async with running(columns=113) as app:
            assert app.lines()[-1] == WHOLE_LIST_BAR

    @pytest.mark.parametrize(
        ("width", "shown"),
        [
            (113, WHOLE_LIST_BAR),
            (112, WHOLE_LIST_BAR.replace("  Tab output", "")),
            (100, LIST_BAR),
            (80, LIST_BAR.replace("  : command", "")),
            (60, " ↑↓ select  Space pause/resume  c cancel  ? help  q quit"),
            (20, " ? help  q quit"),
            (10, " ? help"),
            (5, " ? he"),
        ],
    )
    def test_in_a_narrow_window(self, width: int, shown: str) -> None:
        """Its keys go, Tab first, then v, :, a and on; ? and q last."""
        line = _key_bar("", _LIST_KEYS, width)

        assert "".join(text for _, text in line) == shown

    def test_its_style(self) -> None:
        """In bold, the app's own style: no colour (criterion 6)."""
        assert _key_bar("", _LIST_KEYS, 100) == [("bold", LIST_BAR)]

    async def test_question_mark_lists_every_key(self) -> None:
        async with running() as app:
            await app.keys("?")
            shown = _feedback(app)

            assert "Forge-DL Dashboard Keys:" in shown
            for title, rows in _KEY_SECTIONS:
                assert f"{title}:" in shown
                for key, what in rows:
                    row = rf"^  {re.escape(key)} +{re.escape(what)}$"
                    assert re.search(row, shown, re.M)

    def test_every_key_is_listed(self) -> None:
        """The keys ? lists are those the key bars name, and more."""
        listed = {
            key
            for _, rows in _KEY_SECTIONS
            for keys, _ in rows
            for key in re.split(r", |/", keys)
        }
        for named in ("Up", "Down", "k", "j", "PageUp", "PageDown", "Home", "End"):
            assert named in listed
        for named in ("Space", "c", "t", "v", "i", "a", ":", "Tab", "?", "q"):
            assert named in listed
        for named in ("Enter", "Esc", "Ctrl+L", "Ctrl+C"):
            assert named in listed

    async def test_help_lists_the_keys_too(self) -> None:
        async with running() as app:
            await app.keys(":help\r")

            assert "Keys in the list:" in _feedback(app)
            assert "Keys anywhere:" in _feedback(app)

    async def test_q_leaves_the_app(self) -> None:
        """It asks the service nothing: the service goes on downloading."""
        async with running() as app:
            await app.keys("q")
            assert await asyncio.wait_for(app.task, 5.0) == 0
            assert app.service.requests == []


# ---------------------------------------------------------------------------
# Criterion 6: no new colour
# ---------------------------------------------------------------------------
class TestNoNewColour:
    async def test_the_selected_row_is_in_reverse_video_only(self) -> None:
        """Its colours are dropped, so its text shows on any terminal, and its
        reverse video reaches the window's edge; the other rows keep theirs."""
        async with running() as app:
            lines = app.lines()
            selected = next(y for y, line in enumerate(lines) if line[:5] == "  #3 ")
            other = next(y for y, line in enumerate(lines) if line[:5] == "  #2 ")
            row = app.screen().data_buffer[selected]

            assert app.styles(selected) == {"reverse"}
            assert all("reverse" in row[x].style.split() for x in range(100))
            assert app.styles(other) == {"bold", "white", "", "green", "yellow"}

    async def test_every_style_on_the_screen_is_the_apps(self) -> None:
        async with running() as app:
            await app.keys("i")
            await app.drawn(lambda lines: "Download #3:" in lines)
            for keys in ("", TAB, TAB + ":", ESC):
                await app.keys(keys)
                used = {
                    word
                    for y in range(app.size.rows)
                    for style in app.styles(y)
                    for word in style.split()
                }
                assert used <= STYLES


# ---------------------------------------------------------------------------
# Readable on a dark terminal (#175)
# ---------------------------------------------------------------------------
class TestNothingInBlack:
    """The status words, each bar's empty part, the hidden-downloads line, the
    count line and the No-downloads hint have no colour, so they are in the
    terminal's own text colour. They were in black, #000000, the colour of a
    dark terminal's background. The reason after DISCONNECTED is in its red.
    The rest of the screen keeps its colours."""

    @pytest.mark.parametrize(
        "status",
        ["pending", "downloading", "paused", "completed", "failed", "cancelled"],
    )
    async def test_a_row(self, status: str) -> None:
        """Its status and the dashes after the green have no colour; its
        number, its name, the green part and its percentage keep theirs."""
        filled, blank = InteractiveDashboard._progress_bar(50.0)
        async with running([_view(1, status), _view(2)]) as app:
            y = next(y for y, line in enumerate(app.lines()) if line[:5] == "  #1 ")
            bar = app.cells(y, filled + blank)

            assert set(app.cells(y, "#1")) == {"bold"}
            assert set(app.cells(y, "file-01.bin")) == {"white"}
            assert set(app.cells(y, status)) == {""}
            assert set(bar[: len(filled)]) == {"green"}
            assert set(bar[len(filled) :]) == {""}
            assert set(app.cells(y, " 50.0%")) == {"yellow"}

    @pytest.mark.parametrize(
        ("keys", "line"),
        [
            ("", "16 earlier downloads not shown"),
            (HOME, "16 later downloads not shown"),
            (HOME + DOWN * 24, "1 earlier and 15 later downloads not shown"),
        ],
        ids=["earlier", "later", "earlier and later"],
    )
    async def test_the_hidden_downloads_line(self, keys: str, line: str) -> None:
        async with running(40) as app:
            await app.keys(keys)
            lines = app.lines()

            assert set(app.cells(lines.index(line), line)) == {""}

    async def test_the_count_line(self) -> None:
        async with running() as app:
            count = app.lines().index("Downloads: 3")

            assert set(app.cells(count, "Downloads: 3")) == {""}

    async def test_the_no_downloads_hint(self) -> None:
        hint = "No downloads. Press a to add one, ? for the keys."
        async with running(0) as app:
            y = app.lines().index(hint)

            assert set(app.cells(y, hint)) == {""}

    @pytest.mark.parametrize(
        ("connection", "state", "style"),
        [
            (ConnectionStatus(service_connected=True), "RUNNING", "green"),
            (
                ConnectionStatus(service_connected=True, service_stopping=True),
                "STOPPING",
                "yellow",
            ),
            (ConnectionStatus(), "STOPPED", "red"),
            (
                ConnectionStatus(last_error="[Errno 111] Connection refused"),
                "DISCONNECTED ([Errno 111] Connection refused)",
                "red",
            ),
        ],
        ids=["running", "stopping", "stopped", "disconnected"],
    )
    async def test_the_service_line(
        self, connection: ConnectionStatus, state: str, style: str
    ) -> None:
        """Its state is in its colour, and a disconnected service's reason in
        the red of DISCONNECTED, as the app writes an error whole in red."""
        async with running() as app:
            app.state.publish(replace(app.state.snapshot, connection=connection))
            line = f"Service: {state}"
            lines = await app.drawn(lambda lines: line in lines)
            y = lines.index(line)

            assert set(app.cells(y, "Service:")) == {""}
            assert set(app.cells(y, state)) == {style}


# ---------------------------------------------------------------------------
# Criterion 8: the command line shows only while it is open
# ---------------------------------------------------------------------------
class TestTheCommandLineShowsOnlyWhileOpen:
    @pytest.mark.parametrize(
        ("keys", "shown"),
        [
            ("", False),
            (TAB, False),
            ("a", True),
            (":", True),
            ("\x1b[200~http://127.0.0.1:9/a.bin\x1b[201~", True),
            (":list\r", False),
            (TAB + TAB, False),
            ("c", False),
        ],
        ids=["list", "output", "a", "colon", "paste", "after enter", "tab tab", "c"],
    )
    async def test_after_each_key(self, keys: str, shown: bool) -> None:
        async with running() as app:
            await app.keys(keys)
            screen, rows = app.screen(), app.size.rows

            def filled(y: int) -> bool:
                """Whether line ``y`` is in reverse video to its end, as the
                command line and the selected row are drawn."""
                cells = screen.data_buffer[y]
                return all(
                    "reverse" in cells[x].style.split()
                    for x in range(app.size.columns)
                )

            assert _command_line_shown(app) == shown
            # The key bar is on the bottom line, the command line over it; the
            # list's rows are far above.
            assert app.styles(rows - 1) == {"bold"}
            assert filled(rows - 2) == shown


# ---------------------------------------------------------------------------
# The list's window and the rest, as functions
# ---------------------------------------------------------------------------
class TestTheListsWindow:
    @pytest.mark.parametrize("count", range(0, 13))
    def test_each_window_holds_the_next_smaller_one(self, count: int) -> None:
        """For every selected row and top, a window of n rows is the last n
        of the order the rows give way in, the selected row's last."""
        for selected in [None, *range(count)]:
            for top in [None, *range(count)]:
                order = _giving_order(count, selected, top)
                assert sorted(order) == list(range(count))
                if selected is not None:
                    assert order[-1] == selected
                for rows in range(1, count + 1):
                    start = _list_window(count, selected, top, rows)
                    assert sorted(order[count - rows :]) == list(
                        range(start, start + rows)
                    )

    @pytest.mark.parametrize(
        ("selected", "top", "start"),
        [
            (9, None, 5),  # the last rows
            (2, None, 2),  # moved up to the selected row
            (3, 1, 1),  # the top kept: the row is in the window
            (7, 1, 3),  # moved down to the selected row
            (0, 4, 0),  # moved up to it
            (9, 8, 5),  # kept within the list
        ],
    )
    def test_the_window_moves_as_little_as_holds_the_row(
        self, selected: int, top: int | None, start: int
    ) -> None:
        assert _list_window(10, selected, top, 5) == start

    @pytest.mark.parametrize(
        ("earlier", "later", "line"),
        [
            (1, 0, "1 earlier download not shown"),
            (16, 0, "16 earlier downloads not shown"),
            (0, 1, "1 later download not shown"),
            (0, 16, "16 later downloads not shown"),
            (1, 15, "1 earlier and 15 later downloads not shown"),
        ],
    )
    def test_the_hidden_rows_line(self, earlier: int, later: int, line: str) -> None:
        """In each of its forms, with no style: in the terminal's own text
        colour, never black (#175)."""
        text = Text.from_markup(_hidden_rows(earlier, later))

        assert text.plain == line
        assert not text.spans
        assert not text.style


@pytest.mark.parametrize(
    ("pasted", "line"),
    [
        ("https://example.com/a.bin", "download https://example.com/a.bin"),
        ("  https://example.com/a.bin  \n", "download https://example.com/a.bin"),
        ("ftp://host/f.bin", "download ftp://host/f.bin"),
        ("example.com/f.bin", "download example.com/f.bin"),
        ("pause 2", "pause 2"),
        ("download https://example.com/a.bin", "download https://example.com/a.bin"),
        ("/home/me/urls.txt", "/home/me/urls.txt"),
        ("", "download "),
    ],
)
def test_what_a_paste_opens_the_command_line_with(pasted: str, line: str) -> None:
    assert _pasted(pasted) == line
