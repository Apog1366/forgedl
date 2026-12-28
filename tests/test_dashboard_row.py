"""Tests for one download's row in the interactive app (#16).

The row is Rich markup; these tests read its plain text, as the screen shows
it. The bar is 20 cells in all (filled ``#``, blank ``-``) at every
percentage, and only a running download shows a speed. The rows' file names
take one column, as wide as the longest name shown, at most 30 cells (#117,
#121), and less in a window too narrow for it and a running download's speed
(#157).
"""

from __future__ import annotations

import re

import pytest
from prompt_toolkit.layout.mouse_handlers import MouseHandlers
from prompt_toolkit.layout.screen import Screen, WritePosition
from rich.cells import cell_len
from rich.console import Console
from rich.text import Text

from forgedl.interactive.app import (
    FILENAME_MIN_WIDTH,
    FILENAME_WIDTH,
    PROGRESS_BAR_WIDTH,
    ROW_WIDTH,
    SPEED_WIDTH,
    InteractiveDashboard,
)
from forgedl.interactive.app_state import AppSnapshot, AppState, DownloadView
from forgedl.models import DownloadStatus

# The bar, then the percentage: "##########---------- 50.0%".
BAR = re.compile(r"(#*)(-*) +\d+\.\d%")


def _view(
    status: str = "downloading",
    downloaded: int = 0,
    total: int | None = 200,
    speed: float = 0.0,
    name: str = "a.bin",
    download_id: int = 1,
) -> DownloadView:
    return DownloadView(
        id=download_id,
        url="http://127.0.0.1:9/a.bin",
        output_path=f"/downloads/{name}",
        status=status,
        downloaded_bytes=downloaded,
        total_bytes=total,
        error=None,
        progress=100.0 * downloaded / total if total else 0.0,
        speed_bytes_per_sec=speed,
    )


@pytest.fixture
def row():
    dashboard = InteractiveDashboard(app_state=AppState())

    def render(view: DownloadView) -> str:
        return Text.from_markup(dashboard._render_download_row(view)).plain

    return render


def _bar(text: str) -> tuple[int, int]:
    """The filled and blank cells of a row's bar."""
    match = BAR.search(text)
    assert match, text
    return len(match.group(1)), len(match.group(2))


def _dashboard(*views: DownloadView) -> InteractiveDashboard:
    state = AppState()
    state.publish(AppSnapshot(downloads=views))
    return InteractiveDashboard(app_state=state)


def _rows(*views: DownloadView) -> list[str]:
    """The download rows the app shows for ``views``, in order."""
    dashboard = _dashboard(*views)
    drawn = dashboard._render(dashboard.state.snapshot).plain.splitlines()
    return [line for line in drawn if line.startswith("  #")]


def _completed(name: str, download_id: int = 1) -> DownloadView:
    return _view(status="completed", downloaded=200, name=name, download_id=download_id)


def _window(*views: DownloadView, columns: int, console: int | None = None) -> list[str]:
    """The lines the app's output area shows for ``views`` in a window
    ``columns`` cells wide and 24 lines high, drawn as the app draws it: Rich
    lays the text out at the window's width, whatever its console's (#141),
    which is ``console`` cells wide (by default as wide as the window)."""
    dashboard = _dashboard(*views)
    dashboard._console = Console(width=console or columns)
    screen = Screen()
    dashboard._render_output().write_to_screen(
        screen,
        MouseHandlers(),
        WritePosition(xpos=0, ypos=0, width=columns, height=24),
        parent_style="",
        erase_bg=False,
        z_index=None,
    )
    return [
        "".join(screen.data_buffer[y][x].char for x in range(columns)).rstrip()
        for y in range(24)
    ]


