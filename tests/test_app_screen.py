"""The interactive app in a window too short for its screen (#150).

The app drew its screen from the top and could not scroll it: once its list of
downloads was taller than the window, the newest rows, the ``Downloads:`` count
and every answer went below the window's last line. In an 80x24 window with 22
downloads it showed rows #1 to #20, then the input line. Short of lines, the
screen's parts now give way in one order (``_giving_way``); the input line
never does.

The screen is drawn as prompt_toolkit draws the app, its output area and its
input line together, in a window of a fixed size. The input line holds a
command being typed, ``list``, so it can be found: the command line is open.
Under it is the key bar (#174), on a line of its own: each window here is a
line taller than its size says, and its last line, the key bar's, is not read
(``_screen``, ``_Terminal``), so the output area and the input line have the
lines they had before the key bar.
"""

from __future__ import annotations

import asyncio
import os
import signal
from dataclasses import fields, replace
from itertools import pairwise

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.layout.mouse_handlers import MouseHandlers
from prompt_toolkit.layout.screen import Screen, WritePosition
from prompt_toolkit.output import DummyOutput

import forgedl.api as api
from forgedl.interactive.app import (
    CommandExecutor,
    InteractiveDashboard,
    _giving_way,
    _Heights,
    _lines,
    _Shown,
    _shown,
)
from forgedl.interactive.app_state import AppSnapshot, AppState, DownloadView
from forgedl.interactive.command_interface import ParsedCommand

SHA = "5576a58a474142a55f619be58eea2c14d7d7937cb99d5ef600a704fcde5ddbd8"
TYPED = "list"
# The key bar's line, under the window each test reads (#174).
KEY_BAR = 1
TITLE = ["Forge-DL - CLI Dashboard", "Service: RUNNING", ""]


# A download's file name, from its id.
NAME = "file-{:02}.bin"


def row(download_id: int, name: str = NAME) -> str:
    """Download #``download_id``'s row among names all as wide as its own: 59
    cells with :data:`NAME`, one line at 80 columns."""
    name = name.format(download_id)
    return f"  #{download_id:<4} {name} completed   #################### 100.0%"


def info(download_id: int, name: str = NAME) -> list[str]:
    """The answer of ``info`` for the download: 7 lines."""
    name = name.format(download_id)
    return [
        f"Download #{download_id}:",
        f"  URL: http://127.0.0.1:9/{name}",
        f"  Destination: /downloads/{name}",
        "  Status: completed",
        "  Downloaded: 1,000 bytes",
        "  Total: 1,000 bytes",
        "  Verification: Not performed",
    ]


def _two_lines(download_id: int) -> list[str]:
    """Download #``download_id``'s row at 40 columns."""
    head, bar = row(download_id).split("   #")
    return [head, "#" + bar]


# The answer of verify 1 at 80 columns: its SHA-256 goes on the next line.
VERIFY_1 = ["Verified download #1:", f"SHA-256={SHA}"]


def _view(download_id: int, name: str = NAME) -> DownloadView:
    name = name.format(download_id)
    return DownloadView(
        id=download_id,
        url=f"http://127.0.0.1:9/{name}",
        output_path=f"/downloads/{name}",
        status="completed",
        downloaded_bytes=1000,
        total_bytes=1000,
        error=None,
        progress=100.0,
        speed_bytes_per_sec=0.0,
    )


class _Producer:
    """Stands in for the app's producer: its service has each download."""

    def __init__(self, name: str = NAME) -> None:
        async def send(method: str, params: dict):
            download_id = params["download_id"]
            if method == "VERIFY_DOWNLOAD":
                verified = {"download_id": download_id, "verified": True, "sha256": SHA}
                return True, verified, None
            view = _view(download_id, name)
            record = {
                "id": download_id,
                "url": view.url,
                "output_path": view.output_path,
                "status": view.status,
                "downloaded_bytes": view.downloaded_bytes,
                "total_bytes": view.total_bytes,
            }
            return True, {"download": record}, None

        self.api = api.AsyncServiceAPI(send)


