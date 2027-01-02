"""A download's name with flags or skin tones, as a terminal shows the
interactive app (#157).

A flag (🇯🇵) is two regional indicators. prompt_toolkit counted each as 2
cells, where Rich, Unicode and the C library count 1, and its screen diff
writes only the cells that changed, moving the cursor to them by the cells it
counts. Past a flag the terminal's cursor was elsewhere: with 22 downloads
named 🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-trip-NN.bin at 80x24 in tmux 3.4, after ``verify 1``
row #16 read trip-14.bin and a bar read ``6###``; after ``info 2`` row #22
read trip-14.bin. A skin tone (👍🏽) was 2 cells to prompt_toolkit, none to
Rich and tmux 3.4, with the same result.

The app runs here with prompt_toolkit's own VT100 output, and what it writes
is played on :class:`_Vt`, a terminal as far as the app's drawing needs, which
draws a flag in as many cells as the test says: terminals do not agree (tmux
3.4 draws 1 to 6 flags in a row in 2, 2, 4, 4, 4 and 6 cells).

The command line is open, as after : (#174), and the lines read are those
above the key bar, on the bottom line: the input line is the last of them.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import os
import re
import signal
import unicodedata
from dataclasses import replace
from types import MappingProxyType

import prompt_toolkit.layout.screen
import prompt_toolkit.utils
import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.mouse_handlers import MouseHandlers
from prompt_toolkit.layout.processors import TransformationInput
from prompt_toolkit.layout.screen import Char, Screen, WritePosition
from prompt_toolkit.output.vt100 import Vt100_Output
from rich.cells import cell_len
from rich.console import Console
from rich.text import Span, Text

from forgedl.interactive.app import (
    _EMOJI_SECOND,
    _SECOND,
    CommandExecutor,
    InteractiveDashboard,
    _anchor_flags,
    _cell_len,
    _cells,
    _count_as_rich_does,
    _fit,
    _FlagWindow,
    _left_of,
    _lines,
    _MarkSeconds,
    _name_column,
    _PadEmoji,
    _right_of,
    _seconds,
    _widened_text,
)
from forgedl.interactive.app_state import AppSnapshot, AppState, DownloadView
from forgedl.interactive.command_interface import ParsedCommand

from .test_app_screen import (
    KEY_BAR,
    TYPED,
    VERIFY_1,
    _app,
    _Producer,
    _text,
    _until,
    _view,
    info,
    row,
)

FLAG = "\U0001f1ef\U0001f1f5"  # 🇯🇵: J and P, two regional indicators
# The issue's names: 🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-trip-01.bin and on.
FLAGS = FLAG * 6 + "-trip-{:02}.bin"
REGIONAL_INDICATORS = frozenset(map(chr, range(0x1F1E6, 0x1F200)))
TONE = "\U0001f3fd"  # 🏽: a skin tone
THUMB = "\U0001f44d" + TONE  # 👍🏽: a thumbs up with a skin tone
ACCENT = "\N{COMBINING ACUTE ACCENT}"  # combines with the letter before it
# The emoji that take a skin tone and that Unicode and Rich count as 1 cell:
# ☝ ⛹ ✌ ✍ 🏋 🏌 🕴 🕵 🖐. tmux 3.4 draws each in 2.
NARROW_BASES = frozenset(
    "\U0000261d\U000026f9\U0000270c\U0000270d"
    "\U0001f3cb\U0001f3cc\U0001f574\U0001f575\U0001f590"
)
VS16 = "\N{VARIATION SELECTOR-16}"  # the character before it as an emoji
ZWJ = "\N{ZERO WIDTH JOINER}"  # joins the emoji on either side into one
MARK = "\N{COMBINING ENCLOSING KEYCAP}"  # makes 1️ a keycap: 1️⃣

# A control sequence (its parameters and final byte), another escape, or one
# character.
_TOKEN = re.compile(r"\x1b\[([?0-9;]*)[ -/]*([@-~])|\x1b.|.", re.S)


class _Vt:
    """A terminal ``columns`` by ``rows``, as far as prompt_toolkit's drawing
    needs, that draws a flag in ``flag`` cells and an emoji with a skin tone
    in ``tone``.

    A flag is two regional indicators written one after the other; one alone
    takes a cell. Writing over any cell of a flag, or erasing one, erases the
    whole flag, as a terminal does with a wide character, which takes 2 cells.
    A skin tone takes 2 cells of its own (``tone`` 4) or, as in tmux 3.4,
    goes into the wide character that ends right before the cursor, whatever
    moved the cursor there (``tone`` 2). It draws the characters of
    :attr:`WIDE` in 2 cells, whatever Rich counts.
    """

    WIDE: frozenset[str] = frozenset()

    def __init__(self, columns: int, rows: int, flag: int, tone: int = 2) -> None:
        self.columns, self.rows, self.flag, self.tone = columns, rows, flag, tone
        # A character in its first cell, "" in the other cells it takes.
        self.cells = [[" "] * columns for _ in range(rows)]
        self.x = self.y = 0
        # The column of the regional indicator just written, which the next
        # one makes a flag with.
        self.joins: int | None = None

    def play(self, data: str) -> None:
        for token in _TOKEN.finditer(data):
            text, params, final = token.group(0), token.group(1), token.group(2)
            if final is not None:
                self._control(params, final)
            elif text == "\r":
                self.x, self.joins = 0, None
            elif text == "\n":
                self.y, self.joins = min(self.y + 1, self.rows - 1), None
            elif text == "\b":
                self.x, self.joins = max(self.x - 1, 0), None
            elif text >= " " and not text.startswith("\x1b"):
                self._put(text)

    def lines(self) -> list[str]:
        return ["".join(line).rstrip() for line in self.cells]

    def resize(self, columns: int) -> None:
        """Make the terminal ``columns`` wide: a character cut at the new
        edge is erased."""
        for y, line in enumerate(self.cells):
            if columns < self.columns:
                self._erase(y, columns, self.columns)
                del line[columns:]
            else:
                line.extend([" "] * (columns - self.columns))
        self.columns = columns
        self.x = min(self.x, columns)

    def _control(self, params: str, final: str) -> None:
        if final == "m":  # colours and attributes
            return
        self.joins = None
        numbers = [int(n) if n else 0 for n in params.lstrip("?").split(";")]
        n = max(numbers[0], 1)
        if final == "A":
            self.y = max(self.y - n, 0)
        elif final == "B":
            self.y = min(self.y + n, self.rows - 1)
        elif final == "C":
            self.x = min(self.x + n, self.columns)
        elif final == "D":
            self.x = max(min(self.x, self.columns - 1) - n, 0)
        elif final == "G":
            self.x = min(n, self.columns) - 1
        elif final == "H":
            row, column = (numbers + [0])[:2]
            self.y, self.x = max(row, 1) - 1, max(column, 1) - 1
        elif final == "X":
            self._erase(self.y, self.x, self.x + n)
        elif final == "K" and not params:
            self._erase(self.y, self.x, self.columns)
        elif final == "J" and params in ("", "0"):
            self._erase(self.y, self.x, self.columns)
            for y in range(self.y + 1, self.rows):
                self._erase(y, 0, self.columns)
        elif final == "J" and params == "2":
            for y in range(self.rows):
                self._erase(y, 0, self.columns)

    def _put(self, char: str) -> None:
        line = self.cells[self.y]
        if char in REGIONAL_INDICATORS and self.joins is not None:
            start = self.joins
            self._erase(self.y, start + 1, start + self.flag)
            line[start] += char
            for x in range(start + 1, min(start + self.flag, self.columns)):
                line[x] = ""
            self.x, self.joins = min(start + self.flag, self.columns), None
            return
        if char == TONE and self.tone == 2:
            left = self._left()
            if left is not None and self._width(left) == 2:
                line[left] += char
                return
        cells = 2 if char == TONE or char in self.WIDE or cell_len(char) == 2 else 1
        if self.x + cells > self.columns:
            return
        self._erase(self.y, self.x, self.x + cells)
        line[self.x : self.x + cells] = [char] + [""] * (cells - 1)
        self.joins = self.x if char in REGIONAL_INDICATORS else None
        self.x += cells

    def _left(self) -> int | None:
        """The first cell of the character that ends right before the
        cursor: none when the cursor is in a character."""
        line, x = self.cells[self.y], min(self.x, self.columns)
        start = x - 1
        if start > 0 and line[start] == "":
            start -= 1
        if start < 0 or line[start] == "":
            return None
        end = start + 1
        while end < self.columns and line[end] == "":
            end += 1
        return start if end == x else None

    def _width(self, x: int) -> int:
        """The cells the character in the cell ``x`` takes."""
        line, end = self.cells[self.y], x + 1
        while end < self.columns and line[end] == "":
            end += 1
        return end - x

    def _erase(self, y: int, start: int, end: int) -> None:
        """Erase the cells from ``start`` to ``end``, and the rest of each
        character one of them holds part of."""
        line = self.cells[y]
        start, end = max(start, 0), min(end, self.columns)
        while 0 < start < end and line[start] == "":
            start -= 1
        while end < self.columns and line[end] == "":
            end += 1
        for x in range(start, end):
            line[x] = " "


# The characters tmux 3.4 writes through a path of its own, which joins none of
# them after a ZWJ.
PRINTABLE_ASCII = frozenset(map(chr, range(0x20, 0x7F)))


def _combines(char: str) -> bool:
    """Whether the C library counts ``char`` as no cell, as tmux 3.4 draws it:
    a mark that combines (VS16, a keycap mark, a virama) or a format character
    (a ZWJ)."""
    return unicodedata.category(char) in ("Mn", "Me", "Cf")


class _Tmux(_Vt):
    """A terminal ``columns`` by ``rows`` that draws regional indicators as
    tmux 3.4 does.

    One takes 2 cells. One written with the cursor right after a character of
    regional indicators is joined into it, whatever moved the cursor there,
    while that character holds fewer than 5: a flag written beside another
    goes into the other's cells, and the cells it was written over keep what
    they held. 6 flags written one after the other take 6 cells (5 regional
    indicators, 5, then 2), and a flag written beside an old one that was not
    redrawn joins it. As prompt_toolkit has it, a line does not wrap: one
    that does not fit in the cells left is not drawn, and the cursor stays in
    the last column, so a flag in the last two columns shows only its first
    regional indicator. An emoji that takes a skin tone takes 2 cells, also
    one Unicode counts as 1, as ☝.

    A character of no cell to the C library, as VS16, a ZWJ, a keycap mark or
    a virama (्), goes into the character that ends right before the cursor,
    whatever moved the cursor there, and is dropped where none does. VS16
    makes a character of 1 cell take 2, as ❤️, over the cell after it. A ZWJ
    joins the character after it into the one before, which keeps its cells:
    🏋🏽‍♀️ takes the 2 of 🏋🏽, 👨‍💻 the 2 of 👨. It joins no printable ASCII
    character, which tmux 3.4 writes through a path of its own: ന്‍x takes 2
    cells. A character holds 21 bytes at most: what would make it more is
    drawn apart, so a family of four (👨‍👩‍👧‍👦, 25 bytes) takes 4 cells, its
    boy apart.
    """

    WIDE = NARROW_BASES

    # The regional indicators a character holds at most.
    MOST = 5
    # The bytes a character holds at most.
    BYTES = 21

    def __init__(self, columns: int, rows: int) -> None:
        super().__init__(columns, rows, flag=2)

    def _put(self, char: str) -> None:
        line, left = self.cells[self.y], self._left()
        if (
            left is not None
            and line[left].endswith(ZWJ)
            and len((line[left] + char).encode()) > self.BYTES
        ):
            super()._put(char)
            return
        joined = left is not None and line[left].endswith(ZWJ)
        if _combines(char) or (joined and char not in PRINTABLE_ASCII):
            if left is not None:
                line[left] += char
                if char == VS16 and self._width(left) == 1 and self.x < self.columns:
                    self._erase(self.y, self.x, self.x + 1)
                    line[self.x] = ""
                    self.x += 1
            return
        if char not in REGIONAL_INDICATORS:
            super()._put(char)
            return
        if (
            left is not None
            and len(line[left]) < self.MOST
            and set(line[left]) <= REGIONAL_INDICATORS
        ):
            line[left] += char
            return
        if self.x + 2 > self.columns:
            return
        self._erase(self.y, self.x, self.x + 2)
        line[self.x], line[self.x + 1] = char, ""
        self.x = min(self.x + 2, self.columns - 1)


class _Stdout:
    """Where the app's terminal output goes: what it wrote, kept."""

    encoding = "utf-8"

    def __init__(self) -> None:
        self.buffer = io.BytesIO()

    def write(self, data: str) -> None:
        self.buffer.write(data.encode(self.encoding))

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False

    def take(self) -> str:
        """What was written since the last take."""
        data = self.buffer.getvalue().decode(self.encoding)
        self.buffer = io.BytesIO()
        return data


