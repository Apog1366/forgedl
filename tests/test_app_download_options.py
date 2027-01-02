"""The interactive app's ``download`` reads its options as the CLI does (#157).

``download -i`` or ``download -o`` with nothing after it, or an option it does
not take (``download -x URL``), sent the option itself to the service as a URL:
the answer was ``Added 0 download(s).`` (1 with the URL) and ``Error: Invalid
URL: only HTTP and HTTPS URLs are supported``, naming neither the option nor
what was missing. Such a command now sends nothing and says what is wrong, as
does ``download -i FILE URL``, which added the file's URLs and dropped URL.

The commands are typed as the app reads them (``CommandInterface.parse``) and
their answers drawn as its output area shows them. The service is a stand-in
that checks each URL as the service does (``http_url``) and records what it
was sent.

An argument in quotes is one, without them, as the CLI's download gets it
from the shell (#180): ``download -o 'my file.bin' URL`` saved the URL as
``'my`` and answered ``Error: Invalid URL`` for ``file.bin'``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import forgedl.api as api
from forgedl.interactive.app import CommandExecutor, InteractiveDashboard
from forgedl.interactive.app_state import AppState
from forgedl.utils import http_url

URL = "http://127.0.0.1:9/a.bin"


class Service:
    """Takes each download whose URL the service would, and records it."""

    def __init__(self) -> None:
        self.added: list[dict] = []

        async def send(method: str, params: dict):
            assert method == "ADD_DOWNLOAD", method
            try:
                http_url(params["url"])
            except ValueError as exc:
                return True, {"error": {"code": 400, "message": str(exc)}}, None
            self.added.append(params)
            return True, {"download_id": len(self.added), "status": "pending"}, None

        self.api = api.AsyncServiceAPI(send)


@pytest.fixture
def service() -> Service:
    return Service()


@pytest.fixture
def typed(service: Service):
    """Type a command in the app; return the lines its answer shows."""

    async def typed(text: str) -> list[str]:
        dashboard = InteractiveDashboard(app_state=AppState())
        parsed = dashboard.command.parse(text)
        assert dashboard.command.validate(parsed) is None
        feedback = await CommandExecutor(service).execute(parsed, None)
        dashboard._emit_feedback(feedback)
        drawn = dashboard._render(dashboard.state.snapshot).plain.splitlines()
        return drawn[drawn.index("Output:") + 1 :]

    return typed


FILE = "Error: {} needs the path of a file of URLs after it: download -i FILE"
PATH = "Error: {} needs a path after it: download -o PATH <URL>"
UNKNOWN = "Error: Unknown option {}: download takes -o PATH and -i FILE"


class TestAnOptionWithNothingAfterIt:
    async def test_the_issues_way_to_see_it(self, typed, service) -> None:
        """``download -i`` was 'Added 0 download(s).' and the service's
        refusal of '-i' as a URL."""
        assert await typed("download -i") == [FILE.format("-i")]
        assert service.added == []

    @pytest.mark.parametrize(
        ("text", "shown"),
        [
            ("download --input", FILE.format("--input")),
            ("download -o", PATH.format("-o")),
            ("download --output", PATH.format("--output")),
            (f"download {URL} -o", PATH.format("-o")),
            (f"download -o out.bin {URL} -i", FILE.format("-i")),
        ],
    )
    async def test_each_says_what_it_needs_and_nothing_is_sent(
        self, typed, service, text: str, shown: str
    ) -> None:
        assert await typed(text) == [shown]
        assert service.added == []


class TestAnOptionDownloadDoesNotTake:
    async def test_the_issues_way_to_see_it(self, typed, service) -> None:
        """``download -x URL`` was 'Added 1 download(s).' and the service's
        refusal of '-x' as a URL."""
        assert await typed(f"download -x {URL}") == [UNKNOWN.format("-x")]
        assert service.added == []

    @pytest.mark.parametrize(
        ("text", "option"),
        [
            (f"download {URL} -x", "-x"),
            (f"download -w {URL}", "-w"),  # the CLI's --watch
            (f"download --input-file urls.txt {URL}", "--input-file"),
            (f"download --output=a.bin {URL}", "--output=a.bin"),
            (f"download {URL} -o a.bin --verbose", "--verbose"),
        ],
    )
    async def test_it_is_named_and_nothing_is_sent(
        self, typed, service, text: str, option: str
    ) -> None:
        assert await typed(text) == [UNKNOWN.format(option)]
        assert service.added == []

    async def test_it_is_shown_as_typed(self, typed) -> None:
        """Typed text in an answer is escaped (#48)."""
        assert await typed(f"download -[bold]x {URL}") == [UNKNOWN.format("-[bold]x")]


BOTH = "Error: Provide a URL or {} FILE, not both."
T3 = "http://127.0.0.1:9/t3.bin"


class TestAFileOfURLsAndAURL:
    """Line 7 of the QA digest: ``download -i two.txt URL``, two.txt holding 2
    URLs, answered 'Added 2 download(s) from two.txt.' and never added URL,
    where the CLI refuses a URL with --input-file: 'Provide a URL or
    --input-file, not both.'"""

    @pytest.fixture(autouse=True)
    def two_txt(self, tmp_path, monkeypatch) -> None:
        monkeypatch.chdir(tmp_path)
        Path("two.txt").write_text(
            "http://127.0.0.1:9/t1.bin\nhttp://127.0.0.1:9/t2.bin\n"
        )

    async def test_the_issues_way_to_see_it(self, typed, service) -> None:
        assert await typed(f"download -i two.txt {T3}") == [BOTH.format("-i")]
        assert service.added == []

    @pytest.mark.parametrize(
        ("text", "option"),
        [
            (f"download {T3} -i two.txt", "-i"),
            (f"download --input two.txt {T3}", "--input"),
            (f"download -o out.bin -i two.txt {T3}", "-i"),
            ("download -i two.txt two.txt", "-i"),  # a path in the URL's place
        ],
    )
    async def test_nothing_is_sent(self, typed, service, text: str, option: str) -> None:
        assert await typed(text) == [BOTH.format(option)]
        assert service.added == []

    async def test_the_file_alone_still_works(self, typed, service) -> None:
        assert await typed("download -i two.txt") == [
            "Added 2 download(s) from two.txt."
        ]
        assert [a["url"].rsplit("/", 1)[1] for a in service.added] == [
            "t1.bin",
            "t2.bin",
        ]


class TestTheOptionsStillWork:
    async def test_a_url_and_o(self, typed, service, tmp_path, monkeypatch) -> None:
        monkeypatch.chdir(tmp_path)
        assert await typed(f"download {URL} -o out.bin") == ["Added 1 download(s)."]
        assert [(a["url"], a["output_path"]) for a in service.added] == [
            (URL, str(tmp_path / "out.bin"))
        ]

    async def test_a_value_that_starts_with_a_dash(
        self, typed, service, tmp_path, monkeypatch
    ) -> None:
        """What follows -o or -i is its value, as in the CLI."""
        monkeypatch.chdir(tmp_path)
        assert await typed(f"download -o -x.bin {URL}") == ["Added 1 download(s)."]
        assert service.added[0]["output_path"] == str(tmp_path / "-x.bin")

    @pytest.mark.parametrize("text", ["download -i -urls.txt", "-urls.txt"])
    async def test_a_file_of_urls_whose_name_starts_with_a_dash(
        self, typed, service, tmp_path, monkeypatch, text: str
    ) -> None:
        """A path, typed alone or given to download, is not an option: text
        read as a path is a file of URLs (#124)."""
        monkeypatch.chdir(tmp_path)
        Path("-urls.txt").write_text(f"{URL}\n")
        assert await typed(text) == ["Added 1 download(s) from -urls.txt."]
        assert [a["url"] for a in service.added] == [URL]

    async def test_download_urls_txt_with_a_dash(
        self, typed, service, tmp_path, monkeypatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        Path("-urls.txt").write_text(f"{URL}\n")
        assert await typed("download -urls.txt") == [
            "Added 1 download(s) from -urls.txt."
        ]


class TestQuotes:
    @pytest.mark.parametrize(
        ("typed_path", "name"),
        [
            ("'x.bin'", "x.bin"),
            ("'my file.bin'", "my file.bin"),
            ('"my file.bin"', "my file.bin"),
            ("'my  file'.bin", "my  file.bin"),
            ("sub/'my file.bin'", "sub/my file.bin"),
            ("\"it's here.bin\"", "it's here.bin"),
            ("""'it'"'"'s here.bin'""", "it's here.bin"),
            ("it's.bin", "it's.bin"),  # an apostrophe in a word is text
            ("a\\b.bin", "a\\b.bin"),  # and so is a backslash
        ],
    )
    async def test_o_takes_a_quoted_name_as_the_shell_gives_it(
        self, typed, service, tmp_path, monkeypatch, typed_path: str, name: str
    ) -> None:
        monkeypatch.chdir(tmp_path)
        assert await typed(f"download -o {typed_path} {URL}") == [
            "Added 1 download(s)."
        ]
        assert [(a["url"], a["output_path"]) for a in service.added] == [
            (URL, str(tmp_path / name))
        ]

    @pytest.mark.parametrize("text", [f"download '{URL}'", f'"{URL}"', f"'{URL}'"])
    async def test_a_url_in_quotes(self, typed, service, text: str) -> None:
        assert await typed(text) == ["Added 1 download(s)."]
        assert [a["url"] for a in service.added] == [URL]

    async def test_a_url_keeps_the_quotes_in_it(self, typed, service) -> None:
        """A URL may hold an apostrophe: a pasted one is sent as copied."""
        urls = ["http://127.0.0.1:9/'a'.bin", "http://127.0.0.1:9/it's.bin"]
        assert await typed("download " + " ".join(urls)) == ["Added 2 download(s)."]
        assert [a["url"] for a in service.added] == urls

    @pytest.mark.parametrize(
        "text", ["download -i 'my urls.txt'", "download 'my urls.txt'", "'my urls.txt'"]
    )
    async def test_a_quoted_file_of_urls(
        self, typed, service, tmp_path, monkeypatch, text: str
    ) -> None:
        monkeypatch.chdir(tmp_path)
        Path("my urls.txt").write_text(f"{URL}\n")
        assert await typed(text) == ["Added 1 download(s) from my urls.txt."]
        assert [a["url"] for a in service.added] == [URL]

    @pytest.mark.parametrize("command", ["", "download "])
    @pytest.mark.parametrize(
        "path",
        [
            "~/'my urls.txt'",
            "'~/my urls.txt'",
            "./'sub dir'/'my urls.txt'",
            './"sub dir"/"my urls.txt"',
            "'sub dir'/'my urls.txt'",
            "lists/'sub dir'/'my urls.txt'",
        ],
    )
    async def test_a_path_quoted_in_part(
        self, typed, service, tmp_path, monkeypatch, command: str, path: str
    ) -> None:
        """Typed alone as given to download, wherever its quotes open (#182):
        ``~/'my urls.txt'`` alone kept them, and named no file."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("HOME", str(tmp_path))
        for folder in (".", "sub dir", "lists/sub dir"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            Path(folder, "my urls.txt").write_text(f"{URL}\n")

        name = path.replace("'", "").replace('"', "")
        assert await typed(command + path) == [f"Added 1 download(s) from {name}."]
        assert [a["url"] for a in service.added] == [URL]

    @pytest.mark.parametrize("path", ["./'my urls.txt'", "./a 'b' c.txt"])
    async def test_a_file_whose_name_holds_the_quotes(
        self, typed, service, tmp_path, monkeypatch, path: str
    ) -> None:
        """Typed alone as it is named, it is that file."""
        monkeypatch.chdir(tmp_path)
        Path(path).write_text(f"{URL}\n")
        assert await typed(path) == [f"Added 1 download(s) from {path}."]
        assert [a["url"] for a in service.added] == [URL]

    @pytest.mark.parametrize(
        "text",
        [
            "'urls.txt",
            "'my urls.txt",
            "'http://h/x.bin",
            '"http://h/x.bin',
            "~/'my urls.txt",
            "./'sub dir'/\"my urls.txt",
        ],
    )
    def test_a_quote_never_closed_typed_alone(self, text: str) -> None:
        """It was 'Error reading URL file' or 'Unknown command' (#182)."""
        command = InteractiveDashboard(app_state=AppState()).command
        quote = '"' if '"' in text else "'"

        parsed = command.parse(text)

        assert parsed.args == []
        assert command.validate(parsed) == f"No closing {quote} in: {text}"

    @pytest.mark.parametrize(
        "text", ["a" * 300, "foo " + "a" * 300, "'" + "a" * 300 + "'", "a" * 300 + "/b"]
    )
    def test_a_name_too_long_for_a_file_typed_alone(self, text: str) -> None:
        """No file has a name over 255 bytes: it is no command. Looking for
        one raised ``OSError``, a traceback over the app (#185)."""
        command = InteractiveDashboard(app_state=AppState()).command
        error = command.validate(command.parse(text))
        assert error == f"Unknown command: '{text}' (type 'help' for commands)"

    @pytest.mark.parametrize("command", ["", "download "])
    async def test_a_path_too_long(self, typed, service, command: str) -> None:
        """Text written as a path says why it is not read (#185)."""
        answer = "".join(await typed(command + "./" + "a" * 300))
        assert answer.startswith("Error reading URL file: Cannot read input file ")
        assert "File name too long" in answer
        assert service.added == []

    async def test_a_url_too_long_for_a_file_name(self, typed, service) -> None:
        """Given to download it is a URL, refused as the CLI refuses it
        (#185): it said ``Executor error: [Errno 36] File name too long``."""
        assert await typed("download " + "a" * 300) == [
            "Added 0 download(s).",
            "Error: Invalid URL: only HTTP and HTTPS URLs are supported",
        ]
        assert service.added == []

    @pytest.mark.parametrize("text", ["config 'x", "config 'x'", "it's"])
    def test_an_unknown_command_with_a_quote(self, text: str) -> None:
        command = InteractiveDashboard(app_state=AppState()).command
        error = command.validate(command.parse(text))
        assert error.startswith("Unknown command: ")

    @pytest.mark.parametrize("quote", ["'", '"'])
    def test_a_quote_never_closed_sends_nothing_and_says_so(self, quote: str) -> None:
        command = InteractiveDashboard(app_state=AppState()).command
        text = f"download -o {quote}my file.bin {URL}"

        parsed = command.parse(text)

        assert parsed.args == []
        assert command.validate(parsed) == f"No closing {quote} in: {text}"