async def _app(
    downloads: int, *commands: str, name: str = NAME
) -> InteractiveDashboard:
    """The app with ``downloads`` completed downloads, after ``commands``."""
    views = tuple(_view(i, name) for i in range(1, downloads + 1))
    state = AppState()
    state.publish(AppSnapshot(downloads=views))
    state.set_connection(service_connected=True)
    dashboard = InteractiveDashboard(app_state=state)
    executor = CommandExecutor(_Producer(name))
    for text in commands:
        name, *args = text.split()
        parsed = ParsedCommand(raw=text, command=name, args=args)
        dashboard._emit_feedback(await executor.execute(parsed, None))
    dashboard._open_command_line(TYPED)
    return dashboard


def _screen(dashboard: InteractiveDashboard, columns: int, rows: int) -> Screen:
    """The app's window, ``columns`` by ``rows`` and the key bar's line under
    them, as prompt_toolkit draws it."""
    screen = Screen()
    dashboard._layout.container.write_to_screen(
        screen,
        MouseHandlers(),
        WritePosition(xpos=0, ypos=0, width=columns, height=rows + KEY_BAR),
        parent_style="",
        erase_bg=False,
        z_index=None,
    )
    return screen


def _text(screen: Screen, columns: int, rows: int) -> list[str]:
    return [
        "".join(screen.data_buffer[y][x].char for x in range(columns)).rstrip()
        for y in range(rows)
    ]


def _style(cell) -> str:
    """A cell's style, without the classes and prompt_toolkit's own marks:
    "" where the app set none, so the cell is in the terminal's own text
    colour."""
    return " ".join(
        part for part in cell.style.split() if not part.startswith(("class:", "["))
    )


def _draw(dashboard: InteractiveDashboard, columns: int, rows: int) -> list[str]:
    """The lines the app's window shows, ``columns`` by ``rows``."""
    return _text(_screen(dashboard, columns, rows), columns, rows)


@pytest.fixture
async def twenty_two() -> InteractiveDashboard:
    """The issue's app: 22 downloads, after verify 1 and info 2."""
    return await _app(22, "verify 1", "info 2")


def _hidden_line(drawn: list[str]) -> list[str]:
    return [line for line in drawn if line.endswith("earlier downloads not shown")]


class TestTheNewestAnswerAndDownloads:
    """Criteria 1 and 2: in 80x24 and 80x20, the whole newest answer, the input
    line, the newest row and the count line show; one line says how many of
    the oldest rows do not."""

    @pytest.mark.parametrize("rows", [24, 20])
    async def test_the_whole_newest_answer_and_the_input_line(
        self, twenty_two, rows: int
    ) -> None:
        drawn = _draw(twenty_two, 80, rows)

        assert drawn[-1] == TYPED
        assert drawn[-8:-1] == info(2)

    @pytest.mark.parametrize(
        ("rows", "newest", "answers"),
        [(24, 7, [*VERIFY_1, *info(2)]), (20, 5, info(2))],
    )
    async def test_the_newest_rows_and_the_count(
        self, twenty_two, rows: int, newest: int, answers: list[str]
    ) -> None:
        """At 80x20 the list keeps 5 rows: verify 1's answer gives way to
        them, as the rows and the answers each keep 5 lines (#174)."""
        drawn = _draw(twenty_two, 80, rows)

        hidden = 22 - newest
        start = drawn.index(f"{hidden} earlier downloads not shown")
        shown = [row(i) for i in range(hidden + 1, 23)]
        assert drawn[start + 1 : start + 1 + newest + 1] == [*shown, "Downloads: 22"]
        assert len(_hidden_line(drawn)) == 1
        assert drawn[:3] == TITLE
        output = ["", "Output:", *answers, TYPED]
        assert drawn[start + newest + 2 :] == output

    @pytest.mark.parametrize("before", [40, 12])
    @pytest.mark.parametrize("rows", [24, 20])
    async def test_after_a_resize(self, twenty_two, before: int, rows: int) -> None:
        """Criterion 7, the window drawn at one size, then at another."""
        _draw(twenty_two, 80, before)

        drawn = _draw(twenty_two, 80, rows)

        assert drawn[-8:] == [*info(2), TYPED]
        assert row(22) in drawn
        assert "Downloads: 22" in drawn
        assert len(_hidden_line(drawn)) == 1

    @pytest.mark.parametrize(
        ("top", "line"),
        [
            (None, "15 earlier downloads not shown"),
            (0, "15 later downloads not shown"),
            (1, "1 earlier and 14 later downloads not shown"),
        ],
        ids=["earlier", "later", "earlier and later"],
    )
    async def test_the_hidden_rows_line_has_no_colour_as_the_count_line(
        self, twenty_two, top: int | None, line: str
    ) -> None:
        """Criterion 10: no new colour. Both are in the terminal's own text
        colour, in each of the hidden-rows line's forms: they were black, the
        colour of a dark terminal's background (#175)."""
        # The list's window from row ``top``, its first row selected; None: the
        # newest rows, as the app opens.
        twenty_two._list_top = top
        twenty_two._selected = None if top is None else top + 1
        screen = _screen(twenty_two, 80, 24)
        drawn = _text(screen, 80, 24)

        hidden = drawn.index(line)
        count = drawn.index("Downloads: 22")
        cells = [
            screen.data_buffer[y][x]
            for y, text in ((hidden, line), (count, "Downloads: 22"))
            for x in range(len(text))
        ]
        assert {_style(cell) for cell in cells} == {""}

    async def test_one_earlier_download(self) -> None:
        """At 40 columns a row takes two lines (#141), so the line that says
        one row is not shown takes one line less than the row."""
        dashboard = await _app(4)

        drawn = _draw(dashboard, 40, 12)

        assert drawn == [
            *TITLE,
            "1 earlier download not shown",
            *[line for i in (2, 3, 4) for line in _two_lines(i)],
            "Downloads: 4",
            TYPED,
        ]