def _seen(line: str, flag: int) -> str:
    """``line`` as compared on a terminal that draws a flag in ``flag`` cells:
    without its spaces, since one that draws it narrower leaves its other
    cells blank, and without the flags on one that draws it wider, which
    loses them under the text after them, not that text."""
    if flag > 2:
        line = "".join(char for char in line if char not in REGIONAL_INDICATORS)
    return "".join(line.split())


async def _played(flag: int | str) -> list[list[str]]:
    """The issue's way to see it, played on a terminal that draws a flag in
    ``flag`` cells, or as tmux 3.4 does (``"tmux"``): its lines at the start,
    after ``verify 1`` and after ``info 2``. The terminal has the key bar's
    line under its 24."""
    stdout = _Stdout()
    rows = 24 + KEY_BAR
    output = Vt100_Output(stdout, lambda: Size(rows=rows, columns=80), term="xterm")
    terminal = _Tmux(80, rows) if flag == "tmux" else _Vt(80, rows, flag)
    executor = CommandExecutor(_Producer(FLAGS))
    frames = []
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        dashboard = await _app(22, name=FLAGS)
        task = asyncio.ensure_future(dashboard.run_async())

        def drawn() -> list[str]:
            screen = dashboard.app.renderer._last_screen if dashboard.app else None
            return _text(screen, 80, 24) if screen else []

        try:
            await _until(lambda: drawn()[-1:] == [TYPED])
            terminal.play(stdout.take())
            frames.append(terminal.lines())
            for text, last in [("verify 1", VERIFY_1[-1]), ("info 2", info(2)[-1])]:
                name, *args = text.split()
                parsed = ParsedCommand(raw=text, command=name, args=args)
                dashboard._emit_feedback(await executor.execute(parsed, None))
                await _until(lambda last=last: last in drawn())
                terminal.play(stdout.take())
                frames.append(terminal.lines())
        finally:
            dashboard._request_exit(None)
            await asyncio.wait_for(task, 5.0)
    return frames


def _rows(lines: list[str]) -> dict[int, str]:
    """The download rows shown, by their number."""
    shown = {}
    for line in lines:
        number = re.match(r"  #(\d+) ", line)
        if number:
            shown[int(number.group(1))] = line
    return shown


class TestTheIssuesWayToSeeIt:
    """22 downloads named 🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-trip-NN.bin at 80x24, then
    ``verify 1`` and ``info 2``: each row shows its own name, bar and
    percentage, on a terminal that draws a flag in fewer cells than
    prompt_toolkit counts, as many or more, and on one that joins flags
    written beside each other, as tmux 3.4 does."""

    @pytest.mark.parametrize("flag", [1, 2, 4, "tmux"])
    async def test_each_row_shows_its_own_name(self, flag: int | str) -> None:
        frames = await _played(flag)

        cells = 2 if flag == "tmux" else flag
        for lines in frames:
            rows = _rows(lines)
            assert 22 in rows
            for number, line in rows.items():
                assert _seen(line, cells) == _seen(row(number, FLAGS), cells), lines
                if cells == 2:
                    assert line == row(number, FLAGS)
        start = frames[2].index("Download #2:")
        answer = frames[2][start : start + 7]
        assert [_seen(line, cells) for line in answer] == [
            _seen(line, cells) for line in info(2, FLAGS)
        ]

    async def test_the_rows_after_verify_1(self) -> None:
        """The issue's: row #16 read trip-14.bin, #22 trip-20.bin, and a bar
        6###; after info 2, #22 read trip-14.bin."""
        frames = await _played(1)

        verify, info_2 = _rows(frames[1]), _rows(frames[2])
        assert "trip-16.bin" in verify[16]
        assert "trip-22.bin" in verify[22]
        assert "#" * 20 + " 100.0%" in verify[16]
        assert "trip-22.bin" in info_2[22]


FRANCE = "\U0001f1eb\U0001f1f7"  # 🇫🇷
# The QA digest's names: rows with flags among them, as many as are not.
NAMES = ["x.bin", "mid-" + FLAG + FRANCE + "-a.bin", FLAG * 6 + "-b.bin"]


def _named(download_id: int, name: str, column: int) -> str:
    """Download #``download_id``'s row, named ``name`` in a column ``column``
    cells wide."""
    padded = name + " " * (column - cell_len(name))
    return f"  #{download_id:<4} {padded} completed   {'#' * 20} 100.0%"


class _Played:
    """The app run with a completed download named each of the names given,
    or each of the downloads given, its output played on ``terminal``. Its
    command line is open, as after : (#174); the lines read leave out the key
    bar's, the bottom line, so the input line is the last."""

    def __init__(self, terminal: _Vt) -> None:
        self.terminal = terminal
        self.size = Size(rows=terminal.rows, columns=terminal.columns)
        self.stdout = _Stdout()
        self.dashboard: InteractiveDashboard | None = None

    @contextlib.asynccontextmanager
    async def running(self, names: list[str | DownloadView]):
        state = AppState()
        views = tuple(
            name if isinstance(name, DownloadView) else _view(i, name)
            for i, name in enumerate(names, 1)
        )
        state.publish(AppSnapshot(downloads=views))
        state.set_connection(service_connected=True)
        output = Vt100_Output(self.stdout, lambda: self.size, term="xterm")
        with (
            create_pipe_input() as pipe,
            create_app_session(input=pipe, output=output),
        ):
            self.pipe = pipe
            self.dashboard = InteractiveDashboard(
                app_state=state, executor=CommandExecutor(None)
            )
            self.dashboard._open_command_line("")
            task = asyncio.ensure_future(self.dashboard.run_async())
            try:
                yield self
            finally:
                self.dashboard._request_exit(None)
                await asyncio.wait_for(task, 5.0)

    def drawn(self) -> list[str]:
        """The lines of the app's last screen, as prompt_toolkit keeps it,
        but the key bar's."""
        app = self.dashboard.app if self.dashboard else None
        screen = app.renderer._last_screen if app else None
        rows = self.size.rows - KEY_BAR
        return _text(screen, self.size.columns, rows) if screen else []

    async def until(self, predicate) -> list[str]:
        """Wait for the app to draw a screen whose lines ``predicate`` holds
        for, then play what it wrote: the terminal's lines, but the key
        bar's."""
        await _until(lambda: predicate(self.drawn()))
        await asyncio.sleep(0.1)
        self.terminal.play(self.stdout.take())
        return self.terminal.lines()[:-KEY_BAR]

    def typed_cells(self) -> list[str]:
        """The terminal's cells of the input line, over the key bar's."""
        return self.terminal.cells[self.terminal.rows - 1 - KEY_BAR]

    def resize(self, columns: int) -> None:
        """Make the terminal ``columns`` wide and tell the app (SIGWINCH)."""
        self.terminal.resize(columns)
        self.size = Size(rows=self.size.rows, columns=columns)
        os.kill(os.getpid(), signal.SIGWINCH)


class TestRowsThatMove:
    """Line 4 of the QA digest: x.bin, mid-🇯🇵🇫🇷-a.bin and
    🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-b.bin at 80x24 in tmux 3.4, then help. Row #3 moved
    to row #2's line, and read '🇯🇵🇯🇵  🇯🇵🇫🇷🇯🇵🇯🇵  🇯🇵-b.bin': a flag
    written beside one prompt_toolkit did not redraw went into its cells.

    At 80x24 the list now keeps its 3 rows while help's answer gives way
    (#174): at 80x12 the rows still give way to it, and row #3 moves."""

    async def test_each_row_shows_its_own_flags(self) -> None:
        played = _Played(_Tmux(80, 12))
        async with played.running(NAMES):
            start = await played.until(lambda drawn: "Downloads: 3" in drawn)
            played.pipe.send_text("help\r")
            # help's last row shows.
            helped = await played.until(lambda drawn: "Ctrl+C" in "".join(drawn))

        rows = [_named(i, name, 18) for i, name in enumerate(NAMES, 1)]
        assert start[3:7] == [*rows, "Downloads: 3"]
        assert helped[3:6] == ["2 earlier downloads not shown", rows[2], "Downloads: 3"]


class TestTheInputLine:
    """Line 5 of the QA digest: 'download http://127.0.0.1:PORT/f/🇯🇵🇫🇷-in.bin'
    typed at 80x24 in tmux 3.4, the window narrowed to 30 columns, then Home
    and End. The line read '...-in.bin89', 2 old cells past the text, the
    cursor 2 cells after its end: the input line wrote its flags one after the
    other, and tmux 3.4 drew both in 2 cells."""

    async def test_the_end_of_a_url_with_flags(self) -> None:
        tail = "127.0.0.1:18996/f/" + FLAG + FRANCE + "-in.bin"
        url = "download http://" + tail
        played = _Played(_Tmux(80, 24))
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            played.pipe.send_text(url)
            typed = await played.until(lambda drawn: drawn[-1].endswith("-in.bin"))
            typed_at = played.terminal.x
            played.resize(30)
            # The first 30 cells of the line, until the app draws it again.
            await played.until(lambda drawn: drawn[-1].endswith("-in.bin"))
            played.pipe.send_text("\x1b[H")  # Home
            home = await played.until(lambda drawn: drawn[-1].startswith("download"))
            played.pipe.send_text("\x1b[F")  # End
            end = await played.until(lambda drawn: drawn[-1].endswith("-in.bin"))
            end_at = played.terminal.x, played.terminal.y

        assert (typed[-1], typed_at) == (url, cell_len(url))
        assert home[-1] == url[:30]
        assert end[-1] == tail
        assert end_at == (29, 22)  # the key bar under it (#174)

    async def test_a_flag_typed_in_a_run_at_the_windows_edge(self) -> None:
        """'download http://127.0.0.1:PORT/f/🇯🇵🇺🇸🇩🇪x' at 30 columns, the
        cursor 3 to the left, then 🇮🇹 typed: the run of flags ends in the
        window's last column. Each flag shows whole, but the last, of which
        tmux 3.4 draws only its first regional indicator there: the first,
        written last, came apart, the cursor moved to the last column before
        its second regional indicator."""
        usa, germany, italy = (
            "\U0001f1fa\U0001f1f8",
            "\U0001f1e9\U0001f1ea",
            "\U0001f1ee\U0001f1f9",
        )
        start = "download http://127.0.0.1:18996/f/"
        played = _Played(_Tmux(30, 24))
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            played.pipe.send_text(start + FLAG + usa + germany + "x")
            await played.until(lambda drawn: drawn[-1].endswith("x"))
            played.pipe.send_text("\x1b[D" * 3 + italy)  # Left 3 times
            typed = await played.until(lambda drawn: italy in drawn[-1])
            typed_at = played.terminal.x, played.terminal.y

        assert typed[-1] == start[12:] + FLAG + usa + italy + germany[0]
        assert typed_at == (28, 22)  # the key bar under it (#174)


