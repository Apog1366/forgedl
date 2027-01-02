"""Single terminal owner: prompt_toolkit application + Rich rendering.

This module contains :class:`InteractiveDashboard`, the **coordinated terminal
UI layer** that ``forgedl`` opens when run with no arguments. It enforces the
single ownership contract:

* **One input owner.** A single prompt_toolkit :class:`Application` is the only
  thing that reads stdin and edits the command line. All input handling lives
  in ``KeyBindings`` and delegates editing to a prompt_toolkit ``Buffer``.
  There is no competing ``select``/``os.read`` loop.
* **One rendering owner.** The only thing that draws to the screen is a single
  ``DynamicContainer`` of Rich segments. All refreshes go through one
  ``invalidate()`` call. There is no competing Rich ``Live`` renderer.
* **Rendering is non-blocking.** The render path only turns the current
  immutable :class:`~forgedl.interactive.app_state.AppSnapshot` into Rich
  segments; it never touches the network or the DB.

The architecture (input reliability comes from prompt_toolkit, not hand-rolled
parsing):

    stdin  ->  prompt_toolkit Buffer (input owner, bracketed paste)
            -> KeyBindings  ---->  CommandInterface (parse / history / feedback)
            -> invalidate()  ---->  DynamicContainer (Rich segments, render owner)
            ->  terminal

* **One loop.** The app, its service I/O and its commands run on one asyncio
  loop, prompt_toolkit's. The producer's stream task reads the service and
  changes the app's state there; each command the user sends is a task of its
  own, so Enter returns at once and a slow or hung request blocks neither
  input nor redraw, even for ``LIST_DOWNLOADS``. The app starts no thread.
"""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from functools import cache, cached_property, partial
from itertools import accumulate
from pathlib import Path

import prompt_toolkit.utils
from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import (
    StyleAndTextTuples,
    fragment_list_to_text,
    split_lines,
)
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout.containers import (
    ConditionalContainer,
    DynamicContainer,
    HSplit,
    Window,
)
from prompt_toolkit.layout.controls import BufferControl, UIContent, UIControl
from prompt_toolkit.layout.layout import Layout
from prompt_toolkit.layout.processors import (
    Processor,
    Transformation,
    TransformationInput,
)
from prompt_toolkit.layout.screen import Char, Screen, WritePosition
from prompt_toolkit.layout.utils import explode_text_fragments
from prompt_toolkit.utils import get_cwidth
from rich.cells import cell_len, set_cell_size
from rich.console import Console
from rich.style import Style
from rich.text import Span, Text

from ..api import (
    FLUSHABLE_STATUSES,
    AsyncEventStream,
    DownloadInfo,
    DownloadNotFound,
    FolderGone,
    ServiceError,
    ServiceRefused,
    UnexpectedReply,
    Verification,
    absolute_path,
    get_lifecycle,
)
from ..markup import escape
from ..models import DownloadStatus
from ..utils import format_time, read_url_file
from .app_state import AppSnapshot, AppState, DownloadView
from .command_interface import (
    ALIASES,
    COMMANDS,
    CommandExecutorProtocol,
    CommandInterface,
    ParsedCommand,
    is_file_input,
)
from .producer import ServiceProducer

logger = logging.getLogger(__name__)

# The cells of a download row's progress bar, filled and blank together.
PROGRESS_BAR_WIDTH = 20
# The most cells a download row's file name takes; a longer one is cut. The
# name column is as wide as the longest name shown, up to this, and a shorter
# name is padded to it, so every row's status, bar and percentage start at the
# same column (#117) and short names leave room for the speed (#121).
FILENAME_WIDTH = 30
# The cells of a download row but its name and speed: "  #", the id in 4 cells
# and a space before the name; a space, the status in 11 cells, a space, the
# bar, a space and the percentage ("100.0%") after it. An id of more than 4
# digits takes a cell more for each.
ROW_WIDTH = 3 + 4 + 1 + 1 + 11 + 1 + PROGRESS_BAR_WIDTH + 1 + 6
# The most cells a running download's speed takes, with the space before it:
# below 1 PB/s, its number has at most 4 digits before the point.
SPEED_WIDTH = len(" 1023.9 KB/s")
# The fewest cells the name column gives way to in a narrow window (#157): a
# name cut shorter tells too little. In a window too narrow for a row with a
# name this long and a speed, the speed goes on the next line.
FILENAME_MIN_WIDTH = 10

# ---------------------------------------------------------------------------
# Rich segment helpers
# ---------------------------------------------------------------------------
def _text_rich(text: str, style: str | None = None) -> Text:
    if not text:
        return Text()
    return Text(text, style=style)


def _styled(value: str, style: str) -> str:
    """``value`` in ``style``, as markup that prints it as written (#48).

    The value goes through :func:`escape` (``rich.markup.escape``). Rich reads
    the backslashes before a tag as escapes, two for each one it shows, so the
    backslashes at the value's end, before the closing tag, are doubled: the
    tag stays a tag. ``rich.markup.escape`` alone does not do it on every
    version: 13.0's doubles none, later ones only a single one.
    """
    escaped = escape(value)
    body = escaped.rstrip("\\")
    ending = "\\" * (2 * (len(escaped) - len(body)))
    return f"[{style}]{body}{ending}[/]"


# ---------------------------------------------------------------------------
# Rich -> prompt_toolkit rendering bridge
# ---------------------------------------------------------------------------
# prompt_toolkit has no native Rich integration. We render Rich renderables to
# segment lists via ``Console.render``, convert each segment to a
# ``(style_str, text)`` fragment, and show those in a ``_ScreenControl``
# inside a ``Window``. The ``DynamicContainer`` recreates the window on every
# invalidate so the rendered output always reflects the latest snapshot.


def _text_to_fragments(
    console: Console, content: Text, width: int
) -> list[tuple[str, str]]:
    """Convert a Rich ``Text`` to prompt_toolkit formatted-text fragments,
    its lines wrapped at ``width`` cells."""
    fragments: list[tuple[str, str]] = []
    for segment in console.render(content, console.options.update_width(width)):
        fragments.append((_fragment_style(segment.style), segment.text))
    return fragments


def _lines(console: Console, content: Text, width: int) -> list[StyleAndTextTuples]:
    """``content`` laid out at ``width`` cells, as the lines it takes on the
    screen. Each flag's second regional indicator is marked first
    (:func:`_marked`), so a line a word was folded in a flag of shows its run
    of flags as the text pairs it. An emoji of 1 cell with a skin tone, as
    ☝🏽, or with VS16, as ❤️, takes 2 cells, as tmux 3.4 draws it
    (:func:`_widened`, :func:`_padded`); a letter a ZWJ joins on after a
    virama, as in क्‍ष, takes none, also with Rich 13 (:func:`_stood_in`)."""
    content, joiners = _stood_in(_marked(_widened_text(content)))
    fragments = _text_to_fragments(console, content, width)
    if joiners:
        chars = iter(joiners)
        fragments = [
            (style, re.sub(_ZWJ, lambda _: next(chars), text))
            for style, text in fragments
        ]
    lines = list(split_lines(fragments))
    # Rich ends the text with a newline, after which no text is shown.
    if lines and not fragment_list_to_text(lines[-1]):
        lines.pop()
    return [part for line in lines for part in _wrapped(_padded(line), width)]


@cache
def _cells(char: str) -> int:
    """The cells prompt_toolkit's window gives ``char``: a control character
    shows as ``^A`` or ``<85>`` (:class:`Char`)."""
    return Char(char).width


def _wrapped(line: StyleAndTextTuples, width: int) -> list[StyleAndTextTuples]:
    """``line`` as the lines a window ``width`` cells wide shows it in.

    Rich and prompt_toolkit may count a text's cells otherwise: Rich counts a
    control character as no cell, prompt_toolkit shows \\x01 as ^A, 2 cells,
    and a woman technologist (👩‍💻, a woman and a laptop joined by a
    zero-width joiner) was 2 cells to Rich 15, 4 to prompt_toolkit, until
    #169. A line Rich laid out at ``width`` can then be wider than the
    window, which wraps it before the character that does not fit (#141).
    Split here as the window wraps it, each line the window shows is counted,
    so the newest answer's end is not pushed below the window: a name with
    flags did, when prompt_toolkit counted a flag as 4 cells (#154).
    """
    lines: list[StyleAndTextTuples] = [[]]
    x = 0
    for style, text, *_ in line:
        start = 0
        for i, char in enumerate(text):
            cells = _cells(char)
            if x + cells > width and x:
                if i > start:
                    lines[-1].append((style, text[start:i]))
                lines.append([])
                start, x = i, 0
            x += cells
        if start < len(text):
            lines[-1].append((style, text[start:]))
    return lines


# ---------------------------------------------------------------------------
# Flags (#157)
# ---------------------------------------------------------------------------
# A flag (🇯🇵) is two regional indicators. Rich, Unicode (East Asian Width N)
# and the C library's wcwidth count each as 1 cell, a flag as 2;
# prompt_toolkit, through the wcwidth package, counted each as 2. Its screen
# diff writes only the cells that changed and moves the cursor to them by the
# cells it counts, so past a flag the terminal's cursor was elsewhere: with 22
# downloads named 🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-trip-NN.bin, a row's new number went into a
# bar and its old name stayed. So prompt_toolkit now counts a flag as Rich
# does, and each cell past a flag is written at its own column.
#
# Terminals do not agree either. tmux 3.4 joins a regional indicator written
# with the cursor right after a character of them into that character,
# whatever moved the cursor there, while it holds fewer than 5: 1 to 6 flags
# written in a row take 2, 2, 4, 4, 4 and 6 cells, and a flag written beside
# one prompt_toolkit did not write again went into its cells. Once help moved
# row #3 to row #2's line, 🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-b.bin read 🇯🇵🇯🇵  🇯🇵🇫🇷🇯🇵🇯🇵  🇯🇵-b.bin,
# 🇫🇷 left from mid-🇯🇵🇫🇷-a.bin. So a run of flags is written whole, from its
# last flag to its first (_anchor_flags): none is written beside another.
#
# A skin tone (🏽, an emoji modifier) after an emoji makes one character of
# them, 👍🏽. Rich 15 counts a skin tone as no cell, prompt_toolkit as 2, so a
# 👍🏽 was 4 cells to prompt_toolkit, 2 to Rich and tmux 3.4: with a running
# download named 👍🏽👍🏽👍🏽-ok-long-name.bin at 80x24, its row's speed went
# alone on the next line, and its new text went 2 cells off per 👍🏽. So
# prompt_toolkit counts a skin tone as Rich does too (Rich 13 counts 2), and
# each cell past one is written at its own column, as past a flag.
#
# prompt_toolkit's window puts a character of no cell, as such a skin tone, in
# a cell of its own before it merges it into the cell before, and the next
# character is written over that cell. After a line's last character nothing
# is: with info of a download named end👍🏽, its Destination read
# .../end👍🏽🏽, the skin tone drawn again and joined to its emoji by tmux 3.4.
# So that cell is emptied (_drop_strays).
#
# An emoji that takes a skin tone and that Unicode, Rich and prompt_toolkit
# count as 1 cell, as ☝, is drawn in 2 by tmux 3.4, also with its skin tone.
# Written at its counted column, the cell after ☝🏽 erased it: a slow
# download named ☝🏽-up-long-name-for-row.bin read ' -up-long-name-for-…'. So
# such an emoji with a skin tone takes 2 cells: to Rich with a variation
# selector 16 (VS16) after the emoji, which Rich 15 counts as a cell more
# (_widened), and to prompt_toolkit with a cell after it, which the screen
# joins to it (_padded, _join_seconds). Rich 13 counts a skin tone as 2 cells
# of its own; it is written with its emoji, as one character of the screen.
#
# A ZWJ (zero-width joiner) joins emoji into one: 🏋🏽‍♀️ is 🏋🏽, a ZWJ and ♀️.
# Rich 15 counts it as 2 cells, and tmux 3.4 draws it in 2: it puts the
# character after a ZWJ into the one before, whatever moved the cursor there.
# So such an emoji is not widened, and its characters are one character of
# the screen (_join_seconds): with a cell after 🏋🏽, the row of a download
# named 🏋🏽‍♀️-mine.bin had its columns 1 right of the others, and ♀️ written
# apart went into the second cell of 🏋🏽.
#
# Joined to an emoji of 2 cells, or on one, a ZWJ sequence is 2 cells to Rich 15
# and tmux 3.4 too, but prompt_toolkit counted each of its emoji: 👨‍💻 took 4
# cells, 🏳️‍🌈 and ❤️‍🔥 3, a family of three 6, and the screen diff wrote its
# row's new digits 1 to 4 cells off (#169). So what its first ZWJ joins on is
# not given to prompt_toolkit's window to count: it is carried in a class of the
# cell before (_written_with), which the screen joins to that cell
# (_join_seconds), and the emoji takes the cells Rich counts, with a cell after
# it where its first emoji is 1 cell, as 🏳️ is (_emoji).
#
# A ZWJ joins letters too: in Indic text it follows a virama, a sign of no cell,
# as in क्‍ष, ශ්‍රී and ന്‍. Rich 15 counts क्‍ष as 1 cell, and tmux 3.4 draws it
# in 1, but what the ZWJ joins on was carried in a class of the virama's cell,
# which prompt_toolkit merges into the cell before it, and the class was lost: a
# download kept as क्‍ष-hindi.bin read क्-hindi.bin (#171). So a character takes
# each character of no cell after it (_characters), and the class goes on क.
# tmux 3.4 joins no printable ASCII character after a ZWJ, as it writes one
# through a path of its own: ന്‍x is 2 cells there, 1 to Rich 15, and carried in
# the class of ന's cell the x went under the cell after it. So a ZWJ joins no
# such character to a character of the screen (_EMOJI), and the names are
# measured and cut by the cells tmux 3.4 draws them in (_cell_len).
# Rich 13 counts what a ZWJ joins on after a virama, so there क्‍ष took 2 cells,
# and tmux 3.4 left the second blank: क्‍ष -hindi.bin (#180). _cell_len counts it
# as Rich 15 does.
#
# A character of 1 cell with VS16 after it, as ❤️ or ♀️, is 2 cells to Rich 15
# and tmux 3.4, 1 to prompt_toolkit. In a line with a flag or a skin tone, the
# cell after it, written at its counted column, went into its second cell:
# a download named 👍🏽❤️love.bin read 👍🏽❤️ ove.bin. So it takes a cell after it
# too (_emoji), as ☝🏽 does. Rich 13 counts VS16 as no cell: there ❤️ takes 1.
#
# A spacing mark, as the vowel signs ा ि ी (Hindi) and ා (Sinhala), is 1 cell to
# the C library and tmux 3.4, none to Rich 15 and prompt_toolkit; Rich 13 counts
# it as the C library does. So नाम was 3 cells to tmux 3.4 and 2 to the app: the
# row of a download named नाम-हिंदी.bin had its columns 3 cells right of a plain
# row's, and the screen diff wrote its new digits 3 cells off (#171). So a
# letter with a spacing mark takes the cells tmux 3.4 draws it in (_cell_len):
# the names are measured and cut so (_name_column, _fit), and a cell is put
# after it for each of its marks, which the screen joins to it (_emoji).
#
# A run of regional indicators pairs into flags from its start in the text,
# and a line's edge may cut it between a flag's two: where a word too long
# for a line is folded, or where the input line's sideways scroll hides the
# first. Paired from the line's start, every flag after the cut paired
# wrong: with info of 🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-b.bin at 18 columns, its Destination's
# next line read 🇵🇯🇵🇯 -b.bin. So each flag's second regional indicator is
# marked in the text (_marked, _MarkSeconds), and one that starts a line's
# run is written as a blank cell, the run paired from the next: tmux 3.4
# draws one alone in 2 cells, over the flag after it.