class TestBar:
    @pytest.mark.parametrize(
        ("downloaded", "filled", "shown"),
        [(0, 0, "  0.0%"), (100, 10, " 50.0%"), (200, 20, "100.0%")],
    )
    def test_the_bar_is_20_cells_and_filled_by_the_percentage(
        self, row, downloaded: int, filled: int, shown: str
    ) -> None:
        """Before #16 a full 20 blank cells followed the filled ones, so the
        bar was 40 cells and only half of it was filled at 100%."""
        text = row(_view(downloaded=downloaded))
        assert shown in text
        assert _bar(text) == (filled, PROGRESS_BAR_WIDTH - filled)
        assert PROGRESS_BAR_WIDTH == 20

    @pytest.mark.parametrize(
        ("downloaded", "filled"),
        [(1, 0), (9, 0), (10, 1), (139, 13), (199, 19)],
    )
    def test_the_filled_cells_are_rounded_down(
        self, row, downloaded: int, filled: int
    ) -> None:
        assert _bar(row(_view(downloaded=downloaded, total=200))) == (
            filled,
            PROGRESS_BAR_WIDTH - filled,
        )

    def test_a_percentage_shown_as_100_has_a_full_bar(self, row) -> None:
        """99.96% is shown as 100.0%, so its bar is full too."""
        text = row(_view(downloaded=9996, total=10000))
        assert "100.0%" in text
        assert _bar(text) == (20, 0)

    def test_a_finished_download_has_a_full_bar(self, row) -> None:
        text = row(_view(status="completed", downloaded=200, total=200))
        assert _bar(text) == (20, 0)


# The bar, blank, then the percentage of a download whose size is not known.
UNKNOWN = " " + "-" * PROGRESS_BAR_WIDTH + "     ?%"


class TestAnUnknownSize:
    """Line 2 of #169's QA digest: 4 slow downloads started one by one, the
    4th waiting with no byte in and no size known (``info 4``: Total:
    Unknown). Its row read ``downloading ###################- 99.0%``: the
    app gave 99.0% to any running download with no size."""

    def test_the_issues_way_to_see_it(self, row) -> None:
        """No byte in, no size, no speed: a blank bar, and ?% for its
        percentage, in the same 6 cells."""
        text = row(_view(downloaded=0, total=None))

        assert text.endswith(" downloading " + UNKNOWN[1:])
        assert "99.0%" not in text
        assert "#" not in text.split("downloading")[1]

    @pytest.mark.parametrize("status", list(DownloadStatus))
    def test_with_bytes_in_and_in_any_status(self, row, status) -> None:
        """A download in one stream with no size given has its bytes in and
        none of a total; so has one paused or failed. Only a running one
        shows its speed."""
        text = row(_view(status=status.value, downloaded=150, total=None, speed=2048))

        speed = " 2.0 KB/s" if status is DownloadStatus.DOWNLOADING else ""
        assert text.endswith(UNKNOWN + speed)

    def test_its_columns_line_up_with_a_known_sizes(self) -> None:
        unknown = _view(downloaded=0, total=None)
        rows = _rows(unknown, _view(downloaded=100, download_id=2))

        assert [len(text) for text in rows] == [len(rows[1])] * 2
        assert rows[0].index("?%") == rows[1].index("%") - 1

    @pytest.mark.parametrize("status", ["downloading", "completed"])
    def test_a_file_of_0_bytes_is_all_in(self, row, status: str) -> None:
        """Its size is known: all of its 0 bytes are in, as ``download``'s
        watch shows it (#90). A running one had 99.0%, a stopped one 0.0%."""
        text = row(_view(status=status, downloaded=0, total=0))

        assert "100.0%" in text
        assert _bar(text) == (PROGRESS_BAR_WIDTH, 0)


class TestSpeed:
    @pytest.mark.parametrize("status", list(DownloadStatus))
    def test_only_a_downloading_download_shows_its_speed(
        self, row, status: DownloadStatus
    ) -> None:
        """Before #16 a finished download kept the last speed the service
        sent. Verifying is not running either: no bytes come in while the
        file is checked."""
        text = row(_view(status=status.value, downloaded=100, speed=2048.0))
        if status is DownloadStatus.DOWNLOADING:
            assert text.endswith(" 2.0 KB/s")
        else:
            assert "/s" not in text

    def test_there_are_eight_states(self) -> None:
        assert {s.value for s in DownloadStatus} == {
            "pending",
            "downloading",
            "verifying",
            "verified",
            "completed",
            "paused",
            "failed",
            "cancelled",
        }

    def test_a_downloading_download_at_no_speed_shows_none(self, row) -> None:
        assert "/s" not in row(_view(downloaded=100, speed=0.0))