GERMANY = "\U0001f1e9\U0001f1ea"  # 🇩🇪
# Line 8's name.
CUT = FLAG * 6 + "-b.bin"


def _terminal(name: str, columns: int, rows: int) -> _Vt:
    """tmux 3.4 (``"tmux"``), or a terminal that draws a flag in 2 cells and
    one regional indicator alone in 1."""
    return _Tmux(columns, rows) if name == "tmux" else _Vt(columns, rows, 2)


class TestAFlagCutAtALinesEdge:
    """Line 8 of the QA digest: a flag cut at a line's edge paired the rest of
    its run wrong in tmux 3.4, where a line folds between a flag's two regional
    indicators or the input line's scroll hides the first. info of
    🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-b.bin at a width that folds its Destination inside the
    flags showed '🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯 -b.bin' on the next line; '🇯🇵🇫🇷🇩🇪' and 24
    letters typed at 30 columns showed '🇵🇫🇷🇩 abc...'. The second regional
    indicator left shows as a blank cell, and the flags after it as the text
    pairs them."""

    @pytest.mark.parametrize("terminal", ["tmux", "plain"])
    async def test_a_destination_folded_in_a_flag(self, terminal: str) -> None:
        """At 18 columns the Destination's path takes lines of its own,
        folded after 7 of its 12 regional indicators. tmux 3.4 draws the 7th,
        alone in the last column, in no cell: it takes 2."""
        played = _Played(_terminal(terminal, 18, 40))
        executor = CommandExecutor(_Producer(CUT))
        async with played.running([CUT]):
            await played.until(lambda drawn: "Downloads: 1" in drawn)
            parsed = ParsedCommand(raw="info 1", command="info", args=["1"])
            played.dashboard._emit_feedback(await executor.execute(parsed, None))
            lines = await played.until(lambda drawn: "Download #1:" in drawn)

        start = lines.index("  Destination:")
        cut = "" if terminal == "tmux" else FLAG[0]
        assert lines[start + 1 : start + 3] == [
            "/downloads/" + FLAG * 3 + cut,
            " " + FLAG * 2 + "-b.bin",
        ]

    @pytest.mark.parametrize("terminal", ["tmux", "plain"])
    async def test_a_flag_scrolled_off_the_input_line(self, terminal: str) -> None:
        """The text and the cursor's cell after it are 31 cells: the input
        line scrolls 1, which hides 🇯🇵's first regional indicator."""
        letters = "abcdefghijklmnopqrstuvwx"
        played = _Played(_terminal(terminal, 30, 24))
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            played.pipe.send_text(FLAG + FRANCE + GERMANY + letters)
            typed = await played.until(lambda drawn: drawn[-1].endswith(letters))
            typed_at = played.terminal.x, played.terminal.y

        assert typed[-1] == " " + FRANCE + GERMANY + letters
        assert typed_at == (29, 22)  # the key bar under it (#174)


# Line 6's name.
THUMBS = THUMB * 3 + "-ok-long-name.bin"


def _thumbs(downloaded: int, speed: float, name: str = THUMBS) -> DownloadView:
    """Line 6's download, or one named ``name``, running: ``downloaded`` of
    its 1000 bytes, at ``speed`` bytes a second."""
    return DownloadView(
        id=1,
        url="http://127.0.0.1:9/thumbs.bin",
        output_path=f"/downloads/{name}",
        status="downloading",
        downloaded_bytes=downloaded,
        total_bytes=1000,
        error=None,
        progress=downloaded / 10,
        speed_bytes_per_sec=speed,
    )


class TestASkinTone:
    """Line 6 of the QA digest: a slow download named
    👍🏽👍🏽👍🏽-ok-long-name.bin at 80x24 in tmux 3.4. Its row read
    '👍🏽👍🏽👍🏽-ok-long-name.bin p… downloading ##---', its ' KB/s' alone on
    the next line: prompt_toolkit counted 👍🏽 as 4 cells, Rich and tmux 2,
    so the row was wider than the window and the screen diff wrote 2 cells off
    per 👍🏽. A resize mixed it more."""

    @pytest.mark.parametrize("tone", range(0x1F3FB, 0x1F400))
    def test_a_skin_tone_counts_as_to_rich(self, tone: int) -> None:
        """No cell since Rich 15, so 👍🏽 is 2; Rich 13 counts 2, so 4."""
        toned = THUMB[0] + chr(tone)

        assert _cells(chr(tone)) == cell_len(chr(tone))
        assert Char(toned).width == cell_len(toned)

    @pytest.mark.parametrize("tone", [4, "tmux"])
    async def test_its_row_shows_its_own_text(self, tone: int | str) -> None:
        """The row takes one line, and the terminal shows it as the app drew
        it, on tmux 3.4 and on a terminal that draws a skin tone in 2 cells of
        its own. Where a terminal draws a skin tone in other cells than Rich
        counts, its text is the same: tmux 3.4, which joins it into its emoji,
        leaves the 2 cells Rich 13 counts blank, and the other terminal loses
        one Rich 15 counts as no cell under the text after it."""
        terminal = _Tmux(80, 24) if tone == "tmux" else _Vt(80, 24, 2, tone)
        played = _Played(terminal)
        frames = []
        async with played.running([_thumbs(132, 12.3 * 1024)]):

            async def frame(predicate) -> None:
                frames.append((await played.until(predicate), played.drawn()))

            await frame(lambda drawn: "Downloads: 1" in drawn)
            faster = _thumbs(457, 1023.9 * 1024)
            played.dashboard.state.publish(AppSnapshot(downloads=(faster,)))
            await frame(lambda drawn: "1023.9 KB/s" in drawn[3])
            played.resize(100)
            await frame(lambda drawn: THUMBS in drawn[3])
            played.resize(80)
            await frame(lambda drawn: THUMBS not in drawn[3])

        ends = ["##------------------  13.2% 12.3 KB/s"] + [
            "#########-----------  45.7% 1023.9 KB/s"
        ] * 3
        counted = cell_len(TONE)
        drawn_in = 0 if tone == "tmux" else 2
        for (lines, drawn), end in zip(frames, ends, strict=True):
            assert drawn[3].startswith("  #1    " + THUMB * 3 + "-ok-")
            assert drawn[3].endswith(" downloading " + end)
            assert drawn[4] == lines[4] == "Downloads: 1"
            if counted == drawn_in:
                assert lines[3] == drawn[3]
            else:
                shown = drawn[3] if tone == "tmux" else drawn[3].replace(TONE, "")
                assert "".join(lines[3].split()) == "".join(shown.split())


# Line 9's name: an emoji with a skin tone ends it.
ENDED = "end" + THUMB


class TestASkinToneAtALinesEnd:
    """Line 9 of the QA digest: info of a download named end👍🏽 in tmux 3.4.
    Its Destination read '/downloads/end👍🏽🏽': prompt_toolkit puts a skin
    tone Rich 15 counts as no cell in a cell of its own before it merges it
    into its emoji, and at a line's end nothing was written over that cell."""

    @pytest.mark.parametrize("terminal", ["tmux", "plain"])
    async def test_its_destination_shows_one_skin_tone(self, terminal: str) -> None:
        played = _Played(_terminal(terminal, 80, 24))
        executor = CommandExecutor(_Producer(ENDED))
        async with played.running([ENDED]):
            await played.until(lambda drawn: "Downloads: 1" in drawn)
            parsed = ParsedCommand(raw="info 1", command="info", args=["1"])
            played.dashboard._emit_feedback(await executor.execute(parsed, None))
            lines = await played.until(lambda drawn: "Download #1:" in drawn)

        assert "  Destination: /downloads/" + ENDED in lines

    @pytest.mark.parametrize(
        "text", ["a" + THUMB, "ae" + ACCENT], ids=["skin tone", "accent"]
    )
    def test_no_cell_holds_a_character_of_no_cell_alone(self, text: str) -> None:
        """Merged into the cell before, as an accent that combines is, and in
        no cell of its own; Rich 13 counts a skin tone as 2 cells, a
        character of its own."""
        cells, _ = _laid([("", text)], 6)

        assert "".join(cell.char for cell in cells).rstrip() == text
        assert all(cell.width or not cell.char for cell in cells)


# Line 10's name: an emoji Rich counts as 1 cell, with a skin tone.
POINTING = "\U0000261d" + TONE  # ☝🏽: an index pointing up with a skin tone
POINTED = POINTING + "-up-long-name-for-row.bin"


def _toned_cells() -> int:
    """The cells Rich counts ☝🏽 in, as the app lays it out: 2 since Rich 15,
    with a variation selector 16 after ☝; 3 to Rich 13, which counts a skin
    tone as 2 cells and not that selector."""
    return 2 if cell_len(TONE) == 0 else 3


class TestASkinToneOnANarrowEmoji:
    """Line 10 of the QA digest: a slow download named
    ☝🏽-up-long-name-for-row.bin at 80x24 in tmux 3.4. Its row read
    ' -up-long-name-for-…': Rich 15 and prompt_toolkit counted ☝🏽 as 1
    cell, tmux 3.4 drew it in 2, and the cell after it, written at its counted
    column, erased it."""

    async def test_its_row_shows_it(self) -> None:
        """In its row, at the start of its name cut at 20 cells. Rich 13
        leaves the third cell it counts blank."""
        played = _Played(_Tmux(80, 24))
        async with played.running([_thumbs(132, 12.3 * 1024, POINTED)]):
            lines = await played.until(lambda drawn: "Downloads: 1" in drawn)
            drawn = played.drawn()

        cells = _toned_cells()
        cut = POINTED[2 : 20 - cells + 1] + "…"
        end = " downloading ##------------------  13.2% 12.3 KB/s"
        shown = "  #1    " + POINTING + " " * (cells - 2) + cut + end
        assert lines[3:5] == [shown, "Downloads: 1"]
        assert drawn[3] == "  #1    " + POINTING + cut + end

    @pytest.mark.parametrize("tone", range(0x1F3FB, 0x1F400))
    @pytest.mark.parametrize("base", sorted(NARROW_BASES))
    def test_each_takes_the_cells_rich_counts(self, base: str, tone: int) -> None:
        """On the screen, one character with its skin tone, in as many cells
        as Rich counts, which the cell after it is written past."""
        toned = base + chr(tone)
        line = _lines(Console(), Text("a" + toned + "b"), 7)

        cells, escapes = _laid(line[0], 7)

        counted = _toned_cells()
        assert [(cell.char, cell.width) for cell in cells[: counted + 2]] == [
            ("a", 1),
            (toned, counted),
            *[("", 0)] * (counted - 1),
            ("b", 1),
        ]
        assert escapes[1] == f"\x1b[2G\x1b[{counted}X\x1b[2G"
        assert escapes[counted + 1] == f"\x1b[{counted + 2}G"

    def test_its_name_and_text_are_counted_so(self) -> None:
        """The name column and a name cut to it count ☝🏽 as Rich lays it out,
        and a text keeps its styles."""
        assert _name_column([POINTED]) == _toned_cells() + 25
        assert cell_len(_fit(POINTED, 20)) == 20
        assert _fit(POINTED, 20).startswith(POINTING[0])

        content = _widened_text(Text.from_markup(f"[bold]{POINTING}[/] x"))

        assert content.plain.replace(VS16, "") == POINTING + " x"
        assert content.spans == [Span(0, len(content.plain) - 2, "bold")]


