# Development status

What works, what is known to be broken, and the tests, on `main` as of the change
that last updated this page (#11). The version is 0.1.0, not released yet.
[CHANGELOG.md](CHANGELOG.md) lists every change since the fork [smm13344331/forgedl]
began; [ARCHITECTURE.md](ARCHITECTURE.md) describes the code. A bare `(#N)` on this
page, in the other docs, commit messages and code comments is an issue or pull
request of [smm13344331/forgedl], and one of Apog1366/forgedl is written
`Apog1366/forgedl#N`.

## Tests

- **844 tests** in 27 files under `tests/` (`uv run --extra dev pytest --collect-only
  -q` counts them).
- On CI, at `main`'s last run before this page was updated, **843 pass and 1 is an
  expected failure**, on Python 3.10, on Python 3.15, and on Python 3.10 with every
  dependency at its lowest allowed version. The whole run takes about a minute and a
  half.
- The expected failure is `test_successful_assembly_removes_temp_storage_variant1` in
  `tests/test_downloader.py`: a copy of another test that fails, marked `xfail`
  (strict). Its reason names #19, which closed with it still failing.
- ruff passes on the whole tree, with the rules pinned in `pyproject.toml`.

## What works

### Downloads

- HTTP and HTTPS downloads, run by the background service.
- A download from the CLI or the app saves in the folder it runs in: the URL's file
  name, or a relative `-o` path resolved there. The service gets the absolute path,
  and `info` shows it (#37).
- A file whose server takes byte ranges downloads in 4 MiB chunks, four at a time,
  each in its own file, then is assembled and renamed into place. Any other file
  downloads in one stream, as does an empty file whose server answers the range
  probe with 416 (#89). A server that refuses HEAD (403, 404, 405 or 501) but serves
  GET, as an S3 presigned GET URL answers HEAD 403, gives the chunks' size, ETag and
  Last-Modified by a one-byte GET (#115).
- Every request asks for the file's own bytes (`Accept-Encoding: identity`), so a
  server that compresses its answers downloads the right file (#13).
- A download in one stream (a server without byte ranges, a compressed or a chunked
  answer) shows its bytes growing in `--watch`, the app and `list` while it runs, and
  records the file's size as its downloaded bytes and its total once complete; one cut
  part-way starts over from byte 0, with a validator or without (#40). `list` and
  `info` show it `downloading` while it runs (#89). `--watch` ends a completed file of
  0 bytes at 100%, as any other (#90).
- A download in chunks shows its bytes, percentage and speed moving as its chunks
  write, in `--watch`, the app, `list` and `info`, not only when a chunk ends; its
  bytes are the sum of the bytes its chunks have written, and its speed is measured
  over the last second (#42). A download whose bytes stop, in chunks or in one
  stream, has no speed a second after its last bytes (#90); one whose bytes come in
  bursts seconds apart keeps their speed between them (bursts in several blocks
  each from their third), while one that stalls again after a stall has none a
  second after its last bytes, and the speed after a stall leaves the stall out
  (#103). Paused or failed,
  `list` and `info` show the bytes its chunk files hold, as the app does (#69), also
  after a crash (`kill -9`) of the service (#103), and one in one stream its total
  as the server gave it (#103).
- Pause and resume: a resumed download keeps its completed chunks, and an unfinished
  chunk goes on after the bytes it kept, when the server's file is unchanged (ETag or
  Last-Modified); otherwise it starts over (#43). Those bytes count from the resume's
  start, also for a chunk that waits for a place, so its speed and its bytes in
  `list` and `info` are the real ones (#89).
- Retries with a growing wait; a chunk's attempt that kept new bytes is not counted
  (#43). A server certificate that fails verification is not retried (#128).
- A destination that holds a file is not overwritten unless the download can resume
  it.
- No two downloads that may still write a file save to one destination: an `-o` file
  that a pending, downloading or paused download saves to is refused, naming that
  download; a URL's file name one holds (without `-o`, an `-o` folder, each URL of
  `-i`) is saved under the first free numbered name, `setup (1).bin`, and `download`
  and the app say so; a retry or a resume whose destination another holds is refused
  (#41).
- A destination that is a folder that exists gets the file in it, under the URL's
  file name (#54). Without `-o`, a folder of the URL's file name is refused as in the
  way, never saved in (#77).
- The file name taken from a URL is one name in its folder: an encoded slash (`%2F`),
  `..` or an absolute path in the URL never saves a file outside the folder (#84).
- A connection error names the host, the port and the cause (#43).
- A redirect loop says so, `Too many redirects: 10 from URL (is it a redirect
  loop?)`, and a redirect to a URL no request can be made to says `Invalid URL` and
  is not retried; they read `0, message='', url=...` and the bare URL (#148).
- A redirect to a URL that is not HTTP or HTTPS (`ftp://`) fails at once, `Redirected
  to a URL that is not HTTP or HTTPS: URL`; it was retried and failed naming only the
  URL (#155).
- Chunk files follow `XDG_DATA_HOME`, beside the database, and a download paused with
  them in the old home folder moves them on resume (#43), then removes the old
  `chunks` and `forgedl` folders when it leaves them empty (#54).

### The service

- One background service per user, started by `download` and by the app when it is
  not running, and by `service start`; it goes on after them. Each start waits up to
  10 s for the new service to answer (`service start`: its `--timeout`), enough for a
  busy machine (#135).
- A runtime folder whose path is too long for a socket gets a short private one
  (#14). A start that fails says why (#14).
- A rotated log in the state folder, at the level `--log-level` sets; no error is
  swallowed, and no event is dropped silently (#8).
- At its start, downloads that were running when it stopped are paused, ready to
  resume.
- `service stop` and `service restart` succeed while downloads run: the service lets
  them finish for the command's `--timeout` (5 s for `stop`, 10 s for `restart`),
  pauses the rest and exits, and the command waits for it; `resume` goes on with a
  paused one (#39). Meanwhile `service status` says `STOPPING` and how long the wait
  has left (#69), and the interactive app's header says `STOPPING` (#104). The command gives the pause up to 30 s, which on a busy machine
  takes seconds (#69), and waits for the service to let its lock go, so a service
  that answers nothing meanwhile is not taken for gone (#103). While it waits the service starts no download: `download`,
  `resume` and `retry` are refused (#69).
- `pause`, `resume`, `cancel` and `retry` refuse a download in a state that does not
  allow them, and change nothing (#15).
- `cancel` of a running download leaves it cancelled, with `Cancelled by user`, and
  `retry` starts it again; `pause` of one leaves it paused, to resume (#38). From a
  server with no byte ranges and no ETag or Last-Modified, `retry` and `resume` start
  its partial file over (#69), also after a crash (`kill -9`) of the service (#103).
  A cancel or pause handled in the same turn of the loop as the retry or resume it
  follows leaves no download counted as active (#69).
- `pause --all` pauses every running download as `pause` pauses one, and counts each
  under Paused; `resume --all` resumes them (#45). It pauses the pending ones too,
  those that wait for their turn (`max_concurrent_files`) among them, so none starts
  after it; `resume --all` then runs them within the limit again (#143).
- At most `max_concurrent_files` downloads run at once (4 by default); the others
  wait, pending, in the order they came. A pause or a cancel takes one out of the
  line, a `SET_CONFIG` that raises the limit starts those that wait, and a stop
  leaves them paused, never started (#124). A resumed download waits pending too, as
  `list`, `info` and the app show it: a resume recorded it downloading as it waited.
  One left pending by a crash (`kill -9`) is paused by the next start (#140).
- `SET_CONFIG` in a running service applies a new `max_http_requests` at once; it
  failed with an internal error (#124). No command sends it yet. A download that waits
  for its turn takes the settings as it starts, so it runs under the new limit; it
  failed as it started, `HTTP concurrency limit changed from 2 to 8` (#140).
- `download` of a URL that is not HTTP or HTTPS is refused by the service too, for
  every client, and nothing is recorded (#124).
- A URL whose scheme has a capital letter (`HTTP://`, `Https://`) or with spaces
  around it downloads, recorded as fetched (`http://`, no spaces), from every client
  and a URL file; it was recorded as typed and failed at once, `Only HTTP and HTTPS
  URLs are supported` (#148).
- A URL that names no host (`https://:443/x`) or a port past 65535 is refused by the
  CLI and the service, naming why, and nothing is recorded; it was retried 4 times and
  failed naming only the URL (#148).
- A URL with a tab or a line break inside is refused by the CLI, a URL file and the
  service, `Invalid URL: it holds a tab or a line break`. It was recorded with it and
  fetched without it, as urlsplit and yarl take one out: `info` showed the tab, and a
  line break in the port made the URL span two lines (#155).

### The event stream

- One typed, versioned stream (version 1) from the service to its clients: a snapshot,
  then one event per change (#4).
- A running download's progress, with the chunks that changed, up to 10 times a second
  (`progress_interval_ms`) (#5).
- A client that loses an event sees the gap and asks for a fresh snapshot (#4, #8).

### The commands

- `download` with a URL, `-o`, `-i` and `--watch`; `list`; `info`; `pause`, `resume`,
  `cancel` and `retry`; `pause --all`, `resume --all`, `retry --all` and
  `verify --all`; `verify` with `--expected-sha256`; `flush` and `flush --all`;
  `service start`, `stop`, `restart` and `status`; `--version` (#18); shell
  completion.
- `flush` and the `--all` forms ask before they act, unless given `--yes`, and
  change nothing without a terminal to ask in; `flush --all` cancels running and
  queued downloads and deletes their records once they have stopped, and a deleted
  record's chunk files go with it (#50).
- The help prints as written, with no `[]` or `<bool>` (#17).
- In colour, the hint after `download` shows every `<ID>` in the same cyan (#59).
- A URL, a file name or an error text prints as written: a `[hd]` in it is kept
  (#17), and a backslash at its end is printed once, not twice (#44).
- `download --watch` ends a failed download's bar with its whole reason, wrapped
  under its start when it is long, and every bar keeps its size and speed (#134).
- `info` and `verify` show their times as the local date and time (#44).
- `info`'s Updated is the time of the download's last change of status, as its
  completion, a pause or a failure, and `list` shows the download changed last first
  (#176).
- `verify` of a file larger than its download reports a size mismatch and exits 1,
  and leaves the record readable; a record with more bytes than its total is read
  capped, with a warning, and blocks no other; `flush` reports a list it could not
  read as an error and exits 1 (#35).
- `verify` and `verify --all` fail a file smaller than its download, and one changed
  since its last passing verify; a failure keeps the size and SHA-256 that verify
  recorded, `verify --all` names each failure, and every failed verification exits 1
  (#36). `verify --all` skips a download whose transfer failed or was cancelled with
  no file, such as a 404, and it does not make it exit 1 (#59), as its help and
  question say (#90); a folder or an empty file at its
  destination counts as no file (#77). An empty file passes `verify` and
  `verify --all` when the download has 0 bytes, as a 200 with `Content-Length: 0`
  (#77). `verify` and `verify --all` name a destination that is a folder
  `Destination is not a file`, with no size (#77). A retry drops a verify's result,
  so `list` and `info` show the file it downloads again as not verified, and the next
  verify does not compare it with the old file's size and SHA-256 (#69). `verify`
  refuses a paused download and leaves it paused, to resume (#69). A failure of
  `verify` or `verify --all`, of any kind, replaces an earlier pass: `list` shows
  `✗` and `info` `Status: FAILED` with the reason, never `VERIFIED` or the old
  SHA-256 and size (#65). A download that failed with `File already exists`
  wrote no file: `verify` refuses it and `verify --all` skips it, neither records
  anything, and it stays failed, to retry once the other file is moved (#76).
- The CLI and the app share one client API, and the service imports nothing from the
  CLI (#6).

### The interactive app

- A live list of every download, with its bar and percentage, and its speed while it
  downloads (#16), redrawn only when something changes. A download whose size is not
  known shows a blank bar and `?%`, and a file of 0 bytes 100% (#169). Its columns
  line up: the file names take as many cells as the longest one shown, at most 30
  (#117, #121).
  The statuses, the bars' empty part, the line that says how many downloads are not
  shown, the `Downloads:` count and the `No downloads` hint are in the terminal's own
  text colour, and the reason after `Service: DISCONNECTED` in its red, so they read
  on a dark terminal, where black did not (#175).
  While a download runs, the names leave room for its speed in the window's width,
  so in a window of 70 columns or more each row takes one line, its speed at its end,
  also when its name has an emoji with a skin tone (👍🏽), which took 2 more cells to
  prompt_toolkit than to Rich (#157). An emoji Unicode counts as 1 cell shows with its
  skin tone (☝🏽), in the 2 cells tmux 3.4 draws it in (#157), and one a zero-width
  joiner makes of others in the 2 cells Rich counts: of an emoji of 1 cell
  (🏋🏽‍♀️, #167), and on an emoji of 2 cells or joined to one (👨‍💻 🏳️‍🌈 ❤️‍🔥 👨‍👩‍👧),
  whose row showed old digits (#169). A family of four (👨‍👩‍👧‍👦), which tmux 3.4 draws
  in 4 cells, lines up too, its last emoji under the text after it (#169). An emoji
  with a variation selector 16 (❤️) takes its 2 cells, and the text after it shows
  (#167); a keycap (1️⃣) takes its 2 cells with its mark (#169).
- Driven from the keyboard as htop is (#174): the list has the keyboard when the app
  opens, Up/Down (k/j), PageUp/PageDown and Home/End move a selected row drawn in
  reverse video to the window's edge, and the list scrolls to keep it in view. On the
  selected download, Space pauses or resumes it, `c` cancels it after y/n, `t`
  retries it, `v` verifies it and `i` shows its details, with no number typed. `a`
  opens the command line with `download ` typed, `:` opens it empty and a pasted URL
  opens it with `download ` and the URL; Enter runs the command and Esc goes back to
  the list, and the command line is on the screen only while it is open. Tab moves to
  the Output area, which scrolls back through the last 60 answers; a URL pasted there
  opens the command line too (#182), and so does one pasted at `c`'s question, which
  it answers no (#185). A key bar on the bottom line names the keys of
  what has the keyboard, `?` lists every key, and `q` leaves the app while the
  service goes on downloading. No colour is new.
- A line wider than the terminal goes on to the next one, none is cut: at 80
  columns, `verify`'s SHA-256 and a long Destination in `info` show whole (#141).
  Where it goes on between a flag's two regional indicators, the flags after them
  show whole, also in tmux 3.4 (#157).
- In a window too short for its list and answers, the end of the newest answer, the
  selected row and the count stay on the screen, and a line says how many earlier or
  later downloads are not shown (#150), also when a name has flags (🇯🇵), which took
  more cells to prompt_toolkit than to Rich (#154). The list keeps 5 rows and the
  Output area 5 lines while the other gives way, so a long answer leaves the list to
  move in (#174).
- A row whose name has flags shows its own name, flags, bar and percentage after other
  rows move, also in a terminal that draws flags in other cells than counted or joins
  a flag written beside another, as tmux 3.4 does (#157). A row whose name has an
  emoji with a skin tone shows its own text as its speed changes and after a resize
  (#157). A row whose name has a spacing vowel sign, as in Hindi (ा ि ी) or Sinhala
  (ා), lines up with the others and shows its own percentage and speed in tmux 3.4,
  which gives each such sign a cell, and so does the input line (#171).
- The input line shows the typed text from its start in a window wide enough for it,
  also after the window was narrower and after a long command from the history (#154).
  A text with flags shows as typed, with no old text after it, also in tmux 3.4,
  and so do the flags after one its sideways scroll cuts (#157). An emoji Unicode
  counts as 1 cell shows with its skin tone (☝🏽), as in the output area, and so does
  an emoji with a variation selector 16 (❤️) (#167), one a zero-width joiner makes of
  others (👨‍💻 🏳️‍🌈) and a keycap (1️⃣) (#169). Left, Right, Backspace and Delete take
  an emoji with its skin tone, what a zero-width joiner joins to it or its keycap mark
  as one character, so a letter typed after Left never goes between ☝ and its skin
  tone, and Backspace after ☝🏽 deletes it whole (#169). A letter a zero-width joiner
  joins after a virama in Indic text, as क्‍ष, shows whole there, in the rows and in
  `info`, with no blank cell after it, also with Rich 13 (#180). Left, Right, Backspace and Delete take a letter with the signs on it, as
  कि, क् or क्‍ष, as one character, so Backspace after कि deletes it whole (#171).
  Their Emacs keys, Ctrl+B, Ctrl+F and Ctrl+D, take an emoji and a letter with its
  signs whole as they do (#171).
- Its service I/O on one asyncio loop: a slow command blocks neither typing nor the
  list, and commands run side by side (#7).
- It shows when the service is gone and reconnects by itself.
- Its `download URL`, a pasted URL and `download -i FILE`, without `-o`, save under
  the URLs' file names (#53), in the folder the app runs in (#37).
- The path of a file of URLs, typed alone or given to `download`, adds a download of
  each URL in it, as `download -i FILE` does (#124). A URL of another scheme, or with
  no scheme, is not read as a path: the service's refusal is shown (#141). Text too
  long for a file's name names no file, and a path that long says so (#185).
- Its `download -i` or `download -o` with nothing after it, and an option `download`
  does not take (`download -x URL`), add nothing and name the option (#157).
  `download -i FILE URL` adds nothing and says to give a URL or `-i FILE`, not both,
  as the CLI does (#157).
- A name, path or URL in quotes is one argument, without them:
  `download -o 'my file.bin' URL` saves `my file.bin`, as in the CLI (#180). So is the
  path of a file of URLs typed alone, as `~/'my urls.txt'` (#182).
- A file name or an error text that ends in a backslash prints with one, as in the
  CLI (#58).
- A file name, URL, path, status, error text or typed argument prints as written: a
  `[hd]` in it is kept, and its `list` shows each status in its brackets, as
  `[downloading ]` (#48).
- Its `list` gives a total it does not know as `Unknown` (#58).
- Its `clear` empties the output area, as Ctrl+L does (#66).
- Its `exit`, `quit` and `q`, in any case, leave it (#80).
- Up and Down in the command line recall a command with the cursor at its end
  (#117).
- Its `help` names every command and key, and `help COMMAND` shows only that
  command's (#80). It says its `flush` counts the records a flush would delete and
  deletes none, as it does, and that count is the CLI's: the completed, verified,
  cancelled and failed records, or with `-a` every one (#141).
- Its `verify` of a file that fails says why, and its `info` shows the download's
  verification, as the CLI's do (#66).

### The browser extension

- `browser/extension/`: one Manifest V3 extension for Firefox and the Chrome family
  (`browser/README.md`) (#22). A right-click "Download with ForgeDL" on a link; a
  settings switch, off at install, for the browser's own downloads over a size (5 MB
  at first) or of the types picked, which leaves to the browser each one ForgeDL
  cannot take or fetch; a toolbar popup of the downloads, live, with Pause, Resume and
  the last hand-overs' results, drawn as the approved pictures (ForgeDL's green and red
  only on the bars, the browser's greys elsewhere); the save folder: ForgeDL's
  `output-dir` or "Ask each time" (a small window with ForgeDL's folder, recent folders
  and the desktop's folder dialog; Cancel sends nothing, and a download the switch took
  stays the browser's).
- The popup changes its rows in place as progress comes, up to five times a second: a
  row's Pause or Resume button stays the same while its download is listed, so a
  click on it is not lost to a redraw, and the end-to-end test clicks the button it
  found before a redraw (#94).
- In one Downloads folder for both (the default), a download the switch takes keeps
  the browser's name (ForgeDL takes the browser's path, beside its `.part` or
  `.crdownload`), and when the browser finishes first ForgeDL's copy is dropped and the
  browser's file kept: the helper removes only a file it began at a path of its own,
  never one at the browser's (#22). Only a copy the hand-over added is dropped: an
  earlier download of the same address that the hand-over resumed is paused again, and
  one that was running already is left as it was.
- The site's cookies, referer and user agent go with each hand-over, the cookies only
  after a one-time yes. The service holds them in memory by download id
  (`forgedl.site_request`), sends the cookies each to its own domain and path, and
  never writes them to its database or log; a resume after a restart takes one more
  hand-over. `ADD_DOWNLOAD`, `RESUME_DOWNLOAD` and `RETRY_DOWNLOAD` take them as
  `site` (#22).
- The native messaging helper (`forgedl.browser.host`) relays to the service and
  starts it when it is not running; `forgedl browser install` registers it with each
  installed browser (only the extension's ids may start it; no port is opened) and
  opens the extension: Mozilla's signed file in Firefox, the extensions page in the
  Chrome family. `download_dir` in `config.toml` (the `output-dir` setting) is read,
  and kept when the service saves the other settings (#22).
- Every release carries the extension: the wheel has its folder, the manifest's
  version is the package's (a test), and `.github/workflows/release.yml` signs it
  unlisted on addons.mozilla.org with the key in the repository's secrets (skipped,
  with a warning, without it) and attaches it to the release (#22).
- Its tests: `tests/test_site_request.py`, `tests/test_browser_service.py` (the real
  service: the headers sent, none to another host after a redirect, the login kept
  out of the database and every log, a resume sending it again),
  `tests/test_browser_host.py` (the helper's framing and commands, and the real
  helper starting a stopped service), `tests/test_browser_install.py`, and
  `tests/test_browser_extension_e2e.py`: Firefox and Chromium with the extension, the
  real helper and service, run by CI's `browser` job in a Debian container
  (`browser/e2e.sh`).

### The project

- CI runs ruff and the tests on every pull request and push to `main` (#9), and the
  tests on the lowest dependency versions (#18); `web-ext lint`, a check that the
  wheel carries the extension, and the extension's end-to-end test (#22).
- `uv.lock` is committed (#1); Dependabot proposes updates weekly (#18).
- The version has one source, `pyproject.toml`; a changelog and a release guide
  (#18).
- [smm13344331/forgedl]'s `main` holds upstream's `master` as of c7dcf04 (25 Dec 2026),
  merged with its own work kept wherever the two conflict; the CHANGELOG's
  entries for #124, under Added, Removed and Fixed, say what was kept, adapted and
  left out (#124).

## What is known to be broken

### Open issues

None.

### Found while these docs were brought up to the code

These have no issue yet:

- `bandwidth_limit` limits only a download in one stream; a download in chunks is not
  limited. `min_file_size` and `max_redirects` are not used.

## Not built yet

- What [ARCHITECTURE.md](ARCHITECTURE.md#14-planned) lists under Planned: the settings
  not yet used, a command that changes the settings while the service runs, checksums
  per chunk, and drawing the chunks in the app.

[smm13344331/forgedl]: https://github.com/smm13344331/forgedl