# The 26 regional indicators, A to Z.
_REGIONAL_INDICATORS = frozenset(map(chr, range(0x1F1E6, 0x1F200)))

# The 5 skin tones, light to dark: 🏻 🏼 🏽 🏾 🏿.
_SKIN_TONES = frozenset(map(chr, range(0x1F3FB, 0x1F400)))

# The class of a flag's second regional indicator on the screen, and the mark
# Rich keeps on it from the text to its segment.
_SECOND = "class:flag-second"
_SECOND_MARK = "flag-second"
_SECOND_STYLE = Style.from_meta({_SECOND_MARK: True})

# The emoji that take a skin tone (Unicode's emoji modifier bases) and that
# Unicode, Rich and prompt_toolkit count as 1 cell: ☝ ⛹ ✌ ✍ 🏋 🏌 🕴 🕵 🖐.
# tmux 3.4 draws each in 2.
_NARROW_BASES = frozenset(
    "\U0000261d\U000026f9\U0000270c\U0000270d"
    "\U0001f3cb\U0001f3cc\U0001f574\U0001f575\U0001f590"
)
# Variation selector 16: the character before it shows as an emoji.
_VS16 = "\N{VARIATION SELECTOR-16}"
# Zero-width joiner: joins the emoji on either side of it into one.
_ZWJ = "\N{ZERO WIDTH JOINER}"
# The keycap mark: a digit, # or * with VS16 before it is a keycap, as 1️⃣.
_KEYCAP = "\N{COMBINING ENCLOSING KEYCAP}"
_BASE = "[" + "".join(sorted(_NARROW_BASES)) + "]"
_TONE = "[" + "".join(sorted(_SKIN_TONES)) + "]"
# One of them right before a skin tone that no ZWJ joins more to; one with
# VS16 between, as widened.
_TONED_BASE = re.compile(f"{_BASE}(?={_TONE}(?!{_ZWJ}))")
_WIDENED = re.compile(f"({_BASE}){_VS16}({_TONE})")
# What tmux 3.4 joins after a ZWJ: any character but a printable ASCII one.
_JOINS = "[^ -~]"
# An emoji with what goes with it: each VS16, skin tone and keycap mark after
# it, and each character a ZWJ joins to it, with theirs. Ended at its VS16, a
# keycap's mark went into the cell put after it, which held nothing (#169). A
# character of the screen takes each character of no cell after it as well
# (_characters).
_EMOJI = re.compile(f".(?:{_VS16}|{_TONE}|{_KEYCAP}|{_ZWJ}{_JOINS})*", re.S)
# A ZWJ and the printable ASCII character after it, which tmux 3.4 does not
# join to the character before (_cell_len).
_UNJOINED = re.compile(f"{_ZWJ}([ -~])")
# A ZWJ with a character before it, and the one it joins on; and the combining
# class Unicode gives each virama (्, ්).
_JOINED_ON = re.compile(f"(?<=.){_ZWJ}({_JOINS})", re.S)
_VIRAMA = 9
# The class of the cell after an emoji that takes a cell more than
# prompt_toolkit counts (_emoji), which is its second cell.
_EMOJI_SECOND = "class:emoji-second"
# The start of the class that carries what a ZWJ joins to the emoji of the cell
# it is in, which prompt_toolkit did not count (_written_with): the code points'
# numbers in hexadecimal, as class:emoji-joined-200d-1f4bb for 👨‍💻's.
_JOINED = "class:emoji-joined-"


@cache
def _vs16_widens(base: str) -> bool:
    """Whether Rich counts ``base`` with VS16 after it as a cell more: Rich 15
    does, Rich 13 does not."""
    return cell_len(base + _VS16) > cell_len(base)


def _widened(text: str) -> str:
    """``text`` with VS16 between each emoji of :data:`_NARROW_BASES` and the
    skin tone right after it, where Rich then counts the two as 2 cells, as
    tmux 3.4 draws them; Rich 15 counts ☝🏽 as 1. Rich 13, which counts a
    skin tone as 2 cells, does not count VS16: there the text is kept. So is
    an emoji a ZWJ goes on from, as 🏋🏽‍♀️, which Rich 15 counts as 2."""
    return _TONED_BASE.sub(
        lambda found: found[0] + _VS16 if _vs16_widens(found[0]) else found[0], text
    )


@cache
def _spacing(char: str) -> int:
    """The cells the C library and tmux 3.4 give ``char`` if it is a spacing
    mark, as the vowel signs ा and ා: 1, or 2 for a wide one; else 0."""
    if unicodedata.category(char) != "Mc":
        return 0
    return 2 if unicodedata.east_asian_width(char) in "WF" else 1


def _cell_len(text: str) -> int:
    """The cells tmux 3.4 draws ``text`` in, as the app lays it out: those Rich
    counts in it, widened (:func:`_widened`); those of each printable ASCII
    character after a ZWJ, which tmux 3.4 does not join to the character
    before and Rich 15 counts as joined (:data:`_UNJOINED`); and those of each
    spacing mark that Rich counts as fewer (:func:`_spacing`): Rich 15 counts
    none, Rich 13 as the C library does. Less those Rich 13 counts in a
    character a ZWJ joins on after a virama, as the ष of क्‍ष, which tmux 3.4
    draws in the cell before and Rich 15 counts as none (#180)."""
    cells = cell_len(_widened(text))
    if text.isascii():
        return cells
    unjoined = _UNJOINED.findall(text)
    cells += sum(cell_len(char) - cell_len(_ZWJ + char) for char in unjoined)
    cells -= sum(cell_len(text[i]) for i in _overcounted(text))
    marks = [char for char in text if _spacing(char)]
    return cells + sum(max(0, _spacing(char) - cell_len(char)) for char in marks)


def _overcounted(text: str) -> list[int]:
    """The places in ``text`` of each character a ZWJ joins on after a virama,
    as the ष of क्‍ष, that Rich counts cells for: Rich 13 does, Rich 15 does
    not, as tmux 3.4 draws it in the cell before (#180)."""
    return [
        found.start(1)
        for found in _JOINED_ON.finditer(text)
        if unicodedata.combining(text[found.start() - 1]) == _VIRAMA
        and not _spacing(found[1])
        and cell_len(found[0])
    ]


def _stood_in(content: Text) -> tuple[Text, str]:
    """``content`` for Rich to lay out, with a ZWJ, which every Rich counts as
    no cell, in the place of each character it counts and the screen does not
    (:func:`_overcounted`), so Rich folds a line where the cells it is drawn
    in end (#182); and what each ZWJ of the text laid out stands for, in
    order: such a character, or the ZWJ itself. With none, ``content`` as it
    is and no text."""
    text = content.plain
    places = _overcounted(text)
    if not places:
        return content, ""
    chars = list(text)
    for i in places:
        chars[i] = _ZWJ
    laid = content.blank_copy("".join(chars))
    laid.spans = list(content.spans)
    joiners = "".join(
        char for char, shown in zip(text, chars, strict=True) if shown == _ZWJ
    )
    return laid, joiners


def _widened_text(content: Text) -> Text:
    """``content`` widened as :func:`_widened` widens its text, with its
    styles: a VS16 is in each style of both characters around it."""
    places = [
        found.end()
        for found in _TONED_BASE.finditer(content.plain)
        if _vs16_widens(found[0])
    ]
    if not places:
        return content
    widened = content.blank_copy(_widened(content.plain))
    widened.spans = [
        Span(
            start + bisect_right(places, start), end + bisect_left(places, end), style
        )
        for start, end, style in content.spans
    ]
    return widened


@dataclass(frozen=True)
class _Emoji:
    """An emoji in a text that Rich counts in other cells than prompt_toolkit
    (:func:`_emoji`): from ``start`` to ``end`` in the text. What is from
    ``joined`` on (its first ZWJ, else its end) is written with it and not
    counted; ``pads`` cells are put after it, its second cell."""

    start: int
    joined: int
    end: int
    pads: int


def _characters(text: str) -> Iterator[tuple[int, int]]:
    """Where each character of ``text`` starts and ends as the screen shows it:
    an emoji with what goes with it (:data:`_EMOJI`), and each character of no
    cell after it (:func:`_cells`), as a virama (्) or an accent that combines,
    which prompt_toolkit's window merges into its cell, with what a ZWJ after
    it joins on: क्‍ष is one (#171)."""
    start = 0
    while start < len(text):
        end = _EMOJI.match(text, start).end()
        while end < len(text) and not _cells(text[end]):
            end = _EMOJI.match(text, end).end()
        yield start, end
        start = end


def _emoji(text: str) -> list[_Emoji]:
    """Each emoji in ``text`` that Rich counts, widened as :func:`_widened`
    widens it, in other cells than prompt_toolkit, and how it takes the cells
    Rich counts (:func:`_cell_len`). The text may be widened already.

    * ☝🏽 is 2 cells to Rich 15, 1 to prompt_toolkit, and so is ❤️, a
      character of 1 cell with VS16: a cell is put after it.
    * 👨‍💻 is 2 cells to Rich 15, 4 to prompt_toolkit, which counts each emoji
      a ZWJ joins (🏳️‍🌈 and ❤️‍🔥 3, a family of three 6): what its first ZWJ
      joins on is not counted, and a cell is put after it where its first
      emoji is 1 cell, as 🏳️. So with क्‍ष, 1 cell to Rich 15 and tmux 3.4,
      2 to Rich 13 and prompt_toolkit: what its ZWJ joins on, ‍ष, is not counted.
    * A letter with a spacing mark, as ना, is counted as the cells tmux 3.4
      draws it in, 2 (:func:`_cell_len`), and prompt_toolkit counts 1: a cell
      is put after it for each of its marks.

    An emoji a ZWJ joins others to that both count alike, as 🏋🏽‍♀️, 2 cells,
    is not one: the screen joins its characters (:func:`_join_seconds`).
    """
    if text.isascii() or (
        _VS16 not in text
        and _ZWJ not in text
        and not _TONED_BASE.search(text)
        and not any(map(_spacing, text))
    ):
        return []
    found = []
    for start, end in _characters(text):
        emoji = text[start:end]
        rich = _cell_len(emoji)
        counted = sum(map(_cells, emoji))
        if len(emoji) == 1 or rich == counted:
            continue
        joined = end
        if rich < counted and _ZWJ in emoji:
            joined = start + emoji.index(_ZWJ)
            counted = sum(map(_cells, text[start:joined]))
        pads = max(0, rich - counted)
        if pads or joined < end:
            found.append(_Emoji(start, joined, end, pads))
    return found


def _joined_class(joined: str) -> str:
    """The class that carries ``joined``, what a ZWJ joins to an emoji, in the
    cell of the emoji (:data:`_JOINED`)."""
    return _JOINED + "-".join(f"{ord(char):x}" for char in joined)


def _carrier(text: str) -> int:
    """Where in ``text``, an emoji up to its first ZWJ, is the character whose
    cell carries what the ZWJ joins on: its last of a cell or more, so what is
    joined is written right after it and the characters of no cell merged into
    its cell, as after the virama of क्."""
    return max((i for i, char in enumerate(text) if _cells(char)), default=0)


def _written_with(style: str, text: str, joined: str) -> StyleAndTextTuples:
    """``text``, an emoji up to its first ZWJ, in ``style``, with ``joined``,
    what that ZWJ joins on, carried in the class of its cell (:func:`_carrier`,
    :func:`_joined_class`): prompt_toolkit's window does not count it, and the
    screen writes it in that cell (:func:`_join_seconds`)."""
    if not joined:
        return [(style, text)]
    i = _carrier(text)
    written = [(style, text[:i])] if i else []
    return [*written, (f"{style} {_joined_class(joined)}", text[i:])]


def _padded(line: StyleAndTextTuples) -> StyleAndTextTuples:
    """``line`` with each emoji that Rich counts in other cells than
    prompt_toolkit (:func:`_emoji`) in the cells Rich counts: what its first
    ZWJ joins on carried in the class of its cell (:func:`_written_with`), and
    a cell after it for each cell Rich counts more, its second cell, of the
    class :data:`_EMOJI_SECOND`, which the screen joins to it
    (:func:`_join_seconds`); a letter with a spacing mark, as ना, likewise. A
    VS16 :func:`_widened` put in is dropped, so a terminal is sent ☝🏽 as
    Unicode writes it."""
    places = [_emoji(text) for _, text, *_ in line]
    if not any(places):
        return line
    padded: StyleAndTextTuples = []
    for (style, text, *_), emoji in zip(line, places, strict=True):
        start = 0
        for found in emoji:
            head = _WIDENED.sub(r"\1\2", text[found.start : found.joined])
            shown = _written_with(style, head, text[found.joined : found.end])
            before = text[start : found.start]
            if shown[0][0] == style:
                shown[0] = (style, before + shown[0][1])
            elif before:
                shown.insert(0, (style, before))
            padded += shown
            padded += [(f"{style} {_EMOJI_SECOND}", " ")] * found.pads
            start = found.end
        padded.append((style, text[start:]))
    return padded


def _count_as_rich_does() -> None:
    """Make prompt_toolkit count a regional indicator as 1 cell, a flag as 2,
    and a skin tone as Rich does: as none since Rich 15, so 👍🏽 is 2.

    prompt_toolkit keeps each character's cells in one table, which its
    windows lay text out by and its screen diff moves the cursor by
    (``get_cwidth``); a character it has not counted yet is counted by the
    wcwidth package. The regional indicators and skin tones are put in it, as
    Rich counts them. A character of no cell is merged into the one before
    it, as a skin tone goes with its emoji. Rich 13 counts a skin tone as 2
    cells, as the wcwidth package does, which then stays.

    The table is not part of prompt_toolkit's API: in a release without it,
    or with one that cannot be updated so, nothing is changed, and a flag or
    a skin tone takes the cells prompt_toolkit counts. Each cell past it is
    still written at its own column (:func:`_anchor_flags`, which counts as
    prompt_toolkit does).
    """
    table = getattr(prompt_toolkit.utils, "_CHAR_SIZES_CACHE", None)
    update = getattr(table, "update", None)
    if callable(update):
        update(dict.fromkeys(_REGIONAL_INDICATORS, 1))
        update({tone: cell_len(tone) for tone in _SKIN_TONES})