class TestAnAnswerTallerThanTheSpaceLeft:
    """Criterion 3: with 3 downloads in a 40x20 window, after help and info 1,
    info 1's end shows; an answer taller than the space left shows its end,
    not its start."""

    async def test_help_then_info(self) -> None:
        dashboard = await _app(3, "help", "info 1")

        drawn = _draw(dashboard, 40, 20)

        assert drawn[-8:] == [*info(1), TYPED]
        # The list keeps its 3 rows: help's answer gave way first (#174).
        rows = [line for i in (1, 2, 3) for line in _two_lines(i)]
        count = "Downloads: 3"
        assert drawn[:12] == [*TITLE, *rows, count, "", "Output:"]

    async def test_help_shows_its_end(self) -> None:
        dashboard = await _app(3, "help")

        drawn = _draw(dashboard, 40, 20)

        assert "Forge-DL Dashboard Commands:" not in drawn
        # Its last row, Ctrl+C's (#174).
        assert " ".join(drawn[:-1]).split()[-3:] == ["goes", "on", "downloading"]
        assert drawn[-1] == TYPED

    async def test_info_in_a_short_window(self) -> None:
        dashboard = await _app(3, "info 1")

        drawn = _draw(dashboard, 40, 8)

        assert drawn[-2:] == ["  Verification: Not performed", TYPED]


