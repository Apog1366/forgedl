"""The interactive app's window as prompt_toolkit draws it (#154).

Two things prompt_toolkit does on its own, that the app did not count on:

* It counts some characters' cells otherwise than Rich, which lays the output
  area out: a flag (two regional indicators, 🇯🇵) was 2 cells to Rich, 4 to
  prompt_toolkit, until it was made to count 2 as well (#157). A row Rich laid
  out in one line of 80 cells took two lines of the window, uncounted, so the
  newest answer's end went below the window. A thumbs up with a skin tone
  (👍🏽) was too (#157), and a woman technologist (👩‍💻, a woman and a laptop
  joined by a zero-width joiner), 2 cells to Rich 15, 4 to prompt_toolkit
  (#169). A control character still is: none to Rich, 2 or 4 to
  prompt_toolkit, which shows \\x01 as ^A.
* It keeps the input line's sideways scroll while the cursor shows: with
  ``lis`` typed, a window narrowed to 2 columns and widened back to 80 showed
  ``s`` until Home was pressed.

The windows are drawn as in ``test_app_screen``: the output area and the input
line together, at a fixed size.
"""

from __future__ import annotations

import asyncio
import os
import signal

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.formatted_text import fragment_list_to_text
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.layout.screen import Char
from rich.cells import cell_len
from rich.console import Console
from rich.text import Text

from forgedl.interactive.app import (
    _EMOJI_SECOND,
    _JOINED,
    _lines,
    _text_to_fragments,
)

from .test_app_screen import (
    TYPED,
    VERIFY_1,
    _app,
    _draw,
    _hidden_line,
    _Terminal,
    _text,
    _until,
    info,
    row,
)

FLAG = "\U0001f1ef\U0001f1f5"  # 🇯🇵: J and P, two regional indicators
# The issue's names: 🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-trip-01.bin and on.
FLAGS = FLAG * 6 + "-trip-{:02}.bin"
# A woman technologist: 2 cells to Rich 15, 4 to prompt_toolkit's own count.
TECHNOLOGIST = "\U0001f469‍\U0001f4bb"
# A control character: no cell to Rich, 2 to prompt_toolkit, which shows ^A.
CONTROL = "\x01"


def _cells(text: str) -> int:
    """The cells prompt_toolkit's window gives ``text``."""
    return sum(Char(char).width for char in text)


def _written(style: str, text: str) -> str:
    """A fragment's text as the screen writes it: with what a ZWJ joins to its
    emoji, which prompt_toolkit's window does not count, carried in its class
    (#169)."""
    for part in style.split():
        if part.startswith(_JOINED):
            codes = part[len(_JOINED) :].split("-")
            text += "".join(chr(int(code, 16)) for code in codes)
    return text


def _until_blank(drawn: list[str]) -> list[str]:
    """``drawn`` without the blank lines at its end."""
    while drawn and not drawn[-1]:
        drawn = drawn[:-1]
    return drawn


class TestAFlagInAName:
    """Line 1: 22 downloads named 🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-trip-NN.bin, 80x24, after
    verify 1 then info 2. info 2 ended at ``Status: completed``, its last 3
    lines below the window; at the issue's base, all of it."""

    @pytest.fixture
    async def flags(self):
        return await _app(22, "verify 1", "info 2", name=FLAGS)

    # 40 lines hold every row, each one line since a flag counts 2 cells
    # (#157), so no hidden-rows line shows. At 20, the list keeps 5 rows and
    # verify 1's answer gives way to them (#174).
    @pytest.mark.parametrize(
        ("rows", "hidden", "verified"), [(24, 1, True), (20, 1, False), (40, 0, True)]
    )
    async def test_the_whole_newest_answer_shows(
        self, flags, rows: int, hidden: int, verified: bool
    ) -> None:
        drawn = _draw(flags, 80, rows)

        assert drawn[-1] == TYPED
        # A row taken out can leave a blank line above the input line.
        assert _until_blank(drawn[:-1])[-7:] == info(2, FLAGS)
        assert (VERIFY_1[-1] in drawn) == verified
        assert "Downloads: 22" in drawn
        # The newest row shows whole, on as many lines as it takes.
        assert row(22, FLAGS) in "".join(drawn)
        assert len(_hidden_line(drawn)) == hidden

    async def test_each_line_counted_is_one_line_of_the_window(self, flags) -> None:
        """The window wraps none of the lines the output area counts: drawn
        in as many lines as it counts, each shows as it was counted."""
        content = flags._render_output().content.create_content(80, 200)
        counted = [
            fragment_list_to_text(content.get_line(i)).rstrip()
            for i in range(content.line_count)
        ]

        drawn = _draw(flags, 80, len(counted) + 1)

        assert drawn == [*counted, TYPED]
        assert counted[-7:] == info(2, FLAGS)

    async def test_a_resize_of_the_running_app(self) -> None:
        """The running app, told its terminal is 80x24 (SIGWINCH) after 80x40,
        shows the whole newest answer."""
        terminal = _Terminal(80, 40)
        with (
            create_pipe_input() as pipe,
            create_app_session(input=pipe, output=terminal),
        ):
            dashboard = await _app(22, "verify 1", "info 2", name=FLAGS)
            task = asyncio.ensure_future(dashboard.run_async())

            def drawn(height: int) -> list[str]:
                screen = dashboard.app.renderer._last_screen if dashboard.app else None
                return _text(screen, 80, height) if screen else []

            try:
                await _until(lambda: drawn(40)[-1:] == [TYPED])
                terminal.resize(80, 24)
                os.kill(os.getpid(), signal.SIGWINCH)
                await _until(lambda: drawn(24)[-1:] == [TYPED])
                shown = drawn(24)
            finally:
                dashboard._request_exit(None)
                await asyncio.wait_for(task, 5.0)

        assert shown[-1] == TYPED
        assert _until_blank(shown[:-1])[-7:] == info(2, FLAGS)