# Before any window is drawn: prompt_toolkit keeps each character it drew,
# with the cells it counted then.
_count_as_rich_does()


def _seconds(chars: Iterable[str]) -> Iterator[int]:
    """The places among ``chars`` of each flag's second regional indicator: a
    run of them pairs into flags from its start."""
    run = 0
    for i, char in enumerate(chars):
        run = run + 1 if char in _REGIONAL_INDICATORS else 0
        if run and not run % 2:
            yield i


def _marked(content: Text) -> Text:
    """``content`` with each flag's second regional indicator marked: Rich
    keeps the mark on its segment, which takes the class :data:`_SECOND`
    (:func:`_fragment_style`), wherever the text is folded."""
    seconds = list(_seconds(content.plain))
    if not seconds:
        return content
    marked = content.copy()
    for i in seconds:
        marked.stylize(_SECOND_STYLE, i, i + 1)
    return marked


def _fragment_style(style: Style | None) -> str:
    """A Rich segment's ``style`` as prompt_toolkit's style of its fragment:
    a flag's second regional indicator, marked (:func:`_marked`), takes the
    class :data:`_SECOND` too."""
    if not style:
        return ""
    name = str(style)  # without the mark: Rich writes no meta in it
    if not style.meta.get(_SECOND_MARK):
        return name
    # Rich names a style with no attribute "none", as the mark alone is.
    return _SECOND if name == "none" else f"{name} {_SECOND}"


class _MarkSeconds(Processor):
    """Marks each flag's second regional indicator in the input line's text
    with the class :data:`_SECOND`, as :func:`_marked` does in the output
    area's."""

    def apply_transformation(self, ti: TransformationInput) -> Transformation:
        fragments = explode_text_fragments(ti.fragments)
        for i in list(_seconds(text for _, text, *_ in fragments)):
            style, text, *rest = fragments[i]
            fragments[i] = (f"{style} {_SECOND}", text, *rest)
        return Transformation(fragments)


class _PadEmoji(Processor):
    """Gives each emoji in the input line's text that Rich counts in other
    cells than prompt_toolkit (:func:`_emoji`) the cells Rich counts, as
    :func:`_padded` does in the output area, so ☝🏽, ❤️ and 👨‍💻 take the 2
    cells tmux 3.4 draws them in: what its first ZWJ joins on is not in the
    line shown, but carried in the class of its cell (:func:`_written_with`),
    and a cell is put after it where Rich counts more, in its style, its
    second cell, which the screen joins to it (:func:`_join_seconds`). The
    cursor after the emoji is after that cell."""

    def apply_transformation(self, ti: TransformationInput) -> Transformation:
        fragments = explode_text_fragments(ti.fragments)
        text = "".join(text for _, text, *_ in fragments)
        emoji = _emoji(text)
        if not emoji:
            return Transformation(fragments)
        hidden: set[int] = set()
        carried: dict[int, str] = {}
        for found in emoji:
            if found.joined < found.end:
                hidden.update(range(found.joined, found.end))
                head = text[found.start : found.joined]
                joined = text[found.joined : found.end]
                carried[found.start + _carrier(head)] = _joined_class(joined)
        pads = {found.end: found for found in emoji if found.pads}
        # The line shown, where each character of the text is on it, and
        # which character of the text each of its own is: a cell put in is
        # the character after its emoji's.
        shown: StyleAndTextTuples = []
        to_shown: list[int] = []
        to_text: list[int] = []
        for i in range(len(fragments) + 1):
            if i in pads:
                style = fragments[pads[i].start][0]
                shown += [(f"{style} {_EMOJI_SECOND}", " ")] * pads[i].pads
                to_text += [i] * pads[i].pads
            to_shown.append(len(shown))
            if i < len(fragments) and i not in hidden:
                style, char, *rest = fragments[i]
                if i in carried:
                    style = f"{style} {carried[i]}"
                shown.append((style, char, *rest))
                to_text.append(i)
        to_text.append(len(fragments))
        return Transformation(
            shown,
            source_to_display=partial(_moved, to_shown),
            display_to_source=partial(_moved, to_text),
        )


def _starts(text: str) -> list[int]:
    """Where each character of ``text`` starts, an emoji with what goes with
    it one character, and a letter with each character of no cell after it,
    as क्‍ष (:func:`_characters`), and where the text ends."""
    return [start for start, _ in _characters(text)] + [len(text)]


def _left_of(text: str, i: int, count: int = 1) -> int:
    """Where the cursor at ``i`` in ``text`` goes ``count`` characters left:
    before an emoji with its skin tone, as ☝🏽, not between them (#169). A
    negative count goes right, as prompt_toolkit's own Left does (Esc - Left),
    and a count of 0 stays."""
    if count < 0:
        return _right_of(text, i, -count)
    if count == 0:
        return i
    starts = _starts(text)
    return starts[max(0, bisect_left(starts, i) - count)]


def _right_of(text: str, i: int, count: int = 1) -> int:
    """Where the cursor at ``i`` in ``text`` goes ``count`` characters right:
    after an emoji with what goes with it (#169). A negative count goes left,
    and a count of 0 stays."""
    if count < 0:
        return _left_of(text, i, -count)
    if count == 0:
        return i
    starts = _starts(text)
    return starts[min(len(starts) - 1, bisect_right(starts, i) + count - 1)]


def _delete_to(buffer: Buffer, place: int) -> None:
    """Delete the text between ``buffer``'s cursor and ``place``, on either
    side of it: with a negative count, Backspace deletes after the cursor and
    Delete before it, as prompt_toolkit's own Backspace does (#169)."""
    at = buffer.cursor_position
    if place < at:
        buffer.delete_before_cursor(at - place)
    else:
        buffer.delete(place - at)


def _moved(places: list[int], i: int) -> int:
    """Where ``i`` goes by ``places``, the place of each index from 0 on; an
    index past them goes as far past the last place."""
    last = len(places) - 1
    if i > last:
        return places[last] + i - last
    return places[i] if i >= 0 else i


def _flagged(char: Char) -> bool:
    """Whether a screen's cell holds a regional indicator (with a character
    of no cell merged into it, if any)."""
    return char.char[:1] in _REGIONAL_INDICATORS


def _second(char: Char) -> bool:
    """Whether a screen's cell holds a flag's second regional indicator: at
    the start of a run of them, its first is not on the line."""
    return _flagged(char) and _SECOND in char.style.split()


def _toned(char: Char) -> bool:
    """Whether a screen's cell holds a skin tone, as 👍🏽 does."""
    return not _SKIN_TONES.isdisjoint(char.char)


def _joined(char: Char) -> bool:
    """Whether a screen's cell holds an emoji a ZWJ joins others to, as 👨‍💻:
    a terminal may draw it in other cells than counted. tmux 3.4 draws a
    family of four (👨‍👩‍👧‍👦) in 4, its last emoji apart: one of its cells
    holds 21 bytes at most."""
    return _ZWJ in char.char


def _lone_tone(char: Char) -> bool:
    """Whether a screen's cell holds a skin tone of its own, not merged into
    the emoji before it: Rich 13 counts one as 2 cells."""
    return char.char[:1] in _SKIN_TONES


def _join_seconds(row: dict[int, Char], left: int, right: int) -> None:
    """Make each emoji in ``row``, from ``left`` to ``right``, one character
    of the screen in the cells counted, as prompt_toolkit puts a wide
    character:

    * A cell with a class that carries what a ZWJ joins to its emoji, which
      prompt_toolkit did not count (:func:`_written_with`), holds it after the
      emoji, and the class is dropped: 👨‍💻 is one character of 2 cells.
    * A cell of the class :data:`_EMOJI_SECOND` is a cell more of the
      character before it (:func:`_padded`): the second of ☝🏽, ❤️ or 🏳️‍🌈,
      which takes 2, and of a letter with a spacing mark, as ना; ကော, with 2
      marks, takes 3.
    * A cell that ends with a ZWJ, which prompt_toolkit merged into it, takes
      in the character after it, as the ZWJ joins them: 🏋🏽‍♀️ takes the cells
      of 🏋🏽 and ♀️.
    """
    for x, char in list(row.items()):
        if left <= x < right and _JOINED in char.style:
            classes = char.style.split()
            joined = next(part for part in classes if part.startswith(_JOINED))
            classes.remove(joined)
            codes = joined[len(_JOINED) :].split("-")
            text = char.char + "".join(chr(int(code, 16)) for code in codes)
            emoji = Char(text, " ".join(classes))
            emoji.width = char.width
            row[x] = emoji
    seconds = [
        x
        for x, char in row.items()
        if left < x < right and _EMOJI_SECOND in char.style.split()
    ]
    for x in sorted(seconds):
        start = x - 1
        while start > left and start in row and not row[start].width:
            start -= 1
        emoji = row.get(start)
        if emoji is not None and emoji.char.strip() and start + emoji.width == x:
            wide = Char(emoji.char, emoji.style)
            wide.width = emoji.width + 1
            row[start], row[x] = wide, Char("", emoji.style)
    for x in sorted(x for x in row if left <= x < right):
        emoji = row[x]
        while emoji.char.endswith(_ZWJ) and emoji.width:
            joined = row.get(x + emoji.width)
            if (
                x + emoji.width >= right
                or joined is None
                or not joined.char.strip()
                or _flagged(joined)
            ):
                break
            width = emoji.width + joined.width
            emoji = Char(emoji.char + joined.char, emoji.style)
            emoji.width = width
            row[x] = emoji
            for cell in range(x + 1, x + width):
                row[cell] = Char("", emoji.style)


def _anchor_flags(screen: Screen, area: WritePosition) -> None:
    """Make the terminal show the flags, skin tones and emoji a ZWJ joins of
    the lines in ``area`` of ``screen`` where prompt_toolkit counts them,
    however it draws them.

    In each line, from its first regional indicator, skin tone or ZWJ on:

    * Each cell is written after a zero-width escape that moves the cursor to
      its column (CHA), so the cursor is where prompt_toolkit counts it, also
      past a flag, a 👍🏽 or a 👨‍👩‍👧‍👦 the terminal drew in other cells than
      counted.
    * A run of regional indicators, paired into flags from its start, is
      written from its last flag to its first (:func:`_write_backwards`), so
      no flag is written beside another's regional indicators, which tmux 3.4
      would join it into. A cell with a skin tone or a ZWJ (:func:`_joined`)
      is a run of its own, taking its second cell first where it has one
      (:func:`_join_seconds`); a skin tone in a cell of its own
      (:func:`_lone_tone`) is a run with the character before it, from which
      the line's anchored cells start.
    * A run that starts with a flag's second regional indicator (:func:`_second`),
      its first cut off by the line's edge, starts at the next: that one is
      written as a blank cell, since tmux 3.4 draws a regional indicator
      alone in 2 cells, over the flag after it.

    prompt_toolkit writes a cell, and the escape before it, only when the cell
    changed. The windows here span the terminal's width from its first column:
    a cell's column on the screen is its column in the terminal.
    """
    left, right = area.xpos, area.xpos + area.width
    for y in range(area.ypos, area.ypos + area.height):
        row = screen.data_buffer[y]
        _join_seconds(row, left, right)
        flags = [
            x
            for x, char in row.items()
            if left <= x < right and (_flagged(char) or _toned(char) or _joined(char))
        ]
        if not flags:
            continue
        escapes = screen.zero_width_escapes[y]
        cells = []
        x = min(flags)
        if _lone_tone(row[x]) and x > left:
            # The character before it: one of 2 cells leaves its second empty.
            x -= 2 if x - 2 >= left and not row[x - 1].char else 1
        while x < right:
            cells.append(x)
            x += row[x].width or 1
        i = 0
        while i < len(cells):
            end = i
            char = row[cells[i]]
            if _toned(char) or _joined(char):
                end += 1
            elif (
                i + 1 < len(cells)
                and _lone_tone(row[cells[i + 1]])
                and char.char.strip()
                and not _flagged(char)
            ):
                end += 2
            elif not _second(char):
                while end < len(cells) and _flagged(row[cells[end]]):
                    end += 1
            if end == i:
                if _second(char):
                    row[cells[i]] = Char(" ", char.style)
                escapes[cells[i]] = f"\x1b[{cells[i] + 1}G" + escapes[cells[i]]
                i += 1
                continue
            after = cells[end] if end < len(cells) else None
            _write_backwards(row, escapes, cells[i:end], after)
            i = end


def _write_backwards(
    row: dict[int, Char], escapes: dict[int, str], run: list[int], after: int | None
) -> None:
    """Have prompt_toolkit write the regional indicators in the cells ``run``
    of a screen's ``row`` from the last flag to the first; a run of one cell
    with a skin tone, or of a character and a skin tone of its own, as one
    flag.

    The cells hold the flags in that order, and the escape before each flag
    moves the cursor to its own column, the first one after erasing the run's
    cells (ECH): each flag is written beside erased cells or a character that
    is not one. A flag's two regional indicators are one character of the
    screen, in their cells, as prompt_toolkit puts a wide character, so it
    writes them one after the other and a terminal joins them: written apart,
    the second one in the window's last column came after a carriage return
    and a move to that column, which prompt_toolkit writes before that column.
    Each flag keeps the cells its own took: an emoji with a skin tone joined
    to its second cell (:func:`_join_seconds`) takes 2.

    The run's cells, and the cell ``after`` it, take a style class named after
    the run's place and text, so prompt_toolkit writes all of them when one
    changed, in that order: a flag it would not write again is not left beside
    one it writes, and the escape before the cell after the run moves the
    cursor back after it. A blank cell there is given the default colour, which
    is written as no colour at all, so prompt_toolkit writes it also where it
    ends the line, as it writes no blank cell of no style there. A run that
    ends at the window's edge has no cell after it: prompt_toolkit moves the
    cursor from the edge by a carriage return.
    """
    chars = {x: row[x] for x in run}
    key = (run[0], tuple((char.char, char.style) for char in chars.values()))
    tag = f" class:flags-{hash(key) & 0xFFFFFFFFFFFFFFFF:016x}"
    end = run[-1] + (chars[run[-1]].width or 1)
    erase = f"\x1b[{run[0] + 1}G\x1b[{end - run[0]}X"
    slot = run[0]
    for flag in reversed([run[i : i + 2] for i in range(0, len(run), 2)]):
        style = chars[flag[0]].style + tag
        glyph = Char("".join(chars[x].char for x in flag), style)
        glyph.width = sum(chars[x].width for x in flag)
        row[slot] = glyph
        for x in range(slot + 1, slot + glyph.width):
            row[x] = Char("", style)
        move = f"\x1b[{flag[0] + 1}G"
        escapes[slot] = (erase if slot == run[0] else "") + move + escapes[slot]
        slot += glyph.width
    if after is not None:
        char = row[after]
        style = char.style + tag
        if char.char == " " and _plain(char.style):
            style += " fg:default"
        row[after] = Char(char.char, style)
        # As many cells as it took: ❤️ joined to its second cell takes 2.
        row[after].width = char.width