class TestColumns:
    """The file names take one column, as wide as the longest name shown and at
    most 30 cells, so the status, the bar and the percentage start at the same
    columns in every row whatever each name's length (#117). Before #117,
    'app1.bin', '[x] y.bin' and 'i2.bin' each put them elsewhere; with #117 the
    column was always 30 cells, which cut a running download's speed in an
    80-column terminal (#121)."""

    NAMES = [
        "app1.bin",
        "[x] y.bin",
        "i2.bin",
        "n" * 26 + ".bin",  # 30 cells
        "a-name-longer-than-thirty-cells.bin",  # cut, with an ellipsis
        "日本語のファイル.bin",  # wide characters: two cells each
        "日本語のファイル名がとても長いです.bin",  # cut in the middle of one
    ]
    # A name of 30 cells: shown with it, the column is as wide as it may be.
    WIDEST = "n" * 26 + ".bin"

    @staticmethod
    def _columns(text: str) -> tuple[int, int, int]:
        """The cells before the status, the bar and the percentage."""
        status = text.index(" completed ") + 1
        bar = BAR.search(text)
        assert bar, text
        percent = text.index("100.0%")
        return tuple(cell_len(text[:at]) for at in (status, bar.start(), percent))

    def test_the_status_bar_and_percentage_start_at_the_same_columns(self) -> None:
        rows = _rows(*(_completed(name, i) for i, name in enumerate(self.NAMES, 1)))
        # "  #1    " (8 cells), the name (30), a space: the status at 39; its 11
        # cells and a space: the bar at 51; its 20 and a space: the percentage.
        assert len(rows) == len(self.NAMES)
        assert {self._columns(text) for text in rows} == {(39, 51, 72)}
        assert FILENAME_WIDTH == 30

    def test_short_names_line_up_in_a_column_as_wide_as_the_longest(self) -> None:
        rows = _rows(*(_completed(name, i) for i, name in enumerate(self.NAMES[:3], 1)))
        # The name column is '[x] y.bin''s 9 cells: the status at 18, the bar at
        # 30 and the percentage at 51.
        assert {self._columns(text) for text in rows} == {(18, 30, 51)}

    @pytest.mark.parametrize(
        ("names", "width"),
        [
            (["a.bin", "run.iso"], 7),  # short names only
            (["app1.bin", "[x] y.bin", "i2.bin"], 9),
            (["a.bin"], 5),  # one row: its own name
            (["a.bin", "n" * 26 + ".bin"], 30),
            (["a.bin", "a-name-longer-than-thirty-cells.bin"], 30),  # at most 30
            (["a.bin", "日本語のファイル.bin"], 20),  # 8 wide characters and .bin
            (["日本語のファイル名がとても長いです.bin", "a.bin"], 30),
        ],
    )
    def test_the_name_column_is_the_longest_names_width_at_most_30(
        self, names: list[str], width: int
    ) -> None:
        rows = _rows(*(_completed(name, i) for i, name in enumerate(names, 1)))
        # "  #1    " (8 cells), the name column, a space: the status.
        assert {self._columns(text)[0] for text in rows} == {8 + width + 1}

    @pytest.mark.parametrize(
        ("name", "shown"),
        [
            ("app1.bin", "app1.bin" + " " * 22),
            ("n" * 26 + ".bin", "n" * 26 + ".bin"),
            (
                "a-name-longer-than-thirty-cells.bin",
                "a-name-longer-than-thirty-cel…",
            ),
            ("日本語のファイル名がとても長いです.bin", "日本語のファイル名がとても長… "),
        ],
    )
    def test_the_name_is_padded_or_cut_to_a_30_cell_column(
        self, name: str, shown: str
    ) -> None:
        rows = _rows(_completed(name), _completed(self.WIDEST, 2))
        assert rows[0].startswith(f"  #1    {shown} completed ")
        assert cell_len(shown) == FILENAME_WIDTH

    @pytest.mark.parametrize(
        ("names", "shown"),
        [
            (["a.bin", "run.iso"], ["a.bin  ", "run.iso"]),
            (
                ["a.bin", "日本語のファイル.bin"],
                ["a.bin" + " " * 15, "日本語のファイル.bin"],
            ),
        ],
    )
    def test_a_shorter_name_is_padded_to_the_longest(
        self, names: list[str], shown: list[str]
    ) -> None:
        rows = _rows(*(_completed(name, i) for i, name in enumerate(names, 1)))
        assert [row[: row.index(" completed ")] for row in rows] == [
            f"  #{i:<4} {name}" for i, name in enumerate(shown, 1)
        ]