# Texts whose characters Rich and prompt_toolkit may count otherwise: flags, a
# family emoji (three joined by two zero-width joiners), a sun with an emoji
# variation selector, an accent that combines, CJK and control characters
# (prompt_toolkit shows \x01 as ^A and \x85 as <85>).
TEXTS = {
    "flags": FLAG * 30,
    "letters then flags": "a" * 70 + FLAG * 8,
    "a family": "\U0001f468‍\U0001f469‍\U0001f467 " * 12,
    "a sun": "☀️" * 50,
    "an accent": "é" * 90,
    "CJK": "日本語のファイル名" * 6,
    "control characters": "a\x01b\x85c " * 20,
}


class TestTheLinesAsTheWindowCountsThem:
    """Each line the output area lays out fits its window as prompt_toolkit
    counts the cells, with nothing lost and every style kept."""

    @pytest.mark.parametrize("width", [80, 40, 7, 4])
    @pytest.mark.parametrize("text", TEXTS.values(), ids=list(TEXTS))
    def test_each_line_fits_and_none_is_lost(self, text: str, width: int) -> None:
        console = Console()
        content = Text(text)

        lines = _lines(console, content, width)

        assert all(_cells(fragment_list_to_text(line)) <= width for line in lines)
        laid = fragment_list_to_text(_text_to_fragments(console, content, width))
        # Less the cell put after an emoji that takes one more than
        # prompt_toolkit counts, as ☀️ (#167): it is no text. With what a ZWJ
        # joins to an emoji, carried in its class (#169).
        shown = [
            _written(style, text)
            for line in lines
            for style, text, *_ in line
            if _EMOJI_SECOND not in style.split()
        ]
        assert "".join(shown) == laid.replace("\n", "")

    def test_a_line_is_split_where_the_window_wraps_it(self) -> None:
        """60 control characters: no cell to Rich, which leaves them on one
        line of 80; 120 to prompt_toolkit, whose window wraps them after 40."""
        lines = _lines(Console(), Text(CONTROL * 60), 80)

        assert list(map(fragment_list_to_text, lines)) == [CONTROL * 40, CONTROL * 20]

    def test_a_line_of_zwj_emoji_is_one_line(self) -> None:
        """30 woman technologists: 60 cells to Rich 15 and, since #169, to
        prompt_toolkit, so its window wraps none. Rich 13 counts 120 and
        wraps them after 20 itself."""
        lines = _lines(Console(), Text(TECHNOLOGIST * 30), 80)

        written = [
            "".join(_written(style, text) for style, text, *_ in line)
            for line in lines
        ]
        if cell_len(TECHNOLOGIST) == 2:
            assert written == [TECHNOLOGIST * 30]
            assert [_cells(fragment_list_to_text(line)) for line in lines] == [60]
        else:
            assert written == [TECHNOLOGIST * 20, TECHNOLOGIST * 10]

    def test_a_line_of_skin_tones_is_split_only_by_rich(self) -> None:
        """30 thumbs up with a skin tone: since #157 prompt_toolkit counts a
        skin tone as Rich does, so the window wraps no line Rich laid out: 60
        cells and one line to Rich 15, 120 cells and two lines to Rich 13."""
        console, content = Console(), Text("\U0001f44d\U0001f3fd" * 30)

        lines = _lines(console, content, 80)

        laid = fragment_list_to_text(_text_to_fragments(console, content, 80))
        assert list(map(fragment_list_to_text, lines)) == laid.splitlines()

    def test_a_line_of_flags_is_one_line(self) -> None:
        """30 flags: 60 cells to Rich and, since #157, to prompt_toolkit."""
        lines = _lines(Console(), Text(FLAG * 30), 80)

        assert list(map(fragment_list_to_text, lines)) == [FLAG * 30]

    def test_the_styles_are_kept(self) -> None:
        """A style that goes on past the split goes on on the next line."""
        console = Console()
        content = Text.from_markup(f"[green]{CONTROL * 50}[/]{CONTROL * 10}")

        lines = _lines(console, content, 80)

        def cells(fragments) -> list[tuple[str, str]]:
            return [(style, char) for style, text, *_ in fragments for char in text]

        assert [len(cells(line)) for line in lines] == [40, 20]
        whole = cells(_text_to_fragments(console, content, 80))
        assert [cell for line in lines for cell in cells(line)] == [
            cell for cell in whole if cell[1] != "\n"
        ]
        assert {style for style, _ in cells(lines[1])[:10]} == {"green"}
        assert "green" not in {style for style, _ in cells(lines[1])[10:]}