VICTORY = "\U0000270c" + TONE  # ✌🏽: a victory hand with a skin tone


class TestASkinToneOnANarrowEmojiTyped:
    """Line 2 of #167's QA digest: ``download http://127.0.0.1:PORT/f/☝🏽-in✌🏽x.bin``
    typed at 80x24 in tmux 3.4 read ``.../f/ -in x.bin``: the app gave ☝🏽 the
    2 cells tmux 3.4 draws it in only in the output area, and in the input line
    the cell after it, written at its counted column, erased it."""

    async def test_the_line_shows_each(self) -> None:
        """Rich 13 counts each as 3 cells: tmux 3.4 leaves the last blank."""
        start = "download http://127.0.0.1:18996/f/"
        url = start + POINTING + "-in" + VICTORY + "x.bin"
        played = _Played(_Tmux(80, 24))
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            played.pipe.send_text(url)
            typed = await played.until(lambda drawn: drawn[-1].endswith("x.bin"))
            typed_at = played.terminal.x

        cells = _toned_cells()
        blank = " " * (cells - 2)
        assert typed[-1] == start + POINTING + blank + "-in" + VICTORY + blank + "x.bin"
        line = played.typed_cells()
        assert _column(line, "-in") == len(start) + cells
        assert _column(line, "x.bin") == len(start) + 2 * cells + 3
        assert typed_at == len(start) + 2 * cells + 8

    @pytest.mark.skipif(
        _toned_cells() == 3, reason="Rich 13 counts ☝🏽 as prompt_toolkit does"
    )
    def test_a_cell_is_put_after_each(self) -> None:
        """In the input line's text, in the style of the emoji, as its second
        cell; the cursor after the emoji is after that cell."""
        fragments = [("", "a" + POINTING + "b"), ("bold", VICTORY)]
        ti = TransformationInput(None, Document(), 0, lambda i: i, fragments, 9, 1)

        padded = _PadEmoji().apply_transformation(ti)

        assert [(style.split(), text) for style, text, *_ in padded.fragments] == [
            ([], "a"),
            ([], POINTING[0]),
            ([], TONE),
            ([_EMOJI_SECOND], " "),
            ([], "b"),
            (["bold"], VICTORY[0]),
            (["bold"], TONE),
            (["bold", _EMOJI_SECOND], " "),
        ]
        assert list(map(padded.source_to_display, range(7))) == [0, 1, 2, 4, 5, 6, 8]
        assert list(map(padded.display_to_source, range(9))) == [
            0,
            1,
            2,
            3,
            3,
            4,
            5,
            6,
            6,
        ]


FEMALE ="♀" + VS16  # ♀️: a female sign, as an emoji
LIFTER = "\U0001f3cb" + TONE  # 🏋🏽: a person lifting weights, with a skin tone
# 🏋🏽‍♀️: a woman lifting weights, with a skin tone: 🏋🏽 and ♀️ joined by a ZWJ.
LIFTING = LIFTER + ZWJ + FEMALE


def _column(cells: list[str], text: str) -> int:
    """The column ``text`` starts at in a terminal's line of ``cells``."""
    return next(
        x for x in range(len(cells)) if "".join(cells[x : x + len(text)]) == text
    )


class TestAnEmojiJoinedByAZwj:
    """Line 1 of #167's QA digest: ``download -o 🏋🏽‍♀️-mine.bin`` of a slow
    URL, then a slow plain one, at 80x24 in tmux 3.4. Row #1's ``downloading``
    was 1 column right of row #2's: the app put a cell after 🏋🏽, as after ☝🏽,
    where Rich 15 counts the whole emoji, its ZWJ and ♀️ with it, as 2 cells,
    and tmux 3.4 draws it in 2."""

    async def test_its_row_lines_up(self) -> None:
        """Rich 13 counts 🏋🏽‍♀️ as 4 cells: tmux 3.4 leaves the last 2 blank."""
        mine = LIFTING + "-mine.bin"
        plain = replace(_thumbs(132, 12.3 * 1024, "plain.bin"), id=2)
        played = _Played(_Tmux(80, 24))
        async with played.running([_thumbs(132, 12.3 * 1024, mine), plain]):
            lines = await played.until(lambda drawn: "Downloads: 2" in drawn)
            drawn = played.drawn()

        end = " downloading ##------------------  13.2% 12.3 KB/s"
        blank = " " * (cell_len(LIFTING) - 2)
        assert lines[3:6] == [
            "  #1    " + LIFTING + blank + "-mine.bin" + end,
            "  #2    " + "plain.bin".ljust(cell_len(mine)) + end,
            "Downloads: 2",
        ]
        assert drawn[3] == "  #1    " + LIFTING + "-mine.bin" + end
        rows = played.terminal.cells[3:5]
        assert [_column(cells, end) for cells in rows] == [8 + cell_len(mine)] * 2

    def test_it_is_one_character_of_the_screen(self) -> None:
        """In the cells Rich counts, written whole after they are erased: in
        tmux 3.4, ♀️ written apart went into the second cell of 🏋🏽."""
        counted = cell_len(LIFTING)
        line = _lines(Console(), Text("a" + LIFTING + "b"), 8)

        cells, escapes = _laid(line[0], 8)

        assert [(cell.char, cell.width) for cell in cells[: counted + 2]] == [
            ("a", 1),
            (LIFTING, counted),
            *[("", 0)] * (counted - 1),
            ("b", 1),
        ]
        assert escapes[1] == f"\x1b[2G\x1b[{counted}X\x1b[2G"
        assert escapes[counted + 1] == f"\x1b[{counted + 2}G"


HEART = "❤" + VS16  # ❤️: a heart, as an emoji
# Rich 13 counts VS16 as no cell, so ❤️ as 1, as prompt_toolkit does.
rich_counts_vs16 = pytest.mark.skipif(
    cell_len(HEART) == 1, reason="Rich 13 counts VS16 as no cell"
)


class TestAnEmojiWithVs16:
    """Line 3 of #167's QA digest: downloads named 👍🏽❤️love.bin,
    🇯🇵❤️tokyo.bin and 🏋🏽‍♀️-lift.bin, which loses its ZWJ, in tmux 3.4 read
    '👍🏽❤️ ove.bin', '🇯🇵❤️ okyo.bin' and '🏋🏽♀️ lift.bin': tmux 3.4 draws a
    character of 1 cell with VS16 in 2, Rich 15 counts 2, prompt_toolkit
    counted 1, and the cell after it, written at its counted column, went into
    its second cell."""

    @rich_counts_vs16
    async def test_each_row_shows_its_name(self) -> None:
        names = [
            THUMB + HEART + "love.bin",
            FLAG + HEART + "tokyo.bin",
            LIFTER + FEMALE + "-lift.bin",
        ]
        played = _Played(_Tmux(80, 24))
        async with played.running(names):
            lines = await played.until(lambda drawn: "Downloads: 3" in drawn)

        # 👍🏽, 🇯🇵, ❤️, ♀️ and 🏋🏽 take 2 cells each: the names 12, 13 and 13.
        pads = [" ", "", ""]
        rows = [
            f"  #{i:<4} {name}{pad} completed   {'#' * 20} 100.0%"
            for i, (name, pad) in enumerate(zip(names, pads, strict=True), 1)
        ]
        assert lines[3:7] == [*rows, "Downloads: 3"]
        cells = played.terminal.cells[3:6]
        assert [_column(line, " completed") for line in cells] == [8 + 13] * 3

    @rich_counts_vs16
    async def test_the_input_line_shows_it(self) -> None:
        start = "download http://127.0.0.1:18996/f/"
        url = start + FLAG + HEART + "x.bin"
        played = _Played(_Tmux(80, 24))
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            played.pipe.send_text(url)
            typed = await played.until(lambda drawn: drawn[-1].endswith("x.bin"))
            typed_at = played.terminal.x

        assert typed[-1] == url
        assert _column(played.typed_cells(), "x.bin") == len(start) + 4
        assert typed_at == len(start) + 9

    def test_it_takes_the_cells_rich_counts(self) -> None:
        """One character of the screen, also as the cell after a run of
        flags, which takes the run's class."""
        counted = cell_len(HEART)
        line = _lines(Console(), Text(FLAG + HEART + "t"), 7)

        cells, escapes = _laid(line[0], 7)

        assert [(cell.char, cell.width) for cell in cells[: counted + 3]] == [
            (FLAG, 2),
            ("", 0),
            (HEART, counted),
            *[("", 0)] * (counted - 1),
            ("t", 1),
        ]
        assert _tag(cells[2]) == _tag(cells[0])
        assert escapes[2] == "\x1b[3G"
        assert escapes[counted + 2] == f"\x1b[{counted + 3}G"


TECHNOLOGIST = "\U0001f468" + ZWJ + "\U0001f4bb"  # 👨‍💻: a man and a laptop
RAINBOW = "\U0001f3f3" + VS16 + ZWJ + "\U0001f308"  # 🏳️‍🌈: a white flag, a rainbow
FIRE = HEART + ZWJ + "\U0001f525"  # ❤️‍🔥: a heart and a fire
FAMILY = "\U0001f468" + ZWJ + "\U0001f469" + ZWJ + "\U0001f467"  # 👨‍👩‍👧
# Line 1's emoji: on an emoji of 2 cells, or joined to one.
WIDE_ZWJ = {
    "technologist": TECHNOLOGIST,
    "rainbow flag": RAINBOW,
    "heart on fire": FIRE,
    "family": FAMILY,
    "toned technologist": "\U0001f469" + TONE + ZWJ + "\U0001f4bb",  # 👩🏽‍💻
}
# Rich 13 counts each emoji a ZWJ joins, as prompt_toolkit does: 👨‍💻 is 4.
rich_joins_zwj = pytest.mark.skipif(
    cell_len(TECHNOLOGIST) != 2, reason="Rich 13 counts each emoji a ZWJ joins"
)


def _joined_class(joined: str) -> str:
    """The class that carries what a ZWJ joins to an emoji in its cell."""
    return "class:emoji-joined-" + "-".join(f"{ord(char):x}" for char in joined)