def _plain(style: str) -> bool:
    """Whether ``style`` holds only classes and prompt_toolkit's own marks
    (``[transparent]``), as a blank cell past a line's text does: a window
    gives its last line the ``last-line`` class, which has no style."""
    return all(part.startswith(("class:", "[")) for part in style.split())


def _drop_strays(screen: Screen, area: WritePosition) -> None:
    """Empty each cell in ``area`` of ``screen`` that holds a character of no
    cell alone.

    prompt_toolkit's window puts such a character in a cell of its own, then
    merges it into the cell before, where it shows; the next character is
    written over that cell. A cell nothing was written over, after a line's
    last character, held it twice: a skin tone was drawn again after its
    emoji. The cell is left as the window leaves one past a line's text.
    """
    left, right = area.xpos, area.xpos + area.width
    for y in range(area.ypos, area.ypos + area.height):
        row = screen.data_buffer[y]
        strays = [
            x
            for x, char in row.items()
            if left <= x < right and char.char and not char.width
        ]
        for x in strays:
            del row[x]


class _FlagWindow(Window):
    """A window whose flags, skin tones and emoji a ZWJ joins the terminal
    shows where prompt_toolkit counts them (:func:`_anchor_flags`), with no
    character of no cell left after a line's text (:func:`_drop_strays`)."""

    def write_to_screen(
        self, screen, mouse_handlers, write_position, parent_style, erase_bg, z_index
    ) -> None:
        super().write_to_screen(
            screen, mouse_handlers, write_position, parent_style, erase_bg, z_index
        )
        _drop_strays(screen, write_position)
        _anchor_flags(screen, write_position)


# ---------------------------------------------------------------------------
# The output area in a window too short for it (#150)
# ---------------------------------------------------------------------------
# The output area is all of the app's window but its input line and its key
# bar. Drawn from its top, it showed none of the newest downloads and no answer
# once its list was taller than the window: they went below the window's last
# line. Short of lines, its parts now give way in one order (_giving_way), so
# the newest answer's end, the selected row and the count line stay on the
# screen longest.
#
# The list and the answers scroll (#174). The rows shown are a window of the
# list that holds the selected row (_list_window), and the rows give way from
# its edges, so the selected row is the last to go; the answers shown end as
# many lines back as the Output area is scrolled. Neither changes the order.

# The rows and the answers' lines each keep so many while the other gives way
# (_giving_way, #174).
_KEPT = 5

_OUTPUT_HEADING = "[bold]Output:[/]"
# The Output heading while the Output area has the keyboard: in reverse video,
# as the command line is drawn.
_OUTPUT_HEADING_KEYS = "[bold reverse]Output:[/]"


@dataclass(frozen=True)
class _Screen:
    """The output area's parts, top to bottom: the title, the service line, a
    blank line, the download rows, the count line and, once a command
    answered, a blank line, the Output heading and the answers.

    Each part but the answers is Rich *markup*, parsed with
    :meth:`Text.from_markup` when it is laid out, so ``[green]...[/]`` is a
    style, not text. An answer was parsed when it came
    (:meth:`InteractiveDashboard._emit_feedback`) and is shown as it is.
    """

    title: str
    service: str
    # A row for each download, the oldest first, for a window so many cells
    # wide (None: one as wide as the rows' names need); with none, the line
    # that says so. The rows' name column gives way to the window's width
    # (InteractiveDashboard._download_rows, #157).
    rows: Callable[[int | None], tuple[str, ...]]
    count: str
    # The answers kept, the oldest first.
    answers: tuple[Text, ...]
    # The selected row's place among the rows; None with no download.
    selected: int | None = None
    # The first row of the list's window, or None to show its last rows.
    top: int | None = None
    # How many lines the Output area is scrolled back from its newest.
    back: int = 0
    # Whether the Output area has the keyboard.
    output_keys: bool = False

    @property
    def heading(self) -> str:
        """The Output heading, as markup."""
        return _OUTPUT_HEADING_KEYS if self.output_keys else _OUTPUT_HEADING

    def text(self) -> Text:
        """Every part as one text: the output area in a window it fits."""
        parts = [self.title, self.service, "", *self.rows(None), self.count]
        if self.answers:
            parts += ["", self.heading]
        content = Text.from_markup("\n".join(parts))
        for answer in self.answers:
            content.append("\n")
            content.append(answer)
        return content


@dataclass(frozen=True)
class _Drawn:
    """What the output area showed of the list and of the answers, for the
    keys that move by a page and the scrolls that are kept (#174)."""

    start: int  # the first row shown
    rows: int  # how many rows showed
    count: int  # the rows in all
    answers: int  # how many lines of the answers showed
    back: int  # how many lines they were scrolled back from the newest


def _hidden_rows(count: int, later: int = 0) -> str:
    """The line shown in the place of the ``count`` rows before the rows
    shown and the ``later`` ones after them, in the terminal's own text colour
    as the count line is (#175)."""
    if count and later:
        return f"{count} earlier and {later} later downloads not shown"
    hidden, when = (count, "earlier") if count or not later else (later, "later")
    downloads = "download" if hidden == 1 else "downloads"
    return f"{hidden} {when} {downloads} not shown"


def _list_window(count: int, selected: int | None, top: int | None, rows: int) -> int:
    """The first of ``rows`` rows shown of ``count``: from ``top``, or the
    last rows when it is None, moved as little as holds the ``selected`` row,
    and kept within the list. Moving down from the top of the window moves the
    selected row down it; the window scrolls once it reaches its edge, as in
    htop (#174)."""
    start = count - rows if top is None else top
    if selected is not None:
        start = min(max(start, selected - rows + 1), selected)
    return max(0, min(start, count - rows))


def _giving_order(count: int, selected: int | None, top: int | None) -> list[int]:
    """The rows' places in the order they give way, the selected row's last:
    the last ``n`` of them are the rows the list's window of ``n`` rows shows
    (:func:`_list_window`). Each window holds the next smaller one, so one row
    gives way at each step, as the oldest did when the newest rows showed."""
    order: list[int] = []
    start, end = 0, count
    for rows in range(count - 1, 0, -1):
        first = _list_window(count, selected, top, rows)
        order.append(start if first > start else end - 1)
        start, end = first, first + rows
    if count:
        order.append(start)
    return order


@dataclass(frozen=True)
class _Heights:
    """The lines each part of the output area takes at its window's width.

    A part that cannot show in the window need not be measured: a row older
    than the newest that fill it may count as one line, and the answers as the
    last lines that fill it (:class:`_ScreenControl`).
    """

    title: int
    service: int
    rows: tuple[int, ...]  # each row's, the oldest first
    hidden: int  # the hidden-rows line's
    count: int
    heading: int  # the Output heading's
    answers: int  # the answers', together

    @cached_property
    def newest_rows(self) -> tuple[int, ...]:
        """The lines the ``n`` newest rows take, at index ``n``."""
        return tuple(accumulate(reversed(self.rows), initial=0))


@dataclass(frozen=True)
class _Shown:
    """What the output area shows of each of its parts."""

    title: bool
    service: bool
    blank: bool  # the blank line under the service line
    hidden: bool  # the hidden-rows line
    rows: int  # how many of the newest rows
    count: bool
    output_blank: bool  # the blank line over the Output heading
    heading: bool  # the Output heading
    answers: int  # how many of the answers' last lines

    def lines(self, heights: _Heights) -> int:
        """The lines this takes."""
        return (
            heights.title * self.title
            + heights.service * self.service
            + self.blank
            + heights.hidden * self.hidden
            + heights.newest_rows[self.rows]
            + heights.count * self.count
            + self.output_blank
            + heights.heading * self.heading
            + self.answers
        )


def _giving_way(heights: _Heights) -> Iterator[_Shown]:
    """What the output area may show, from all of it to none of it: its parts
    give way in this order, each step once the one before is spent (#150).

    1. The rows farthest from the selected one, the hidden-rows line in their
       place, down to :data:`_KEPT` rows.
    2. The older answers, then the start of the newest answer, down to
       :data:`_KEPT` lines: its end stays.
    3. The rows, down to the selected row.
    4. The answers' lines, down to the newest answer's last.
    5. The blank lines, then the Output heading.
    6. The title, then the service line.
    7. The hidden-rows line, then the selected row, then the count line.
    8. The newest answer's last line.

    The rows and the answers each keep :data:`_KEPT` lines while the other
    gives way (#174): the list stays to move in when a long answer comes, as
    ``?``'s, and the Output area scrolls back to an answer's start. With the
    newest rows shown, the selected row is the newest. The input line and the
    key bar are not in the output area: they never give way.
    """
    answered = heights.answers > 0
    shown = _Shown(
        title=True,
        service=True,
        blank=True,
        hidden=False,
        rows=len(heights.rows),
        count=True,
        output_blank=answered,
        heading=answered,
        answers=heights.answers,
    )
    yield shown
    kept_rows = max(1, min(len(heights.rows), _KEPT))
    for rows in range(len(heights.rows) - 1, kept_rows - 1, -1):
        shown = replace(shown, hidden=True, rows=rows)
        yield shown
    kept_lines = max(1, min(heights.answers, _KEPT))
    for lines in range(heights.answers - 1, kept_lines - 1, -1):
        shown = replace(shown, answers=lines)
        yield shown
    for rows in range(shown.rows - 1, 0, -1):
        shown = replace(shown, hidden=True, rows=rows)
        yield shown
    for lines in range(shown.answers - 1, 0, -1):
        shown = replace(shown, answers=lines)
        yield shown
    for step in (
        {"blank": False},
        {"output_blank": False},
        {"heading": False},
        {"title": False},
        {"service": False},
        {"hidden": False},
        {"rows": 0},
        {"count": False},
        {"answers": 0},
    ):
        shown = replace(shown, **step)
        yield shown


def _to_edge(line: StyleAndTextTuples, width: int) -> StyleAndTextTuples:
    """``line`` with blank cells in reverse video after it to the edge of a
    window ``width`` cells wide, as the window counts its cells (_wrapped):
    the selected row's highlight is as wide as the window (#174)."""
    cells = sum(_cells(char) for _, text, *_ in line for char in text)
    return [*line, ("reverse", " " * (width - cells))] if cells < width else line


def _shown(height: int, heights: _Heights) -> _Shown:
    """What the output area shows in ``height`` lines: all of it when it fits,
    else the first of :func:`_giving_way`'s that fits."""
    return next(
        shown for shown in _giving_way(heights) if shown.lines(heights) <= height
    )


class _ScreenControl(UIControl):
    """Shows the output area's parts in its window: each laid out at the
    window's width (#141), and as many as the window's height holds, in the
    order they give way (:func:`_giving_way`, #150).

    prompt_toolkit gives the control the window's width, and Rich lays the
    text out at it, so a long line goes on the next one, a word too long for
    a line, as a path or a SHA-256, broken where it reaches the edge. Laid
    out at the console's own width (the ``COLUMNS`` variable, else the
    terminal's), a line could be wider than the window, which cut it: at 80
    columns with ``COLUMNS=200``, verify's SHA-256 lost its last 14 digits.
    A line prompt_toolkit counts wider than the window is then split where the
    window wraps it (:func:`_wrapped`, #154), so each line here is one line of
    the window. Its window writes each cell past a flag or a skin tone at its
    own column (:class:`_FlagWindow`, #157). The download rows are made for the window's
    width: their name column leaves room for a running download's speed, so
    a row takes one line (#157).

    Only what may be shown is laid out: of the rows, the last to give way
    that fill the window (:func:`_giving_order`), and of the answers, the
    last lines that do, as far back as the Output area is scrolled. Every row
    takes a line at least, so another row cannot be shown, and is counted as
    one line; an older answer cannot be shown either. Neither is laid out.

    The rows shown are the list's window that holds the selected row, and the
    answers shown end as many lines back as the Output area is scrolled
    (#174). What the window showed of each goes to ``drawn``, if given, so
    the keys that move by a page know the page.
    """

    def __init__(
        self,
        console: Console,
        screen: _Screen,
        drawn: Callable[[_Drawn], None] | None = None,
    ) -> None:
        self._console = console
        self._screen = screen
        self._report = drawn
        self._drawn: dict[tuple[int, int], list[StyleAndTextTuples]] = {}
        self._views: dict[tuple[int, int], _Drawn] = {}

    def _lines_at(self, width: int, height: int) -> list[StyleAndTextTuples]:
        """The lines shown in a window ``width`` cells wide and ``height``
        lines high."""
        height = max(height, 0)
        if (width, height) not in self._drawn:
            self._drawn[width, height] = self._draw(width, height)
        return self._drawn[width, height]

    def _draw(self, width: int, height: int) -> list[StyleAndTextTuples]:
        screen = self._screen

        def laid(markup: str) -> list[StyleAndTextTuples]:
            return _lines(self._console, Text.from_markup(markup), width)

        title = laid(screen.title)
        service = laid(screen.service)
        blank = laid("")
        count = laid(screen.count)
        heading = laid(screen.heading)
        all_rows = screen.rows(width)
        total = len(all_rows)
        order = _giving_order(total, screen.selected, screen.top)
        laid_rows = {i: laid(all_rows[i]) for i in order[max(0, total - height) :]}
        if screen.selected in laid_rows:
            # The selected row's reverse video reaches the window's edge.
            selected = laid_rows[screen.selected]
            laid_rows[screen.selected] = [_to_edge(line, width) for line in selected]
        # The answers' last lines, as many as the window holds and the lines
        # the Output area is scrolled back.
        answers: list[StyleAndTextTuples] = []
        for answer in reversed(screen.answers):
            if len(answers) >= height + screen.back:
                break
            answers[:0] = _lines(self._console, answer, width)
        heights = _Heights(
            title=len(title),
            service=len(service),
            rows=tuple(len(laid_rows[i]) if i in laid_rows else 1 for i in order),
            hidden=self._hidden_height(laid, total, screen),
            count=len(count),
            heading=len(heading),
            answers=min(len(answers), height),
        )
        shown = _shown(height, heights)
        shown_rows = sorted(order[total - shown.rows :])
        start = shown_rows[0] if shown_rows else 0
        hidden = laid(_hidden_rows(start, total - start - shown.rows))
        back = max(0, min(screen.back, len(answers) - shown.answers))
        end = len(answers) - back
        view = _Drawn(start, shown.rows, total, shown.answers, back)
        self._views[width, height] = view
        # The hidden-rows line is over the rows when earlier ones are hidden,
        # else under them.
        earlier = shown.hidden and start > 0
        parts = [
            (shown.title, title),
            (shown.service, service),
            (shown.blank, blank),
            (earlier, hidden),
            (True, [line for i in shown_rows for line in laid_rows[i]]),
            (shown.hidden and not earlier, hidden),
            (shown.count, count),
            (shown.output_blank, blank),
            (shown.heading, heading),
            (True, answers[end - shown.answers : end]),
        ]
        return [line for show, lines in parts if show for line in lines]

    @staticmethod
    def _hidden_height(laid, total: int, screen: _Screen) -> int:
        """The lines the hidden-rows line takes: its longest text among those
        the list's windows of fewer rows than ``total`` need, saying earlier
        rows are hidden, later ones or both (:func:`_hidden_rows`)."""
        kinds = set()
        for rows in range(1, total):
            start = _list_window(total, screen.selected, screen.top, rows)
            kinds.add((start > 0, start + rows < total))
        most = total - 1
        texts = [_hidden_rows(most * earlier, most * later) for earlier, later in kinds]
        return max(len(laid(text)) for text in texts or [_hidden_rows(most)])

    def preferred_height(
        self, width, max_available_height, wrap_lines, get_line_prefix
    ) -> int:
        return len(self._lines_at(width, max_available_height))

    def create_content(self, width: int, height: int) -> UIContent:
        lines = self._lines_at(width, height)
        # What the window shows, not what its preferred height measured.
        if self._report is not None:
            self._report(self._views[width, max(height, 0)])

        def line(i: int) -> StyleAndTextTuples:
            return lines[i] if 0 <= i < len(lines) else []

        # With no line, the window reads line -1: an empty line is shown.
        return UIContent(get_line=line, line_count=max(len(lines), 1))