# A long URL typed: 123 cells.
LONG = "download https://example.com/" + "a" * 90 + ".bin"


def _input(dashboard, columns: int) -> str:
    """The input line, in a window ``columns`` wide."""
    return _draw(dashboard, columns, 6)[-1]


class TestTheInputLine:
    """Line 2: the input line scrolls sideways no more than its text and the
    cell after it (the cursor's, at its end) need, so a window wide enough
    shows the text from its start."""

    async def test_lis_narrowed_to_2_columns_then_widened(self) -> None:
        """The issue's: lis typed, 2 columns then 80; it showed s."""
        dashboard = await _app(0)
        dashboard.command.set_text("lis")

        assert _input(dashboard, 80) == "lis"
        # The cursor's cell after the s.
        assert _input(dashboard, 2) == "s"
        assert _input(dashboard, 80) == "lis"

    async def test_a_long_url_then_a_wider_window(self) -> None:
        dashboard = await _app(0)
        dashboard.command.set_text(LONG)

        assert _input(dashboard, 80) == LONG[-79:]
        assert _input(dashboard, 120) == LONG[4:]
        assert _input(dashboard, 200) == LONG

    async def test_a_short_command_after_a_long_one(self) -> None:
        """A short command from the history after a long one scrolled: it
        showed from its 4th character, nothing of lis."""
        dashboard = await _app(0)
        dashboard.command.set_text(LONG)
        _input(dashboard, 80)

        dashboard.command.set_text("lis")

        assert _input(dashboard, 80) == "lis"

    async def test_the_cursor_moved_in_a_text_wider_than_the_window(self) -> None:
        """Where the text is wider than the window, the scroll stays while the
        cursor shows, as prompt_toolkit keeps it."""
        dashboard = await _app(0)
        text = "".join(str(i % 10) for i in range(100))
        dashboard.command.set_text(text)
        assert _input(dashboard, 40) == text[61:]

        dashboard.command.move_to(85)

        assert _input(dashboard, 40) == text[61:]
        dashboard.command.move_to(30)
        assert _input(dashboard, 40) == text[30:70]

    async def test_a_resize_of_the_running_app(self) -> None:
        """The issue's way to see it, in the running app: lis typed, its
        terminal 2 columns, then 80 (SIGWINCH each time)."""
        terminal = _Terminal(80, 24)
        with (
            create_pipe_input() as pipe,
            create_app_session(input=pipe, output=terminal),
        ):
            dashboard = await _app(0)
            dashboard.command.set_text("")
            task = asyncio.ensure_future(dashboard.run_async())

            def typed(columns: int) -> str:
                screen = dashboard.app.renderer._last_screen if dashboard.app else None
                return _text(screen, columns, 24)[-1] if screen else ""

            try:
                await _until(lambda: dashboard.app and dashboard.app.is_running)
                pipe.send_text("lis")
                await _until(lambda: typed(80) == "lis")
                for columns, shown in [(2, "s"), (80, "lis")]:
                    terminal.resize(columns, 24)
                    os.kill(os.getpid(), signal.SIGWINCH)
                    await _until(lambda c=columns, s=shown: typed(c) == s)
            finally:
                dashboard._request_exit(None)
                await asyncio.wait_for(task, 5.0)
