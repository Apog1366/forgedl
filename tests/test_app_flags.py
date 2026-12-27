"""A download's name with flags, as a terminal shows the interactive app (#157).

A flag (🇯🇵) is two regional indicators. prompt_toolkit counted each as 2
cells, where Rich, Unicode and the C library count 1, and its screen diff
writes only the cells that changed, moving the cursor to them by the cells it
counts. Past a flag the terminal's cursor was elsewhere: with 22 downloads
named 🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-trip-NN.bin at 80x24 in tmux 3.4, after ``verify 1``
row #16 read trip-14.bin and a bar read ``6###``; after ``info 2`` row #22
read trip-14.bin.

The app runs here with prompt_toolkit's own VT100 output, and what it writes
is played on :class:`_Vt`, a terminal as far as the app's drawing needs, which
draws a flag in as many cells as the test says: terminals do not agree (tmux
3.4 draws 1 to 6 flags in a row in 2, 2, 4, 4, 4 and 6 cells).
"""

from __future__ import annotations

import asyncio
import io
import re
from types import MappingProxyType

import prompt_toolkit.layout.screen
import prompt_toolkit.utils
import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.vt100 import Vt100_Output

from forgedl.interactive.app import (
    CommandExecutor,
    _anchored,
    _cells,
    _count_flags_as_rich_does,
)
from forgedl.interactive.command_interface import ParsedCommand

from .test_app_screen import (
    TYPED,
    VERIFY_1,
    _app,
    _Producer,
    _text,
    _until,
    info,
    row,
)

FLAG = "\U0001f1ef\U0001f1f5"  # 🇯🇵: J and P, two regional indicators
# The issue's names: 🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-trip-01.bin and on.
FLAGS = FLAG * 6 + "-trip-{:02}.bin"
REGIONAL_INDICATORS = frozenset(map(chr, range(0x1F1E6, 0x1F200)))

# A control sequence (its parameters and final byte), another escape, or one
# character.
_TOKEN = re.compile(r"\x1b\[([?0-9;]*)[ -/]*([@-~])|\x1b.|.", re.S)


class _Vt:
    """A terminal ``columns`` by ``rows``, as far as prompt_toolkit's drawing
    needs, that draws a flag in ``flag`` cells.

    A flag is two regional indicators written one after the other; one alone
    takes a cell. Writing over any cell of a flag, or erasing one, erases the
    whole flag, as a terminal does with a wide character.
    """

    def __init__(self, columns: int, rows: int, flag: int) -> None:
        self.columns, self.rows, self.flag = columns, rows, flag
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
        if self.x >= self.columns:
            return
        self._erase(self.y, self.x, self.x + 1)
        line[self.x] = char
        self.joins = self.x if char in REGIONAL_INDICATORS else None
        self.x += 1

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


async def _played(flag: int) -> list[list[str]]:
    """The issue's way to see it, played on a terminal that draws a flag in
    ``flag`` cells: its lines at the start, after ``verify 1`` and after
    ``info 2``."""
    stdout = _Stdout()
    output = Vt100_Output(stdout, lambda: Size(rows=24, columns=80), term="xterm")
    terminal = _Vt(80, 24, flag)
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
    prompt_toolkit counts, as many or more."""

    @pytest.mark.parametrize("flag", [1, 2, 4])
    async def test_each_row_shows_its_own_name(self, flag: int) -> None:
        frames = await _played(flag)

        for lines in frames:
            rows = _rows(lines)
            assert 22 in rows
            for number, line in rows.items():
                assert _seen(line, flag) == _seen(row(number, FLAGS), flag), lines
                if flag == 2:
                    assert line == row(number, FLAGS)
        start = frames[2].index("Download #2:")
        answer = frames[2][start : start + 7]
        assert [_seen(line, flag) for line in answer] == [
            _seen(line, flag) for line in info(2, FLAGS)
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


class TestTheCellsPastAFlag:
    """Each cell from a line's first regional indicator on is written at its
    own column; none past it is anchored where the line has none."""

    def test_a_line_without_a_flag_is_kept(self) -> None:
        line = [("bold", "  #1 "), ("", "file.bin")]

        assert _anchored(line) is line

    def test_each_cell_from_the_first_flag_on(self) -> None:
        line = [("bold", "ab"), ("white", FLAG + "c"), ("", "d")]

        assert _anchored(line) == [
            ("bold", "a"),
            ("bold", "b"),
            ("[ZeroWidthEscape]", "\x1b[3G\x1b[2X"),
            ("white", FLAG[0]),
            ("white", FLAG[1]),
            ("[ZeroWidthEscape]", "\x1b[5G"),
            ("white", "c"),
            ("[ZeroWidthEscape]", "\x1b[6G"),
            ("", "d"),
        ]

    def test_flags_pair_from_the_start_of_a_run(self) -> None:
        """Three regional indicators: a flag, then one alone, in 1 cell."""
        j, p = FLAG

        escapes = [text for style, text in _anchored([("", j + p + j)]) if "[" in style]

        assert escapes == ["\x1b[1G\x1b[2X", "\x1b[3G\x1b[1X"]

    def test_a_wide_character_and_one_of_no_cell(self) -> None:
        """A CJK character takes 2 cells; an accent that combines takes none
        and gets no escape: it is drawn in the cell before it."""
        line = [("", FLAG + "日éx")]

        escapes = [text for style, text in _anchored(line) if "[" in style]

        assert escapes == ["\x1b[1G\x1b[2X", "\x1b[3G", "\x1b[5G", "\x1b[6G"]


class TestWithoutPromptToolkitsTable:
    """prompt_toolkit's table of widths is not its API. In a release without
    it, or with one that cannot be updated, the app changes nothing there, and
    each cell past a flag is still written at its own column, as prompt_toolkit
    counts it."""

    @pytest.fixture
    def counted_by_wcwidth(self, monkeypatch):
        """prompt_toolkit's window counting a regional indicator as 2 cells,
        as the wcwidth package does, and any other character here as 1."""
        monkeypatch.setattr(
            prompt_toolkit.layout.screen,
            "get_cwidth",
            lambda char: 2 if char in REGIONAL_INDICATORS else 1,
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

        _count_flags_as_rich_does()

        assert _anchored([("", FLAG + "c")]) == [
            ("[ZeroWidthEscape]", "\x1b[1G\x1b[4X"),
            ("", FLAG[0]),
            ("", FLAG[1]),
            ("[ZeroWidthEscape]", "\x1b[5G"),
            ("", "c"),
        ]