class _InputLine(_FlagWindow):
    """The input line: the command being typed, one line, scrolled sideways
    when it is wider than the window, so the cursor shows.

    prompt_toolkit's window keeps its sideways scroll for as long as the
    cursor shows, also once the window is wider: with ``lis`` typed, a window
    narrowed to 2 columns and widened back to 80 showed ``s`` until Home was
    pressed (#154). It now scrolls no more than the text and the cell after
    it, the cursor's at its end, need past the window's width: a window wide
    enough shows the text from its start, and a wider one more of a long text.

    A flag in it shows where prompt_toolkit counts it, as in the output area
    (#157): its two flags written one after the other, tmux 3.4 drew both in
    2 cells, so ``download http://127.0.0.1:PORT/f/🇯🇵🇫🇷-in.bin`` at 30
    columns, after Home then End, read ``...-in.bin89``, 2 old cells past the
    text, and the cursor was 2 cells after its end. Its flags are anchored
    once it is drawn, at the columns its scroll leaves them in. Each flag's
    second regional indicator is marked in its text (:class:`_MarkSeconds`),
    so where the scroll hides a flag's first, the flags after it pair as the
    text does; paired from the cut, ``🇯🇵🇫🇷🇩🇪`` and 24 letters at 30 columns
    read ``🇵🇫🇷🇩 abc...`` in tmux 3.4. An emoji of 1 cell with a skin tone, as
    ☝🏽, takes the 2 cells tmux 3.4 draws it in, as in the output area
    (:class:`_PadEmoji`, #167): ``download http://127.0.0.1:PORT/f/☝🏽-in✌🏽x.bin``
    read ``.../f/ -in x.bin``, each erased by the cell after it.
    """

    def __init__(self, buffer: Buffer) -> None:
        control = BufferControl(
            buffer=buffer, input_processors=[_MarkSeconds(), _PadEmoji()]
        )
        super().__init__(content=control, height=1, style="reverse")
        self._buffer = buffer

    def write_to_screen(
        self, screen, mouse_handlers, write_position, parent_style, erase_bg, z_index
    ) -> None:
        text = self._buffer.document.current_line
        # The cells of the line shown (_PadEmoji), and the cursor's after it.
        needed = 1 + get_cwidth(text) + sum(
            found.pads - get_cwidth(text[found.joined : found.end])
            for found in _emoji(text)
        )
        overflow = max(0, needed - write_position.width)
        self.horizontal_scroll = min(self.horizontal_scroll, overflow)
        super().write_to_screen(
            screen, mouse_handlers, write_position, parent_style, erase_bg, z_index
        )


# ---------------------------------------------------------------------------
# The key bar (#174)
# ---------------------------------------------------------------------------
# The app is driven from the keyboard as htop is: the list of downloads has the
# keyboard, the arrows select a row and one key acts on it. What has the
# keyboard (InteractiveDashboard._keys) names its keys on the bottom line.

# What can have the keyboard: the list, the command line (open only then), the
# Output area, and the list asking whether to cancel the selected download.
_LIST, _COMMAND, _OUTPUT, _CONFIRM = "list", "command", "output", "confirm"

# Home in the Output area scrolls it back so many lines: past its first line,
# where the draw stops it (_ScreenControl).
_FIRST_LINE = 1 << 30

# A key on the key bar: the key, what it does there, and its rank: in a window
# too narrow for the whole bar, the lowest goes first.
_Key = tuple[str, str, int]

# The list's keys: all of them from 113 columns; under that v and Tab go
# first, then :, a and on, ? and q last; ? lists every key.
_LIST_KEYS: tuple[_Key, ...] = (
    ("↑↓", "select", 8),
    ("Space", "pause/resume", 7),
    ("c", "cancel", 6),
    ("t", "retry", 5),
    ("v", "verify", 1),
    ("i", "info", 4),
    ("a", "add", 3),
    (":", "command", 2),
    ("Tab", "output", 0),
    ("?", "help", 10),
    ("q", "quit", 9),
)
_COMMAND_KEYS: tuple[_Key, ...] = (
    ("Enter", "run", 3),
    ("Esc", "back to the list", 2),
    ("↑↓", "earlier commands", 1),
    ("Tab", "complete", 0),
)
_OUTPUT_KEYS: tuple[_Key, ...] = (
    ("↑↓", "scroll", 3),
    ("PgUp/PgDn", "page", 2),
    ("Home/End", "first/newest", 1),
    ("Tab/Esc", "back to the list", 4),
)
_CONFIRM_KEYS: tuple[_Key, ...] = (("y", "yes", 1), ("n", "no", 1))


def _key_bar(prompt: str, keys: Iterable[_Key], width: int) -> StyleAndTextTuples:
    """The key bar's line in a window ``width`` cells wide: ``prompt``, then
    each key and what it does, two spaces between them, in bold, the app's
    own style. Where the whole bar does not fit, the keys of the lowest rank
    go first; what is still too wide is cut at the window's edge."""
    keys = list(keys)

    def text(kept: list[_Key]) -> str:
        return " " + "  ".join([*([prompt] if prompt else []), *map(_named, kept)])

    while len(keys) > 1 and len(text(keys)) > width:
        lowest = min(rank for *_, rank in keys)
        del keys[max(i for i, (*_, rank) in enumerate(keys) if rank == lowest)]
    return [("bold", text(keys)[:width])]


def _named(key: _Key) -> str:
    return f"{key[0]} {key[1]}"


class _KeyBar(UIControl):
    """The key bar: the keys of what has the keyboard, laid out for its
    window's width each time it is drawn. It has the focus while the command
    line is closed, so no key edits the command line then."""

    def __init__(self, keys: Callable[[], tuple[str, tuple[_Key, ...]]]) -> None:
        self._keys = keys

    def is_focusable(self) -> bool:
        return True

    def create_content(self, width: int, height: int) -> UIContent:
        line = _key_bar(*self._keys(), width)
        return UIContent(get_line=lambda i: line if i == 0 else [], line_count=1)


# ---------------------------------------------------------------------------
# Command executor: runs each command as a task on the app's loop.
# ---------------------------------------------------------------------------
# download's options: what each needs after it, and its usage as help gives it.
_DOWNLOAD_OPTIONS = {
    "-i": ("the path of a file of URLs", "download -i FILE"),
    "--input": ("the path of a file of URLs", "download -i FILE"),
    "-o": ("a path", "download -o PATH <URL>"),
    "--output": ("a path", "download -o PATH <URL>"),
}


def _local_feedback(parsed: ParsedCommand):
    """The feedback of a command that needs no service, else None."""
    if parsed.command == "help":
        return _help_feedback(parsed)
    if parsed.command == "clear":
        # Nothing to show: the dashboard empties its output area (_on_enter).
        return Text()
    if parsed.command in ("exit", "quit"):
        return _text_rich("[yellow]Exiting dashboard...[/]")
    return None


class CommandExecutor(CommandExecutorProtocol):
    """Runs validated commands against the service via an injected producer.

    The executor owns no rendering. A command that needs the service runs as
    an asyncio task on the app's loop (``producer.spawn``): it sends its
    requests through the client API on the producer's connection
    (``producer.api``, an :class:`~forgedl.api.AsyncServiceAPI`), and when it
    ends its feedback goes to :attr:`on_feedback` (the dashboard shows it in
    its output area). Enter returns at once, so a slow or hung request blocks
    neither typing nor redraw, and commands run side by side; the stream task
    keeps publishing snapshots meanwhile. ``help``, ``clear`` and ``exit`` need
    no service and are answered at once.

    :param producer: The :class:`~forgedl.interactive.producer.ServiceProducer`
        (or a stand-in with ``api`` and ``spawn``).
    :param on_feedback: Called on the loop with each command's feedback.
    """

    def __init__(self, producer, on_feedback=None) -> None:
        self._producer = producer
        self.on_feedback = on_feedback

    def submit(self, parsed: ParsedCommand, interface: CommandInterface):
        """Start a parsed command; never waits for the service.

        Returns the feedback of a command that needs no service. Any other runs
        as a task, and None is returned: its feedback goes to
        :attr:`on_feedback` when it ends.
        """
        local = _local_feedback(parsed)
        if local is not None:
            return local
        if self._producer is None:
            return _text_rich("[red]Error:[/] Not connected to service", "red")
        self._producer.spawn(self._run(parsed, interface))
        return None

    async def _run(self, parsed: ParsedCommand, interface: CommandInterface) -> None:
        """A command's task: run it, then hand its feedback on."""
        try:
            feedback = await self.execute(parsed, interface)
        except Exception as exc:
            # A command must never break the app. Its error is the command's
            # feedback; the traceback is logged at debug level, since the
            # app shows its warnings in the same output area.
            logger.debug("The %s command failed", parsed.command, exc_info=True)
            feedback = _text_rich(f"[red]Executor error:[/] {escape(str(exc))}", "red")
        if self.on_feedback is not None:
            self.on_feedback(feedback)

    async def execute(self, parsed: ParsedCommand, interface: CommandInterface):
        """Execute a parsed command and return its feedback."""
        local = _local_feedback(parsed)
        if local is not None:
            return local
        if parsed.command == "download":
            return await self._run_download(parsed, interface)
        if parsed.command == "list":
            return await self._run_list(parsed, interface)
        if parsed.command == "info":
            return await self._run_info(parsed, interface)
        if parsed.command in ("pause", "resume", "cancel", "retry", "verify"):
            return await self._run_mutation(parsed, interface)
        if parsed.command == "flush":
            return await self._run_flush(parsed, interface)
        return _text_rich("[red]Unknown command.[/]")

    # -- download --------------------------------------------------------
    async def _run_download(self, parsed: ParsedCommand, interface: CommandInterface):
        """Add a download for each URL given, or in each file of URLs.

        ``-i FILE`` (``--input``) names a file of URLs and ``-o PATH``
        (``--output``) where to save. Either with nothing after it, or another
        option, sends nothing and says so, naming it (#157): each was sent to
        the service as a URL, which refused it as not HTTP or HTTPS. ``-i
        FILE`` with a URL, or a path, sends nothing either, as the CLI's
        download refuses a URL with ``--input-file`` (#157): only the file's
        URLs were added, and the URL was dropped without a word.
        """
        args = list(parsed.args)
        input_file = None
        input_option = "-i"
        output = None
        positional = []
        i = 0
        while i < len(args):
            a = args[i]
            if a in _DOWNLOAD_OPTIONS:
                if i + 1 == len(args):
                    what, usage = _DOWNLOAD_OPTIONS[a]
                    return _text_rich(
                        f"[red]Error:[/] {escape(a)} needs {what} after it: {usage}",
                        "red",
                    )
                if a in ("-i", "--input"):
                    input_file, input_option = args[i + 1], a
                else:
                    output = args[i + 1]
                i += 2
                continue
            if a.startswith("-") and a != "-" and not is_file_input(a):
                # Text read as a path (``-urls.txt``) is a file of URLs.
                return _text_rich(
                    f"[red]Error:[/] Unknown option {escape(a)}: download takes "
                    "-o PATH and -i FILE",
                    "red",
                )
            positional.append(a)
            i += 1
        if input_file and positional:
            return _text_rich(
                f"[red]Error:[/] Provide a URL or {input_option} FILE, not both.",
                "red",
            )

        # A file of URLs: -i's, or each argument that is a path, not a URL
        # (is_file_input). Every file is read before any download is sent.
        if input_file:
            items = [input_file]
        elif positional:
            items = positional
        else:
            return _text_rich("[red]No URL provided.[/]", "red")
        urls: list[str] = []
        files: list[str] = []
        for item in items:
            if not input_file and not is_file_input(item):
                urls.append(item)
                continue
            try:
                read = read_url_file(Path(item))
            except (OSError, ValueError) as exc:
                return _text_rich(
                    f"[red]Error reading URL file:[/] {escape(str(exc))}", "red"
                )
            if not read:
                return _text_rich(f"[red]No valid URLs in:[/] {escape(item)}", "red")
            urls.extend(read)
            files.append(item)
        # The file is named when it is all that was given.
        source = f" from {escape(items[0])}" if files == items and len(items) == 1 else ""

        # Unless -o names an absolute path, each file is saved in the folder the
        # app runs in: one deleted under it names none, which is said once and
        # sends nothing, as the CLI's download does.
        try:
            absolute_path(Path(output) if output else Path("."))
        except FolderGone as exc:
            return _text_rich(f"[red]Error:[/] {escape(str(exc))}", "red")

        added = 0
        errors: list[str] = []
        notes: list[str] = []
        for u in urls:
            fb = await self._submit_one(u, output, notes)
            if fb is None:
                added += 1
            else:
                errors.append(fb.plain if hasattr(fb, "plain") else str(fb))
        msg = f"[green]Added {added} download(s){source}.[/]"
        if notes:
            msg += "\n" + "\n".join(notes)
        if errors:
            msg += "\n" + "\n".join(errors[:5])
        return _text_rich(msg)

    async def _submit_one(self, url: str, output: str | None, notes: list[str]):
        """Submit a single download. Returns None on success, a feedback Text on
        error. The service's note on a download it took (the free name it saves
        under when another download holds the URL's, #41) goes on ``notes``.

        The file is in the folder the app runs in, not the service's: with no
        ``-o`` it is the URL's file name there, as with ``-o .``, and add()
        sends the path absolute (#37).
        """
        path = Path(output) if output else Path(".")
        try:
            added = await self._producer.api.add(url, path)
        except UnexpectedReply:
            return _text_rich("[red]Error:[/] Unexpected empty response", "red")
        except ServiceError as exc:
            return _text_rich(f"[red]Error:[/] {escape(str(exc))}", "red")
        if added.note:
            notes.append(_styled(added.note, "yellow"))
        # Success: signal by returning None.
        return None

    # -- list / info -----------------------------------------------------
    async def _run_list(self, parsed: ParsedCommand, interface: CommandInterface):
        try:
            downloads = await self._producer.api.list_downloads()
        except UnexpectedReply:
            return _text_rich("[yellow]No downloads found.[/]", "yellow")
        except ServiceError as exc:
            return _text_rich(f"[red]Error:[/] {escape(str(exc))}", "red")
        if not downloads:
            return _text_rich("[cyan]No downloads found.[/]", "cyan")
        lines = ["[bold]Downloads:[/]"]
        for dl in downloads:
            # Padded, then escaped, so a name's escapes take none of its width.
            # The brackets around the status are text: Rich read an unescaped
            # '[downloading ]' as a tag and showed an empty gap (#48).
            status = escape(f"{dl.status:<12}")
            filename = escape(f"{Path(dl.output_path).name:<30}")
            downloaded = dl.downloaded_bytes
            # A download that failed before its size came has no total.
            total = "Unknown" if dl.total_bytes is None else dl.total_bytes
            lines.append(
                f"  #{dl.id}: {filename} \\[{status}] {downloaded}/{total} bytes"
            )
        return _text_rich("\n".join(lines))

    async def _run_info(self, parsed: ParsedCommand, interface: CommandInterface):
        try:
            download_id = int(parsed.args[0])
        except (ValueError, IndexError):
            return _text_rich("[red]Usage: info <ID>[/]", "red")
        try:
            dl = await self._producer.api.info(download_id)
        except DownloadNotFound:
            return _text_rich(f"[red]Download #{download_id} not found.[/]", "red")
        except ServiceError as exc:
            return _text_rich(f"[red]Error:[/] {escape(str(exc))}", "red")
        lines = [f"[bold]Download #{escape(str(download_id))}:[/]"]
        lines.append(f"  URL: {escape(str(dl.url))}")
        lines.append(f"  Destination: {escape(str(dl.output_path))}")
        lines.append(f"  Status: {escape(str(dl.status))}")
        lines.append(f"  Downloaded: {dl.downloaded_bytes:,} bytes")
        if dl.total_bytes:
            lines.append(f"  Total: {dl.total_bytes:,} bytes")
        if dl.error:
            lines.append(f"  Error: {escape(str(dl.error))}")
        lines.extend(_verification_lines(dl))
        return _text_rich("\n".join(lines))

    # -- mutations -------------------------------------------------------
    async def _run_mutation(self, parsed: ParsedCommand, interface: CommandInterface):
        if not parsed.args:
            return _text_rich(f"[red]Usage: {parsed.command} <ID>[/]", "red")
        try:
            download_id = int(parsed.args[0])
        except ValueError:
            return _text_rich(
                f"[red]Invalid download ID '{escape(parsed.args[0])}'[/]", "red"
            )
        service = self._producer.api
        method = {
            "pause": service.pause,
            "resume": service.resume,
            "cancel": service.cancel,
            "retry": service.retry,
            "verify": service.verify,
        }[parsed.command]
        msg = None
        success = False
        try:
            result = await method(download_id)
        except ServiceRefused as exc:
            msg = exc.message
        except ServiceError as exc:
            return _text_rich(
                f"[red]Error {parsed.command} download #{download_id}:[/] "
                f"{escape(str(exc))}",
                "red",
            )
        else:
            if parsed.command == "verify":
                return _verify_feedback(download_id, result)
            if result.status is None:
                return _text_rich(f"[yellow]{parsed.command} #{download_id}: no confirmation[/]", "yellow")
            elif parsed.command in ("pause",):
                success = result.status == "paused"
            elif parsed.command in ("resume",):
                success = result.status == "resumed"
            elif parsed.command in ("cancel",):
                success = result.status == "cancelled"
            elif parsed.command in ("retry",):
                success = result.status == "scheduled"
        if success:
            return _text_rich(f"[green]{parsed.command.capitalize()} download #{download_id}[/]", "green")
        reason = escape(str(msg)) if msg else "unknown error"
        return _text_rich(f"[red]Error {parsed.command} download #{download_id}:[/] {reason}", "red")

    # -- flush / help ----------------------------------------------------
    async def _run_flush(self, parsed: ParsedCommand, interface: CommandInterface):
        """Count the records ``forgedl flush`` would delete, from the same list:
        every one with ``-a``, else (``-c`` is the default) those in
        :data:`FLUSHABLE_STATUSES`. It deletes none."""
        delete_all = "-a" in parsed.args or "--all" in parsed.args
        try:
            downloads = await self._producer.api.flushable(delete_all=delete_all)
        except UnexpectedReply:
            return _text_rich("[red]Could not list downloads for confirmation[/]", "red")
        except ServiceError as exc:
            return _text_rich(f"[red]Error:[/] {escape(str(exc))}", "red")
        if delete_all:
            return _text_rich(f"[yellow]Would delete {len(downloads)} download record(s)[/]", "yellow")
        statuses = ", ".join(FLUSHABLE_STATUSES)
        return _text_rich(f"[yellow]Would delete {len(downloads)} download record(s) ({statuses})[/]", "yellow")