class TestAZwjEmojiOnAWideOne:
    """Line 1 of #169's QA digest: a slow download whose name, kept by
    ``download -o``, has a ZWJ emoji on an emoji of 2 cells or joined to one
    (👨‍💻 🏳️‍🌈 ❤️‍🔥, a family) at 80x24 in tmux 3.4. Its row's percentage
    and speed showed old digits (``71.4%39177 0B/s``): Rich 15 and tmux 3.4
    count each as 2 cells, prompt_toolkit counted each emoji the ZWJ joins, 3
    to 6 cells, so the screen diff wrote the new digits 1 to 4 cells off."""

    @rich_joins_zwj
    async def test_each_row_shows_its_own_digits(self) -> None:
        """Each row lines up with the plain one, and shows its new percentage
        and speed once they change."""
        names = [emoji + "-long-name.bin" for emoji in WIDE_ZWJ.values()]
        names.append("plain-name-1.bin")
        played = _Played(_Tmux(80, 24))

        def running(downloaded: int, speed: float) -> tuple[DownloadView, ...]:
            return tuple(
                replace(_thumbs(downloaded, speed, name), id=i)
                for i, name in enumerate(names, 1)
            )

        async with played.running(list(running(132, 12.3 * 1024))):
            await played.until(lambda drawn: "Downloads: 6" in drawn)
            played.dashboard.state.publish(
                replace(
                    played.dashboard.state.snapshot,
                    downloads=running(457, 1023.9 * 1024),
                )
            )
            lines = await played.until(lambda drawn: "1023.9 KB/s" in drawn[3])

        end = " downloading #########-----------  45.7% 1023.9 KB/s"
        rows = [f"  #{i:<4} {name}{end}" for i, name in enumerate(names, 1)]
        assert lines[3:10] == [*rows, "Downloads: 6"]
        cells = played.terminal.cells[3:9]
        assert [_column(line, end) for line in cells] == [8 + 16] * 6

    @rich_joins_zwj
    async def test_a_family_of_four_lines_up(self) -> None:
        """tmux 3.4 draws 👨‍👩‍👧‍👦 in 4 cells, its boy apart: one of its
        characters holds 21 bytes at most. Each cell after it is written at
        its own column, so its row lines up, the boy under the text after it."""
        four = FAMILY + ZWJ + "\U0001f466"
        name = four + "-long-name.bin"

        def running(downloaded: int, speed: float) -> tuple[DownloadView, ...]:
            plain = _thumbs(downloaded, speed, "plain-name-1.bin")
            return _thumbs(downloaded, speed, name), replace(plain, id=2)

        played = _Played(_Tmux(80, 24))
        async with played.running(list(running(132, 12.3 * 1024))):
            await played.until(lambda drawn: "Downloads: 2" in drawn)
            faster = running(457, 1023.9 * 1024)
            played.dashboard.state.publish(
                replace(played.dashboard.state.snapshot, downloads=faster)
            )
            lines = await played.until(lambda drawn: "1023.9 KB/s" in drawn[3])
            drawn = played.drawn()

        end = " downloading #########-----------  45.7% 1023.9 KB/s"
        assert drawn[3] == "  #1    " + name + end
        assert lines[3] == "  #1    " + FAMILY + ZWJ + "-long-name.bin" + end
        assert _column(played.terminal.cells[3], end) == 8 + 16

    @rich_joins_zwj
    @pytest.mark.parametrize("emoji", WIDE_ZWJ.values(), ids=list(WIDE_ZWJ))
    def test_it_is_one_character_of_2_cells(self, emoji: str) -> None:
        """On the screen, in the cells Rich counts, written whole after they
        are erased, and the cell after it at its own column. What the ZWJ
        joins on was carried in the class of its cell, which is dropped."""
        line = _lines(Console(), Text("a" + emoji + "b"), 8)

        cells, escapes = _laid(line[0], 8)

        assert [(cell.char, cell.width) for cell in cells[:4]] == [
            ("a", 1),
            (emoji, 2),
            ("", 0),
            ("b", 1),
        ]
        assert escapes[1] == "\x1b[2G\x1b[2X\x1b[2G"
        assert escapes[3] == "\x1b[4G"
        assert not any("emoji-joined" in cell.style for cell in cells)

    @rich_joins_zwj
    async def test_the_input_line_shows_each(self) -> None:
        """Typed, then Home and End: the cursor goes back to the text's end,
        which it was 2 to 4 cells past per emoji when prompt_toolkit counted
        them as 3 to 6 cells."""
        start = "download http://127.0.0.1:18996/f/"
        url = start + TECHNOLOGIST + "-in" + RAINBOW + "x" + FIRE + "y.bin"
        played = _Played(_Tmux(80, 24))
        buffer = None
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            buffer = played.dashboard.command.buffer
            played.pipe.send_text(url)
            typed = await played.until(lambda drawn: drawn[-1].endswith("y.bin"))
            typed_at = played.terminal.x
            played.pipe.send_text("\x1b[H")  # Home
            await _until(lambda: buffer.cursor_position == 0)
            played.pipe.send_text("\x1b[F")  # End
            await played.until(lambda drawn: buffer.cursor_position == len(url))
            end_at = played.terminal.x

        assert typed[-1] == url
        line = played.typed_cells()
        assert _column(line, "-in") == len(start) + 2
        assert _column(line, "y.bin") == len(start) + 10
        assert typed_at == end_at == len(start) + 15

    @rich_joins_zwj
    def test_what_a_zwj_joins_on_is_not_in_the_input_line_shown(self) -> None:
        """It is carried in the class of its emoji's cell; 🏳️ is 1 cell, so a
        cell is put after 🏳️‍🌈. The cursor after an emoji is after its cells."""
        fragments = [("", "a" + TECHNOLOGIST + "b"), ("bold", RAINBOW)]
        ti = TransformationInput(None, Document(), 0, lambda i: i, fragments, 9, 1)

        shown = _PadEmoji().apply_transformation(ti)

        assert [(style.split(), text) for style, text, *_ in shown.fragments] == [
            ([], "a"),
            ([_joined_class(TECHNOLOGIST[1:])], TECHNOLOGIST[0]),
            ([], "b"),
            (["bold", _joined_class(RAINBOW[2:])], RAINBOW[0]),
            (["bold"], VS16),
            (["bold", _EMOJI_SECOND], " "),
        ]
        assert list(map(shown.source_to_display, range(10))) == [
            0,
            1,
            2,
            2,
            2,
            3,
            4,
            5,
            5,
            6,
        ]
        assert list(map(shown.display_to_source, range(7))) == [0, 1, 4, 5, 6, 9, 9]


# Line 3's keycaps: a digit, # or *, VS16 and the keycap mark.
KEYCAPS = {name: char + VS16 + MARK for name, char in [("1", "1"), ("#", "#"), ("*", "*")]}


def _recorded(played: _Played) -> list[str]:
    """What the app writes to ``played``'s terminal from now on, kept."""
    written: list[str] = []
    play = played.terminal.play

    def recorded(data: str) -> None:
        written.append(data)
        play(data)

    played.terminal.play = recorded
    return written


class TestAKeycap:
    """Line 3 of #169's QA digest: a keycap (1️⃣ #️⃣ *️⃣) in a name or the
    input line lost its mark: the app wrote ``1️`` in 2 cells and never sent
    U+20E3 (E2 83 A3), so a terminal that draws keycaps showed a bare digit.
    The emoji was ended at its VS16, and the cell put after it took the mark
    into its own, which held nothing."""

    @rich_counts_vs16
    async def test_its_row_sends_its_mark(self) -> None:
        """``download -o '1️⃣-keycap.bin'``: its row is sent the keycap whole,
        and lines up with a plain row's."""
        name = KEYCAPS["1"] + "-keycap-x.bin"

        def running(downloaded: int, speed: float) -> list[DownloadView]:
            plain = _thumbs(downloaded, speed, "plain-name1.bin")
            return [_thumbs(downloaded, speed, name), replace(plain, id=2)]

        played = _Played(_Tmux(80, 24))
        written = _recorded(played)
        async with played.running(running(132, 12.3 * 1024)):
            lines = await played.until(lambda drawn: "Downloads: 2" in drawn)

        assert b"\xe2\x83\xa3" in "".join(written).encode()
        end = " downloading ##------------------  13.2% 12.3 KB/s"
        assert lines[3:5] == ["  #1    " + name + end, "  #2    plain-name1.bin" + end]
        rows = played.terminal.cells[3:5]
        assert [_column(line, end) for line in rows] == [8 + 15] * 2

    @pytest.mark.parametrize("keycap", KEYCAPS.values(), ids=list(KEYCAPS))
    def test_it_is_one_character_with_its_mark(self, keycap: str) -> None:
        """On the screen, its mark in its cell, in the cells Rich counts: 2
        since Rich 15, 1 to Rich 13, which counts VS16 as no cell."""
        counted = cell_len(keycap)
        line = _lines(Console(), Text("a" + keycap + "b"), 6)

        cells, _ = _laid(line[0], 6)

        assert [(cell.char, cell.width) for cell in cells[: counted + 2]] == [
            ("a", 1),
            (keycap, counted),
            *[("", 0)] * (counted - 1),
            ("b", 1),
        ]

    @rich_counts_vs16
    async def test_the_input_line_sends_each_mark(self) -> None:
        start = "download http://127.0.0.1:18996/f/"
        url = start + KEYCAPS["1"] + "x" + KEYCAPS["#"] + "y.bin"
        played = _Played(_Tmux(80, 24))
        written = _recorded(played)
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            buffer = played.dashboard.command.buffer
            played.pipe.send_text(url)
            typed = await played.until(lambda drawn: drawn[-1].endswith("y.bin"))
            played.pipe.send_text("\x1b[H")  # Home
            await _until(lambda: buffer.cursor_position == 0)
            played.pipe.send_text("\x1b[F")  # End
            await played.until(lambda drawn: buffer.cursor_position == len(url))
            end_at = played.terminal.x

        assert "".join(written).count(MARK) >= 2
        assert typed[-1] == url
        line = played.typed_cells()
        assert _column(line, "x") == len(start) + 2
        assert _column(line, "y.bin") == len(start) + 5
        assert end_at == len(start) + 10

    @rich_counts_vs16
    def test_the_cell_put_after_it_is_after_its_mark(self) -> None:
        fragments = [("", "a" + KEYCAPS["*"] + "b")]
        ti = TransformationInput(None, Document(), 0, lambda i: i, fragments, 9, 1)

        shown = _PadEmoji().apply_transformation(ti)

        assert [(style.split(), text) for style, text, *_ in shown.fragments] == [
            ([], "a"),
            ([], "*"),
            ([], VS16),
            ([], MARK),
            ([_EMOJI_SECOND], " "),
            ([], "b"),
        ]


LEFT, RIGHT, BACKSPACE, DELETE = "\x1b[D", "\x1b[C", "\x7f", "\x1b[3~"
HOME, ESC_MINUS = "\x1b[H", "\x1b-"