class TestAWindowItFits:
    """Criterion 4: a window the screen fits shows it as before."""

    async def test_every_part(self) -> None:
        dashboard = await _app(3, "info 1")

        drawn = _draw(dashboard, 80, 24)

        shown = [*TITLE, *map(row, (1, 2, 3)), "Downloads: 3", "", "Output:", *info(1)]
        assert drawn == shown + [""] * (23 - len(shown)) + [TYPED]

    async def test_every_row_of_22(self, twenty_two) -> None:
        drawn = _draw(twenty_two, 80, 40)

        assert drawn[:26] == [*TITLE, *map(row, range(1, 23)), "Downloads: 22"]
        assert drawn[26:38] == ["", "Output:", *VERIFY_1, *info(2), ""]
        assert drawn[-1] == TYPED
        assert not _hidden_line(drawn)

    @pytest.mark.parametrize("commands", [(), ("help", "info 1"), ("verify 1",)])
    @pytest.mark.parametrize("columns", [80, 40])
    async def test_the_lines_and_their_styles_are_the_whole_texts(
        self, commands: tuple[str, ...], columns: int
    ) -> None:
        """The screen shows the whole text's lines, styles and all, as the
        app laid it out in one piece; the selected row's reverse video goes on
        to the window's edge (#174)."""
        dashboard = await _app(3, *commands)
        whole = dashboard._render(dashboard.state.snapshot)

        content = dashboard._render_output().content.create_content(columns, 200)

        def cells(line) -> list[tuple[str, str]]:
            return [(style, char) for style, text, *_ in line for char in text]

        def unpadded(line) -> list[tuple[str, str]]:
            shown = cells(line)
            while shown and shown[-1] == ("reverse", " "):
                shown.pop()
            return shown

        shown = [unpadded(content.get_line(i)) for i in range(content.line_count)]
        assert shown == [
            unpadded(line) for line in _lines(dashboard._console, whole, columns)
        ]
        padded = [cells(content.get_line(i)) for i in range(content.line_count)]
        selected = [
            line
            for line in padded
            if line and {style for style, _ in line} == {"reverse"}
        ]
        # The newest row, #3: one line at 80 columns, two at 40.
        assert [len(line) for line in selected] == [columns] * (80 // columns)

    @pytest.mark.parametrize("clear", ["typed", "Ctrl+L"])
    async def test_clear_empties_the_answers(self, twenty_two, clear: str) -> None:
        if clear == "typed":
            twenty_two.command.set_text("clear")
            twenty_two._on_enter(None)  # it closes the command line (#174)
            twenty_two._open_command_line(TYPED)
        else:
            twenty_two._clear_output()

        drawn = _draw(twenty_two, 80, 24)

        assert drawn == [
            *TITLE,
            "4 earlier downloads not shown",
            *map(row, range(5, 23)),
            "Downloads: 22",
            TYPED,
        ]


# The issue's screen at 80 columns: 22 rows, and the answers of verify 1 (2
# lines) and info 2 (7). At 40 columns a row takes two lines, and verify 1's
# answer three.
AT_80 = _Heights(
    title=1, service=1, rows=(1,) * 22, hidden=1, count=1, heading=1, answers=9
)
AT_40 = replace(AT_80, rows=(2,) * 22, answers=10)
ALL_80 = _Shown(
    title=True,
    service=True,
    blank=True,
    hidden=False,
    rows=22,
    count=True,
    output_blank=True,
    heading=True,
    answers=9,
)
ALL_40 = replace(ALL_80, answers=10)
# The parts the order leaves to a window of 4 lines, then of none.
LAST = dict(title=False, service=False, blank=False, output_blank=False, heading=False)
NONE = _Shown(False, False, False, False, 0, False, False, False, 0)


class TestTheOrder:
    """Criteria 5, 6 and 8: short of lines, the parts give way in one order;
    the function that says what shows is driven at each window size (its
    output area is a line shorter than the window: the input line's). The
    rows and the answers each keep 5 lines while the other gives way (#174)."""

    def test_the_parts_give_way_in_order(self) -> None:
        states = list(_giving_way(AT_80))
        gone = [
            part.name
            for before, after in pairwise(states)
            for part in fields(_Shown)
            if getattr(after, part.name) < getattr(before, part.name)
        ]
        steps = [part for i, part in enumerate(gone) if gone[i - 1 : i] != [part]]

        assert steps == [
            "rows",  # the oldest rows, down to 5 (#174)
            "answers",  # the older answers, then the newest's start, down to 5
            "rows",  # down to the newest
            "answers",  # down to the newest answer's last line
            "blank",
            "output_blank",
            "heading",
            "title",
            "service",
            "hidden",
            "rows",  # the newest row
            "count",
            "answers",  # the newest answer's last line
        ]
        assert states[1] == replace(ALL_80, hidden=True, rows=21)
        assert states[-1] == NONE

    @pytest.mark.parametrize(
        ("heights", "rows", "shown"),
        [
            (AT_80, 24, replace(ALL_80, hidden=True, rows=7)),
            (AT_80, 20, replace(ALL_80, hidden=True, rows=5, answers=7)),
            (AT_80, 12, replace(ALL_80, hidden=True, rows=1, answers=3)),
            (AT_80, 5, replace(ALL_80, **LAST, hidden=True, rows=1, answers=1)),
            (AT_80, 1, NONE),
            (AT_40, 24, replace(ALL_40, hidden=True, rows=5, answers=6)),
            (AT_40, 20, replace(ALL_40, hidden=True, rows=3, answers=5)),
            (AT_40, 12, replace(ALL_40, hidden=True, rows=1, answers=2)),
            (AT_40, 5, replace(ALL_40, **LAST, hidden=False, rows=1, answers=1)),
            (AT_40, 1, NONE),
        ],
    )
    def test_what_each_window_shows(
        self, heights: _Heights, rows: int, shown: _Shown
    ) -> None:
        assert _shown(rows - 1, heights) == shown

    @pytest.mark.parametrize("heights", [AT_80, AT_40])
    def test_every_height(self, heights: _Heights) -> None:
        everything = next(_giving_way(heights))
        for height in range(everything.lines(heights) + 2):
            shown = _shown(height, heights)
            assert shown.lines(heights) <= height
            assert (shown == everything) == (height >= everything.lines(heights))

    async def test_80x12(self, twenty_two) -> None:
        assert _draw(twenty_two, 80, 12) == [
            *TITLE,
            "21 earlier downloads not shown",
            row(22),
            "Downloads: 22",
            "",
            "Output:",
            *info(2)[-3:],
            TYPED,
        ]

    async def test_80x5(self, twenty_two) -> None:
        assert _draw(twenty_two, 80, 5) == [
            "21 earlier downloads not shown",
            row(22),
            "Downloads: 22",
            info(2)[-1],
            TYPED,
        ]

    async def test_80x1(self, twenty_two) -> None:
        assert _draw(twenty_two, 80, 1) == [TYPED]

    async def test_under_80_columns(self, twenty_two) -> None:
        """A row takes two lines at 40 columns (#141); the order is the same."""
        newest = ["  #22   file-22.bin completed", "#################### 100.0%"]

        assert _draw(twenty_two, 40, 12) == [
            *TITLE,
            "21 earlier downloads not shown",
            *newest,
            "Downloads: 22",
            "",
            "Output:",
            *info(2)[-2:],
            TYPED,
        ]
        assert _draw(twenty_two, 40, 5) == [
            *newest,
            "Downloads: 22",
            info(2)[-1],
            TYPED,
        ]
        assert _draw(twenty_two, 40, 1) == [TYPED]

    @pytest.mark.parametrize("rows", [1, 2, 3, 4, 5])
    @pytest.mark.parametrize("columns", [80, 40, 10])
    @pytest.mark.parametrize("app", ["22 downloads", "no download, no answer"])
    async def test_a_window_of_1_to_5_rows(
        self, twenty_two, columns: int, rows: int, app: str
    ) -> None:
        dashboard = twenty_two if app == "22 downloads" else await _app(0)

        drawn = _draw(dashboard, columns, rows)

        assert len(drawn) == rows
        assert drawn[-1] == TYPED
        if rows > 1 and app == "22 downloads" and columns > len(info(2)[-1]):
            # A row of two lines left out can leave a blank line above the
            # input line.
            assert info(2)[-1] in drawn


class _Terminal(DummyOutput):
    """A terminal whose size the test sets, with the key bar's line under its
    ``rows``."""

    def __init__(self, columns: int, rows: int) -> None:
        self.resize(columns, rows)

    def resize(self, columns: int, rows: int) -> None:
        self.size = Size(rows=rows + KEY_BAR, columns=columns)

    def get_size(self) -> Size:
        return self.size


async def _until(predicate, timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


@pytest.mark.parametrize("before", [40, 12])
@pytest.mark.parametrize("rows", [24, 20])
async def test_a_resize_of_the_running_app(before: int, rows: int) -> None:
    """Criterion 7: the running app, told its terminal changed size (SIGWINCH),
    draws its window again at the new size, by the order."""
    terminal = _Terminal(80, before)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=terminal):
        dashboard = await _app(22, "verify 1", "info 2")
        task = asyncio.ensure_future(dashboard.run_async())

        def drawn(height: int) -> list[str]:
            screen = dashboard.app.renderer._last_screen if dashboard.app else None
            return _text(screen, 80, height) if screen else []

        try:
            await _until(lambda: drawn(before)[-1:] == [TYPED])
            terminal.resize(80, rows)
            os.kill(os.getpid(), signal.SIGWINCH)
            await _until(lambda: drawn(rows)[-1:] == [TYPED])
            # The app's screen is reset when it exits.
            shown = drawn(rows)
        finally:
            dashboard._request_exit(None)
            await asyncio.wait_for(task, 5.0)

    assert shown[-8:] == [*info(2), TYPED]
    assert row(22) in shown
    assert "Downloads: 22" in shown
    assert len(_hidden_line(shown)) == 1