def _verify_feedback(download_id: int, result: Verification) -> Text:
    """A verify's answer, as the CLI's ``verify`` gives it: a file that fails
    says why, with its size and SHA-256."""
    if result.verified:
        sha = escape(str(result.sha256 or ""))
        return _text_rich(f"[green]Verified download #{download_id}:[/] SHA-256={sha}", "green")
    if result.verified is None:
        return _text_rich(f"[yellow]verify #{download_id}: no confirmation[/]", "yellow")
    reason = escape(str(result.verification_error or "Verification failed"))
    lines = [f"[red]Download #{download_id} verification failed:[/] {reason}"]
    if result.actual_size is not None:
        lines.append(f"  Actual size: {result.actual_size:,} bytes")
    sha = escape(str(result.sha256 or ""))
    if sha and result.sha256_changed and result.stored_sha256:
        lines.append(f"  Calculated SHA-256: {sha}")
        lines.append(f"  Stored SHA-256:     {escape(result.stored_sha256)}")
    elif sha and result.expected_sha256:
        lines.append(f"  Calculated SHA-256: {sha}")
        lines.append(f"  Expected SHA-256:   {escape(result.expected_sha256)}")
    elif sha:
        lines.append(f"  SHA-256: {sha}")
    return _text_rich("\n".join(lines), "red")


def _verification_lines(dl: DownloadInfo) -> list[str]:
    """A download's verification in ``info``, as the CLI's ``info`` gives it:
    a verify that failed shows why, never VERIFIED, even when an earlier one
    passed, and the expected SHA-256 the download keeps."""
    if dl.verification_error:
        lines = [
            "  Verification:",
            "    Status: [red]FAILED[/]",
            f"    Verification error: {escape(str(dl.verification_error))}",
        ]
        if dl.expected_sha256:
            lines.append(f"    Expected SHA-256: {escape(dl.expected_sha256)}")
        if dl.verified_at:
            lines.append(f"    Last passed: {format_time(dl.verified_at)}")
        return lines
    if not dl.verified_at:
        return ["  Verification: Not performed"]
    lines = [
        "  Verification:",
        "    Status: [green]VERIFIED[/]",
        f"    Verified at: {format_time(dl.verified_at)}",
    ]
    if dl.sha256:
        lines.append(f"    SHA-256: {escape(dl.sha256)}")
    # A verified file of 0 bytes has a size too (#90).
    if dl.actual_size is not None:
        lines.append(f"    Actual size: {dl.actual_size:,} bytes")
    if dl.sha256 and dl.expected_sha256:
        if dl.sha256 == dl.expected_sha256:
            lines.append("    Checksum match: [green]YES[/]")
        else:
            lines.append("    Checksum match: [red]NO[/]")
            lines.append(f"    Expected: {escape(dl.expected_sha256)}")
    return lines


# The app's help, by section: each row is the command it shows (None for a
# key), its usage and what it does. ``help CMD`` shows the rows of CMD.
_HELP_SECTIONS: tuple[tuple[str, tuple[tuple[str | None, str, str], ...]], ...] = (
    (
        "General",
        (
            ("help", "help [cmd]", "Show this help or command-specific help"),
            ("list", "list", "List all downloads with status"),
            ("info", "info <ID>", "Show detailed info for download ID"),
            ("clear", "clear", "Clear command output"),
            ("exit", "exit, quit, q", "Exit dashboard"),
        ),
    ),
    (
        "Download Management",
        (
            (
                "download",
                "download <URL>",
                "Add a new download (or paste a bare URL)",
            ),
            (
                "download",
                "download -o PATH <URL>",
                "Save it to PATH, or in PATH if a folder",
            ),
            (
                "download",
                "download -i FILE",
                "Batch-add from a URL file (or type its path)",
            ),
            ("pause", "pause <ID>", "Pause a download"),
            ("resume", "resume <ID>", "Resume a paused download"),
            ("cancel", "cancel <ID>", "Cancel a download"),
            ("retry", "retry <ID>", "Retry a failed/cancelled download"),
            ("verify", "verify <ID>", "Verify a completed download"),
        ),
    ),
    (
        "Administration",
        (
            (
                "flush",
                "flush [-c|-a]",
                "Count the records a flush would delete (deletes none)",
            ),
        ),
    ),
)

# The app's keys, by what has the keyboard (#174): each row is a key and what
# it does. help shows them after the commands, and ? alone.
_KEY_SECTIONS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "Keys in the list",
        (
            ("Up/Down, k/j", "Select the download above or below"),
            ("PageUp/PageDown", "Move the selection by a page"),
            ("Home/End", "Select the first or the last download"),
            ("Space", "Pause the selected download, or resume it"),
            ("c", "Cancel the selected download, after y/n"),
            ("t", "Retry the selected download"),
            ("v", "Verify the selected download"),
            ("i", "Show the selected download's details"),
            ("a", "Open the command line with 'download '"),
            (":", "Open the command line"),
            ("Paste a URL", "Open the command line with download and the URL"),
            ("Tab", "Move to the Output area"),
            ("?", "List every key"),
            ("q", "Leave the app; the service goes on downloading"),
        ),
    ),
    (
        "Keys in the command line",
        (
            ("Enter", "Run the command, then back to the list"),
            ("Esc", "Back to the list"),
            ("Up/Down", "Earlier and later commands"),
            ("Tab", "Complete a command or URL"),
            ("Left/Right", "Move the cursor"),
            ("Backspace/Delete", "Delete a character"),
        ),
    ),
    (
        "Keys in the Output area",
        (
            ("Up/Down, k/j", "Scroll back or on by a line"),
            ("PageUp/PageDown", "Scroll back or on by a page"),
            ("Home/End", "Go to the first or the newest line"),
            ("Paste a URL", "Open the command line with download and the URL"),
            ("Tab, Esc", "Back to the list"),
        ),
    ),
    (
        "Keys anywhere",
        (
            ("Ctrl+L", "Clear the Output area"),
            ("Ctrl+C", "Leave the app; the service goes on downloading"),
        ),
    ),
)
_HELP_SECTIONS += tuple(
    (title, tuple((None, key, what) for key, what in rows))
    for title, rows in _KEY_SECTIONS
)

_HELP_WIDTH = 2 + max(len(usage) for _, rows in _HELP_SECTIONS for _, usage, _ in rows)


def _help_row(usage: str, what: str) -> str:
    """One row of the help, as markup: a usage such as ``help [cmd]`` is not
    read as a tag (#80)."""
    return f"  {escape(usage.ljust(_HELP_WIDTH))}{what}"


def _help_feedback(parsed: ParsedCommand):
    """The whole help, or with command names the rows of each (#80)."""
    if parsed.args:
        lines = []
        for name in parsed.args:
            command = ALIASES.get(name.lower(), name.lower())
            rows = [
                _help_row(usage, what)
                for _, section in _HELP_SECTIONS
                for shown, usage, what in section
                if shown == command
            ]
            unknown = (
                f"[red]Unknown command: '{escape(name)}' "
                "(type 'help' for commands)[/]"
            )
            lines.extend(rows or [unknown])
        return _text_rich("\n".join(lines))
    lines = ["", "[bold]Forge-DL Dashboard Commands:[/]"]
    for title, rows in _HELP_SECTIONS:
        lines += ["", f"[bold]{title}:[/]"]
        lines += [_help_row(usage, what) for _, usage, what in rows]
    return _text_rich("\n".join(lines) + "\n")


def _keys_feedback() -> Text:
    """Every key, by what has the keyboard: what ? shows (#174)."""
    lines = ["", "[bold]Forge-DL Dashboard Keys:[/]"]
    for title, rows in _KEY_SECTIONS:
        lines += ["", f"[bold]{title}:[/]"]
        lines += [_help_row(key, what) for key, what in rows]
    return _text_rich("\n".join(lines) + "\n")


def _one_line(text: str) -> str:
    """Pasted ``text`` as one line of the command line: its lines joined by
    spaces, so one URL a line is a URL a word."""
    return " ".join(line.strip() for line in text.splitlines() if line.strip())


def _pasted(text: str) -> str:
    """The command a paste opens the command line with (#174): the pasted
    line, after ``download `` unless it starts with a command or is the path
    of a file of URLs, which typed alone downloads them; so a pasted URL, or
    one URL a line, is a download of each."""
    line = _one_line(text)
    first = line.split(maxsplit=1)[0].lower() if line else ""
    if ALIASES.get(first, first) in COMMANDS or (line and is_file_input(line)):
        return line
    return f"download {line}"