class TestTheCursorStepsOverAnEmoji:
    """Line 4 of #169's QA digest: Left stepped into ☝🏽 one code point at a
    time. At 80x24 in tmux 3.4, ``abc☝🏽defghi`` typed, Left 7 times and Z
    typed read ``abc☝Zd fghi`` until a resize: Z went between ☝ and its skin
    tone, which tmux 3.4 draws in 2 cells of its own after a letter. Backspace
    right after ☝🏽 deleted its skin tone only, and left the cursor 1 cell
    right: ☝ alone is 2 cells to tmux 3.4, 1 to the app."""

    async def test_the_issues_way_to_see_it(self) -> None:
        """Left 7 times goes before ☝🏽, so Z goes there. Rich 13 counts ☝🏽 as
        3 cells: tmux 3.4 leaves the last blank."""
        played = _Played(_Tmux(80, 24))
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            buffer = played.dashboard.command.buffer
            played.pipe.send_text("abc" + POINTING + "defghi")
            await played.until(lambda drawn: drawn[-1].endswith("defghi"))
            played.pipe.send_text(LEFT * 7 + "Z")
            typed = await played.until(lambda drawn: "Z" in drawn[-1])
            typed_at = played.terminal.x

        blank = " " * (_toned_cells() - 2)
        assert buffer.text == "abcZ" + POINTING + "defghi"
        assert typed[-1] == "abcZ" + POINTING + blank + "defghi"
        assert typed_at == 4

    @pytest.mark.parametrize(
        ("keys", "text", "at"),
        [
            (BACKSPACE, "abc", 3),
            (LEFT * 3 + BACKSPACE, "abcdef", 3),
            (LEFT * 4 + DELETE, "abcdef", 3),
            ("\x1b[H" + RIGHT * 4 + "Z", "abc" + POINTING + "Zdef", None),  # Home
        ],
        ids=["backspace after it", "backspace before d", "delete", "right"],
    )
    async def test_backspace_delete_and_right(
        self, keys: str, text: str, at: int | None
    ) -> None:
        """In ``abc☝🏽``, or ``abc☝🏽def``, each takes ☝🏽 whole."""
        typed = "abc" + POINTING + ("" if keys == BACKSPACE else "def")
        played = _Played(_Tmux(80, 24))
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            buffer = played.dashboard.command.buffer
            played.pipe.send_text(typed)
            await _until(lambda: buffer.text == typed)
            played.pipe.send_text(keys)
            await _until(lambda: buffer.text == text)
            shown = await played.until(lambda drawn: drawn[-1] == text)
            shown_at = played.terminal.x

        blank = " " * (_toned_cells() - 2)
        assert shown[-1] == text.replace(POINTING, POINTING + blank)
        if at is not None:
            assert shown_at == at

    def test_each_emoji_is_one_character(self) -> None:
        """With its skin tone, what a ZWJ joins to it, or its keycap mark; a
        cursor between them goes to its start or its end."""
        text = "a" + POINTING + "b" + TECHNOLOGIST + "c" + KEYCAPS["1"]
        starts = [0, 1, 3, 4, 7, 8, 11]

        assert [_left_of(text, i) for i in starts] == [0, 0, 1, 3, 4, 7, 8]
        assert [_right_of(text, i) for i in starts] == [1, 3, 4, 7, 8, 11, 11]
        assert (_left_of(text, 2), _right_of(text, 2)) == (1, 3)
        assert (_left_of(text, 11, 2), _right_of(text, 0, 3)) == (7, 4)

    def test_a_negative_count_goes_the_other_way(self) -> None:
        """As prompt_toolkit's own Left and Right do (Esc - Left); a count of
        0 stays, even inside an emoji."""
        text = "a" + POINTING + "b" + TECHNOLOGIST + "c" + KEYCAPS["1"]

        assert [_left_of(text, i, -1) for i in (0, 1, 7, 11)] == [1, 3, 8, 11]
        assert [_right_of(text, i, -1) for i in (0, 1, 7, 11)] == [0, 0, 4, 8]
        assert (_left_of(text, 1, -3), _right_of(text, 11, -2)) == (7, 7)
        assert (_left_of(text, 2, 0), _right_of(text, 2, 0)) == (2, 2)

    @pytest.mark.parametrize(
        ("keys", "text"),
        [
            (ESC_MINUS + LEFT + "Z", "abc" + POINTING + "defZ"),
            (LEFT * 4 + ESC_MINUS + LEFT + "Z", "abc" + POINTING + "Zdef"),
            (HOME + ESC_MINUS + RIGHT + "Z", "Zabc" + POINTING + "def"),
            (LEFT * 3 + ESC_MINUS + RIGHT + "Z", "abcZ" + POINTING + "def"),
            (LEFT * 4 + ESC_MINUS + BACKSPACE, "abcdef"),
            (LEFT * 4 + ESC_MINUS + "2" + BACKSPACE, "abcef"),
            (LEFT * 3 + ESC_MINUS + DELETE, "abcdef"),
            (LEFT * 2 + ESC_MINUS + "2" + DELETE, "abcef"),
        ],
        ids=[
            "left at the end",
            "left",
            "right at the start",
            "right",
            "backspace",
            "backspace by 2",
            "delete",
            "delete by 2",
        ],
    )
    async def test_a_negative_count(self, keys: str, text: str) -> None:
        """Esc - before a key takes it the other way, ☝🏽 whole: a Left is a
        Right, a Backspace a Delete, and back. Left at the end raised
        IndexError, Backspace failed prompt_toolkit's assertion, Delete took
        all but the last character after the cursor."""
        typed = "abc" + POINTING + "def"
        played = _Played(_Tmux(80, 24))
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            buffer = played.dashboard.command.buffer
            played.pipe.send_text(typed)
            await _until(lambda: buffer.text == typed)
            played.pipe.send_text(keys)
            await _until(lambda: buffer.text == text)
            shown = await played.until(lambda drawn: drawn[-1] == text)

        blank = " " * (_toned_cells() - 2)
        assert shown[-1] == text.replace(POINTING, POINTING + blank)


C_B, C_F, C_D, ESC_2 = "\x02", "\x06", "\x04", "\x1b2"
TONED, JOINED = "abc" + POINTING + "def", "x" + TECHNOLOGIST + "y"


def _as_tmux_shows(text: str) -> str:
    """``text`` in the input line as tmux 3.4 shows it: a blank cell after ☝🏽
    and 👨‍💻 for each cell Rich counts past the 2 tmux 3.4 draws them in."""
    text = text.replace(POINTING, POINTING + " " * (_toned_cells() - 2))
    blank = " " * (cell_len(TECHNOLOGIST) - 2)
    return text.replace(TECHNOLOGIST, TECHNOLOGIST + blank)


class TestTheEmacsKeysStepOverAnEmoji:
    """Line 2 of #171's QA digest: prompt_toolkit's Emacs keys C-b, C-f and
    C-d still stepped one code point at a time, where Left, Right and Delete
    took ☝🏽 whole (#169). At 80x24 in tmux 3.4, ``abc☝🏽defghi`` typed, C-b 7
    times and Z typed read ``abc☝Zd fghi`` until a resize; C-d between ☝ and
    its skin tone deleted the tone only, and C-b into 👨‍💻 and a letter typed
    split it (``x👨Q‍💻y``)."""

    async def test_the_issues_way_to_see_it(self) -> None:
        """C-b 7 times goes before ☝🏽, so Z goes there."""
        played = _Played(_Tmux(80, 24))
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            buffer = played.dashboard.command.buffer
            played.pipe.send_text("abc" + POINTING + "defghi")
            await played.until(lambda drawn: drawn[-1].endswith("defghi"))
            played.pipe.send_text(C_B * 7 + "Z")
            typed = await played.until(lambda drawn: "Z" in drawn[-1])
            typed_at = played.terminal.x

        assert buffer.text == "abcZ" + POINTING + "defghi"
        assert typed[-1] == _as_tmux_shows(buffer.text)
        assert typed_at == 4

    @pytest.mark.parametrize(
        ("typed", "keys", "text"),
        [
            (TONED, C_B * 4 + C_D, "abcdef"),
            (TONED, HOME + C_F * 4 + "Z", "abc" + POINTING + "Zdef"),
            (JOINED, C_B * 2 + "Q", "xQ" + TECHNOLOGIST + "y"),
            (JOINED, HOME + C_F * 2 + "Q", "x" + TECHNOLOGIST + "Qy"),
            ("aकिb", C_B * 2 + C_D, "ab"),
            (TONED, HOME + C_F * 3 + ESC_2 + C_D, "abcef"),
            (TONED, C_B * 4 + ESC_MINUS + C_B + "Z", "abc" + POINTING + "Zdef"),
        ],
        ids=[
            "c-d",
            "c-f",
            "c-b into a zwj emoji",
            "c-f over a zwj emoji",
            "c-d before a letter with its sign",
            "c-d by 2",
            "c-b by -1",
        ],
    )
    async def test_each_takes_it_whole(
        self, typed: str, keys: str, text: str
    ) -> None:
        """C-b, C-f and C-d take ☝🏽, 👨‍💻 and कि whole, as Left, Right and
        Delete do, with a count before them too. C-b 4 times and C-d left
        ``abc☝def``, C-b twice and Q read ``x👨‍Q💻y``, and C-d before कि
        deleted only क."""
        played = _Played(_Tmux(80, 24))
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            buffer = played.dashboard.command.buffer
            played.pipe.send_text(typed)
            await _until(lambda: buffer.text == typed)
            played.pipe.send_text(keys)
            await _until(lambda: buffer.text != typed)
            shown = await played.until(lambda drawn: drawn[-1] == buffer.text)

        assert buffer.text == text
        assert shown[-1] == _as_tmux_shows(text)


def _laid(fragments, width: int) -> tuple[list[Char], dict[int, str]]:
    """A line of ``fragments`` as a flag window ``width`` cells wide puts it
    on a screen: its cells and the escapes written before them."""
    screen = Screen()
    _FlagWindow(FormattedTextControl(fragments)).write_to_screen(
        screen, MouseHandlers(), WritePosition(0, 0, width, 1), "", False, None
    )
    return [screen.data_buffer[0][x] for x in range(width)], dict(
        screen.zero_width_escapes[0]
    )


def _tag(char: Char) -> str:
    """The class a cell of a run of flags, or the one after it, takes."""
    return next(part for part in char.style.split() if part.startswith("class:flags"))


class TestTheCellsPastAFlag:
    """Each cell from a line's first regional indicator or skin tone on is
    written at its own column; none is where the line has none."""

    def test_a_line_without_a_flag_is_kept(self) -> None:
        cells, escapes = _laid([("bold", "  #1 "), ("", "file.bin")], 14)

        assert escapes == {}
        assert "".join(cell.char for cell in cells) == "  #1 file.bin "
        assert {cell.style.split()[0] for cell in cells[:5]} == {"bold"}
        assert "class:flags" not in "".join(cell.style for cell in cells)

    def test_each_cell_from_the_first_flag_on(self) -> None:
        cells, escapes = _laid([("bold", "ab"), ("white", FLAG + "c"), ("", "d")], 8)

        assert escapes == {
            2: "\x1b[3G\x1b[2X\x1b[3G",
            4: "\x1b[5G",
            5: "\x1b[6G",
            6: "\x1b[7G",
            7: "\x1b[8G",
        }
        assert "".join(cell.char for cell in cells) == "ab" + FLAG + "cd  "
        assert cells[2].style.split()[0] == "white"
        assert _tag(cells[2]) == _tag(cells[4])
        assert "class:flags" not in cells[5].style

    def test_a_run_is_written_from_its_last_flag_to_its_first(self) -> None:
        """Its cells hold 🇫🇷 then 🇯🇵, each written at its own column: the
        first after the run's cells are erased."""
        cells, escapes = _laid([("", "a" + FLAG + FRANCE + "-")], 6)

        assert "".join(cell.char for cell in cells) == "a" + FRANCE + FLAG + "-"
        assert escapes == {1: "\x1b[2G\x1b[4X\x1b[4G", 3: "\x1b[2G", 5: "\x1b[6G"}

    def test_a_flag_is_one_character_of_the_screen(self) -> None:
        """Its regional indicators in its first cell, nothing in its second:
        prompt_toolkit writes them one after the other, also where the second
        cell is the window's last, before which it moves the cursor."""
        cells, escapes = _laid([("", "a" + FLAG + FRANCE)], 5)

        assert [(cell.char, cell.width) for cell in cells[1:]] == [
            (FRANCE, 2),
            ("", 0),
            (FLAG, 2),
            ("", 0),
        ]
        assert escapes == {1: "\x1b[2G\x1b[4X\x1b[4G", 3: "\x1b[2G"}

    def test_flags_pair_from_the_start_of_a_run(self) -> None:
        """Three regional indicators: a flag, then one alone, written first."""
        j, p = FLAG

        cells, escapes = _laid([("", j + p + j)], 4)

        assert "".join(cell.char for cell in cells) == j + j + p + " "
        assert escapes == {0: "\x1b[1G\x1b[3X\x1b[3G", 1: "\x1b[1G", 3: "\x1b[4G"}

    def test_a_run_that_starts_with_a_flags_second(self) -> None:
        """A flag's second regional indicator, marked so in the text, starts
        the line's run: its first is not on the line. It is a blank cell, in
        its style, and the run pairs from the next."""
        j, p = FLAG

        cells, escapes = _laid([(f"bold {_SECOND}", p), ("", FLAG * 2 + "-")], 7)

        assert "".join(cell.char for cell in cells) == " " + FLAG * 2 + "- "
        assert cells[0].style.split()[:2] == ["bold", _SECOND]
        assert escapes == {
            0: "\x1b[1G",
            1: "\x1b[2G\x1b[4X\x1b[4G",
            3: "\x1b[2G",
            5: "\x1b[6G",
            6: "\x1b[7G",
        }

    def test_a_flags_second_after_its_first(self) -> None:
        """Marked inside a run, it is written with its first, as one flag."""
        cells, _ = _laid([("", "a" + FLAG[0]), (_SECOND, FLAG[1]), ("", "b")], 4)

        assert [(cell.char, cell.width) for cell in cells] == [
            ("a", 1),
            (FLAG, 2),
            ("", 0),
            ("b", 1),
        ]