class TestTerminalWidth:
    """A row whose name is short fits a narrow terminal (#121). With every name
    padded to 30 cells (#117), a row was 78 cells before its speed: an
    80-column terminal cut a running download's speed, and a 60-column one the
    percentage and half the bar of every row.

    The screen is drawn as the app draws it, in a window ``columns`` cells
    wide: Rich lays the text out at the window's width, whatever its console's
    (#141). The console is as wide as the window, or wider, as with a
    ``COLUMNS`` wider than the terminal."""

    COMPLETED = _completed("a.bin")
    RUNNING = _view(
        downloaded=132,
        total=1000,
        speed=4.6 * 1024 * 1024,
        name="run.iso",
        download_id=16,
    )

    def _screen(self, columns: int, console: int) -> list[str]:
        return _window(self.COMPLETED, self.RUNNING, columns=columns, console=console)

    @pytest.mark.parametrize("console", [80, 200])
    def test_a_running_row_shows_its_speed_at_80_columns(self, console: int) -> None:
        lines = self._screen(80, console)
        assert (
            "  #16   run.iso downloading ##------------------  13.2% 4.6 MB/s" in lines
        )
        assert "  #1    a.bin   completed   #################### 100.0%" in lines

    @pytest.mark.parametrize("console", [60, 200])
    def test_a_completed_row_shows_its_bar_and_percentage_at_60_columns(
        self, console: int
    ) -> None:
        lines = self._screen(60, console)
        assert "  #1    a.bin   completed   #################### 100.0%" in lines


def _running(
    name: str, download_id: int = 1, speed: float = 2.7 * 1024 * 1024
) -> DownloadView:
    return _view(
        downloaded=132, total=1000, speed=speed, name=name, download_id=download_id
    )