# ---------------------------------------------------------------------------
# InteractiveDashboard: the single terminal owner
# ---------------------------------------------------------------------------
class InteractiveDashboard:
    """Coordinated terminal UI layer: one input owner, one render owner.

    The dashboard builds a prompt_toolkit :class:`Application`. The command
    :class:`~forgedl.interactive.command_interface.CommandInterface` owns the
    input buffer; :class:`CommandExecutor` runs commands. A
    :class:`DynamicContainer` renders the current ``AppSnapshot`` as Rich
    segments. All refreshes go through ``invalidate()`` from the event loop.

    Render and input stay decoupled: the executor runs each service command as
    a task on the loop, so a slow ``LIST_DOWNLOADS`` never stalls typing; its
    feedback shows in the output area when it ends.
    """

    def __init__(
        self,
        *,
        app_state: AppState,
        command_interface: CommandInterface | None = None,
        executor: CommandExecutorProtocol | None = None,
        ipc_client=None,
    ) -> None:
        self.state = app_state
        self.command = command_interface or CommandInterface(
            executor=executor or (CommandExecutor(ipc_client) if ipc_client else None),
        )
        # A command that ran as a task shows its feedback when it ends.
        runner = self.command.executor
        if isinstance(runner, CommandExecutor) and runner.on_feedback is None:
            runner.on_feedback = self._emit_feedback
        self._ipc_client = ipc_client
        self._should_exit = False
        self._feedback: list[Text] = []

        # What has the keyboard, as in htop (#174): the list at first. The
        # selected download is kept by its id, so a row added or gone does
        # not move the selection to another download, and by its place, for
        # when it is gone. The list's window starts at _list_top, or shows the
        # last rows while None; the Output area is scrolled _output_back lines
        # back from its newest. _drawn is what the last draw showed.
        self._keys = _LIST
        self._selected: int | None = None
        self._selected_at = 0
        self._list_top: int | None = None
        self._output_back = 0
        self._drawn = _Drawn(start=0, rows=1, count=0, answers=1, back=0)
        self._cancelling: int | None = None  # the download c asks y/n for

        # The single Application instance.
        self.app: Application | None = None
        self._console = Console()
        self._kb = KeyBindings()
        self._producer = None
        self._output_container = DynamicContainer(self._render_output)
        self._build_bindings()
        self._build_layout()

    # -- key bindings (single input owner) ------------------------------
    def _build_bindings(self) -> None:
        kb = self._kb
        listing = Condition(lambda: self._keys == _LIST)
        typing = Condition(lambda: self._keys == _COMMAND)
        reading = Condition(lambda: self._keys == _OUTPUT)
        asking = Condition(lambda: self._keys == _CONFIRM)

        @kb.add("c-l")
        def _(event):
            self._clear_output()

        @kb.add("c-c")
        def _(event):
            self._request_exit(event)

        # The list's keys (#174). An arrow moves the selected row, and the
        # list's window scrolls once the row reaches its edge.
        @kb.add("up", filter=listing)
        @kb.add("k", filter=listing)
        def _(event):
            self._move(-1)

        @kb.add("down", filter=listing)
        @kb.add("j", filter=listing)
        def _(event):
            self._move(1)

        @kb.add("pageup", filter=listing)
        def _(event):
            self._move_page(-1)

        @kb.add("pagedown", filter=listing)
        def _(event):
            self._move_page(1)

        @kb.add("home", filter=listing)
        def _(event):
            self._list_top = 0
            self._select(0)

        @kb.add("end", filter=listing)
        def _(event):
            self._list_top = None
            self._select(len(self.state.snapshot.downloads) - 1)

        @kb.add(" ", filter=listing)
        def _(event):
            self._act("pause")

        @kb.add("c", filter=listing)
        def _(event):
            self._ask_cancel()

        @kb.add("t", filter=listing)
        def _(event):
            self._act("retry")

        @kb.add("v", filter=listing)
        def _(event):
            self._act("verify")

        @kb.add("i", filter=listing)
        def _(event):
            self._act("info")

        @kb.add("a", filter=listing)
        def _(event):
            self._open_command_line("download ")

        @kb.add(":", filter=listing)
        def _(event):
            self._open_command_line("")

        # A paste opens it from the Output area too (#182), and from c's
        # question, which it answers no (#185): at both it was dropped with no
        # sign.
        @kb.add(Keys.BracketedPaste, filter=listing | reading | asking)
        def _(event):
            self._cancelling = None
            self._open_command_line(_pasted(event.data))

        @kb.add("tab", filter=listing)
        def _(event):
            self._give_keys(_OUTPUT)

        @kb.add("?", filter=listing)
        def _(event):
            self._emit_feedback(_keys_feedback())

        @kb.add("q", filter=listing)
        def _(event):
            self._request_exit(event)

        # c's question: y cancels the download, any other key does not, nor
        # does a paste (above).
        @kb.add("y", filter=asking)
        @kb.add("Y", filter=asking)
        def _(event):
            self._answer_cancel(True)

        @kb.add(Keys.Any, filter=asking)
        @kb.add("escape", filter=asking, eager=True)
        def _(event):
            self._answer_cancel(False)

        # The Output area's keys: they scroll it back through its lines.
        @kb.add("up", filter=reading)
        @kb.add("k", filter=reading)
        def _(event):
            self._scroll(1)

        @kb.add("down", filter=reading)
        @kb.add("j", filter=reading)
        def _(event):
            self._scroll(-1)

        @kb.add("pageup", filter=reading)
        def _(event):
            self._scroll(max(1, self._drawn.answers))

        @kb.add("pagedown", filter=reading)
        def _(event):
            self._scroll(-max(1, self._drawn.answers))

        @kb.add("home", filter=reading)
        def _(event):
            self._scroll(_FIRST_LINE)

        @kb.add("end", filter=reading)
        def _(event):
            self._scroll(-_FIRST_LINE)

        @kb.add("tab", filter=reading)
        @kb.add("escape", filter=reading, eager=True)
        def _(event):
            self._give_keys(_LIST)

        # The command line's keys, open after a, : or a paste. Its Esc is not
        # eager: Esc and a key after it are a count, as Esc - Left, or a Meta
        # key, as Esc b; on its own it goes back to the list once the app's
        # timeoutlen has passed (run_async).
        @kb.add("escape", filter=typing)
        def _(event):
            self._close_command_line()

        @kb.add(Keys.BracketedPaste, filter=typing)
        def _(event):
            # A paste of lines is one line, so one URL a line is a download
            # of each; in an empty line, as a paste at the list opens it.
            buffer = event.current_buffer
            pasted = _pasted(event.data) if not buffer.text else _one_line(event.data)
            buffer.insert_text(pasted)

        @kb.add("up", filter=typing)
        def _(event):
            self.command.history_prev()

        @kb.add("down", filter=typing)
        def _(event):
            self.command.history_next()

        # Left, Right, Backspace and Delete take an emoji with what goes with
        # it as one character (_left_of, _right_of). One code point at a time,
        # Left stepped into ☝🏽, a letter typed there left the skin tone after
        # it, which tmux 3.4 draws in 2 cells of its own, and Backspace after
        # ☝🏽 left ☝, 2 cells to tmux 3.4 and 1 to the app (#169). They take a
        # letter with the signs on it as one character too, as कि, क् or क्‍ष,
        # one character of the screen (_characters): Backspace after it and
        # Delete before it delete it with its signs (#171). A count before a
        # key (Esc 3 Left) takes so many, and a negative one (Esc - Left) goes
        # the other way, as prompt_toolkit's own keys do. Its Emacs keys
        # Ctrl+B, Ctrl+F and Ctrl+D do what Left, Right and Delete do: one
        # code point at a time, Ctrl+B stepped into ☝🏽 as Left did, and Ctrl+D
        # between ☝ and its skin tone deleted the tone only (#171). Ctrl+H is
        # Backspace.
        @kb.add("left", filter=typing)
        @kb.add("c-b", filter=typing)
        def _(event):
            buffer = event.current_buffer
            buffer.cursor_position = _left_of(
                buffer.text, buffer.cursor_position, event.arg
            )

        @kb.add("right", filter=typing)
        @kb.add("c-f", filter=typing)
        def _(event):
            buffer = event.current_buffer
            buffer.cursor_position = _right_of(
                buffer.text, buffer.cursor_position, event.arg
            )

        @kb.add("backspace", filter=typing)
        def _(event):
            buffer = event.current_buffer
            _delete_to(buffer, _left_of(buffer.text, buffer.cursor_position, event.arg))

        @kb.add("delete", filter=typing)
        @kb.add("c-d", filter=typing)
        def _(event):
            buffer = event.current_buffer
            _delete_to(
                buffer, _right_of(buffer.text, buffer.cursor_position, event.arg)
            )

        @kb.add("tab", filter=typing)
        def _(event):
            # Complete the command word on first Tab; on second Tab (when the
            # buffer is a bare URL prefix) complete the URL.
            text = self.command.text
            if text.startswith("http://") or text.startswith("https://"):
                self.command.complete_url(text.strip())
            else:
                self.command.complete_command(text)

    def _on_enter(self, buf) -> None:
        """Buffer accept-handler: pressing Enter submits the command, and the
        list has the keyboard again (#174)."""
        text = self.command.text
        command = self.command.parse(text).command
        result = self.command.submit()
        self._close_command_line()
        if command == "clear":
            # A typed 'clear' empties the output area, as Ctrl+L does.
            self._clear_output()
            return
        self._show(result)
        # The parsed command, as for its answer: q, quit and exit in any case
        # leave, as they say they do (#80).
        if command == "exit":
            self._request_exit(None)

    def _show(self, result) -> None:
        """Show a command's feedback known at once, if it has any text."""
        if result is not None:
            feedback_text = getattr(result, "plain", getattr(result, "text", "")) or ""
            if feedback_text.strip():
                self._emit_feedback(result)

    # -- what has the keyboard (#174) ------------------------------------
    def _give_keys(self, keys: str) -> None:
        """Give the keyboard to ``keys``: the list, the Output area or c's
        question. The key bar has the focus then, so no key edits the
        command line, which is not shown."""
        self._keys = keys
        self.command.set_text("")
        self.command.history.reset()
        self._layout.focus(self._key_bar_window)
        self.trigger_refresh()

    def _open_command_line(self, text: str) -> None:
        """Open the command line with ``text`` typed, the cursor at its end;
        Up recalls the last command."""
        self._keys = _COMMAND
        self.command.set_text(text)
        self.command.history.reset()
        self._layout.focus(self._input_window)
        self.trigger_refresh()

    def _close_command_line(self) -> None:
        """Close the command line, what it holds dropped: the list has the
        keyboard again."""
        if self._keys == _COMMAND:
            self._give_keys(_LIST)

    def _key_bar_keys(self) -> tuple[str, tuple[_Key, ...]]:
        """What the key bar shows: a question, if any, and the keys of what
        has the keyboard."""
        if self._keys == _COMMAND:
            return "", _COMMAND_KEYS
        if self._keys == _OUTPUT:
            return "", _OUTPUT_KEYS
        if self._keys == _CONFIRM:
            return f"Cancel download #{self._cancelling}?", _CONFIRM_KEYS
        return "", _LIST_KEYS

    # -- the selected download (#174) ------------------------------------
    def _selection(self, downloads: tuple[DownloadView, ...]) -> int | None:
        """The selected row's place among ``downloads``; None with none. The
        newest is selected at first; a selected download that is gone gives
        its place to the one now there."""
        if not downloads:
            return None
        for at, download in enumerate(downloads):
            if download.id == self._selected:
                self._selected_at = at
                return at
        if self._selected is None:
            at = len(downloads) - 1
        else:
            at = min(self._selected_at, len(downloads) - 1)
        self._selected, self._selected_at = downloads[at].id, at
        return at

    def _selected_download(self) -> DownloadView | None:
        downloads = self.state.snapshot.downloads
        at = self._selection(downloads)
        return None if at is None else downloads[at]

    def _select(self, at: int) -> None:
        """Select the row at ``at``, kept within the list."""
        downloads = self.state.snapshot.downloads
        if downloads:
            at = max(0, min(at, len(downloads) - 1))
            self._selected, self._selected_at = downloads[at].id, at
            self.trigger_refresh()

    def _move(self, rows: int) -> None:
        """Move the selected row by ``rows``, up when negative."""
        at = self._selection(self.state.snapshot.downloads)
        if at is not None:
            self._select(at + rows)

    def _move_page(self, pages: int) -> None:
        """Move the selected row by a page of the rows shown, and the list's
        window with it, so the row keeps its place in the window."""
        downloads = self.state.snapshot.downloads
        at = self._selection(downloads)
        if at is None:
            return
        to = max(0, min(at + pages * max(1, self._drawn.rows), len(downloads) - 1))
        self._list_top = max(0, self._drawn.start + to - at)
        self._select(to)

    def _act(self, command: str) -> None:
        """Run ``command`` on the selected download, as if typed with its
        number: pause resumes a download that is paused."""
        selected = self._selected_download()
        if selected is None:
            return
        if command == "pause" and selected.status == DownloadStatus.PAUSED:
            command = "resume"
        self._run(command, selected.id)

    def _run(self, command: str, download_id: int) -> None:
        """Run ``command`` on a download, its answer shown in Output."""
        executor = self.command.executor
        if executor is not None:
            raw = f"{command} {download_id}"
            parsed = ParsedCommand(raw=raw, command=command, args=[str(download_id)])
            self._show(executor.submit(parsed, self.command))

    def _ask_cancel(self) -> None:
        """Ask y/n on the key bar whether to cancel the selected download."""
        selected = self._selected_download()
        if selected is not None:
            self._cancelling = selected.id
            self._give_keys(_CONFIRM)

    def _answer_cancel(self, yes: bool) -> None:
        """c's answer: y cancels the download it asked about."""
        download_id, self._cancelling = self._cancelling, None
        self._give_keys(_LIST)
        if yes and download_id is not None:
            self._run("cancel", download_id)

    def _scroll(self, lines: int) -> None:
        """Scroll the Output area ``lines`` back, on when negative; the draw
        keeps it within the answers' lines."""
        self._output_back = max(0, self._output_back + lines)
        self.trigger_refresh()

    def _on_drawn(self, drawn: _Drawn) -> None:
        """Keep what the output area showed: the list's window and the
        Output area's scroll as drawn, within the list and the answers. A
        window that shows the last row keeps showing the last rows, so a new
        download shows."""
        self._drawn = drawn
        if drawn.rows and self.state.snapshot.downloads:
            last = drawn.start + drawn.rows >= drawn.count
            self._list_top = None if last else drawn.start
        self._output_back = drawn.back

    # -- layout ----------------------------------------------------------
    def _build_layout(self) -> None:
        # The command line, bound to the CommandInterface's Buffer so key
        # bindings can read/edit it, shown only while it is open (#174).
        self._input_window = _InputLine(self.command.buffer)
        # Accept-handler: pressing Enter submits the command.
        self.command.buffer.accept_handler = self._on_enter
        # The key bar, on the bottom line: it has the focus while the command
        # line is closed.
        self._key_bar_window = Window(
            _KeyBar(self._key_bar_keys), height=1, always_hide_cursor=True
        )
        typing = Condition(lambda: self._keys == _COMMAND)
        # Stack the render output above the command line and the key bar.
        self._layout = Layout(
            HSplit(
                [
                    self._output_container,
                    ConditionalContainer(self._input_window, filter=typing),
                    self._key_bar_window,
                ]
            ),
            focused_element=self._key_bar_window,
        )

    def _render_output(self) -> Window:
        """DynamicContainer callable: render current snapshot + feedback.

        Rich wraps the lines at the window's width; should prompt_toolkit
        count a character's cells otherwise than Rich, the rest of the line
        goes on the next, as the window would wrap it (#141), and is counted
        (#154). In a window too short for all of it, the parts give way in one
        order (#150, :func:`_giving_way`). A flag or a skin tone shows where
        prompt_toolkit counts it (#157, :class:`_FlagWindow`).
        """
        snapshot: AppSnapshot = self.state.snapshot
        screen = self._screen(snapshot)
        control = _ScreenControl(self._console, screen, self._on_drawn)
        return _FlagWindow(control, wrap_lines=True)

    # -- rendering (single render owner) --------------------------------
    def _screen(self, snapshot: AppSnapshot) -> _Screen:
        """Turn a snapshot into the output area's parts (the only screen
        writer): the title, the service line, a row for each download, the
        count line and the answers kept, the last 60 (:class:`_Screen`); the
        selected row, the list's window and the Output area's scroll."""
        conn = snapshot.connection
        if conn.service_connected and conn.service_stopping:
            # A stop waits for the running downloads and the service starts no
            # download, as service status says.
            service = "Service: [yellow]STOPPING[/]"
        elif conn.service_connected:
            service = "Service: [green]RUNNING[/]"
        elif conn.last_error:
            # The reason in the red of DISCONNECTED, as the app writes an error
            # whole in red (#175).
            service = f"Service: [red]DISCONNECTED ({escape(str(conn.last_error))})[/]"
        else:
            service = "Service: [red]STOPPED[/]"

        downloads = snapshot.downloads
        selected = self._selection(downloads)
        return _Screen(
            title="[bold cyan]Forge-DL - CLI Dashboard[/]",
            service=service,
            rows=partial(self._download_rows, downloads, selected=selected),
            count=f"Downloads: {len(downloads)}",
            answers=tuple(self._feedback),
            selected=selected,
            top=self._list_top,
            back=self._output_back,
            output_keys=self._keys == _OUTPUT,
        )

    def _download_rows(
        self,
        downloads: tuple[DownloadView, ...],
        width: int | None,
        selected: int | None = None,
    ) -> tuple[str, ...]:
        """A row for each of ``downloads``, for a window ``width`` cells wide
        (None: one as wide as the names need); with none, the line that says
        so. The row at ``selected`` is drawn in reverse video, without its
        colours, as the command line is drawn (#174).

        The name column (:func:`_name_column`) is as wide as the longest name,
        at most 30 cells, and gives way to the window's width: while a download
        runs, it leaves room for the widest speed (:data:`SPEED_WIDTH`), so
        the speed ends its row. With the column as wide as the longest name, a
        running row at 80 columns put its speed alone on the next line once a
        name was over 21 cells, and each running row took two lines (#157).
        The room is kept whatever the speed shown, so the columns do not move
        as it changes.

        The column keeps :data:`FILENAME_MIN_WIDTH` cells at least. In a window
        too narrow for that and the speed (under 70 columns), it leaves room
        for the rest of the row, and the speed goes on the next line; in one
        too narrow for the rest of the row too, it is not cut for the window:
        each row takes more than a line whatever its name.
        """
        if not downloads:
            return ("No downloads. Press a to add one, ? for the keys.",)
        room = None
        if width is not None:
            running = any(dl.status == DownloadStatus.DOWNLOADING for dl in downloads)
            widest_id = max(4, *(len(str(dl.id)) for dl in downloads))
            rest = width - (ROW_WIDTH + widest_id - 4)
            room = next(
                (
                    left
                    for left in (rest - SPEED_WIDTH * running, rest)
                    if left >= FILENAME_MIN_WIDTH
                ),
                None,
            )
        name_width = _name_column((dl.filename for dl in downloads), room)
        rows = [self._render_download_row(dl, name_width) for dl in downloads]
        if selected is not None:
            rows[selected] = _styled(Text.from_markup(rows[selected]).plain, "reverse")
        return tuple(rows)

    def _render(self, snapshot: AppSnapshot) -> Text:
        """The output area for ``snapshot`` as one text, all of it: what a
        window it fits shows."""
        return self._screen(snapshot).text()

    def _render_download_row(
        self, dl: DownloadView, name_width: int | None = None
    ) -> str:
        """One download's row, its file name in ``name_width`` cells: the name
        column of the rows shown (:func:`_name_column`). By default the column
        is this row's own name's."""
        if name_width is None:
            name_width = _name_column([dl.filename])
        # The bar is drawn from the percentage as shown, so "100.0%" is a
        # full bar. With no size known, it is blank and the percentage "?%".
        pct = self._progress_pct(dl)
        if pct is None:
            filled, blank = self._progress_bar(0.0)
            shown = f"{'?':>5}%"
        else:
            pct = round(pct, 1)
            filled, blank = self._progress_bar(pct)
            shown = f"{pct:5.1f}%"
        line = (
            f"  [bold]#{dl.id:<4}[/] "
            f"{_styled(_fit(dl.filename, name_width), 'white')} "
            f"{escape(f'{dl.status:<11}')} "
            f"[green]{filled}[/]{blank} "
            f"[yellow]{shown}[/]"
        )
        # Only a running download has a speed: the service may still carry
        # the last one it measured for a download that has stopped, and no
        # bytes come in while a finished file is verified.
        if dl.status == DownloadStatus.DOWNLOADING and dl.speed_bytes_per_sec > 0:
            line += f" [cyan]{self._format_bytes(dl.speed_bytes_per_sec)}[/]/s"
        return line

    def _progress_pct(self, dl: DownloadView) -> float | None:
        """The share of the download's bytes that are in, as a percentage:
        None while its size is not known, whatever its status. A running
        download with no size had 99.0, a full bar, also with no byte in yet
        (#169). All of a file of 0 bytes is in: 100.0, as ``download``'s
        watch shows it (#90)."""
        if dl.total_bytes is None:
            return None
        if not dl.total_bytes:
            return 100.0
        return min(100.0, 100.0 * dl.downloaded_bytes / dl.total_bytes)

    @staticmethod
    def _progress_bar(pct: float, width: int = PROGRESS_BAR_WIDTH) -> tuple[str, str]:
        """The bar's filled and blank cells, ``width`` cells in all.

        The filled cells are the percentage's share of ``width``, rounded
        down: none at 0%, half at 50%, all of them at 100%.
        """
        filled = max(0, min(width, int(width * pct / 100.0)))
        return "#" * filled, "-" * (width - filled)

    @staticmethod
    def _format_bytes(size: int) -> str:
        for unit in ["B", "KB", "MB", "GB", "TB"]:
            if abs(size) < 1024.0:
                return f"{size:.1f} {unit}"
            size /= 1024.0
        return f"{size:.1f} PB"

    # -- feedback --------------------------------------------------------
    def _emit_feedback(self, feedback):
        """Render a CommandFeedback into the output window.

        Stores the feedback text and triggers a screen refresh so it appears
        in the dashboard output area.

        The feedback's text is markup, parsed here on its own, with its style
        as the base style of the whole text. A tag closing that style after
        the text would follow its last value, and turn a backslash at that
        value's end into the tag's escape (#58).
        """
        if feedback is None:
            return
        text = getattr(feedback, "plain", getattr(feedback, "text", str(feedback)))
        style = getattr(feedback, "style", None) or ""
        self._feedback.append(Text.from_markup(str(text), style=style))
        # Keep the feedback list bounded.
        if len(self._feedback) > 60:
            self._feedback = self._feedback[-60:]
        # A new answer shows: the Output area goes back to its newest line.
        self._output_back = 0
        self.trigger_refresh()

    def _clear_output(self) -> None:
        self.command._feedback.clear()
        self._feedback.clear()
        self._output_back = 0
        self.trigger_refresh()

    # -- exit ------------------------------------------------------------
    def _request_exit(self, event) -> None:
        self._should_exit = True
        if self.app is not None:
            self.app.exit()

    # -- render trigger (called from event loop) ------------------------
    def trigger_refresh(self) -> None:
        """Refresh the screen. Called on the app's loop."""
        if self.app is not None and self.app.is_running:
            self.app.invalidate()

    # -- run -------------------------------------------------------------
    def run(self) -> int:
        """Run the interactive dashboard until exit, on a loop of its own.

        The background service is started first when it is not running: that
        waits for its socket, so it happens before the loop. Then
        :meth:`run_async` runs the app and its service I/O on one asyncio loop.
        """
        if self._producer is not None:
            self._producer.ensure_service()
        try:
            return asyncio.run(self.run_async())
        except Exception as exc:
            # The app's last boundary. The terminal is the shell's again, and
            # no handler is set up here: Python prints the logged error and
            # its traceback on standard error.
            logger.error("Interactive dashboard error: %s", exc, exc_info=True)
            return 1

    async def run_async(self) -> int:
        """Run the interactive dashboard on the running loop until exit.

        The producer connects first (it waits up to two seconds for the
        snapshot), then its stream task and the commands' tasks run on this
        loop beside the prompt_toolkit application. On exit, also while it
        reconnects, each of them is cancelled and awaited and the connection
        closed, so no task is left pending.
        """
        self.app = Application(
            layout=self._layout,
            key_bindings=self._kb,
            full_screen=True,
            mouse_support=True,
            min_redraw_interval=0.05,
        )
        # Esc goes back to the list (#174). prompt_toolkit takes a lone Esc as
        # the key once no byte followed it for ttimeoutlen (0.5 s by default),
        # and the command line's Esc, a count's or a Meta key's start too, once
        # no key followed it for timeoutlen (1 s): 1.5 s in all, made 0.55 s.
        # A key's bytes, and Esc with a key after it, come in one read.
        self.app.ttimeoutlen = 0.05
        self.app.timeoutlen = 0.5
        # Subscribe so the first snapshot renders immediately and any future
        # producer update refreshes the screen.
        def _on_update(snapshot: AppSnapshot):
            self.trigger_refresh()

        self.state.subscribe(_on_update)

        # The app owns the terminal: its own warnings (a stream event it
        # skipped) go to its output area, not to stderr under the screen.
        log_handler = _FeedbackLogHandler(self)
        package_logger = logging.getLogger("forgedl")
        package_logger.addHandler(log_handler)
        propagate = package_logger.propagate
        package_logger.propagate = False

        try:
            await self._before_run()
            await self.app.run_async()
        finally:
            await self._after_run()
            # A key that exits the app also invalidates it, and prompt_toolkit
            # may start that redraw's task a turn after its own cleanup: let
            # it start, then end it, so the app leaves no task behind.
            await asyncio.sleep(0)
            await self.app.cancel_and_wait_for_background_tasks()
            self.state.unsubscribe(_on_update)
            package_logger.removeHandler(log_handler)
            package_logger.propagate = propagate
        self._should_exit = False
        return 0

    async def _before_run(self) -> None:
        """Hook for subclasses to set up the service connection before the app.

        The producer connects and subscribes to the service's event stream,
        then starts its stream task on this loop, *before* the prompt_toolkit
        app starts. A failure to connect is surfaced through the connection
        state the dashboard renders, and the stream task keeps trying to
        reconnect.
        """
        if self._producer is None:
            return
        await self._producer.connect()
        # Connected or not, the app starts: when not, it shows DISCONNECTED
        # and the stream task publishes the connection as it recovers.
        self._producer.start()

    async def _after_run(self) -> None:
        """Hook for subclasses to tear down the service connection after the app."""
        if self._producer is not None:
            await self._producer.stop()

    def is_running(self) -> bool:
        return bool(self.app and self.app.is_running)