class TestTheSecondsMarked:
    """Each flag's second regional indicator is marked in the text, so a line
    whose run of flags a fold or a scroll cut knows where its flags start."""

    def test_a_run_pairs_from_its_start(self) -> None:
        text = "a" + FLAG + FLAG[0] + "b" + FLAG * 2

        assert list(_seconds(text)) == [2, 6, 8]

    def test_in_a_text_folded_in_a_flag(self) -> None:
        """At 3 columns, ``ab🇯🇵🇯🇵`` folds after the first 🇯: the next line
        starts with its 🇵, which keeps the text's style and takes the class."""
        j, p = FLAG

        lines = _lines(Console(), Text.from_markup("ab[bold]" + FLAG * 2), 3)

        assert lines == [
            [("", "ab"), ("bold", j)],
            [(f"bold {_SECOND}", p), ("bold", j), (f"bold {_SECOND}", p)],
        ]

    def test_with_no_style(self) -> None:
        lines = _lines(Console(), Text(FLAG), 1)

        assert lines == [[("", FLAG[0])], [(_SECOND, FLAG[1])]]

    def test_in_the_input_lines_text(self) -> None:
        fragments = [("", "a" + FLAG + FLAG[0]), ("bold", FLAG[1])]
        ti = TransformationInput(None, Document(), 0, lambda i: i, fragments, 9, 1)

        marked = _MarkSeconds().apply_transformation(ti).fragments

        assert "".join(text for _, text in marked) == "a" + FLAG * 2
        assert [style.split() for style, _ in marked] == [
            [],
            [],
            [_SECOND],
            [],
            ["bold", _SECOND],
        ]

    def test_a_run_is_written_whole_when_one_flag_changed(self) -> None:
        """The run's cells and the one after it take a class named after the
        run's place and text, so prompt_toolkit, which writes the cells that
        changed, writes all of them, and none where nothing changed."""
        before, _ = _laid([("", "a" + FLAG * 2 + "-")], 6)
        again, _ = _laid([("", "a" + FLAG * 2 + "-")], 6)
        after, _ = _laid([("", "a" + FLAG + FRANCE + "-")], 6)
        moved, _ = _laid([("", "ab" + FLAG * 2 + "-")], 7)

        def changed(old: list[Char], new: list[Char]) -> list[int]:
            return [
                x
                for x, (o, n) in enumerate(zip(old, new, strict=False))
                if (o.char, o.style) != (n.char, n.style)
            ]

        assert changed(before, again) == []
        assert changed(before, after) == [1, 2, 3, 4, 5]
        assert len({_tag(cell) for cell in before[1:6]}) == 1
        assert _tag(moved[2]) != _tag(before[1])

    def test_a_blank_cell_after_a_run_is_written(self) -> None:
        """Where the run ends the line, the cell after it takes the default
        colour, so prompt_toolkit writes it: it writes no blank cell of no
        style past a line's text. One that is not blank keeps its style."""
        ended, _ = _laid([("", "a" + FLAG)], 5)
        followed, _ = _laid([("", "a" + FLAG), ("green", "b")], 5)

        assert ended[3].char == " "
        assert ended[3].style.split()[-2:] == [_tag(ended[1]), "fg:default"]
        assert followed[3].style.split()[0] == "green"
        assert followed[3].style.split()[-1] == _tag(followed[1])

    def test_each_cell_from_the_first_skin_tone_on(self) -> None:
        """The cell with the skin tone is written whole after its cells are
        erased, and with the cell after it. Since Rich 15, which counts a skin
        tone as no cell, a 👍🏽 is one character of the screen in 2 cells; with
        Rich 13's count, 2, the skin tone is a character of its own after the
        thumbs up, written with it as one character in 4 cells."""
        cells, escapes = _laid([("", "a" + THUMB + "b")], 7)

        chars = [(cell.char, cell.width) for cell in cells]
        if cell_len(TONE) == 0:
            assert chars == [("a", 1), (THUMB, 2), ("", 0), ("b", 1)] + [(" ", 1)] * 3
            assert escapes == {
                1: "\x1b[2G\x1b[2X\x1b[2G",
                **{x: f"\x1b[{x + 1}G" for x in range(3, 7)},
            }
            assert _tag(cells[1]) == _tag(cells[3])
        else:
            assert chars == [("a", 1), (THUMB, 4)] + [("", 0)] * 3 + [
                ("b", 1),
                (" ", 1),
            ]
            assert escapes == {1: "\x1b[2G\x1b[4X\x1b[2G", 5: "\x1b[6G", 6: "\x1b[7G"}
            assert _tag(cells[1]) == _tag(cells[5])

    def test_a_wide_character_and_one_of_no_cell(self) -> None:
        """A CJK character takes 2 cells; an accent that combines takes none
        and gets no escape: it is drawn in the cell before it."""
        line = [("", FLAG + "日éx")]

        _, escapes = _laid(line, 6)

        assert escapes == {
            0: "\x1b[1G\x1b[2X\x1b[1G",
            2: "\x1b[3G",
            4: "\x1b[5G",
            5: "\x1b[6G",
        }


class TestWithoutPromptToolkitsTable:
    """prompt_toolkit's table of widths is not its API. In a release without
    it, or with one that cannot be updated, the app changes nothing there, and
    each cell past a flag is still written at its own column, as prompt_toolkit
    counts it."""

    @pytest.fixture
    def counted_by_wcwidth(self, monkeypatch):
        """prompt_toolkit's window counting a regional indicator as 2 cells,
        as the wcwidth package does, any other character here as 1, and a
        text as its characters together, as prompt_toolkit counts one."""
        monkeypatch.setattr(
            prompt_toolkit.layout.screen,
            "get_cwidth",
            lambda text: sum(2 if char in REGIONAL_INDICATORS else 1 for char in text),
        )
        _cells.cache_clear()
        yield
        _cells.cache_clear()

    @pytest.mark.parametrize("table", ["absent", "read-only"])
    def test_the_cells_past_a_flag_are_still_anchored(
        self, monkeypatch, counted_by_wcwidth, table: str
    ) -> None:
        if table == "absent":
            monkeypatch.delattr(prompt_toolkit.utils, "_CHAR_SIZES_CACHE")
        else:
            monkeypatch.setattr(
                prompt_toolkit.utils, "_CHAR_SIZES_CACHE", MappingProxyType({})
            )

        _count_as_rich_does()

        # The line as prompt_toolkit's window puts it on the screen: a
        # character of 2 cells, then nothing in its second cell.
        screen = Screen()
        row = screen.data_buffer[0]
        for x, char in [(0, FLAG[0]), (2, FLAG[1]), (4, "c")]:
            row[x] = Char(char, "")
        row[1] = row[3] = Char("", "")
        _anchor_flags(screen, WritePosition(0, 0, 6, 1))

        assert [(row[x].char, row[x].width) for x in (0, 4)] == [(FLAG, 4), ("c", 1)]
        assert dict(screen.zero_width_escapes[0]) == {
            0: "\x1b[1G\x1b[4X\x1b[1G",
            4: "\x1b[5G",
            5: "\x1b[6G",
        }


# Line 1 of #171's QA digest: letters a ZWJ joins after a virama, a sign of no
# cell: क्‍ष (Hindi) and ශ්‍රී (Sinhala, which ends with a sign of no cell too),
# 1 cell each to Rich 15 and tmux 3.4, and ന്‍ with x after it (Malayalam),
# which tmux 3.4 draws in 2: it joins no printable ASCII character after a ZWJ.
INDIC_ZWJ = {
    "hindi": "क्" + ZWJ + "ष",
    "sinhala": "ශ්" + ZWJ + "රී",
    "malayalam": "ന്" + ZWJ + "x",
}
KSSA, SHRI, CHILLU = INDIC_ZWJ.values()
END = "\x1b[F"


def _tmux_cells(text: str) -> int:
    """The cells tmux 3.4 draws ``text`` in, as :class:`_Tmux` does: none for a
    character of no cell to the C library, nor for one a ZWJ joins to the
    character before; 2 for a wide character, 1 for any other."""
    cells = 0
    for i, char in enumerate(text):
        joined = i and text[i - 1] == ZWJ and char not in PRINTABLE_ASCII
        if _combines(char) or joined:
            continue
        cells += 2 if cell_len(char) == 2 else 1
    return cells