class TestTheNameColumnGivesWay:
    """At 80 columns a running download's speed went alone to the first column
    of the next line once a name shown was over 21 cells, and every running row
    took two lines: the name column was as wide as the longest name, up to 30
    cells (#121), and a row 48 cells and that column before its speed (#157).
    The column now gives way to the window's width: while a download runs it
    leaves room for the widest speed, " 1023.9 KB/s", and it is never narrower
    than 10 cells."""

    LONG = "live-a-rather-long-name-for-the-row.bin"  # 39 cells

    @staticmethod
    def _rows(lines: list[str]) -> list[str]:
        """The lines from the first row to the count line."""
        return lines[3 : lines.index(next(x for x in lines if x.startswith("Down")))]

    @pytest.mark.parametrize("console", [80, 200])
    def test_the_issues_way_to_see_it(self, console: int) -> None:
        lines = _window(
            _running(self.LONG), _running("short.bin", 2), columns=80, console=console
        )
        assert lines[3:6] == [
            "  #1    live-a-rather-long-… downloading ##------------------  13.2% 2.7 MB/s",
            "  #2    short.bin            downloading ##------------------  13.2% 2.7 MB/s",
            "Downloads: 2",
        ]

    def test_the_widest_speed_ends_its_row_at_80_columns(self) -> None:
        lines = _window(
            _running("n" * 26 + ".bin", speed=1023.9 * 1024), columns=80
        )
        assert lines[3:5] == [
            "  #1    nnnnnnnnnnnnnnnnnnn… downloading ##------------------  13.2% "
            "1023.9 KB/s",
            "Downloads: 1",
        ]
        assert len(lines[3]) == 80
        assert SPEED_WIDTH == len(" 1023.9 KB/s")

    @pytest.mark.parametrize("columns", [70, 71, 75, 79, 80, 81, 89, 90, 91, 120])
    def test_a_running_row_takes_one_line_in_a_window_of_70_columns_or_more(
        self, columns: int
    ) -> None:
        lines = _window(
            _running(self.LONG, speed=1023.9 * 1024),
            _running("short.bin", 2),
            _completed("n" * 26 + ".bin", 3),
            columns=columns,
        )
        rows = self._rows(lines)
        assert len(rows) == 3
        assert rows[0].endswith(" 1023.9 KB/s")
        assert rows[1].endswith(" 2.7 MB/s")
        # The name column: what the window leaves it, 10 cells at least and
        # 30 at most; the status starts after it and a space.
        name = min(FILENAME_WIDTH, columns - ROW_WIDTH - SPEED_WIDTH)
        assert name >= FILENAME_MIN_WIDTH
        assert {row.index(" downloading ") for row in rows[:2]} == {8 + name}
        assert rows[2].index(" completed ") == 8 + name
        assert ROW_WIDTH + SPEED_WIDTH + FILENAME_MIN_WIDTH == 70

    @pytest.mark.parametrize("columns", [70, 80, 120])
    def test_a_name_with_skin_tones_takes_one_line(self, columns: int) -> None:
        """A thumbs up with a skin tone (👍🏽) was 4 cells to prompt_toolkit,
        2 to Rich: at 80 columns, a running row named
        👍🏽👍🏽👍🏽-ok-long-name.bin put its speed alone on the next line."""
        thumbs = "\U0001f44d\U0001f3fd" * 3 + "-ok-long-name.bin"
        lines = _window(_running(thumbs, speed=1023.9 * 1024), columns=columns)
        rows = self._rows(lines)
        assert len(rows) == 1
        assert rows[0].startswith("  #1    " + thumbs[:2])
        assert rows[0].endswith(" 1023.9 KB/s")

    def test_the_columns_stay_as_the_speed_changes(self) -> None:
        """The room kept is the widest speed's, whatever the speed shown."""
        status = {
            _window(_running(self.LONG, speed=speed), columns=80)[3].index(" down")
            for speed in (0, 512, 2.7 * 1024 * 1024, 1023.9 * 1024, 9.9 * 1024**3)
        }
        assert status == {8 + 20}

    def test_with_no_download_running_the_column_keeps_its_30_cells(self) -> None:
        """No speed needs room: at 80 columns a row of a 30-cell name is 78
        cells, as with #121."""
        widest = "n" * 26 + ".bin"
        lines = _window(_completed(widest), _completed("a.bin", 2), columns=80)
        assert self._rows(lines) == [
            f"  #1    {widest} completed   #################### 100.0%",
            f"  #2    {'a.bin':<30} completed   #################### 100.0%",
        ]

    def test_a_short_name_keeps_its_own_column(self) -> None:
        """A longest name shorter than the room still makes the column
        narrower (#121)."""
        lines = _window(_running("a.bin"), columns=65)
        assert lines[3] == "  #1    a.bin downloading ##------------------  13.2% 2.7 MB/s"

    @pytest.mark.parametrize(
        ("columns", "shown"),
        [(58, "live-a-ra…"), (60, "live-a-rath…"), (69, "live-a-rather-long-n…")],
    )
    def test_under_70_columns_the_speed_goes_on_the_next_line(
        self, columns: int, shown: str
    ) -> None:
        """Leaving the speed room there would cut the name under 10 cells, which
        tells too little: the rest of the row fits, and the speed goes on the
        next line."""
        lines = _window(_running(self.LONG), columns=columns)
        assert lines[3:6] == [
            f"  #1    {shown} downloading ##------------------  13.2%",
            "2.7 MB/s",
            "Downloads: 1",
        ]
        assert len(lines[3]) == columns

    def test_under_58_columns_no_name_is_cut_for_the_window(self) -> None:
        """No row fits there with a name of 10 cells: each row takes two
        lines whatever its name, so the name is shown as it is at 80 columns."""
        widest = "n" * 26 + ".bin"
        lines = _window(_completed(widest), _running("a.bin", 2), columns=57)
        assert self._rows(lines) == [
            f"  #1    {widest} completed",
            "#################### 100.0%",
            f"  #2    {'a.bin':<30} downloading",
            "##------------------  13.2% 2.7 MB/s",
        ]

    def test_an_id_of_5_digits_takes_its_cell_from_the_name(self) -> None:
        lines = _window(_running(self.LONG, 12345), _running("a.bin", 2), columns=80)
        assert self._rows(lines) == [
            "  #12345 live-a-rather-long… downloading ##------------------  13.2% "
            "2.7 MB/s",
            "  #2    a.bin               downloading ##------------------  13.2% "
            "2.7 MB/s",
        ]
