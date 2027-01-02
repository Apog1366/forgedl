# Changelog

The upstream history up to 93e4ca3 (version 0.1.0, never released or tagged) has no
entry here: the entries start with the first change of the fork
[smm13344331/forgedl] (#1). A bare `(#N)` in this changelog, the other docs, commit
messages and code comments is an issue or pull request of [smm13344331/forgedl], and
one of Apog1366/forgedl is written `Apog1366/forgedl#N`.

Every notable change to ForgeDL is written here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and ForgeDL follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). Every pull request adds
its line under Unreleased; [RELEASING.md](RELEASING.md) says how, and how a release
is made.

## [Unreleased]

### Added

- GitHub Actions runs ruff and the test suite on Python 3.10 and the newest stable
  Python for every pull request and every push to `main` (#9).
- The service writes a rotated log, `service.log` in `$XDG_STATE_HOME/forgedl`, and
  `service start` and `service restart` take `--log-level`; an error or a dropped
  event is logged instead of swallowed (#8).
- `forgedl --version` prints the installed version, written only in `pyproject.toml`;
  this changelog and `RELEASING.md`; dependencies as ranges whose lower bounds a CI
  job tests; weekly Dependabot updates of `uv.lock` and the GitHub Actions (#18).
- A browser extension for Firefox and the Chrome family sends downloads to the
  service through a native messaging helper that `forgedl browser install` registers:
  a right-click "Download with ForgeDL", a switch for the browser's own downloads, a
  popup with Pause and Resume, the site's login passed after a one-time yes and kept
  in memory only, and each release signed for Firefox by CI (#22).
- Upstream's `master` is merged into [smm13344331/forgedl], as of c7dcf04
  (25 Dec 2026); where upstream's changes conflict with [smm13344331/forgedl]'s
  work, [smm13344331/forgedl]'s is kept (#124). From upstream:
  - At most `max_concurrent_files` downloads run at once; the others wait their turn,
    pending. A pause or a cancel takes one out of the line, a raised limit starts
    those that wait, and a stop leaves them paused, never started.
  - The interactive app downloads the URLs of a file whose path is typed alone or
    given to `download`, as `download -i` does.
  - `CONTRIBUTING.md`, and upstream's description of the package.

### Changed

- `uv.lock` is committed, and the tests run with `uv run --extra dev pytest` (#1).
- ruff's rules are pinned in `pyproject.toml`, and the code passes them (#12).
- The service sends the dashboard one typed, versioned event stream (#4).
- The configuration is read with `tomllib` (`tomli` before Python 3.11) and written
  with `tomli-w`, in place of the unmaintained `toml` package (#10).
- The CLI and the dashboard share one client API, `forgedl.api`, and the service no
  longer imports `cli.py` (#6).
- The service sends a download's progress as it happens, up to 10 times a second
  (`progress_interval_ms`), with the chunks that changed (#5).
- The dashboard runs its service I/O on asyncio instead of threads (#7).
- `ARCHITECTURE.md` describes the code as it is, with what is not built under
  Planned; `DEVELOPMENT_STATUS.md` says what works, what is known to be broken and
  how many tests there are; `README.md` and `COMMANDS.md` document every command and
  option `forgedl --help` shows (#11).
- `CHANGELOG.md` and `DEVELOPMENT_STATUS.md` name [smm13344331/forgedl] where they
  left it unnamed and say whose issues their bare `(#N)` numbers are, so they read
  right in Apog1366/forgedl too; `RELEASING.md` says a changelog line's `(#N)` is an
  issue of [smm13344331/forgedl] (#160).
- The interactive app is driven from the keyboard as htop is: the list has the
  keyboard, the arrows (or k/j), PageUp/PageDown and Home/End move a selected row in
  reverse video and the list scrolls; Space pauses or resumes the selected download,
  `c` cancels it after y/n, `t` retries it, `v` verifies it and `i` shows its details.
  `a` opens the command line with `download ` typed, `:` opens it empty and a pasted
  URL opens it with `download ` and the URL; Esc goes back to the list. Tab moves to
  the Output area, which scrolls back through the last 60 answers. A key bar on the
  bottom line names the keys, `?` lists every key and `q` leaves. The command line is
  on the screen only while it is open, and the list keeps 5 rows while a long answer
  gives way (#174).

### Removed

- The legacy dashboard; one IPC client is left, in `forgedl.service` (#3).
- Of upstream's `master`, these are not merged, as they conflict with
  [smm13344331/forgedl]'s work (#124): its web interface (`frontend/`,
  `src/forgedl/web/`), built on the event broadcast the typed stream replaced and
  serving an unauthenticated port; the legacy dashboard, again, and its speed fixes;
  its speed and progress pipeline, its pause and task bookkeeping, its threaded
  verify and database lock, and its verification of every download as it completes;
  its `default_download_directory` (a download without `-o` saves in the command's
  folder, #37); and `DECISIONS.md`, `KNOWN_ISSUES.md` and `HOME_INVESTIGATION/`,
  about a design neither tree has now.
- `test_controlled_http_server_range_request`, merged from upstream into
  `tests/test_persistent_resume.py`: it served a byte range with aiohttp and fetched
  it with aiohttp's client, calling no ForgeDL code. The resume tests in that file
  check the byte ranges ForgeDL itself asks for (#139).

### Fixed

- The test suite finishes: socket timeouts, a 60-second limit for each test and
  fixed tests (#19).
- A download from a server that compresses its answers no longer fails at the range
  probe (#13).
- The service starts when its runtime path is too long for a Unix socket,
  `service start` prints why a start failed, and the tests stop every service they
  start (#14).
- `pause`, `resume`, `cancel` and `retry` refuse a download in a state that does not
  allow them and change nothing; `pause` turned a completed download to paused (#15).
- An unfinished chunk resumes after the bytes it kept, and a retry that kept new
  bytes does not use up the retries (#43).
- Chunk files follow `XDG_DATA_HOME`, in the database's data folder (#43).
- A connection error names the host, the port and the cause, not aiohttp's
  `ssl:default` (#43).
- The dashboard's bar is 20 cells and full at 100%, and only a downloading download
  shows a speed (#16).
- The CLI prints its help and hints as written: no `[]`, no `<bool>`, and a `[hd]`
  in a URL or a file name is kept (#17).
- A download paused with its chunk files under the home folder moves them to the
  current chunk folder on resume and leaves none behind (#43).
- The CLI prints a file name or another value that ends in a backslash with one
  backslash, not two: `-o back\` showed `back\\` (#44).
- `info` shows Created and Updated as a local date and time, as it shows Verified
  at, not as Unix seconds (#44).
- The interactive app prints a value that ends in a backslash with one backslash, as
  the CLI does: a download saved as `back\` showed `back\\` in `list` and `info`
  (#58).
- The interactive app's `list` gives a total it does not know as `Unknown`, as the
  CLI's `info` does: a download that failed before its size came showed
  `0/None bytes` (#58).
- The browser extension's popup shows the downloads being fetched and the newest
  when ForgeDL holds more than one message to the browser can carry (1 MiB, some
  3,500 downloads), and says how many older ones it leaves out; it stayed empty, with
  no error (#61).
- `forgedl browser install` no longer says it registered the helper with a
  Chrome-family browser installed as a snap, such as Ubuntu's Chromium, which reads
  no manifest outside its snap and cannot start the helper: it says so instead, and
  README names the snap and Flatpak limit (#61).
- The test that progress reaches the client within 250 ms judges the 95th percentile
  of the changes it measures, with a ceiling of 1 s for the slowest, so one slow
  sample on a busy shared CI runner no longer fails it (#52).
- `verify` of a file larger than its download reports a size mismatch and exits 1; it
  wrote the file's size into the record, above its total, and from then on `list`,
  `info`, `flush` and the app failed for every download. A record with more bytes
  than its total is read capped at its total, with a warning, so it blocks no other,
  and `flush` reports a list it could not read as an error, not as
  `No downloads to delete.` (#35).
- `verify` and `verify --all` fail a file smaller than its download with a size
  mismatch, and, with no expected SHA-256, a file whose SHA-256 changed since its last
  passing verify; both passed, and wrote the file's size and SHA-256 into the record.
  A failed verification no longer writes them, `verify --all` names each failure and
  why and marks the download failed as `verify` does, and every failed verification
  exits 1: a checksum mismatch exited 0. `list` and `info` show a download whose last
  verify failed as failed (`✗`), not verified (#36).
- The browser extension's popup counts every download being fetched, and adds up
  their speed, also those its list leaves out: with 3,600 downloading at once it said
  `3600 downloads · 3428 active`. Its list fits those being fetched before those
  waiting for a free slot, so a few running ahead of thousands queued are no longer
  pushed out by the newest queued (#61).
- The browser extension's popup changes its rows in place when progress comes, up to
  five times a second, so a row's Pause or Resume button stays the same while its
  download is listed: it drew every row anew, and a click whose press and release
  fell on either side of a redraw was lost. Its end-to-end test in Chromium failed
  at random for the same reason, when the list was redrawn between finding the
  button and clicking it (#94).
- `verify --all` skips a failed or cancelled download with no file, such as a 404,
  and names it `Skipped`, not `Missing file`: such a download made it exit 1 although
  every file it checked passed. A completed download whose file is gone still fails
  (#59).
- In a colour terminal, the hint after `download` shows every `<ID>` in the same
  cyan: Rich's highlighter read the text from the first `<` to the last `>` as one
  tag, so `forgedl pause <ID>` showed `<ID` in bold and `forgedl cancel <ID>` only
  its `>` (#59).
- `verify --help` says that the download keeps an `--expected-sha256`, even one
  whose verify failed, and that a later verify without one compares the file with
  it; it said such a verify compares with the SHA-256 of the last passing verify, so
  a mistyped one that kept failing an unchanged file looked like a bug (#59).
- `cancel` of a running download leaves it cancelled, with `Cancelled by user`, and
  `retry` starts it again; its task ended by writing it paused, over the cancel, and
  `retry` then refused it (#38).
- The interactive app's `clear` empties the output area, as Ctrl+L does: it left the
  answers there and added `Output cleared.` under them (#66).
- The interactive app's `verify` of a file that fails says why, with the file's size
  and SHA-256, and its `info` shows the download's verification, as the CLI's `verify`
  and `info` do: a truncated, changed or missing file printed
  `Error verify download #N: None` (#66).
- `service stop` and `service restart` succeed while a download runs: their
  `--timeout` goes to the service, which lets running downloads finish that long
  (5 s by default for `stop`, 10 s for `restart`), then pauses the rest and exits,
  and the CLI waits for it that long and a little more. The service waited 30 s
  whatever the timeout, so the CLI gave up first, exited 1 and left `status`
  saying `UNRESPONSIVE`, and `restart` started no service. A paused download goes
  on with `forgedl resume ID`, and a stop on a signal waits 5 s too (#39).
- `download URL -o DIR`, DIR a folder that exists, saves the file in it under the
  URL's file name, and the `Submitted` line and `info` name that file; it failed at
  once with `File already exists and cannot be safely resumed: DIR`, which never
  said DIR was a folder. A destination that is a folder when its download starts
  fails with `Destination is a folder, not a file` (#54).
- A download paused with its chunk files under the home folder and resumed with
  `XDG_DATA_HOME` set elsewhere removes `~/.local/share/forgedl/chunks`, and the
  `forgedl` folder above it, when it leaves them empty; both stayed for good. One
  that still holds something, such as another paused download's chunks, is kept
  (#54).
- A download in one stream (a server without byte ranges, a compressed or a chunked
  answer) shows its bytes growing in `list` and `info` while it runs, and once
  complete records the file's size as its downloaded bytes and its total, which
  `list`, `info` and the end of `--watch` show. Its record kept the numbers it had
  before the stream began: `Downloaded 0`, `Total 0` or `Unknown`, and after a cut
  and a start over, the bytes the cut transfer held. One cut part-way with no ETag
  or Last-Modified starts over instead of failing with `Cannot safely resume
  existing file` (#40).
- The file name a download takes from its URL is always one name in its folder: an
  encoded slash (`%2F`) in the URL's last part saved the file outside the folder or
  at the absolute path the URL named (`..%2Fx.bin` as `../x.bin`, `%2Ftmp%2Fx.bin` as
  `/tmp/x.bin`), with `-o DIR`, without `-o`, and in the browser hand-over when the
  browser gives no name. Such a name keeps only its last part, control characters are
  dropped, a leading `~` becomes `_`, and a URL that leaves no name saves as
  `download.bin`. A request with no destination saves under the URL's name in the
  service's folder even when a folder there has that name (#84).
- `verify --all` skips a failed or cancelled download whose destination is a folder
  or an empty file, as it skips one with nothing there: a folder refused as the
  destination was listed as `Error — Cannot read file: [Errno 21] Is a directory`,
  and the empty file a server that closes before the first byte leaves as
  `Error — Destination file is empty`, and either made it exit 1 (#77).
- In a colour terminal, `download`'s `Submitting 1 download(s) to background
  service.` shows only its count in cyan: Rich's highlighter read `download(s)` as a
  call and showed `download` in bold magenta and its brackets in bold (#77).
- `info`, in the CLI and the interactive app, shows the expected SHA-256 a download
  keeps after a failed verify: after `verify 1 -e 000...0` failed it showed only
  `SHA-256 checksum mismatch`, so a mistyped one was seen only by running `verify`
  again. A bad `--expected-sha256` is refused as
  `must be 64 hexadecimal characters`, not `64 lowercase hex characters`: upper case
  is accepted, as the help says (#77).
- `download --watch` ends a download cancelled, from this terminal or another, as
  `ID 1: CANCELLED` in grey, not as a red `ID 1: FAILED: Cancelled by user`: the watch
  counted a cancel as a failure. COMMANDS says how the watch shows each end (#77).
- `download URL` without `-o` no longer saves into a folder named as the URL's file:
  with `./same` a folder, `download http://host/same` saved `same/same`, where the
  interactive app's `download` refuses it (`Destination is a folder, not a file`). The
  CLI sent the URL's file name as the destination, which the service read as a folder
  to save in; it now sends none, as the app does (#77).
- `verify` and `verify --all` pass the empty file of a download of 0 bytes: a 200
  with `Content-Length: 0` completed with a 0-byte file, but `verify --all` listed it
  as `Error — Destination file is empty` and exited 1, and `verify 1` said the same,
  exited 1 and marked it failed. An empty file still fails when the download has more
  bytes or an unknown size. A verified size of 0 is read back as 0, not as unknown
  (#77).
- `verify` of a download refused as a folder says
  `Destination is not a file: PATH` and gives no size: it printed
  `Cannot read destination file for verification: [Errno 21] Is a directory: ...` and
  `Actual size: 4,096 bytes`, the folder's own size, where `verify --all` says
  `its destination is not a file`. `verify --all` names a completed download whose
  destination became a folder the same way (#77).
- A `service stop -t 0` sent while a `service stop -t 30` waits for a download stops
  the service at once: a later stop can shorten the service's wait, never lengthen
  it. The service kept the first timeout, so the second command gave up after 2 s
  with `Service did not stop within timeout.` and exited 1 (#69).
- `service restart -t 0` while a download runs pauses it and starts the new service:
  the start waits at least 10 s, as `service start`, whatever the restart's
  `--timeout`. It stopped the service, then gave the start 0 s, which always fails,
  so it exited 1 with no service running (#69).
- `service stop` and `service restart` refuse `--timeout inf` with exit 2 and say
  why, as they refuse `nan`. It passed their check, the service refused it, and the
  command printed only `Error: Failed to send shutdown request.` (#69).
- The interactive app's `q`, and `exit` or `quit` in any case, such as `EXIT` or
  `Quit`, leave the app: they printed `Exiting dashboard...` and the app stayed open,
  as only a lower-case `exit` or `quit` left (#80).
- The interactive app's `help` names `clear`, `download -o PATH` and
  `exit, quit, q`, and its first row shows `help [cmd]`, not `help` and a gap where
  Rich read `[cmd]` as a tag. `help COMMAND`, such as `help verify` or `help q`,
  shows only that command's rows, and an unknown one says so; it showed the whole
  help (#80).
- Two downloads to one destination at once no longer both end completed with one
  file, the one that ended last having replaced the other's. While a download is
  pending, downloading or paused, an `-o` naming its file is refused with
  `PATH is already the destination of download 3 (pending)`, and a URL's file name
  it holds (without `-o`, an `-o` folder, each URL of `download -i`) is saved under
  the first free numbered name, `setup (1).bin`, which `download` and the app say. A
  retry or a resume whose destination another download holds is refused (#41).
- `retry` and `retry --all` drop a verify's result: after a verify that failed with
  `Destination file does not exist`, a retry downloaded the file again, and `list`
  still showed `completed ✗` and `info` `Verification: FAILED` for a file that is
  there; after one that passed, a stale `✓` and `VERIFIED`. The retried file shows as
  not verified until a verify of it (#69).
- `verify` after a retry downloaded a file the server changed checks the new file: it
  compared it with the size and SHA-256 of the old file's last passing verify, so it
  failed with `SHA-256 changed since the last verify`, or, with no known total, with
  `Size mismatch` even given the new file's `--expected-sha256`, and only `flush` and
  a new download cleared it (#69).
- `verify` refuses a paused download, as a pending or downloading one, and leaves it
  paused: it failed it with `Destination file does not exist`, since its bytes are in
  its chunk files, and `resume` then refused it as failed (#69).
- `retry` and `retry --all` start over a cancelled download from a server that sends
  no byte ranges and no ETag or Last-Modified: they refused it (`cannot be safely
  resumed`, exit 1) though the partial file is the download's own, and only deleting
  the file let it run. The file stays until the server sends the file again, so a
  retry whose link no longer serves (a 404) fails and leaves it. A file the download
  did not write is still never overwritten (#69).
- A download whose retry or resume is followed at once by a cancel or a pause, both
  handled in one turn of the service's loop (two requests in one write), is no longer
  kept as running: `service status` showed `Active downloads: 1` with nothing running,
  and `retry --all` and `resume --all` skipped it as `already active` until a single
  `retry`, `resume` or a restart (#69).
- `service status` while a `service stop` or `service restart` waits for running
  downloads says `STOPPING`, with the process ID, the downloads it waits for, the
  seconds left before it pauses them, and that `forgedl service stop -t 0` pauses them
  now. It said `UNRESPONSIVE`, `Socket exists: True (stale or unresponsive)` and
  `IPC error: Service reports not running`, though the service still answered and
  took a shorter stop (#69).
- `resume` and `resume --all` start over a download paused while it ran from a server
  that sends no byte ranges and no ETag or Last-Modified, as `retry` does: the resume
  failed it with `File already exists and cannot be safely resumed: NAME`, though the
  partial file is the download's own, and only a `retry` then started it over (#69).
- `info`'s Updated moves when a verify changes the download's verification, as the
  first verify of a file or one that fails a changed file: it kept showing the
  download's own time. A verify that changes nothing leaves it (#69).
- A stop or a restart while clients connect, as `service restart -t 1` with many
  downloads running, no longer ends the service with
  `Exception ignored in: <function _SelectorTransport.__del__>` and
  `TypeError: 'NoneType' object is not iterable` in `service.log`: a connection
  accepted just before the service stopped listening was left half made. The service
  now takes the waiting connections before it closes its socket, and closes each
  (#69).
- A download in chunks shows its bytes, percentage and speed moving as data arrives,
  in `download --watch`, the app, `list` and `info`: it reported its bytes only when a
  chunk ended, so `--watch` showed `0.0/41.9 MB ? 0%` for 21 seconds and then jumped
  to 40%, and `list` and `info` showed `Downloaded: 0 bytes` while the chunk files
  held 14 MB. Its bytes are the sum of the bytes its chunks have written, and so are
  `list`'s and `info`'s, with each chunk's bytes as it writes them. The service
  measures a download's speed over its last second, so reports a few microseconds
  apart no longer read as hundreds of megabytes a second, and `--watch` shows that
  speed from the first bytes instead of `?` (#42).
- `list` and `info` show a paused download in chunks at the bytes its chunk files
  hold, as the app does: they showed `Downloaded: 0 bytes` while its chunk files held
  4.5 MB and the app showed 10.2%, since a download in chunks writes its own bytes
  only once it completes. They now give the sum of its chunks' bytes, as the event
  stream does (#69).
- `service stop` and `service restart` wait up to 30 seconds past their `--timeout`
  for the service to go: they gave it 2 seconds (a restart 3), so on a busy machine
  `service stop -t 2` with nine running downloads said `Service did not stop within
  timeout.` and exited 1, and `restart` started no service, though the service paused
  them all and exited seconds later (#69).
- `service start --timeout` refuses 0 or less, `nan` and `inf` with exit 2 and says
  why, as `service stop` refuses a negative or `nan`: with `-t -1`, `-t nan` or
  `-t 0` it started a service, gave up on it at once with `Error: Service failed to
  start within timeout`, exited 1 and stopped it (#69).
- `download`, `resume` and `retry`, and their `--all` forms, sent while a `service
  stop` or `service restart` waits for running downloads, are refused with `The
  service is stopping and starts no download; try again once it has stopped`: the
  download was accepted and ran, and `service status` counted it, but the stop waited
  only for the downloads running when it began, so the service exited under it with
  `Task was destroyed but it is pending!` in its log, and its record stayed
  downloading until the next start paused it (#69).
- A repeat `verify` or `verify --all` that finds the file as its last pass recorded
  it changes nothing: `info`'s Verified at and Updated stay that pass's. A second or
  more after that pass it moved both, since the verify set its own time before it
  compared the record (#69).
- In the interactive app, `download URL`, a pasted URL and each URL of
  `download -i FILE`, without `-o`, save under the URL's file name, as `forgedl
  download URL` does: each failed at once with `File already exists and cannot be
  safely resumed: .`, since the service recorded a request with no destination, or
  an empty one, as `.`, its own folder (#53).
- `verify --all` records every failure as `verify` does: a verified download whose
  file was then deleted, emptied, made unreadable or replaced by a folder was named
  as failed, but kept `verified ✓` in `list` and `Status: VERIFIED` with the old
  SHA-256 and size in `info`, and `info` of a completed one showed
  `Verification: Not performed`. Each is now `failed ✗`, and `info` says
  `Status: FAILED` with the reason. A later `verify --all` checks such a download
  again, so a file still gone is still a missing file, not skipped (#65, #70).
- A download that failed with `File already exists and cannot be safely resumed`, a
  file it did not write being at its destination (the same URL downloaded twice, two
  URLs that end in one file name, a file put there by hand), is never verified with
  that file. `verify N` took it as the download's own: it said `verified
  successfully` with the other file's SHA-256 and size, `verify --all` listed it
  `Verified`, `list` showed `verified ✓`, and `retry` then refused it as verified.
  `verify N` now refuses it with `Cannot verify download N: it failed before writing
  a file of its own (...)` and exits 1, `verify --all` skips it as a download with no
  file, and neither records anything: it stays failed, and `retry` downloads its file
  once the other file is moved or deleted (#76).
- `forgedl download` saves a relative `-o` path and the default file name in the
  folder it runs in, as does the interactive app's `download`, and sends the service
  the absolute path, which the `Submitted` line, `list` and `info` show. They were
  saved in the folder the service was started from, `info` showed the path with no
  folder, and a file of the same name there made the download fail as
  `File already exists`. Without `-o`, the command's folder is sent, as with `-o .`,
  so a folder of the URL's name there is still refused, never saved in. A path that
  starts with `~/` or `~user/` names that home folder, also as `--output=~/file.zip`;
  any other `~` name, as `-o ~tmp.bin`, is a file of that name in the command's
  folder, as the shell names it (#37).
- `pause --all` pauses every running download, as `pause` pauses one: their
  transfers stop, `list` shows them `paused`, its summary counts them under Paused,
  and `resume --all` resumes them. It skipped each running download as
  `already paused or not active` and paused none (#45).
- The interactive app prints text in square brackets as written: its `list` shows
  each status in its brackets, as `[downloading ]`, where it showed an empty gap,
  and a file name, URL, path, error text or typed argument keeps its `[..]` parts,
  as `[hd] clip.mp4` in a download's row. A download's row shows a file name that
  ends in a backslash as written, where it showed `back\` as `back[/]` (#48).
- An empty file downloads from a server that takes byte ranges: such a server
  answers the range probe (`Range: bytes=0-0`) with 416 and `Content-Range:
  bytes */0`, as RFC 9110 has it for 0 bytes, and the download failed with
  `Unexpected HTTP response: 416` and `Total: Unknown`. A 416 to the probe now means
  one stream, which completes with the file's size, 0 (#89).
- With `max_concurrent_chunks_per_file = 1`, `list` and `info` show a running
  download as `downloading`: the one-stream download never wrote its status to the
  database, as a download in chunks does, so it showed `pending`, its bytes growing,
  until it completed (#89).
- A resumed download in chunks counts the bytes its unfinished chunks kept from the
  start: each counted 0 until it started again, so its kept bytes arrived as new and
  the speed read up to 30 times the real one for about a second, and a resume with a
  lower `max_concurrent_chunks_per_file` showed `list` and `info` short by the bytes
  of the chunks that waited (#89).
- `flush` and the `--all` forms of `pause`, `resume`, `retry` and `verify` ask before
  they act, and only a yes acts; `--yes` acts without asking, and without it and a
  terminal to ask in they change nothing and exit 1. They printed
  `Use --yes to skip confirmation.` and acted at once. `flush --all` cancels each
  running or queued download and deletes its record once it has stopped: the
  download ran on without its record, which no command could reach, until it failed.
  A deleted record's chunk files go with it (#50).
- `download --watch` shows a stalled download at `0 bytes/s` about a second after
  its last bytes: it kept the last speed it had for as long as no byte arrived, as
  `255.7 kB/s` for a download whose server stopped after 1 MB and held the
  connection, in one stream or in chunks, since a stall sends no progress report.
  The service now sends a download that had a speed one more update once it has
  reported nothing for a second, with no speed, so the app stops showing its speed
  too (#90).
- `download --watch` ended by a `service stop` says that the stop paused the download,
  as `Paused, not running: ID 1`, and that `forgedl resume` continues it once a
  service runs again: it said `Lost the connection to the service. Downloads continue
  running in background.`, though nothing ran. The service now sends each subscriber
  what is queued for it, the `paused` records among it, before it closes the stream,
  for up to half a second (#90).
- `forgedl download` run from a folder deleted under the shell, without `-o` or with
  a relative one, says `Error: The current folder no longer exists: run from a folder
  that exists, or give -o an absolute path.` and exits 1, before it starts the
  service: it crashed with a Python traceback (`FileNotFoundError` from
  `os.getcwd`). The interactive app's `download` says the same, where it showed
  `Executor error: [Errno 2] No such file or directory` (#90).
- `list` wraps a destination too long for its column after a `/`, so its file name
  stays whole on a line of its own when it fits: it cut each at the column's end, and
  since every destination is an absolute path (#37), at 80 columns the rows read
  `/home/me/Downloads/ubun…` and the file names were hidden (#90).
- `info` of a verified download of 0 bytes shows `Actual size: 0 bytes` under
  Verification, as every other verified download shows its size and as `verify`
  printed `Size: 0 bytes`: it took a size of 0 for none and showed no line. The
  interactive app's `info` does the same (#90).
- `download --watch` keeps the speed of a download whose bytes come in bursts
  seconds apart between them: from a server sending 16 KiB every 2 s it read
  `8.2 kB/s`, `0 bytes/s`, `8.2 kB/s`... as the speed fell to nothing a second
  after each burst, and the app's speed came and went too. A download keeps its
  speed until it has reported nothing for twice the longest wait between its
  recent reports, and a stalled stream still shows `0 bytes/s` a second after its
  last bytes (#90).
- `verify --help` and `verify --all`'s question say that only a download whose
  transfer failed or was cancelled with no file of its own is skipped, and that one
  a verify failed after its transfer completed is checked again: they said a failed
  or cancelled one with no file is skipped, though a verified download whose file
  was deleted is listed as a missing file on every `verify --all` (#90).
- `download --watch` of a file of 0 bytes ends at `0/0 bytes` and 100%, as a 1 kB
  file ends at 100%: it ended at `0/0 bytes ? 0%` though it completed, since Rich
  gives a total of 0 a percentage of 0 (#90).
- `service stop` and `service restart` no longer take a service that answers nothing
  for gone: with the service stopped (`kill -STOP`) a second into `service stop -t 1`,
  the stop said `Service stopped successfully.` and exited 0 at 11 s while it still
  ran, and a restart started a service that exited with `Another instance is already
  running`, leaving none. Each connect the stop polled with waited in the service's
  socket backlog, and once its 100 places were full one timed out. The stop now waits
  for the service to let its lock go, and says `Service did not stop within timeout.`
  if it has not by the end of its wait (#103).
- After a crash of the service (`kill -9`), `list` and `info` show a paused download
  in chunks at the bytes its chunk files hold: they showed `Downloaded: 0 bytes` while
  its chunk files held 5.2 MB, which a resume went on from, since a chunk's record
  gets its bytes only when the chunk stops, and 0 when it is planned. At its start the
  service gives each download a crash left running the bytes its chunk files hold
  (#103).
- After a crash of the service (`kill -9`), `resume` of a download in one stream
  from a server with no byte ranges and no ETag or Last-Modified starts its partial
  file over, as after a pause: it failed it with `File already exists and cannot be
  safely resumed` over its own file, as its record said 0 bytes; `retry` then refused
  it until the file was deleted, and `verify` said it `failed before writing a file of
  its own`. At its start the service gives such a download its file's size (#103).
- `download --watch` shows a stream that stalls again soon after a stall at
  `0 bytes/s` a second after its last bytes: sending 1 MiB, holding 6 s, sending
  256 KiB in 0.1 s and holding 15 s showed 46.7 kB/s for 12 s of the second hold,
  since the first hold counted as a wait between bursts, whose speed is kept for
  twice that wait (#90). A stall, after which a download that had a speed lost it,
  is no such wait (#103).
- `download --watch` shows the speed of a download that goes on after a stall
  without the stall in it: a download in one stream at 262 kB/s, held 4 s, then
  sending again showed 3.6 kB/s rising to 50 kB/s over 1.4 s before 262 kB/s, since
  its speed was measured from its last report before the stall. The report after a
  stall starts the measurement again, as a download's first does, so the next one
  shows the stream's rate (#103).
- `download --watch` keeps the speed of a download whose bursts each arrive in
  several blocks between them again: from a server sending 128 KiB at 1 MiB/s every
  2 s it showed each burst at 1.0-1.1 MB/s, then `0 bytes/s` a second on, as each
  wait, after which the burst's speed was lost, counted as a stall. A wait that
  comes again, after a burst shorter than a second, is one between bursts, so from
  the third burst on the speed is about 65 kB/s and stays between them (#103).
- After a crash of the service (`kill -9`), `list` and `info` show a paused download
  in one stream with the size its server gave: 3 MiB from a server with no byte
  ranges, killed after 3 s, showed `671,744` of `671,744` in `list`, as if complete,
  and `Total: Unknown` in `info`, as its record got the size only when the stream
  stopped. The record now holds it from the stream's first byte (#103).
- The test that a resumed download in chunks counts the bytes its chunks kept
  pauses only once `list` and `info` show every chunk's held bytes written: it paused
  once the server had sent them, so a chunk could still be reading its last slice,
  keep less, and fail the test on a busy machine (1 run in 9 with 24 at once) (#107).
- The interactive app's header says `Service: STOPPING` while a `service stop` or
  `service restart` waits for the running downloads, as `service status` does: it
  said `Service: RUNNING` while the service refused every download with `The service
  is stopping and starts no download`. The event stream says when a stop begins (a
  `stopping` event), and its snapshot says whether one waits (#104).
- The interactive app's `download`, run in a folder deleted under it, says
  `Error: The current folder no longer exists: ...` once and adds nothing, as the
  CLI's `download` does: `download -i FILE` of 7 URLs printed the line once per URL,
  up to 5 times, under `Added 0 download(s) from FILE.` (#104).
- A download from a server that refuses HEAD with 403 or 404 but serves GET, as an
  S3 presigned GET URL answers HEAD 403, takes its size, ETag and Last-Modified from
  a one-byte GET, as after a 405 or 501: it failed with `HEAD request failed: 403`,
  though the range probe's GET had just got the file's first byte (#115).
- Up and Down in the interactive app recall a command with the cursor at its end, so
  what is typed next follows it: `info 1`, Enter, Up, `X` gave `Xinfo 1`, the cursor
  left at the start of the empty line (#117).
- The interactive app's rows line up: each file name takes 30 cells, padded or cut
  with an ellipsis, so the status, the bar and the percentage start at the same
  column in every row; `app1.bin`, `[x] y.bin` and `i2.bin` each put them elsewhere
  (#117).
- A number in `config.toml` that is not finite (TOML's `nan` or `inf`) is a wrong
  value: the service logs why and starts with every default, as for 0 or a negative.
  With `timeout = nan` it took the value (`nan <= 0` is false), and its first
  download ended it with `ValueError: cannot convert float NaN to integer` from
  aiohttp's timeout; with `timeout = inf` every download failed (#116).
- The row fix of #117 no longer cuts a short-named row's speed in an 80-column
  terminal: the name column is as wide as the longest file name shown, at most 30
  cells, instead of always 30, so the rows still line up and `run.iso`'s row shows
  its bar, percentage and speed again; at 60 columns a completed `a.bin` row shows
  its whole bar and percentage, as before #117 (#121).
- `forgedl browser install` fetches Firefox's signed extension from the releases of
  the repository that publishes them, `Apog1366/forgedl`, named once in
  `forgedl.browser.RELEASES_URL` (#123).
- The wheel and the sdist ship the licence text they declare: upstream's `LICENSE`
  and `NOTICE`, listed in `license-files` (#124).
- From upstream's `master` (#124): a `SET_CONFIG` in a running service no longer
  fails with an internal error, and applies a new `max_http_requests` at once; the
  service refuses an `ADD_DOWNLOAD` of a URL that is not HTTP or HTTPS, for every
  client, and records nothing; and its process exits even when an asynchronous
  generator does not close.
- A server certificate that fails verification (self-signed, expired, another host's,
  signed by an unknown CA) fails the download at its first attempt, as
  `Download failed after 1 attempt: ... CERTIFICATE_VERIFY_FAILED ...`, instead of
  after 4 attempts and about 5 seconds of waits that could not pass it (#128).
- An https URL to a server that closes the connection in its TLS handshake, as one
  that speaks only plain HTTP may, fails with
  `Cannot connect to host HOST:PORT: Connection closed in the TLS handshake (is it an
  HTTPS server?)` instead of a blank cause after the port (#128).
- Commands and browser hand-overs started together while the service is down no
  longer fail with "Another instance is already running": the one whose service
  takes the lock starts it, and the others wait for it to answer and add their
  downloads (#125).
- A download, or a chunk, that failed at its first attempt says `failed after 1
  attempt`, not `1 attempts`: every certificate that fails verification, and every
  failure with `retry_attempts = 0` (#131).
- `download --watch` ends a failed download's bar with its whole reason, as
  `ID 7: FAILED: Download failed after 1 attempt: Cannot connect to host
  127.0.0.1:9: Connection refused`: it cut the reason at 30 characters, mid-word
  (`... after 1 attemp`), so the cause never showed. Once a download has failed, the
  bars' first column wraps, so a long reason goes on under its start and every bar
  keeps its size, speed and percentage (#134).
- On a busy machine, `forgedl download` and the app no longer fail to start a stopped
  service with `Could not start background service: Service failed to start within
  timeout`: their start waited 5 s for the new service, then killed it, and starts
  took up to 4.8 s at a load of 16 to 19 on 20 CPUs. They now wait 10 s, as
  `service start` does (#135).
- `resume` and `resume --all` record a download pending until it starts, as `download`
  and `retry` do, so one that waits for its turn (`max_concurrent_files`) shows
  pending in `list`, `info` and the app: `resume --all` of nine paused downloads with
  the limit at 4 showed all nine downloading, five of them moving no byte. A download
  a crash (`kill -9`) left pending is paused by the service's next start, as one it
  left downloading; it stayed pending with nothing to start it (#140).
- A download that waits for its turn (`max_concurrent_files`) takes the service's
  settings as it starts, not as it was added: after a `SET_CONFIG` that changed
  `max_http_requests`, it failed as it started with `HTTP concurrency limit changed
  from 2 to 8` (#140).
- `pause --all` pauses the pending downloads too, those that wait for their turn
  (`max_concurrent_files`) among them, so none starts after it. It paused only the
  downloading ones: with nine downloads and the limit at 4 it reported `Paused: 4`,
  and the ones that waited started as the paused ones freed their places (#143).
- The tests that a config file's wrong value is refused with a message read only
  what `forgedl.config` logged. They read every logger's records, so a pending
  asyncio task left by an earlier test and destroyed while one of them ran added its
  own error and failed it, on the lowest dependency versions on CI (#139).
- The interactive app sends a URL of another scheme, typed alone or given to
  `download`, and one with no scheme given to `download`, to the service, which says
  `Invalid URL: only HTTP and HTTPS URLs are supported`. It read them as the path of
  a file of URLs: `download ftp://host/file.bin` said `Error reading URL file: Cannot
  read input file 'ftp:/host/file.bin': [Errno 2] No such file or directory`. Text
  with no scheme is a path when it names a file, starts with `/`, `./`, `../` or
  `~`, holds a backslash, ends in `.txt`, or holds a slash after a folder that is
  there (#141).
- The interactive app wraps a line wider than its window at the window's width.
  It laid its text out at the width `COLUMNS` gave, else the terminal's, and cut
  what did not fit the window: at 80 columns with `COLUMNS=200`, `verify`'s
  `Verified download #1: SHA-256=...` showed 50 of the hash's 64 digits, and a long
  Destination in `info` was cut (#141).
- The interactive app's `help` says its `flush` counts the records a flush would
  delete and deletes none, as it does and the README says. It said `Delete download
  records from database`, and `flush -c` then answered `Would delete 5 completed
  download record(s)` (#141).
- The interactive app's `flush` counts the records `forgedl flush` would delete,
  from the same list: the completed, verified, cancelled and failed ones, or with
  `-a` every one. It counted only the completed ones: with 1 verified and 2
  completed, `flush -c` said `Would delete 2 completed download record(s)` where
  `forgedl flush` listed 3 (#141).
- A URL whose scheme has a capital letter (`HTTP://`, `Https://`) or with spaces
  around it is downloaded, and recorded with its scheme in lower case and no spaces.
  `download`, a URL file and the service took it, recorded it as typed, and the
  download then failed at once, `Only HTTP and HTTPS URLs are supported`. `download`
  of a URL that is not HTTP or HTTPS says `Invalid URL: only HTTP and HTTPS URLs are
  supported`, as the service does (#148).
- A download's failure names its cause. A redirect loop ended `Download failed after
  4 attempts: 0, message='', url=...`; it says `Too many redirects: 10 from URL (is it
  a redirect loop?)`. A URL that names no host (`https://:443/x`) or a port past
  65535 (`http://host:99999/x`) was taken, retried 4 times, and ended naming only the
  URL; `download`, a URL file and the service refuse it, `Invalid URL: it names no
  host`, `Invalid URL: its port is not a number from 0 to 65535`, and record nothing.
  A redirect to such a URL fails at once, `Invalid URL: URL` (#148).
- The interactive app keeps the newest answer and downloads in view on a short window (#150).
- The interactive app keeps the end of the newest answer in view on a short window
  also when a download's name has flags (🇯🇵). prompt_toolkit counts a flag as 4
  cells where Rich counts 2, so a row took a line more than the app counted: with 22
  downloads named `🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-trip-NN.bin` at 80x24, after `verify 1` and
  `info 2`, the last lines of `info 2` were below the window (#154).
- The interactive app's input line shows the typed text from its start once the
  window is wide enough for it. It kept its sideways scroll: with `lis` typed, the
  window narrowed to 2 columns and widened back to 80 showed `s` until Home was
  pressed, a long URL in a wider window kept its start hidden, and `lis` from the
  history after a long command showed nothing of it (#154).
- A redirect to a URL that is not HTTP or HTTPS (`Location: ftp://host/x.bin`) fails
  at once, `Download failed after 1 attempt: Redirected to a URL that is not HTTP or
  HTTPS: ftp://host/x.bin`. It was retried 4 times and ended `Download failed after
  4 attempts: ftp://host/x.bin`, naming no cause (#155).
- A URL with a tab or a line break inside is refused, `Invalid URL: it holds a tab or
  a line break`, by `download`, a URL file and the service. It was recorded with it
  and fetched without it, as urlsplit and yarl take one out wherever it is:
  `download $'http://host/f/in\ttab.bin'` fetched `/f/intab.bin` and `info` showed
  the tab, and a line break in the port made `info`'s URL span two lines. A download
  recorded before this with one fails at once with the same text (#155).
- The interactive app shows each download's own row when names have flags (🇯🇵).
  prompt_toolkit counted a flag as 4 cells, where Rich and the C library count 2, and
  redrew only the cells that changed, so past a flag the terminal's cursor was
  elsewhere: with 22 downloads named `🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-trip-NN.bin` at 80x24 in
  tmux 3.4, after `verify 1` row #16 read `trip-14.bin` and a bar read `6###`, and
  after `info 2` row #22 read `trip-14.bin`. prompt_toolkit now counts a flag as 2
  cells, and each cell past a flag is written at its own column, so a terminal that
  draws flags in other cells (tmux 3.4 draws 6 in a row in 6) shows no other row's
  text (#157).
- The interactive app's running download shows its speed at the end of its row at 80
  columns. The name column was as wide as the longest name shown, up to 30 cells, so
  once a name was over 21 cells each running row's speed went alone to the start of
  the next line, and the row took two. While a download runs, the column now leaves
  room for the widest speed (`1023.9 KB/s`) in the window's width: at 80 columns a
  name is cut at 20 cells then, and a window of 70 columns or more shows each row on
  one line. The column is never cut under 10 cells: under 70 columns the speed goes on
  the next line (#157).
- The interactive app's `download -i` or `download -o` with nothing after it, and
  `download` with an option it does not take (`download -x URL`), add nothing and say
  what is wrong: `Error: -i needs the path of a file of URLs after it: download -i
  FILE`, `Error: Unknown option -x: download takes -o PATH and -i FILE`. The option was
  sent to the service as a URL, and the answer was `Added 0 download(s).` (1 with the
  URL) and `Error: Invalid URL: only HTTP and HTTPS URLs are supported`, naming neither
  the option nor what was missing (#157).
- The interactive app shows each row's own flags after rows move. tmux 3.4 joins a
  flag written beside another into its cells, and prompt_toolkit writes only the cells
  that changed: with downloads `x.bin`, `mid-🇯🇵🇫🇷-a.bin` and
  `🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-b.bin` at 80x24 in tmux 3.4, after `help` row #3 read
  `🇯🇵🇯🇵  🇯🇵🇫🇷🇯🇵🇯🇵  🇯🇵-b.bin`, row #2's 🇫🇷 among its own. A run of flags is now
  written whole when one of them changes, from its last flag to its first, so none is
  written beside another, and tmux 3.4 shows each flag in its own cells (#157).
- The interactive app's input line shows a text with flags as typed. It wrote them
  one after the other, and tmux 3.4 drew two in 2 cells: with
  `download http://127.0.0.1:PORT/f/🇯🇵🇫🇷-in.bin` typed at 30 columns, Home then End
  showed `...-in.bin89`, 2 old cells past the text, and the cursor 2 cells after its
  end. Its flags are now written as the output area's are (#157).
- The interactive app shows a row whose name has an emoji with a skin tone (👍🏽) on
  one line, with its own text. prompt_toolkit counted a skin tone as 2 cells, where
  Rich 15 and tmux 3.4 count it with its emoji: with a running download named
  `👍🏽👍🏽👍🏽-ok-long-name.bin` at 80x24 in tmux 3.4, the row's ` KB/s` went alone
  on the next line, and as the speed changed and after a resize its new text went 2
  cells off per 👍🏽 and left old text. A skin tone now counts as it does to Rich (no
  cell since Rich 15), and each cell past one is written at its own column, as past a
  flag (#157).
- The interactive app's `download -i FILE URL` adds nothing and says
  `Error: Provide a URL or -i FILE, not both.`, as `forgedl download URL
  --input-file FILE` refuses it. It added the file's URLs and dropped the URL without a
  word: with `two.txt` holding 2 URLs, `download -i two.txt
  http://127.0.0.1:PORT/f/t3.bin` answered `Added 2 download(s) from two.txt.` and
  never added `t3.bin` (#157).
- The interactive app shows the flags (🇯🇵) after one cut at a line's edge as the
  text pairs them. Where a line folded between a flag's two regional indicators, or
  the input line's scroll hid the first, the ones after it paired from the one left:
  in tmux 3.4, `info` of `🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-b.bin` at 18 columns showed
  `🇵🇯🇵🇯 -b.bin` on its Destination's next line, and `🇯🇵🇫🇷🇩🇪` and 24 letters
  typed at 30 columns showed `🇵🇫🇷🇩 abc...`. The one left is now a blank cell, and
  the flags after it show whole (#157).
- The interactive app shows a line that ends in an emoji with a skin tone with one
  skin tone. prompt_toolkit puts a character of no cell, as Rich 15 counts a skin
  tone, in a cell of its own before it merges it into the one before, and at a line's
  end nothing was written over that cell: in tmux 3.4, `info` of a download named
  `end👍🏽` showed its Destination as `/downloads/end👍🏽🏽`. That cell is now left
  empty (#157).
- The interactive app shows an emoji that Unicode counts as 1 cell with a skin tone
  (☝🏽 ✌🏽 ✍🏿 ⛹🏻). Rich 15 and prompt_toolkit counted it as 1 cell, tmux 3.4 draws it
  in 2, and the cell after it, written at its counted column, erased it: a slow
  download named `☝🏽-up-long-name-for-row.bin` at 80x24 in tmux 3.4 showed its row as
  ` -up-long-name-for-…`. Such an emoji with a skin tone now takes 2 cells (#157).
- The interactive app lines up the row of a download named with an emoji that a
  zero-width joiner makes of a toned emoji and another (🏋🏽‍♀️ 🕵🏻‍♂️), as `download
  -o` keeps it. The app took a cell more for it than Rich lays it out in: at 80x24 in
  tmux 3.4, the row of a slow download `-o 🏋🏽‍♀️-mine.bin` had its `downloading` 1
  column right of a slow plain download's, and a row as wide as the window wrapped its
  last cell. Such an emoji now takes the 2 cells Rich counts and tmux 3.4 draws it in
  (#167).
- The interactive app's input line shows an emoji that Unicode counts as 1 cell with
  a skin tone (☝🏽 ✌🏽), as the output area does. It took 2 cells in the output area
  only: in the input line the cell after it, written at its counted column, erased it,
  and `download http://127.0.0.1:PORT/f/☝🏽-in✌🏽x.bin` typed at 80x24 in tmux 3.4
  read `.../f/ -in x.bin` (#167).
- The interactive app shows the character after an emoji with a variation selector 16
  (❤️ ♀️ ♂️) in a line with a flag or a skin tone. tmux 3.4 draws such an emoji in 2
  cells, Rich 15 counts 2 and prompt_toolkit counted 1, so the cell after it, written
  at its counted column, went into its second cell: downloads named `👍🏽❤️love.bin`,
  `🇯🇵❤️tokyo.bin` and `🏋🏽♀️-lift.bin` read `👍🏽❤️ ove.bin`, `🇯🇵❤️ okyo.bin`
  and `🏋🏽♀️ lift.bin`. Such an emoji now takes 2 cells, also in the input line; with
  Rich 13, which counts it as 1 cell, it still takes 1 (#167).
- The interactive app shows the row of a download named with an emoji that a
  zero-width joiner makes on an emoji of 2 cells or joined to one (👨‍💻 🏳️‍🌈 ❤️‍🔥 👨‍👩‍👧),
  as `download -o` keeps it, with its own percentage and speed. Rich 15 and tmux 3.4
  count such an emoji as 2 cells, and the app counted each emoji in it, 3 to 6 cells:
  at 80x24 in tmux 3.4 its row showed old digits, as `71.4%39177 0B/s`. It now takes
  the 2 cells Rich counts, also in the input line, and the text after it is written at
  its own columns, so a family of four (👨‍👩‍👧‍👦), which tmux 3.4 draws in 4 cells, lines
  up too (#169).
- The interactive app shows a download whose size is not known with a blank bar and
  `?%`. A running one showed a full bar and 99.0%, also with no byte in yet: the 4th
  of 4 slow downloads, waiting with 0 bytes, read `downloading ###################-
  99.0%`. A file of 0 bytes now shows 100%, as `download`'s watch does, where a
  running one showed 99.0% and a stopped one 0.0% (#169).
- The interactive app shows a keycap (1️⃣ #️⃣ *️⃣) in a name or the input line with
  its mark. The app wrote `1️` in 2 cells and never sent the keycap mark (U+20E3), so
  a terminal that draws keycaps showed a bare digit (#169).
- The interactive app's Left, Right, Backspace and Delete take an emoji with its skin
  tone, what a zero-width joiner joins to it or its keycap mark as one character. Left
  stepped into ☝🏽 one code point at a time: at 80x24 in tmux 3.4, `abc☝🏽defghi`
  typed, Left 7 times and Z typed read `abc☝Zd fghi` until a resize, and Backspace
  right after ☝🏽 deleted its skin tone only and left the cursor 1 cell right. A count
  before one of them (Esc 3 Left) takes so many characters, and a negative one (Esc -
  Left) goes the other way, as prompt_toolkit's own keys do (#169).
- The interactive app shows the letter a zero-width joiner joins after a virama in
  Indic text, as in क्‍ष, ශ්‍රී and ന്‍x. With Rich 15, `download -o 'क्‍ष-hindi.bin'`
  showed `क्-hindi.bin` in its row and in `info`, and `info क्‍ष-ශ්‍රී-end` typed showed
  `info क्-ශ්ී-end`. A printable ASCII character after the joiner, as the x of ന്‍x,
  takes a cell of its own, as tmux 3.4 draws it. Left, Right, Backspace and Delete in
  the input line now take a letter with the signs on it, as कि, क् or क्‍ष, as one
  character: Backspace after it deleted only its last sign (ि, ्, ्‍ष), and Delete
  before कि only क; each now deletes the letter with its signs (#171).
- The interactive app lines up the row of a download whose name has a spacing vowel
  sign, as in Hindi (ा ि ी) or Sinhala (ා), and shows its own percentage and speed.
  tmux 3.4 gives each such sign a cell, and Rich 15 and prompt_toolkit none: at 80x24
  in tmux 3.4 the row of a slow download named `नाम-हिंदी.bin` had its columns 3
  cells right of a plain row's and read `downloadin# #------------------11
  58.228658.6 KB/s`. Each sign now takes its cell, also in the input line (#171).
- The interactive app's Ctrl+B, Ctrl+F and Ctrl+D, prompt_toolkit's Emacs keys, take
  an emoji with its skin tone, what a zero-width joiner joins to it or its keycap
  mark, and a letter with the signs on it, as one character, as Left, Right and
  Delete do, with a count before them too. They stepped one code point: at 80x24 in
  tmux 3.4, `abc☝🏽defghi` typed, Ctrl+B 7 times and Z typed read `abc☝Zd fghi`
  until a resize, Ctrl+D between ☝ and its skin tone deleted the tone only, and
  Ctrl+B into 👨‍💻 then a letter typed split it (#171).
- `info`'s Updated is the time of the download's last change of status: its start,
  a pause, a resume, a cancel, a failure, a retry, its completion or a verify. A
  download that ran for 40 seconds and completed showed Updated equal to Created,
  since no change of status moved it, and `list`, which shows the download updated
  last first, kept the order in which they were added (#176).
- The interactive app draws each row's status, the empty part of its bar, the line
  that says how many earlier or later downloads are not shown, the `Downloads:` count
  and the `No downloads` hint in the terminal's own text colour, and the reason after
  `Service: DISCONNECTED` in the same red. They were drawn in black, #000000, the
  colour of a dark terminal's background, and could not be read there (#175).
- The interactive app's command line takes an argument in quotes as one, without them,
  as the shell gives it to the CLI. Typed there, `download -o 'x.bin' URL` saved a
  file named `'x.bin'`, and `download -o 'my file.bin' URL` saved the URL as `'my` and
  said `Error: Invalid URL` for `file.bin'`. A quote never closed now sends nothing
  and says so; an apostrophe inside a word or a URL is kept (#180).
- With Rich 13, the interactive app shows no blank cell after a letter a zero-width
  joiner joins after a virama. In tmux 3.4 a download saved as `क्‍ष-hindi.bin` read
  `क्‍ष -hindi.bin` in its row, its name column one cell wider, as Rich 13 counts the
  joined letter as a cell of its own (#180).
- The path of a file of URLs typed alone in the interactive app may have its quotes
  open after its start, as `~/'my urls.txt'` or `./'sub dir'/'my urls.txt'`: it adds
  the file's URLs, as `download ~/'my urls.txt'` does. It said `Error reading URL
  file`, the quotes kept in the path. A quote never closed in a path or URL typed
  alone, as `'urls.txt`, now says `No closing '`, not `Error reading URL file` or
  `Unknown command` (#182).
- With Rich 13, in a window of 58 to 69 columns, the interactive app keeps the
  percentage of a running download named with a letter a zero-width joiner joins, as
  `क्‍ष-hindi.bin`, on its row's first line, as any other name's. It went on the next
  line, with the speed (#182).
- A URL pasted in the interactive app while the Output area has the keyboard opens the
  command line with `download ` and the URL, as at the list. The paste was dropped
  with no sign (#182).
- A line with no command in the interactive app whose name part is over 255 bytes, as
  300 letters, says `Unknown command`, and a path that long says `Error reading URL
  file` and why. Before Python 3.14 it printed a traceback over the app (`OSError:
  File name too long`) and waited for Enter. `download` and the same text says
  `Invalid URL`, as the CLI does, not `Executor error` (#185).
- A URL pasted in the interactive app while the key bar asks `Cancel download #N?`
  answers no and opens the command line with `download ` and the URL, as at the list.
  The question closed and the paste was dropped with no sign (#185).

[smm13344331/forgedl]: https://github.com/smm13344331/forgedl
[Unreleased]: https://github.com/Apog1366/forgedl/compare/93e4ca3...HEAD