class _FeedbackLogHandler(logging.Handler):
    """Shows ForgeDL's warnings in the dashboard's output area."""

    def __init__(self, dashboard: InteractiveDashboard) -> None:
        super().__init__(level=logging.WARNING)
        self._dashboard = dashboard

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = escape(record.getMessage())
            self._dashboard._emit_feedback(Text(message, style="yellow"))
        except Exception:  # noqa: BLE001 - handleError reports it
            # A warning must never break the app. A handler that fails reports
            # its error and traceback through handleError, as logging's own
            # handlers do: logging it again could fail the same way.
            self.handleError(record)


def _name_column(names: Iterable[str], room: int | None = None) -> int:
    """The cells of the download rows' name column: the longest of ``names``
    (the names shown), at most :data:`FILENAME_WIDTH` and at most ``room``, the
    cells the window leaves it, if given (#157).

    A column as wide as the longest name lines the rows up (#117) without
    padding short names to the cap, which cut a running download's speed in an
    80-column terminal (#121). A wide character takes two cells, and so does an
    emoji of 1 cell with a skin tone, as ☝🏽 (:func:`_widened`); each name
    takes the cells tmux 3.4 draws it in, as a spacing mark, as ा, its cell
    (:func:`_cell_len`, #171).
    """
    widths = (_cell_len(name) for name in names)
    width = min(FILENAME_WIDTH, max(widths, default=0))
    return width if room is None else min(width, room)


def _fit(text: str, width: int) -> str:
    """``text`` in exactly ``width`` terminal cells, so the columns after it
    line up (#117).

    A longer text is cut, with a trailing ellipsis; a shorter one is padded
    with spaces. A wide character, as in a CJK name, takes two cells, and so
    does an emoji of 1 cell with a skin tone, as ☝🏽: the text is widened as
    its line is laid out (:func:`_widened`). It takes the cells tmux 3.4 draws
    it in, as a spacing mark, as ा, its cell (:func:`_sized`, #171).
    """
    text = _widened(text)
    if _cell_len(text) > width > 1:
        text = _sized(text, width - 1).rstrip() + "…"
    return _sized(text, width)


def _sized(text: str, width: int) -> str:
    """``text``, widened, cut or padded with spaces to ``width`` cells as tmux
    3.4 draws it (:func:`_cell_len`), as Rich's ``set_cell_size`` does by the
    cells Rich counts. A text Rich counts in fewer cells, as ന്‍x or one with a
    spacing mark, is cut before the first character that does not fit
    (:func:`_characters`), so a letter keeps its signs."""
    if _cell_len(text) == cell_len(text):
        return set_cell_size(text, width)
    kept = cells = 0
    for start, end in _characters(text):
        size = _cell_len(text[start:end])
        if cells + size > width:
            break
        kept, cells = end, cells + size
    return text[:kept] + " " * (width - cells)


def run_interactive(
    *,
    app_state: AppState | None = None,
    command_interface: CommandInterface | None = None,
    executor: CommandExecutorProtocol | None = None,
    ipc_client=None,
    producer=None,
) -> int:
    """Convenience entry point used by ``__main__``.

    When called with no arguments (the production path) this builds the shared
    ``AppState``, a ``ServiceProducer`` around the service's async IPC client
    (:class:`~forgedl.api.AsyncEventStream`), connects to the background
    service, and runs until the user exits. Every parameter is optional so
    tests can inject their own collaborators:

    * ``producer`` -- a fully wired :class:`ServiceProducer`. When provided the
      ``ipc_client``/``app_state`` fallbacks are skipped (``state`` is taken
      from the producer). This is how tests drive the UI with a fake producer.
    * ``command_interface`` / ``executor`` -- override the injected command
      layer (used by tests to observe submitted commands).
    """
    # Build defaults when called from the CLI (``run_interactive()``).
    if producer is None:
        lifecycle = get_lifecycle()
        state = app_state or AppState()
        ipc = ipc_client or AsyncEventStream.at(lifecycle.get_socket_path())
        producer = ServiceProducer(state, lifecycle, ipc)
    elif app_state is None:
        state = producer._state
    else:
        state = app_state

    dashboard = InteractiveDashboard(
        app_state=state,
        command_interface=command_interface,
        executor=executor or CommandExecutor(producer),
    )
    # Attach the producer so _before_run/_after_run can connect/stop it.
    dashboard._producer = producer

    return dashboard.run()