class TestALetterAZwjJoinsAfterAVirama:
    """Line 1 of #171's QA digest: ``download -o 'क्‍ष-hindi.bin' URL`` (also
    ශ්‍රී and ന്‍x) at 80x24 in tmux 3.4 showed ``क्-hindi.bin`` in its row and
    in ``info``, and ``info क्‍ष-ශ්‍රී-end`` typed showed ``info क्-ශ්ී-end``.
    What the ZWJ joins on was carried in a class of the virama's cell, which
    prompt_toolkit merges into the cell before it, so the class was lost. The
    x of ന്‍x, which tmux 3.4 does not join, takes a cell of its own.

    Line 2 of #180's QA digest: with Rich 13.0, which counts क्‍ष and ශ්‍රී as 2
    cells, their rows read ``क्‍ष -hindi.bin``, a blank cell after the letter."""

    async def test_each_row_and_its_info_show_its_name(self) -> None:
        names = [f"{letter}-{script}.bin" for script, letter in INDIC_ZWJ.items()]
        names.append("plain.bin")
        column = max(map(_tmux_cells, names))
        played = _Played(_Tmux(80, 24))
        answers = []
        async with played.running(names):
            rows = await played.until(lambda drawn: "Downloads: 4" in drawn)
            cells = played.terminal.cells[3:7]
            columns = [_column(line, " completed") for line in cells]
            for i, name in enumerate(names[:3], 1):
                executor = CommandExecutor(_Producer(name))
                parsed = ParsedCommand(raw=f"info {i}", command="info", args=[str(i)])
                played.dashboard._emit_feedback(await executor.execute(parsed, None))
                heading = f"Download #{i}:"
                answered = await played.until(lambda drawn, h=heading: h in drawn)
                start = answered.index(heading)
                answers.append(answered[start : start + 7])

        assert rows[3:8] == [
            f"  #{i:<4} {name}{' ' * (column - _tmux_cells(name))} completed   "
            f"{'#' * 20} 100.0%"
            for i, name in enumerate(names, 1)
        ] + ["Downloads: 4"]
        assert columns == [8 + column] * 4
        assert answers == [info(i, name) for i, name in enumerate(names[:3], 1)]

    async def test_a_running_row_that_fills_the_window_is_one_line(self) -> None:
        """At 80 columns, with the widest speed and a name cut for it: Rich 13
        counts the row as 81 cells, and is not to fold its speed (#180)."""
        played = _Played(_Tmux(80, 24))
        name = KSSA + "-a-long-name-for-the-row.bin"
        view = _thumbs(457, 1023.9 * 1024, name)
        async with played.running([view]):
            lines = await played.until(lambda drawn: "Downloads: 1" in drawn)

        assert lines[3].startswith("  #1    " + KSSA + "-a-long-name")
        assert lines[3].endswith("…" + " downloading #########-----------  45.7% 1023.9 KB/s")
        assert _tmux_cells(lines[3]) == 80
        assert lines[4] == "Downloads: 1"

    @pytest.mark.parametrize("columns", [58, 64, 69])
    async def test_a_running_row_the_window_folds_keeps_its_percentage(
        self, columns: int
    ) -> None:
        """On the first line, as a plain name's row does, its speed alone on
        the next. Rich 13 folded it by its own count, a cell more, and the
        percentage went with the speed (#182)."""
        played = _Played(_Tmux(columns, 24))
        names = [KSSA + "-a-long-name-for-the-row.bin", "k-a-long-name-for-the-row.bin"]
        views = [
            replace(_thumbs(457, 1023.9 * 1024, name), id=i)
            for i, name in enumerate(names, 1)
        ]
        async with played.running(views):
            lines = await played.until(lambda drawn: "Downloads: 2" in drawn)

        assert lines[3].startswith("  #1    " + KSSA + "-a-long")
        assert lines[3].endswith("… downloading #########-----------  45.7%")
        assert lines[5] == lines[3].replace(KSSA, "k").replace("#1 ", "#2 ")
        assert lines[4] == lines[6] == "1023.9 KB/s"
        assert lines[7] == "Downloads: 2"

    @pytest.mark.parametrize("letter", [KSSA, SHRI, KSSA + "्" + ZWJ + "म"])
    def test_a_text_is_folded_by_its_cells(self, letter: str) -> None:
        """2 words of 3 letters to a line of 7 cells, each letter whole and in
        its style (#182)."""
        word = letter * 3
        content = Text.from_markup(f"[bold]{word}[/] [red]{word}[/] [bold]{word}[/]")

        def drawn(style: str, text: str) -> str:
            """``text`` with what a ZWJ joins to it, carried in its class."""
            carried = re.search("class:emoji-joined-([0-9a-f-]+)", style)
            codes = carried[1].split("-") if carried else []
            return text + "".join(chr(int(code, 16)) for code in codes)

        lines = _lines(Console(), content, 7)
        shown = ["".join(drawn(*part) for part in line).rstrip() for line in lines]
        styled = {
            name: "".join(
                drawn(style, text)
                for line in lines
                for style, text in line
                if style.split(" ")[0] == name
            )
            for name in ("bold", "red")
        }

        assert shown == [f"{word} {word}", word]
        assert styled == {"bold": word * 2, "red": word}

    async def test_the_input_line_shows_them(self) -> None:
        """Typed, then Home and End: the cursor goes back to the text's end."""
        typed = "info " + KSSA + "-" + SHRI + "-" + CHILLU + "-end"
        played = _Played(_Tmux(80, 24))
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            buffer = played.dashboard.command.buffer
            played.pipe.send_text(typed)
            shown = await played.until(lambda drawn: drawn[-1].endswith("-end"))
            typed_at = played.terminal.x
            played.pipe.send_text(HOME)
            await _until(lambda: buffer.cursor_position == 0)
            played.pipe.send_text(END)
            await played.until(lambda drawn: buffer.cursor_position == len(typed))
            end_at = played.terminal.x

        assert shown[-1] == typed
        assert typed_at == end_at == _tmux_cells(typed)

    @pytest.mark.parametrize("letter", INDIC_ZWJ.values(), ids=list(INDIC_ZWJ))
    def test_it_is_one_character_of_the_screen(self, letter: str) -> None:
        """In the cells the app counts, written whole after they are erased,
        and the cell after it at its own column: ന്‍x takes 2, as tmux 3.4
        draws it. The class that carried what the ZWJ joins on is dropped."""
        counted = _tmux_cells(letter)
        line = _lines(Console(), Text("a" + letter + "b"), 8)

        cells, escapes = _laid(line[0], 8)

        assert [(cell.char, cell.width) for cell in cells[: counted + 2]] == [
            ("a", 1),
            (letter, counted),
            *[("", 0)] * (counted - 1),
            ("b", 1),
        ]
        assert escapes[1] == f"\x1b[2G\x1b[{counted}X\x1b[2G"
        assert escapes[counted + 1] == f"\x1b[{counted + 2}G"
        assert not any("emoji-joined" in cell.style for cell in cells)

    def test_the_letter_before_the_virama_carries_what_is_joined(self) -> None:
        """In the input line, what the ZWJ joins on is carried in the class of
        क, not of the virama, which prompt_toolkit merges into क's cell."""
        fragments = [("", "a" + KSSA + "b")]
        ti = TransformationInput(None, Document(), 0, lambda i: i, fragments, 9, 1)

        shown = _PadEmoji().apply_transformation(ti)

        assert [(style.split(), text) for style, text, *_ in shown.fragments] == [
            ([], "a"),
            ([_joined_class(ZWJ + "ष")], "क"),
            ([], "्"),
            ([], "b"),
        ]

    def test_the_cursor_steps_over_it_whole(self) -> None:
        """Left and Right take a letter with its signs of no cell and what a
        ZWJ joins to it as one character, as they take an emoji; the x of ന്‍x
        is one of its own."""
        text = "a" + KSSA + "b" + SHRI + CHILLU

        assert [_right_of(text, i) for i in (0, 1, 5, 6, 11)] == [1, 5, 6, 11, 14]
        assert [_left_of(text, i) for i in (15, 14, 11, 6, 5)] == [14, 11, 6, 5, 1]
        assert (_left_of(text, 3), _right_of(text, 3)) == (1, 5)

    @pytest.mark.parametrize("key", ["backspace", "delete"])
    @pytest.mark.parametrize(
        "letter", ["कि", "क्", KSSA], ids=["vowel sign", "virama", "zwj"]
    )
    async def test_backspace_and_delete_take_it_whole(
        self, letter: str, key: str
    ) -> None:
        """In ``aकिb``, ``aक्b`` or ``aक्‍षb``, Backspace after the letter and
        Delete before it delete it with its signs, as they delete an emoji
        whole. Backspace deleted its last sign only (ि, ्, ्‍ष), and Delete
        only क, which left its signs on a."""
        typed = "a" + letter + "b"
        keys = LEFT + BACKSPACE if key == "backspace" else LEFT * 2 + DELETE
        played = _Played(_Tmux(80, 24))
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            buffer = played.dashboard.command.buffer
            played.pipe.send_text(typed)
            await _until(lambda: buffer.text == typed)
            played.pipe.send_text(keys)
            await _until(lambda: buffer.text != typed)
            shown = await played.until(lambda drawn: drawn[-1] == buffer.text)
            shown_at = played.terminal.x

        assert (buffer.text, shown[-1], shown_at) == ("ab", "ab", 1)

    def test_the_names_are_measured_and_cut_as_tmux_draws_them(self) -> None:
        """ന്‍x is 2 cells to tmux 3.4, 1 to Rich 15: its name's column takes
        the cells tmux 3.4 draws, and each cut of it the cells asked for, as
        the app counts them."""
        name = CHILLU + "-malayalam.bin"

        assert _name_column([name]) == _cell_len(name) == _tmux_cells(name) == 16
        for width in range(1, 19):
            assert _cell_len(_fit(name, width)) == width, width

    @pytest.mark.parametrize("letter", [KSSA, SHRI, KSSA + "्" + ZWJ + "म"])
    def test_a_joined_letter_is_measured_as_1_cell(self, letter: str) -> None:
        """With Rich 13 too, which counts each letter joined (#180)."""
        name = letter + "-name.bin"

        assert _name_column([name]) == _tmux_cells(name) == 10
        for width in range(1, 13):
            assert _tmux_cells(_fit(name, width)) == width, width


# Line 3 of #171's QA digest: names with spacing marks, 1 cell each to the C
# library and tmux 3.4, none to Rich 15 and prompt_toolkit: the vowel signs ा ि ी
# (Hindi) and ා (Sinhala, with ං); ကော (Myanmar) has 2 on one letter.
SPACED = ["नाम-हिंदी.bin", "ලංකා-sinhala.bin", "ကော-myanmar.bin"]


class TestASpacingMark:
    """Line 3 of #171's QA digest: a slow download named नाम-हिंदी.bin at 80x24
    in tmux 3.4 read ``downloadin# #------------------11 58.228658.6 KB/s``, its
    columns 3 cells right of a plain row's. tmux 3.4 gives each spacing mark a
    cell, Rich 15 and prompt_toolkit none: नाम was 3 cells to tmux 3.4, 2 to the
    app, so its name was not padded enough and the screen diff wrote its new
    digits 3 cells off."""

    async def test_each_row_shows_its_own_digits(self) -> None:
        """Each row lines up with the plain one, and shows its new percentage
        and speed once they change."""
        names = [*SPACED, "plain-name.bin"]
        column = max(map(_tmux_cells, names))
        played = _Played(_Tmux(80, 24))

        def running(downloaded: int, speed: float) -> tuple[DownloadView, ...]:
            return tuple(
                replace(_thumbs(downloaded, speed, name), id=i)
                for i, name in enumerate(names, 1)
            )

        async with played.running(list(running(132, 12.3 * 1024))):
            await played.until(lambda drawn: "Downloads: 4" in drawn)
            played.dashboard.state.publish(
                replace(
                    played.dashboard.state.snapshot,
                    downloads=running(457, 1023.9 * 1024),
                )
            )
            lines = await played.until(lambda drawn: "1023.9 KB/s" in drawn[3])

        end = " downloading #########-----------  45.7% 1023.9 KB/s"
        rows = [
            f"  #{i:<4} {name}{' ' * (column - _tmux_cells(name))}{end}"
            for i, name in enumerate(names, 1)
        ]
        assert lines[3:8] == [*rows, "Downloads: 4"]
        cells = played.terminal.cells[3:7]
        assert [_column(line, end) for line in cells] == [8 + column] * 4

    @pytest.mark.parametrize("name", SPACED)
    def test_its_name_is_measured_and_cut_as_tmux_draws_it(self, name: str) -> None:
        """Its column is as wide as tmux 3.4 draws it, and cut to any width,
        with its ellipsis, it takes that width there."""
        assert _name_column([name]) == _tmux_cells(name)
        for width in range(1, _tmux_cells(name) + 3):
            assert _tmux_cells(_fit(name, width)) == width, width

    def test_a_letter_with_its_marks_is_one_character_of_the_screen(self) -> None:
        """In the cells tmux 3.4 draws it in: ना 2, ကော, with 2 marks, 3. Both
        count their cells alike, so no cell is written at its own column."""
        line = _lines(Console(), Text("aनाbကောc"), 12)

        cells, escapes = _laid(line[0], 12)

        assert [(cell.char, cell.width) for cell in cells[:8]] == [
            ("a", 1),
            ("ना", 2),
            ("", 0),
            ("b", 1),
            ("ကော", 3),
            ("", 0),
            ("", 0),
            ("c", 1),
        ]
        assert escapes == {}

    async def test_the_input_line_shows_it(self) -> None:
        """Typed, then Home and Z: Z goes at the line's start. The cursor went
        3 cells right of it, so the line read ``dowZdownload ...``."""
        url = "download http://127.0.0.1:18996/f/" + SPACED[0]
        played = _Played(_Tmux(80, 24))
        async with played.running([]):
            await played.until(lambda drawn: "Downloads: 0" in drawn)
            played.pipe.send_text(url)
            typed = await played.until(lambda drawn: drawn[-1].endswith(".bin"))
            typed_at = played.terminal.x
            bin_at = _column(played.typed_cells(), ".bin")
            played.pipe.send_text(HOME + "Z")
            shown = await played.until(lambda drawn: drawn[-1].startswith("Z"))
            shown_at = played.terminal.x

        assert typed[-1] == url
        assert typed_at - 4 == bin_at == _tmux_cells(url) - 4
        assert (shown[-1], shown_at) == ("Z" + url, 1)
