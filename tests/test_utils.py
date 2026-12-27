
"""Tests for Forge-DL utility functions."""

from pathlib import Path

import pytest

from forgedl.utils import (
    calculate_progress,
    destination_key,
    filename_from_url,
    format_bytes,
    get_data_dir,
    get_database_path,
    http_url,
    numbered,
    read_url_file,
    unique_path,
)


@pytest.mark.parametrize(
    ("data_home", "expected"),
    [
        ("/srv/xdg", "/srv/xdg/forgedl"),
        ("relative/xdg", "~/.local/share/forgedl"),
        (None, "~/.local/share/forgedl"),
    ],
)
def test_data_dir_honours_xdg_data_home(
    monkeypatch: pytest.MonkeyPatch,
    data_home: str | None,
    expected: str,
) -> None:
    """The database and the chunk files share one data folder; a relative
    XDG_DATA_HOME is ignored, as the XDG spec says."""
    if data_home is None:
        monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_DATA_HOME", data_home)

    assert get_data_dir() == Path(expected).expanduser()
    assert get_database_path() == get_data_dir() / "downloads.db"


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (0, "0.0 B"),
        (512, "512.0 B"),
        (1024, "1.0 KB"),
        (1024 * 1024, "1.0 MB"),
        (1024**3, "1.0 GB"),
        (None, "Unknown"),
    ],
)
def test_format_bytes(size: int | None, expected: str) -> None:
    assert format_bytes(size) == expected


def test_format_bytes_rejects_negative_size() -> None:
    with pytest.raises(ValueError):
        format_bytes(-1)


def test_calculate_progress() -> None:
    assert calculate_progress(100, 50) == 50.0
    assert calculate_progress(100, 100) == 100.0
    assert calculate_progress(100, 0) == 0.0


def test_calculate_progress_unknown_total() -> None:
    assert calculate_progress(None, 500) == 0.0


def test_calculate_progress_zero_total() -> None:
    assert calculate_progress(0, 0) == 0.0


@pytest.mark.parametrize(
    ("total", "downloaded"),
    [
        (100, -1),
        (-1, 0),
        (100, 101),
    ],
)
def test_calculate_progress_rejects_invalid_values(
    total: int,
    downloaded: int,
) -> None:
    with pytest.raises(ValueError):
        calculate_progress(total, downloaded)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        # A plain name is kept as it is, decoded.
        ("/files/report.pdf", "report.pdf"),
        ("/files/a%20b%5B1%5D.tar.gz", "a b[1].tar.gz"),
        ("/files/caf%C3%A9.txt", "café.txt"),
        ("/dir/", "dir"),
        # An encoded slash ends a part as a plain one does (#84).
        ("/..%2Fx", "x"),
        ("/%2Ftmp%2Fx", "x"),
        ("/%2Ftmp%2Fforgedl-absolute.bin", "forgedl-absolute.bin"),
        ("/a%2F..%2F..%2Fx", "x"),
        ("/a%2f..%2f..%2fx", "x"),
        ("/..%5C..%5Cx", "x"),
        ("/x%2F", "download.bin"),
        # No name, or only . or ..: the fallback.
        ("/%2E%2E", "download.bin"),
        ("/%2E", "download.bin"),
        ("/..", "download.bin"),
        ("/", "download.bin"),
        ("", "download.bin"),
        # Control characters go: NUL alone leaves no name.
        ("/%00", "download.bin"),
        ("/a%00b%0A.bin", "ab.bin"),
        ("/%20%20", "download.bin"),
        # A leading ~ is not read as a home folder.
        ("/~", "_"),
        ("/%7Eroot", "_root"),
        ("/a~b", "a~b"),
    ],
)
def test_filename_from_url_is_one_name_in_a_folder(path: str, expected: str) -> None:
    name = filename_from_url(f"http://example.test{path}?q=%2Fetc")

    assert name == expected
    assert Path(name).name == name
    assert (Path("/folder") / name).parent == Path("/folder")


def test_filename_from_url_keeps_a_name_within_255_bytes() -> None:
    name = filename_from_url("http://example.test/" + "%C3%A9" * 200)

    assert name == "é" * 127
    assert len(name.encode("utf-8")) <= 255


def test_destination_key_is_one_for_every_way_of_writing_a_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(tmp_path)

    assert destination_key("a.bin") == tmp_path.resolve() / "a.bin"
    assert destination_key("./a.bin") == destination_key(tmp_path / "a.bin")
    assert destination_key("~/a.bin") == destination_key(home / "a.bin")
    assert destination_key(tmp_path / "link" / "a.bin") == destination_key(
        tmp_path / "real" / "a.bin"
    )


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("setup.bin", "setup (2).bin"),
        ("a.tar.gz", "a (2).tar.gz"),
        ("v1.2.zip", "v1.2 (2).zip"),
        ("README", "README (2)"),
    ],
)
def test_numbered_puts_the_number_before_the_suffix(name: str, expected: str) -> None:
    assert numbered(Path("/d") / name, 2) == Path("/d") / expected


def test_unique_path_passes_taken_destinations_and_files(tmp_path: Path) -> None:
    (tmp_path / "setup (1).bin").write_bytes(b"mine")
    taken = {destination_key(tmp_path / "setup.bin")}

    assert unique_path(tmp_path / "setup.bin", taken) == tmp_path / "setup (2).bin"
    assert unique_path(tmp_path / "other.bin", taken) == tmp_path / "other.bin"


class TestHttpUrl:
    """The URL a download records and fetches. A scheme is read whatever its
    case (RFC 3986), and the spaces around a URL are no part of it: before,
    ``HTTP://`` and `` http://`` passed the check, were recorded, and failed
    at once, 'Only HTTP and HTTPS URLs are supported'."""

    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("http://example.com/a.bin", "http://example.com/a.bin"),
            ("HTTP://example.com/a.bin", "http://example.com/a.bin"),
            ("Https://Example.com/A.bin", "https://Example.com/A.bin"),
            (" http://example.com/a.bin", "http://example.com/a.bin"),
            ("\thttps://example.com/a b.bin  \n", "https://example.com/a b.bin"),
        ],
    )
    def test_a_url_it_takes(self, url: str, expected: str) -> None:
        assert http_url(url) == expected

    @pytest.mark.parametrize(
        "url",
        [
            "ftp://example.com/a.bin",
            "example.com/a.bin",
            "https://",
            "",
            " ",
            # urlsplit takes off a control character before the scheme.
            "\x01http://example.com/a.bin",
        ],
    )
    def test_a_url_that_is_not_http_is_refused(self, url: str) -> None:
        with pytest.raises(
            ValueError,
            match="^Invalid URL: only HTTP and HTTPS URLs are supported$",
        ):
            http_url(url)

    @pytest.mark.parametrize(
        ("url", "cause"),
        [
            ("https://:443/x", "Invalid URL: it names no host"),
            ("http://user@/x", "Invalid URL: it names no host"),
            ("http://host:99999/x", "Invalid URL: its port is not a number from 0 to 65535"),
            ("http://host:x/x", "Invalid URL: its port is not a number from 0 to 65535"),
            ("http://[::1/x", "Invalid URL: its host cannot be read (Invalid IPv6 URL)"),
        ],
    )
    def test_a_url_no_request_can_fetch_is_refused_naming_why(
        self, url: str, cause: str
    ) -> None:
        """Before, such a URL was taken, retried 4 times, and failed 'Download
        failed after 4 attempts: <the URL>'."""
        with pytest.raises(ValueError) as refused:
            http_url(url)
        assert str(refused.value) == cause

    @pytest.mark.parametrize(
        "url",
        [
            "http://example.com/f/in\ttab.bin",
            "http://example.com/f/in\nline.bin",
            "http://example.com/f/in\rline.bin",
            "http://example.com:80\n80/f.bin",
            "http://exam\tple.com/f.bin",
            "https://example.com/f.bin?a=1\tb",
        ],
    )
    def test_a_url_with_a_tab_or_line_break_inside_is_refused(
        self, url: str
    ) -> None:
        """urlsplit and yarl take a tab or a line break out wherever it is.
        Before, such a URL was recorded with it and fetched without it: the
        server saw /f/intab.bin, and a line break in the port made the URL
        recorded span two lines."""
        with pytest.raises(ValueError) as refused:
            http_url(url)
        assert str(refused.value) == "Invalid URL: it holds a tab or a line break"


class TestReadUrlFile:
    """The file of URLs that ``download -i`` and the app read (#124, from
    upstream's tests)."""

    def test_its_urls_in_order_without_blank_lines_or_comments(
        self, tmp_path: Path
    ) -> None:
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

    def test_its_urls_are_the_ones_fetched(self, tmp_path: Path) -> None:
        url_file = tmp_path / "urls.txt"
        url_file.write_text("HTTP://example.com/a\nHttps://example.com/B\n")
        assert read_url_file(url_file) == [
            "http://example.com/a",
            "https://example.com/B",
        ]

    def test_a_line_that_is_not_a_url_is_named(self, tmp_path: Path) -> None:
        url_file = tmp_path / "urls.txt"
        url_file.write_text("https://example.com/a\nnotaurl\n")
        with pytest.raises(ValueError, match=r"Invalid URL on line\(s\): 2"):
            read_url_file(url_file)

    def test_a_line_with_a_tab_inside_its_url_is_named(self, tmp_path: Path) -> None:
        """Its URL would be fetched without the tab (#155)."""
        url_file = tmp_path / "urls.txt"
        url_file.write_text("https://example.com/a\nhttps://example.com/in\ttab\n")
        with pytest.raises(ValueError, match=r"Invalid URL on line\(s\): 2"):
            read_url_file(url_file)

    def test_a_file_with_no_url_is_refused(self, tmp_path: Path) -> None:
        url_file = tmp_path / "urls.txt"
        url_file.write_text("\n\n# only comments\n")
        with pytest.raises(ValueError, match="no URLs"):
            read_url_file(url_file)

    def test_a_missing_file_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="Cannot read input file"):
            read_url_file(tmp_path / "missing.txt")
