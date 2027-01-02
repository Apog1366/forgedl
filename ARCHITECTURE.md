# ForgeDL architecture

This page describes the code on `main` as it is. What is not built yet is under
[Planned](#14-planned); what is known to be broken is in
[DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md). [COMMANDS.md](COMMANDS.md) describes
the commands as a user sees them.

## 1. Overview

ForgeDL is two front ends and one background service:

```
  forgedl COMMAND                      forgedl (no arguments)
  cli.py: Typer and Rich               interactive/: prompt_toolkit, one asyncio loop
          │ synchronous                          │ asyncio
          └──────────── forgedl.api: the client API ─────────────┘
                                   │
                   Unix socket: requests, replies, the event stream
                                   │
                    python -m forgedl.service (service/)
          DownloadService: the requests, the downloads' tasks, the event stream
                │                                  │
     DownloadManager (downloader.py)      DownloadDatabase (database.py)
          aiohttp, HTTP and HTTPS                 SQLite
```

- The service is one process per user. It owns the database and runs every download
  as an asyncio task on its own loop. It goes on when the front end that started it
  ends.
- The front ends never open the database or run a download. They reach the service
  only through the client API (`forgedl.api`), over the service's Unix socket.
- The service sends every change to a download on its event stream: a snapshot, then
  one event per change. The interactive app and `download --watch` draw from it.

## 2. Entry points

| Entry | Code | What it runs |
|-------|------|--------------|
| `forgedl` | `forgedl.__main__:main` (`[project.scripts]` in `pyproject.toml`) | With no arguments, the interactive app (`interactive.run_interactive`); with any, the Typer app (`cli.app`). |
| `python -m forgedl` | `forgedl/__main__.py` | The same. |
| `python -m forgedl.service [--runtime-dir DIR] [--log-level LEVEL]` | `forgedl/service/__main__.py` | The background service (section 6). The launcher starts it (section 11.1); it is not meant to be run by hand. |
| The browser extension's helper | `forgedl.browser.host:main` | The native messaging helper (section 8, "The browser extension"). A browser starts it, through the script `forgedl browser install` writes; it is not meant to be run by hand. |

## 3. Modules

```
src/forgedl/
├── __main__.py         The entry point (section 2)
├── cli.py              The commands: parse the arguments, call the client API, print (Typer, Rich)
├── api.py              The client API: the front ends' one way to the service (section 8)
├── browser/            The browser extension's side in Python (section 8, "The browser extension")
│   ├── __init__.py         The extension's ids and folder (the wheel carries it as browser/extension/)
│   ├── host.py             The native messaging helper the browser starts
│   └── install.py          forgedl browser install: registers the helper, opens the extension
├── markup.py           escape: the front ends' outside text as Rich markup that prints as written
├── site_request.py     SiteRequest: a browser's cookies, referer and user agent for one download
├── interactive/        The interactive app (section 9)
│   ├── app.py              InteractiveDashboard (the terminal's one owner), CommandExecutor, run_interactive
│   ├── app_state.py        AppState: the downloads as the app shows them, with publish and subscribe
│   ├── command_interface.py  CommandInterface: the prompt's text, history, completion and parsing
│   └── producer.py         ServiceProducer: the app's service I/O, as tasks on its loop
├── service/            The background service (sections 6 and 7)
│   ├── __main__.py         The service's process: start, serve, stop
│   ├── download_handler.py DownloadService: the requests, the downloads' tasks, the events
│   ├── lifecycle.py        ServiceLifecycle: socket path, locks, pid file, launcher, stop
│   ├── ipc.py              IPCServer and the message types
│   ├── framing.py          The socket's one frame format
│   ├── events.py           The event stream's typed events, encoder and decoder
│   ├── stream.py           EventStream: the service's side of the stream
│   ├── coalescer.py        ProgressCoalescer: one progress update per download per interval
│   ├── slots.py            DownloadSlots: at most max_concurrent_files downloads at once
│   ├── telemetry.py        TelemetryCollector: the running downloads' live numbers
│   ├── client.py           IPCClient: the synchronous client (threads)
│   └── async_client.py     AsyncIPCClient: the asyncio client
├── downloader.py       DownloadManager: the HTTP downloads (section 5)
├── progress.py         ProgressTracker and ProgressCallbacks: the downloader's progress reports
├── database.py         DownloadDatabase: SQLite (section 10)
├── models.py           Download, Chunk, their states, DownloadConfig, DOWNLOAD_COMMANDS (section 4)
├── config.py           ConfigManager: reads and writes config.toml (section 10.3)
├── logs.py             Where the logs go, at what level (section 11.6)
├── utils.py            Shared helpers: the data folder, the database path, the next ID, file names and free numbered ones, URL files, times
├── settings.py         Friendly names, parsing and formatting of the settings; no command uses it yet
└── theme.py            Rich colour styles; no command uses it yet
```

`settings.py`, `theme.py` and `cli.RichProgressHandler` are used only by their tests.

## 4. The domain model (`models.py`)

### Download and Chunk

A `Download` is one file: `id`, `url`, `output_path`, `status`, `total_bytes` (None
while unknown), `downloaded_bytes`, the server's `etag` and `last_modified`, `error`,
`created_at` and `updated_at` (Unix seconds), its `chunks`, and the results of `verify`:
`actual_size`, `verified_size`, `sha256`, `expected_sha256`, `verified_at` and
`verification_error`. `updated_at` is the time of its last change: the database
writes it as each change of status is saved (section 10.1), and a verify that
changes a verification value sets it (section 6.4). `list` shows the downloads
updated last first, and `info` shows it as Updated.

A `Chunk` is a byte range of one download, half-open: `start_byte` is in it,
`end_byte` is not. It has `id` (1, 2, ... within its download), `downloaded_bytes`,
`status`, `retries`, `error`, `temp_path` (its file), and `checksum`, `etag` and
`last_modified`, which nothing fills yet.

Both have eight states: `pending`, `downloading`, `completed`, `verifying`,
`verified`, `paused`, `cancelled` and `failed`.

- A download is `verified` only by `verify` (section 6.4). Nothing sets `verifying`,
  for a download or a chunk, and no chunk becomes `verified`.
- `Download.can_transition_to` and `Chunk.can_transition_to` list the changes of state
  each allows, and `transition` checks them. The downloader and the service set the
  state directly and do not call them; the commands are checked by the table below.

### The commands on a download

`DOWNLOAD_COMMANDS` is the one table of the changes a user's command
(`DownloadCommand`) allows:

| Command | Accepts a download that is | Puts it in |
|---------|----------------------------|------------|
| `pause` | pending, downloading | paused |
| `resume` | paused | pending |
| `cancel` | pending, downloading, paused | cancelled |
| `retry` | failed, cancelled | pending |

A resumed or retried download is pending, as an added one, until the downloader
starts it and records it downloading: at once, or once it has its turn (section 6.3,
`max_concurrent_files`; #140).

The service's handlers of these commands and of their `--all` forms check it
(`Download.allows`). A command given a download in another state is refused with a
400 naming the state (`Download.refusal`: `Cannot pause download 2 in completed
state`), and changes nothing: not the state, not its error text, not a running task.
An unknown id is a 404. `--all` takes every download its command's row allows:
`pause --all` the pending and the downloading ones, `resume --all` the paused ones,
`retry --all` the failed and cancelled ones. `pause --all` took the downloading ones
only, so with more downloads than `max_concurrent_files` those that waited for their
turn started as the paused ones freed their slots (#143). `verify` and `verify --all`
keep their own rule (section 6.4).

### DownloadConfig

`DownloadConfig` holds the settings of `config.toml`, with their defaults, and checks
them (`validate`). [README.md](README.md#configuration) lists them and what each does.
Of them, `min_file_size` and `max_redirects` are read and checked but not applied
(section 14).

## 5. The downloader (`downloader.py`)

`DownloadManager` downloads one file at a time per call, on the caller's asyncio loop,
with aiohttp. The service makes one for its lifetime.

### 5.1 One stream or chunks

`DownloadManager.download(download, config, site, owns_partial_file)`:

1. refuses a URL that is not HTTP or HTTPS, that names no host or a port past 65535,
   or that holds a tab or a line break (`utils.http_url`, naming why), and creates the
   destination's folder;
2. refuses a destination that is a folder (`IsADirectoryError`, `Destination is a
   folder, not a file`), and one that holds a non-empty file, unless the download has
   a validator (ETag or Last-Modified) to resume it with: `FileExistsError`, `File
   already exists and cannot be safely resumed`. A file the caller says is the
   download's own (`owns_partial_file`, a retry's or a resume's, section 6.3) is not
   refused: with no
   validator it is written over from byte 0 only once the server answers 200 (chunks:
   once they are assembled), so a link that no longer serves leaves it as it was (#69);
3. with `max_concurrent_chunks` above 1, downloads in chunks
   (`download_parallel`); else in one stream. The service sets it from
   `max_concurrent_chunks_per_file` (4), so its downloads take the chunk path.

Either way, with a database, the download's record is written `downloading` before
its first request, so `list` and `info` show it running (#89).

`download_parallel` asks for the first byte (`Range: bytes=0-0`, the probe). When the
answer cannot be used for chunks (a 200 to the range request, a 416 for an empty file,
a compressed answer, a body of the wrong length), the file downloads in one stream
from the start. Otherwise it:

1. reads the file's size, ETag and Last-Modified with a HEAD request, or, when HEAD
   is refused (403, 404, 405, 501) or gives no size, a one-byte GET. Some servers
   refuse HEAD alone: an S3 presigned GET URL answers it 403, as its signature names
   the method. A file that is truly gone fails at that GET (#115);
2. plans the chunks: `chunk_size` (4 MiB) each, the last one shorter
   (`_plan_chunks`);
3. records the plan in the database, each chunk's file
   `chunk_<start>_<end>.tmp` in the download's chunk folder (section 10.2);
4. downloads the chunks, at most `max_concurrent_chunks_per_file` of this file at
   once, each with its own retries (section 5.4);
5. assembles them: reads each chunk's file in order into
   `<destination>.forgedl-staging`, checks each one's size and the total, and renames
   the staging file onto the destination; then removes the chunk folder.

A chunk that fails for good fails the download; when several fail, a permanent error
is reported before a temporary one. The chunk files are kept when a download fails or
is paused, so it can go on from them, until its record is deleted (section 10.2).

The one stream (`_download_with_session`) writes straight to the destination, 64 KiB
at a time. Before its first byte it writes the record with the size and validators
the answer gave, as a pause writes them, since its bytes are written only when it
stops: a crash left it with no total, which `list` showed as its bytes, as if
complete (#103). It checks the length against the expected size at the end, and applies
`bandwidth_limit` when it is set; a download in chunks is not limited. Once complete,
its downloaded bytes are the file's size, and so is its total when the server gave
none (a compressed or a chunked answer); it writes them to the database, as the
assembly of chunks does, before the service records the download completed (#40).
When an attempt fails, the file it left is the download's own: with no validator to
resume it, the next attempt starts it over, on the chunk path's fallback as on the
one-stream path.

Every request, the probe and the HEAD included, waits for a place among
`max_http_requests` (8) requests at once, all downloads together (one
`asyncio.Semaphore`, made at the first download; a `SET_CONFIG` replaces it with one
of its new limit, `set_http_limit`, and a download that starts later with another
limit fails: the service gives each its settings as it starts, section 6.3).
Redirects are followed, up to aiohttp's own limit.

### 5.2 Content encoding

Every request of a download sends `Accept-Encoding: identity`: the HEAD size request
and its GET fallback, the one-byte range probe, every chunk and the one-stream GET. A
server that compresses its answers (raw.githubusercontent.com gzips unless asked for
identity) would otherwise report the compressed size and a weak ETag, and serve byte
ranges of the compressed stream instead of the file.

- The one-stream GET takes its expected size, ETag and Last-Modified only from an
  identity answer. A compressed answer (a server or proxy that compresses anyway)
  leaves the size unknown while it arrives and keeps no validator, so an interrupted
  stream starts over rather than resuming; once complete, its total is the size it
  decompressed to (#40).
- A weak ETag (`W/...`) is never sent in `If-Range`, since it never matches there;
  Last-Modified stands in when known, else no `If-Range` is sent.

### 5.3 Ranges

- The probe (`Range: bytes=0-0`) decides between chunks and one stream. A 200, a
  `Content-Encoding` other than identity, or a body of the wrong length means one
  stream; a 206 with no `Content-Range`, or a wrong one, is a protocol error; another
  status is an error, retried when temporary. A 416 means one stream too: a file with
  no first byte is empty, and a server that takes ranges answers so for it
  (`Content-Range: bytes */0`, RFC 9110) (#89).
- A chunk's answer must be a 206 whose `Content-Range` starts and ends where the
  request asked, and whose body has that length.
- A one-stream resume sends `Range: bytes=<size on disk>-` with `If-Range`; a 206 must
  start there and keep the file's total, ETag and Last-Modified, and a 200 starts the
  file over.

### 5.4 Errors and retries

- HTTP 429, 500, 502, 503 and 504 are temporary, and retried; any other status that is
  not expected is permanent. A connection error and a timeout (`timeout`, for the
  connection and for each read) are retried. A server certificate that fails
  verification (self-signed, expired, another host's, an unknown CA's) is not: no
  retry passes it, so the download, or its chunk, fails at once (`no_retry_passes`).
  Nor is a URL no request can be made to, as a redirect may give one with no host
  (aiohttp's `InvalidURL`) or one that is not HTTP or HTTPS (`Location:
  ftp://host/x.bin`, aiohttp's `NonHttpUrlClientError`). A URL of a download with no
  host or a port past 65535 never gets as far as a request: `utils.http_url` refuses
  it, naming why, as the CLI and `ADD_DOWNLOAD` refuse it (section 6.3).
- A download retries `retry_attempts` (3) times, waiting 1 second, then
  `retry_backoff_base` (1.5) times longer each time, up to `retry_backoff_max` (30).
- A chunk retries on its own, with the same waits. An attempt that kept new bytes does
  not count against `retry_attempts`, so a link that drops every few hundred kilobytes
  still finishes a chunk; one that brings nothing new gives up after `retry_attempts`
  retries. A short chunk body with no connection error is a dropped transfer too, and
  is retried; a longer one than asked for is the server's error.
- A connection that cannot be made: its text (a download's `error`, shown by
  `forgedl info`) names the host, the port and the cause, as
  `Cannot connect to host 127.0.0.1:1: Connection refused` (`describe_failure`).
  aiohttp's own text names its TLS setting (`ssl:default`) even for a plain http URL,
  so it is not passed through; a TLS failure keeps it. A cause with no text is named,
  never left blank. asyncio raises a `ConnectionResetError` with no errno and no text
  when the server closes an https connection in its TLS handshake, as one that speaks
  only plain HTTP may; its cause reads `Connection closed in the TLS handshake (is it
  an HTTPS server?)`.
- A redirect loop reads `Too many redirects: 10 from URL (is it a redirect loop?)`,
  and a URL no request can be made to `Invalid URL: URL`, with aiohttp's reason when
  it gives one: aiohttp's own texts are `0, message='', url=...` and the bare URL. A
  redirect to a URL that is not HTTP or HTTPS reads `Redirected to a URL that is not
  HTTP or HTTPS: URL`, where aiohttp's text is the bare URL too.
- The failures a download expects are `EXPECTED_FAILURES`: `DownloadError`, aiohttp's
  errors, a timeout, `OSError` and `ValueError`. Any failure ends the download as
  failed, with its text in `error`; it never ends the caller. A cancellation (a pause,
  a cancel, the service's stop) leaves its copy of the download paused; the service's
  task then records the state the command gave it (section 6.3).

### 5.5 Resuming a download

`download_parallel` given a download that has chunks in the database first moves its
chunk files out of the old home chunk folder, when a pause left them there (section
10.2). It then reads the server's size, ETag and Last-Modified again, and reuses the
chunks only when:

- the size is the one recorded, and
- the ETag is the one recorded, or, when neither has an ETag, the Last-Modified is, and
- a new plan for that size has the same chunks.

Then a completed chunk whose file has its full size is kept; every other chunk is
downloaded again, after the bytes its file kept (below). Such a chunk counts the bytes
it keeps from then on, in its record and in the download's reports, not only once it
starts again: the resume's first report holds every kept byte, so none arrives as new
bytes (a speed many times the real one, section 7.3), and a chunk that waits for a
place among `max_concurrent_chunks_per_file` is not left out of `list` and `info`
(#89). When the chunks cannot be reused, the plan and its files are dropped and the
download starts over, with a new probe.

A chunk's file holds its first bytes, in order. A retry after a dropped connection,
and a resume after a pause, keep those bytes and ask only for the rest
(`Range: bytes=<start + kept>-<end>`), appending to the file:

- Only when an `If-Range` validator (a strong ETag, else Last-Modified) guards the
  request: a changed file then answers 200 and the download fails instead of mixing
  two versions. With no validator a chunk starts over from its first byte.
- A file that is not shorter than its chunk, a completed chunk whose file is wrong,
  and any file left in the chunk folder when a new chunk plan is made start over from
  the chunk's first byte.

### 5.6 Progress reports

The downloader reports through `ProgressTracker` to the `ProgressCallbacks` it was
given; the service's callbacks feed its telemetry and event stream (section 7).

- A chunk reports when it starts, after every 64 KiB it writes, and when it completes,
  fails or is paused (`on_chunk_progress`).
- A download in chunks reports its own bytes, the sum of the bytes its chunks hold,
  as each chunk starts and after every 64 KiB a chunk writes, right after that chunk's
  own report, so its bytes always equal its chunks' (#42); the one stream reports
  after every 64 KiB (`on_download_progress`). Each report carries a speed smoothed
  over the download's recent reports (`SpeedCalculator`); the service measures its
  own (section 7.3).
- A download's end is reported once: `on_download_complete` or `on_download_error`.

`download_many` downloads several files at once, at most `max_concurrent_files`; the
service does not use it, and holds the limit itself (section 6.2).

## 6. The service (`src/forgedl/service/`)

### 6.1 Its process

`python -m forgedl.service` (`service/__main__.py`):

1. sends its warnings and errors to standard error (section 11.6);
2. resolves its socket's path (section 11.4); when no path can be used it logs why and
   exits 1;
3. takes the service's lock, `forgedl-service.lock` in the runtime folder (`flock`);
   when another service holds it, it logs `Another instance is already running,
   exiting` and exits with code 3 (`ALREADY_RUNNING_EXIT_CODE`), and the launcher
   waits for that service (section 11.1);
4. opens its log file, and writes its pid to `forgedl.pid`;
5. sets up: connects the database, takes the database's exclusive lock, marks every
   download that was downloading or verifying (and its chunks) as paused, with the
   bytes its files hold (section 10.1), reads `config.toml`, and makes its
   `DownloadManager` (`DownloadService.initialize`);
6. listens on the socket (`IPCServer`) until SIGTERM, SIGINT or a `SHUTDOWN` request;
7. stops: waits for the running downloads to finish, up to the `SHUTDOWN` request's
   `timeout` (5 seconds when it gives none, and on a signal: `SHUTDOWN_TIMEOUT`), then
   cancels the rest, which leaves them paused; closes the event stream, once each
   subscriber's writer has sent what is queued for it, the `paused` records among
   it, or after 0.5 s (`EventStream.CLOSE_WAIT`, #90); stops
   listening; and removes the socket and pid files (`DownloadService.shutdown`). To
   stop listening (`IPCServer.close`) it removes the socket's file first, so no client
   connects from then on, takes the connections already waiting, then closes the
   server and waits up to 1 s for every connection to close: asyncio makes a
   connection's transport a turn of the loop after accepting it, and one made after
   the close was left half made, which on Python 3.13 printed a `TypeError` from
   `Server._wakeup` in `service.log` (#69). The
   first request or signal sets the wait's deadline (`Shutdown`, `StopDeadline`); a
   later one can bring it closer, never put it off, so a `service stop -t 0` sent
   while a `service stop -t 30` waits stops the service at once. While it waits it
   still answers: `HEALTH` says `running: false`, `stopping: true` and `stop_in`, the
   seconds left until it pauses the rest, and `service status` says `STOPPING`; the
   event stream sends `stopping` when the wait begins, and a snapshot in it says
   `stopping: true`, so the app's header says `STOPPING` too (#104). It
   starts no download then: the wait is for the downloads running when it began, so
   `ADD_DOWNLOAD`, `RESUME_DOWNLOAD`, `RETRY_DOWNLOAD`, `BULK_RESUME_DOWNLOADS` and
   `BULK_RETRY_DOWNLOADS` are refused (503, `DownloadService._stopping`). One started
   in the wait ran on until the service exited under it, and its record was left
   downloading (#69).

A start that fails logs its error and traceback, removes the socket and pid files and
exits 1 (section 11.5).

### 6.2 Its requests

The service answers one request per frame (section 7.1). The request's `method`,
lower-cased, names the `ServiceHandler` method that answers it, which hands it to
`DownloadService`:

| Method | What it does | Sent by |
|--------|--------------|---------|
| `HEALTH` | Running, or stopping and the seconds its stop still waits; pid, lock held, how many downloads run | `service status` |
| `LIST_DOWNLOADS` | Every download record, or those of some states; a running download's with its live numbers, another in chunks with the sum of its chunks' bytes, as the event stream's snapshot | `list`, `flush --all`, the app's `list` and `flush -a` |
| `GET_DOWNLOAD` | One download record, its numbers as `LIST_DOWNLOADS` gives them | `info`, the app's `info` |
| `ADD_DOWNLOAD` | Record a download and start it; an optional `site` (section 8, "The browser extension") | `download`, the app's `download`, the browser extension's helper |
| `PAUSE_DOWNLOAD`, `RESUME_DOWNLOAD`, `CANCEL_DOWNLOAD`, `RETRY_DOWNLOAD` | The commands of section 4; `RESUME_DOWNLOAD` and `RETRY_DOWNLOAD` take an optional `site` | `pause`, `resume`, `cancel`, `retry`, and the app's; the helper |
| `VERIFY_DOWNLOAD` | Verify one download's file (section 6.4) | `verify`, the app's `verify` |
| `BULK_PAUSE_DOWNLOADS`, `BULK_RESUME_DOWNLOADS`, `BULK_RETRY_DOWNLOADS`, `BULK_VERIFY_DOWNLOADS` | The `--all` forms | `pause --all`, `resume --all`, `retry --all`, `verify --all` |
| `GET_HISTORY` | The records of some states (by default completed, failed, cancelled) | `flush` without `--all`, the app's `flush` without `-a` |
| `DELETE_HISTORY` | Delete records by id, and their chunk files (section 10.2); a running or queued download among them is cancelled first, and the records go once its task has ended (section 6.3); publishes `removed` | `flush` |
| `GET_PROGRESS` | One download's numbers from its record | nothing |
| `GET_CONFIG`, `SET_CONFIG` | Read the settings; check and save new ones, and apply at once `progress_interval_ms`, `max_http_requests` (`DownloadManager.set_http_limit`: the requests after it wait under the new limit) and a raised `max_concurrent_files` (section 6.3) | nothing |
| `SHUTDOWN` | Stop the service (section 6.1); `timeout`, seconds (0 or more), bounds its wait for running downloads | `service stop`, `service restart` |
| `SUBSCRIBE` | Subscribe the connection to the event stream (section 7) | the app, `download --watch` |

A reply carries `result`, or `error` as `{"code": ..., "message": ...}`: 400 for a
request it refuses (a missing parameter, a state the command does not accept, a bad
checksum), 404 for an unknown download or method, 409 for a retry whose destination
cannot be resumed and for a destination another download holds (section 6.3), 500
for the service's own failure, 503 for a request that would start a download while a
stop waits (section 6.1) and for a delete whose cancelled download did not stop in
time (section 6.3). A handler that raises is
answered with a 500 and its error is logged; the service goes on serving. A handler
that is a coroutine (`DELETE_HISTORY`, which waits for tasks to end) is awaited, and
the other connections are served meanwhile.

### 6.3 The downloads' tasks

`ADD_DOWNLOAD` refuses a URL that is not HTTP or HTTPS, or that names no host or a
port past 65535 (400, naming why, nothing recorded: `Invalid URL: it names no host`),
as the CLI does before it sends one, and records a URL as `utils.http_url` gives it: its
scheme in lower case (`HTTP://` is `http://`, RFC 3986), with no spaces around it, the
URL the downloader fetches. A URL with a tab or a line break inside is refused too
(`Invalid URL: it holds a tab or a line break`): urlsplit and yarl take one out
wherever it is, so it would be recorded with one and fetched without. It records the download as pending, gives it the
next id (one more than the highest), and starts it at once as an asyncio task of the
service's loop (`download_tasks`); it publishes `added` and replies with the id and the
destination it recorded (`output_path`).

At most `max_concurrent_files` downloads run at once (`slots.DownloadSlots`). Each
task takes a slot before it fetches a byte and holds it until its download ends; with
every slot taken it waits, recorded pending (an added, retried or resumed download)
until the downloader starts it and records it downloading, and the first to wait is
the first to run. A resume recorded it downloading as it waited, so `resume --all` of
more downloads than the limit showed all of them downloading (#140). A pause, a
cancel or a delete of a download that waits stops its task as any other's, so it
leaves the line and takes no slot; `pause --all` pauses those that wait with the
running ones, in one turn of the loop, so none takes a slot the running ones free
(#143). A `SET_CONFIG` that raises the limit starts the
downloads that wait at once; one that lowers it stops none. A stop ends every wait at
once (no download starts while it waits, section 6.1), and the downloads that waited
are left paused, as the stop leaves those it stops.

A download takes the service's settings (`DownloadService.config`) as it gets its
slot, not as it was given, so a `SET_CONFIG` while it waits applies to it. It took
those of when it was given, and after a `SET_CONFIG` that changed `max_http_requests`
it failed as it started: `HTTP concurrency limit changed from 2 to 8` (#140).

A destination that names a folder that exists is recorded
as the URL's file name in that folder, so `-o ~/Downloads` saves in it (#54), and a
request with no destination as the URL's file name; it was recorded as `.`, the
service's folder, and failed at once (#53). That name is never itself read as a
folder to save in, so its path's parent is always the service's folder (#84).

A download that is pending, downloading, verifying or paused may still write its file,
so it holds its destination (`database.HOLDING_STATUSES`) and no other download is
given it (#41). The downloader's own check (section 5.1) runs when a download starts,
before either of two such downloads has written, and the one that ended last replaced
the other's file while both were recorded completed. `ADD_DOWNLOAD` compares the
destination with every held one (`held_destinations`), each as
`utils.destination_key` gives it (`~` expanded, made absolute against the service's
folder, links followed), so `same.bin`, `./same.bin` and its absolute path are one. A
destination the request names as a file is refused (409, `PATH is already the
destination of download 3 (pending)`). One taken from the URL's file name (no
destination, or a folder) gets the first numbered name that is neither held nor a
file (`utils.unique_path`: `setup (1).bin`, `a (1).tar.gz`), and the reply's `note`
says so, which `download` and the app print. Requests are handled one at a time on
the service's loop, so nothing takes the destination between the look and the
record. A download that ended holds nothing: its file, if there, is in the way as
section 5.1 says.

- `pause` cancels the download's task and records it as paused; `cancel` does the same
  and records it as cancelled, with the error `Cancelled by user`.
- `resume` and `retry` start a new task for the download; `retry` first sets it back to
  pending, with no verification result (section 6.4), and refuses (409) a destination
  that holds a non-empty file it cannot resume (no ETag or Last-Modified), unless that
  is the download's own partial file, its size the record's `downloaded_bytes`: that
  one the download starts over, as with no file there (`_unresumable_file`, #69). The
  retry leaves the file to the downloader (`owns_partial_file`, section 5.1), which
  writes over it only once the server sends the file: a retry whose link no longer
  serves fails and leaves the file, as it does with a validator. `retry --all` skips
  what `retry` refuses. `resume` and `resume --all` tell the downloader the same of a
  paused download's own partial file, as a pause in one stream leaves it, so it starts
  over too; any other file they leave to the downloader, which refuses it. Both refuse
  (409) a destination another download holds, and their `--all` forms skip such a
  download, naming the other (#41).
- A task that ends records the download as completed (with the bytes and total the
  downloader wrote, section 5.1) or failed (with its error), from the downloader's
  report, then publishes `completed` or `error`.
- A task that is cancelled ends after the command that cancelled it, and records the
  bytes it holds with the state the command gave the download: cancelled, with its
  error, after a `cancel`, then publishes `cancelled`; paused after a `pause` or the
  service's stop, then publishes `paused` (#38).
- Every task runs one coroutine, `_run_download`, whichever command started it. A task
  that a newer one has replaced in `download_tasks` (a `retry` given while it was
  still ending) records nothing when it ends.
- A task leaves `download_tasks` when it ends, unless a newer one has replaced it. One
  cancelled before it first ran, as a `cancel` or `pause` handled in the same turn of
  the loop as the `retry` or `resume` that started it (two requests in one write),
  never enters `_run_download`; its done callback (`_forget_task`) drops it, so it is
  not counted as active nor skipped by `--all` as `already active` (#69).
- `DELETE_HISTORY` (`flush`) stops a download before it deletes its record
  (`_stop_tasks`). Each download among the ids that has a task is cancelled, as
  `cancel` does when its state allows it (its task is cancelled only otherwise), and
  the request waits until every such task has ended, one started meanwhile (a `retry`)
  too, then deletes the records and their chunk files. A record deleted under its
  task was gone at the task's next write: the download failed then, the service
  counted it active until it did, and no command could reach it (#50). When a task
  has not ended within `DELETE_STOP_TIMEOUT` (10 s, inside a client's 30 s wait), no
  record is deleted, and the reply is an error (503) naming the download.

The destination is used as the client sent it. The API sends an absolute path, and the
CLI and the app send their own folder when no `-o` is given (section 8), so the record
holds an absolute path (#37); a relative path, or no destination, from another client
is resolved against the service's own working folder, the folder it was started from.

### 6.4 Verification

`VERIFY_DOWNLOAD` refuses a download that is pending, downloading, paused or verifying
(400), and an expected SHA-256 that is not 64 hexadecimal characters. A paused one's
bytes are in its chunk files, not at its destination: it was failed as `Destination
file does not exist`, and resume then refused it (#69). It checks a failed download's
file, which may be whole, but refuses one whose `error` starts with the downloader's
`DESTINATION_TAKEN` (`File already exists and cannot be safely resumed`), with 409 and
that error, and records nothing (`_wrote_no_file`, #76). The downloader fails so
before its first request when a file it may not write over is at the destination: a
file the download did not write, as another download's or one put there by hand. Taken
as the download's own, that file made it verified with the file's size and SHA-256
(its `total_bytes` unknown, no size check caught it), and retry then refused it as
verified. Otherwise it checks the destination file at once, on the service's loop:

1. the file exists and is a regular file (anything else, as a folder refused as the
   destination, fails as `Destination is not a file: PATH`, before any read, with no
   `actual_size` in the answer), can be read and is not empty, unless the size the
   file must have (step 3's) is 0, as a 200 with `Content-Length: 0` records: that
   empty file is the download's and goes through the steps below (#77);
2. its SHA-256 (read 8 KiB at a time);
3. that its size is the download's `total_bytes`, or when that is unknown the
   `actual_size` its last passing verify recorded: another fails with
   `size_mismatch` in the answer (#35, #36);
4. when an expected SHA-256 is given (and recorded), that it matches
   (`checksum_mismatch`); the record keeps it, even when the check fails, so a later
   request with none checks against it until another is given (#59); when the
   record holds none, that it is the `sha256` its last passing verify recorded, if
   any (`sha256_changed`, with that one as `stored_sha256`) (#36).

Steps 3 and 4 are one function, `_integrity_failure`, that both verify requests use.
A file that passes makes the download verified, with its size, SHA-256 and time; one
that fails makes it failed, with `verification_error`, and keeps its original `error`.
Either is published (`verified` or `error`). A failure writes no size or SHA-256 of
the file into the record: `actual_size` and `sha256` stay the last pass's, the
reference of the next verify, and `downloaded_bytes` never exceeds `total_bytes`
(#35). A verify that passes is written unless it changes no verification value, and
a verify that changes one sets the record's `updated_at` (#69). The pass's own time
is no such change: a repeat pass that finds the file as the last pass recorded it
keeps that pass's `verified_at` and `updated_at`, and writes nothing
(`_persist_verification`, #69). The CLI exits 1 on
any failed verification. A retry, which downloads the file again,
clears `verification_error`, `verified_at`, `sha256` and `actual_size`
(`_clear_verification`), so the new file shows as not verified and is not compared
with the old one's SHA-256 or size; it keeps `expected_sha256` (#69).

`BULK_VERIFY_DOWNLOADS` checks every completed, verified, failed and cancelled
download's file the same way and reports one result for each, its flag and `error`
saying why one failed, and a summary (`size_mismatches` among its counts). A pass and
every failure (a missing, inaccessible, empty or unreadable file, a destination that
is not a file, a failed size or SHA-256 check) are written as verify writes them: a
pass clears an earlier `verification_error`, and a failure goes through the same
`_record_verify_failure` as verify's, with verify's reason (#65). A failed or
cancelled download with no file of its own at its destination (nothing there, as for a 404 or one cancelled before it wrote a
file; a folder; an empty file, as a server that closes before the first byte leaves,
when the download's size is not 0; whatever is there, when it failed as
`DESTINATION_TAKEN`, #76) has nothing to check: it is reported `status: skipped` with a `reason`, counted in
`skipped` and left as it was. One a verify failed is checked, not skipped, when it had
a file of its own: a verify passed it (`verified_at`), or its transfer completed (no
`error`, which a failed transfer always sets) (#65).
The CLI exits 1 when any failed; a skipped one is no failure.

A failed verify replaces an earlier pass (#65). `verified_at`, `sha256` and
`actual_size` stay the last pass's after a failure, as the next verify's reference,
but the CLI's `list` and `info` read `verification_error` first: `list` shows `✗`,
never `✓`, and `info` `Status: FAILED` with the reason, the kept `expected_sha256`
and the last pass's time as `Last passed`, never `VERIFIED` and never that pass's
SHA-256 and size as the file's. `Verification: Not performed` is only for a download
with neither a `verification_error` nor a `verified_at`. The app's `info` shows the
same.

### 6.5 The database's locks

The service guards its database work with `forgedl-db.lock` in the runtime folder
(`flock`), so that another process writing the database would wait for it (none does
today: the front ends go through the service):

- the handlers' list and lifecycle writes and the verification's take it shared
  (`_with_shared_lock`);
- the start's recovery and the stop's wait take it exclusive.

Each waits up to 30 seconds, except the stop's, which counts in the stop's own
timeout. The database runs in WAL mode, so readers do not hold up its writer.

## 7. IPC and the event stream

The background service listens on one Unix socket, the IPC socket (`forgedl.sock`,
section 11.4). It carries requests and their replies, and, to a connection that
subscribes, the service's event stream.

### 7.1 Frames and connections

- **`framing.py`** - the one frame format of the socket: a 4-byte big-endian payload
  length, a 4-byte little-endian message type, then a JSON payload (UTF-8). It encodes
  frames and reads them whole (read-exact with a timeout), for the IPC server and
  client and the event stream. A request may be up to 1 MiB. A frame cut short is an
  error that ends the connection, never a reader left out of step.
- **`ipc.py`** - the message types (REQUEST=1, RESPONSE=2, EVENT=3), `IPCProtocol` and
  the asyncio `IPCServer`. A request is `{"id": ..., "method": ..., "params": {...}}`
  and its reply `{"id": ..., "result": ..., "error": ...}`. A connection that has not
  subscribed is closed after 5 s without a request; a subscribed one stays open while
  the client keeps it.

### 7.2 The events (`events.py`)

The event stream's typed events are defined once and used by the service's encoder
and every client's decoder. Each event is one EVENT frame:

```json
{"v": 1, "seq": 12, "type": "progress", "data": {...}}
```

- `v` is the stream's version, `STREAM_VERSION`: one integer, today 1, raised only by
  a breaking change to an event's shape.
- `seq` numbers the connection's events: the snapshot carries one, and every event
  after it carries the next.
- `type` is one of `EventType`, and `data` is that type's body:

| Type | Sent when | Its `data` |
|------|-----------|------------|
| `snapshot` | First, on every `SUBSCRIBE` | Every download, each with its chunks, and `stopping`, whether a stop waits (`Snapshot`) |
| `added` | A download is added | The download's whole record after the change (`DownloadChanged`) |
| `paused` | A download is paused | The same |
| `resumed` | A download is resumed or retried | The same |
| `completed` | A download completes | The same |
| `error` | A download fails, or a verification fails | The same |
| `cancelled` | A download is cancelled | The same |
| `verified` | A verification passes | The same |
| `progress` | A running download changed, at most once an interval | Its bytes, `progress` (a percentage), speed and status; `chunks`, each chunk that changed since its last update, whole (id, byte range, bytes done, status, retries, error); and `sampled_at`, when the service took these numbers, in seconds on its monotonic clock (`Progress`) |
| `removed` | Records are deleted (`flush`) | The ids of the deleted downloads (`Removed`) |
| `stopping` | A stop begins: the service waits for its running downloads and starts no download (section 6.1) | Nothing (`Stopping`) |

A download's record (`DownloadState`) is its id, URL, destination, status, bytes,
total, percentage, speed, error, times and chunks. A client derives a chunk's speed
from two `progress` updates that carry it; the service computes none.

`EventDecoder` skips what it cannot read (an unknown type, another version, a
malformed body), counts every skip by kind (`skipped`) and logs each kind once, as a
warning; it never raises. `StreamState` folds a subscriber's events into its downloads
and checks the numbers: a skipped `seq` means an event was lost, and so does a
malformed event (the change it carried is missing), so the client counts them
(`lost`), logs a warning, stops applying events and subscribes again for a fresh
snapshot. An unknown type is skipped and takes its number, as the stream allows: it
is not a gap.

### 7.3 The service's side

- **`stream.py`** - `EventStream`: a client sends `SUBSCRIBE` and gets a snapshot, then
  every event the service publishes, numbered per connection. Each subscriber has a
  bounded queue (1000 events) and its own writer task, so one that does not read holds
  up no one; when its queue is full an event is dropped but its number is used, and
  the client sees the gap. Every dropped event is counted (`EventStream.dropped`); a
  warning says when a subscriber starts to lose events, and another how many it lost
  once it resyncs or goes, so a client that stopped reading does not write one warning
  per event. Subscribing again on the same connection empties the queue and sends a
  fresh snapshot first.
- **`telemetry.py`** - `TelemetryCollector`, the live numbers of the running
  downloads from the progress callbacks. It feeds the stream: the service builds its
  `progress` updates from it and lays it over the database's records in a snapshot,
  and in the `LIST_DOWNLOADS` and `GET_DOWNLOAD` replies (the bytes, the total and
  the percentage, and each chunk's bytes), since a download in one stream writes its
  record only when it ends (#40) and a chunk only when it ends (#42).
  - A download's speed is the bytes it gained over its last second of reports
    (`SPEED_WINDOW`), over at least 0.1 s (`SPEED_MIN_SPAN`): a download in chunks
    reports after each block any of its chunks writes, often several within a
    millisecond, so the rate between two reports means nothing. Its first report has
    no speed; its first bytes after a chunk's start do. Bytes that fall (a chunk that
    starts its file over) start the measurement again, and a download that stops
    has none; nor has one that has reported nothing for `SPEED_WINDOW`, as when its
    server holds the connection and sends nothing (#90). One whose reports come
    further apart, as bytes a server sends in bursts seconds apart, keeps its speed
    until it has reported nothing for `SPEED_STALL_FACTOR` (2) times the longest wait
    between the reports its speed spans, rather than showing none between bursts.
    A stall is no such wait: a download that had a speed over two reports or more,
    and lost it after reporting nothing for that long, has stalled
    (`TelemetryCollector._stalled`), and its next report starts the measurement
    again, as its first does. So the stall's seconds are not in the speed of the
    bytes after it, which read far too low for a second, and a stream that stalls
    again within a second of a stall ending has no speed a second after its last
    bytes, where it kept a speed for twice the first stall (#103). A wait after a
    single report, as after a server's first burst, is still a wait between bursts.
    So is a wait that comes again (`TelemetryCollector._bursts`): a burst shorter
    than `SPEED_WINDOW` that a wait came before, followed by a wait at most
    `SPEED_STALL_FACTOR` times that long, is one of bursts, so bytes that come
    128 KiB every 2 s, read in two reports, keep their speed between bursts from
    the third, where each lost it a second on (#103). The first wait could be a
    stall, and a stream of a second or more before a wait is no burst.
- **`coalescer.py`** - `ProgressCoalescer`: a running download reports every 64 KiB a
  chunk writes, far more often than a client can use. The progress callbacks mark
  which downloads and which of their chunks changed; once an interval the coalescer
  sends one `progress` update per download that changed, built from the telemetry as
  it is then, with the chunks that changed in it.
  - The interval is the config's `progress_interval_ms`: 100 ms (10 updates a second)
    by default, 100 to 200 accepted; another value is refused with a message (by
    `SET_CONFIG`, and at start in the service log).
  - A change after a quiet interval goes out at once; those within the interval after
    it go out together at its end, so a change reaches a client within one interval.
    Each download sends at most one update an interval.
  - Nothing changes, nothing is sent: no timer runs while no change waits.
  - A download whose last update had a speed gets one more once it has been quiet
    for `SPEED_WINDOW` (`quiet`), and another each `quiet` after while the telemetry
    still gives it a speed; once it gives none, that update has no speed: a stall
    sends no report, so a client kept the last speed for as long as the stall lasted
    (#90).
  - An event that carries a download's whole record (`completed`, `paused`, `removed`
    ...) drops its waiting changes, which the record holds, so no update follows it
    with older numbers.
  - A download in chunks reports its own bytes with each change of its chunks' bytes,
    so each update's bytes are the sum of its chunks' (#42); until its first report,
    its updates carry the numbers of its database record.
- **`download_handler.py`** - `DownloadService` publishes a download's whole record
  after the database holds the change, so a snapshot taken after an event always holds
  it.

### 7.4 The clients

- **`client.py`** - `IPCClient`, the synchronous client of the IPC socket, the CLI's.
  One reader thread reads every frame: a reply goes to the request with its `id`, an
  event to a queue (`read_event`). Requests may come from several threads; when the
  service closes the connection, waiting requests fail at once. Its users:
  - the client API's `EventStream` (section 8), the connection of `download --watch`
    (`cli.WatchProgressHandler`);
  - `ServiceLifecycle.send_ipc_request` and `send_shutdown`, which the client API's
    requests from the CLI go through.

  `client.py` is also the one place a synchronous client opens a Unix socket
  (`open_unix_socket`, and `socket_accepts` for the lifecycle's is-it-running check).

  A frame the reader cannot hand on (not JSON, or of a type it does not know) is
  dropped, counted (`IPCClient.dropped`) and logged as a warning, and the next frame is
  read; a dropped event leaves a gap in the numbers, so the stream's reader asks for a
  fresh snapshot at the next event. The async client does the same.
- **`async_client.py`** - `AsyncIPCClient`, the same client on an asyncio loop: the
  same frames, requests, replies and events, read and written with asyncio streams
  (`asyncio.open_unix_connection`). Each connection has one reader task: a reply
  resolves the future of the request with its `id`, an event goes to the connection's
  queue. When the service closes the connection, waiting requests fail at once, and
  `read_event` returns the events that came before, then None. It starts no thread and
  runs nothing in an executor. Its user is the client API's `AsyncEventStream` (section
  8), the interactive app's connection.

## 8. The client API (`src/forgedl/api.py`)

The CLI and the interactive app reach the service only through `forgedl.api`. It
imports no Rich, Typer or prompt_toolkit; what to print is the front end's.

- **`ServiceAPI`** - every request, with typed parameters and a typed result: `add`,
  `list_downloads`, `history`, `info`, `pause`, `resume`, `cancel`, `retry`, `verify`,
  their `--all` forms (`pause_all`, `resume_all`, `retry_all`, `verify_all`),
  `flushable` and `delete` (flush), and `health`. It sends through a transport; the
  CLI's sends each request on a connection of its own (`send_ipc_request`).
- **`EventStream`** - a connection subscribed to the event stream (section 7):
  `download --watch` reads it, and subscribes again after a gap.
- **The async forms** - `AsyncServiceAPI` has each request of `ServiceAPI` as a
  coroutine, with the same parameters, result and errors, and `AsyncEventStream` is
  `EventStream` on an asyncio loop (`service/async_client.py`). The interactive app
  uses them on prompt_toolkit's loop: its producer reads the stream and its commands
  send on the subscribed connection (`AsyncEventStream.send`). Each request is defined
  once (`_Call`: its method, parameters and how its result is read) and sent by both
  forms, so the CLI's synchronous path and the app's async one ask the same and read
  the answer alike.
- **The service** - `ensure_service` (the app, and `download`), `start_service`,
  `stop_service`, `is_running` and `service_status` (the `service` commands), and
  `client_version`, the installed version (`forgedl --version`, `service status`).
- **Errors** - an operation that does not succeed raises a `ServiceError`, whose text
  is the message to show: `ServiceNotRunning`, `ServiceStartFailed`, `RequestFailed`
  (no reply came), `ServiceRefused` (the service's own error, with its `code`),
  `DownloadNotFound`, `UnexpectedReply`, `ShutdownFailed` and `StopTimeout`.

`cli.py` parses arguments, calls the API and prints. The helpers the CLI, the app and
the service share (`get_database_path`, `get_next_download_id`, `filename_from_url`,
`http_url`, `read_url_file`, and `format_time` for the times that `info` and `verify`
show) are in
`utils.py`, so the service imports nothing from `cli.py` and loads no Typer.
`filename_from_url` gives one name in a folder: it splits the URL's path before it
percent-decodes the last part, then keeps only what follows a `/` or `\` in it
(`safe_filename`, which the browser hand-over's `safe_name` uses too), drops control
characters, turns a leading `~` into `_` and falls back to `download.bin`, so an
encoded slash (`%2F`) never names a file outside its folder or at an absolute path
(#84). The CLI and the app put a file name, a URL, a path, a status, an error text
or a typed argument into Rich markup through `markup.escape`, so a `[hd]` in it is
kept and a backslash at its end prints once (#17, #44, #58, #48). Where a closing
tag follows the value, as in the app's download row, the backslashes at its end are
doubled too, so the tag stays a tag (`_styled` in `interactive/app.py`):
`rich.markup.escape` alone doubles none on Rich 13.0 and only a single one later.
Brackets meant as text, as around the status in the app's `list`, are escaped (#48). The hint after `download` prints with Rich's highlighter
off: it reads the text from the first `<` to the last `>` as one tag, and bolded
parts of each `<ID>` (#59).

`flush` and the `--all` forms ask before they send what acts, unless given `--yes`
(`_ask_first`, `typer.confirm` with no as the default): only a yes goes on. With no
terminal to ask in (`_can_ask`: standard input is not a TTY) they ask nothing, send
nothing more and exit 1. The `--all` forms print their one-line description and fetch
nothing to ask; `flush` lists the records it fetched to delete (#50).

A destination is the client's: `add` expands a leading `~` or `~user` to that home
folder with `os.path.expanduser`, which leaves a `~name` that names no user as written,
as the shell does (`Path.expanduser` raises on it), resolves a relative path against
the folder the client runs in and sends it absolute, since the service runs in a
folder of its own (section 6.3). `download` without `--output`, in the CLI or the app,
sends that folder, as `-o .` would: the service saves under the URL's file name in it,
and never reads that name as a folder to save in. The CLI sent the name as the
destination, so with a folder of that name there the file was saved inside it (#77).
A relative path from a folder deleted under the client names nothing (`os.getcwd`
fails): `api.absolute_path` raises `FolderGone`, a `ServiceError` that says so, and
`add` sends nothing; the CLI's `download` checks it before it starts the service
(#90), and the app's `download` before it sends any of its URLs, so either says it
once (#104).

### `download --watch`

`cli.WatchProgressHandler` opens its own connection with the synchronous client,
subscribes, and draws a Rich progress bar for each download the command added, from
the snapshot and then each `added`, `progress` and record event. Its speed column
(`cli.ServiceSpeedColumn`) shows the speed the stream carries, the service's; Rich's
own estimate, which needs two updates of the bar and holds its last value while no
byte arrives, stands in only for a completed download, as its average (#42). A
download with bytes and no speed shows `0 bytes/s`, as a stalled one does a second
after its last bytes (#90). Its percentage column (`cli.WatchPercentageColumn`)
shows 100% for a total of 0, as Rich's full bar does there, where Rich's own gives 0%,
so a completed download of 0 bytes ends at 100% (#90). A download's bar ends
when it completes, fails, is cancelled or is removed: a failed or removed one as
`FAILED` and the whole reason, in red, and a cancelled one as `CANCELLED`, in the grey
of a cancelled download, since a cancel is no failure. Its description column
(`cli.WatchDescriptionColumn`) keeps a file name whole on its line, as Rich's own
does, until a download fails; from then on it wraps, and folds a word wider than the
column, so a long reason goes on under its start instead of pushing every row's bar,
size and speed off the terminal (#134). The watch ends when every one has,
when the service closes the connection, or on Ctrl+C, and exits 0. It subscribes again
after a gap. When the connection closes it names the downloads the stream last showed
paused, as a stop leaves those it stops, and says that `forgedl resume` continues
them; only the others are said to run on in the background (#90).

### The browser extension

Firefox and the Chrome family send downloads to the service through a browser
extension (`browser/`, `src/forgedl/browser/`; #22). A web extension cannot open a
Unix socket, so it talks to a helper program that the browser starts through native
messaging, and the helper talks to the service through the client API.

```
extension (browser/extension/)  --native messaging (stdin/stdout)-->  helper
  (forgedl.browser.host)  --client API, IPC socket (section 7)-->  service
```

- **The extension** (`browser/extension/`, one Manifest V3 manifest for both
  families; `browser/README.md`). Its background hands a download over from the
  right-click entry "Download with ForgeDL", and, with the settings' switch on,
  each browser download over a size or of a type picked. Its pages: the toolbar
  popup (the downloads, live, with Pause and Resume, and the last hand-overs), the
  settings, the "Ask each time" folder window, and the one-time question before a
  site's login (its cookies) is first passed. A hand-over waiting for one of those
  windows is kept in `storage.session`, so it goes on when the browser stopped the
  background meanwhile. The wheel carries the folder as
  `forgedl/browser/extension/` (`pyproject.toml`), and its manifest's version is
  the package's.
- **The helper** (`forgedl.browser.host`). Each message is a 32-bit length in the
  machine's byte order, then UTF-8 JSON. Its commands: `hello`, `add`, `pause`,
  `resume` (a failed download is retried), `downloads`, `watch` (the downloads,
  then again on each change of the service's event stream, at most five times a
  second), `choose_folder` (zenity or kdialog) and `withdraw`. A browser takes no
  message over 1 MiB from its helper, so `downloads` and `watch` send the rows
  that fit (`host.listing`: those being fetched, those waiting for a free slot,
  then the newest) and the `total`, with `active` and `speed`, the popup's
  summary, counted over every download; the popup says how many it leaves out.
  Each command that needs the service starts it first when it is not running
  (`api.start_service`). `add` picks the path: the folder given, else ForgeDL's
  `output-dir` (`download_dir` in `config.toml`, else the desktop's Downloads
  folder), the name the browser suggests or the URL's, numbered when a file or
  any download's destination has it (`utils.unique_path`). A
  browser download the switch took names its file (`browser_path`); saved in
  that file's folder (as by default, when ForgeDL's folder and the browser's
  are the desktop's Downloads folder), ForgeDL takes that very path while
  nothing is there yet (the Chrome family writes `NAME.crdownload`) or only
  Firefox's empty placeholder (beside `NAME.part`), so the file keeps the
  browser's name. A paused, failed or cancelled download of the same URL in the
  same folder is resumed with the new `site` instead of added again. With
  `confirm` (a browser download the switch took), it waits on the event stream
  until ForgeDL fetches the file; when the download fails, or its size is not
  the browser's, it takes the download back (cancelled, its record deleted; an
  older one it resumed is paused again instead) and says why, and the browser
  goes on with its own. When the browser finishes first, the extension sends
  `withdraw` with the hand-over's `result`: a download it `added` is taken back
  the same way, an older one it `resumed` is paused again, and one that was
  `active` already is left alone. Either removes only a file ForgeDL began at a
  path of its own: a
  file at the browser's path is the browser's (it moves its finished file
  there), whatever ForgeDL wrote before, and without `browser_path` no file is
  removed.
- **Its registration** (`forgedl.browser.install`, `forgedl browser install`): a
  manifest in each installed browser's folder for native messaging hosts names
  the helper (a script in the data folder that runs this forgedl's Python) and
  allows only the extension's id (`forgedl.browser.GECKO_ID`, and `CHROME_ID`,
  which the manifest's `key` fixes). No network port is opened. The command then
  opens the extension: the signed file in Firefox (from the wheel, the data
  folder, or the release's assets), the extensions page in the Chrome family. A
  Chrome-family browser whose program runs a snap (`install.snap_program`:
  snapd's launcher, or a script that starts `/snap/bin/...`) reads manifests
  only in its own folder and runs the helper confined, so it is not registered,
  and the command says why. A Flatpak browser is not found.
- **The site request** (`forgedl.site_request.SiteRequest`): the site's cookies,
  the referring page and the user agent of one download. `ADD_DOWNLOAD`,
  `RESUME_DOWNLOAD` and `RETRY_DOWNLOAD` take it as `site`; a malformed one is
  refused with 400 and changes nothing. The service keeps it in memory by
  download id (`DownloadService._sites`), never in the database or the log, and
  drops it when the download completes, is cancelled or deleted; a resume or
  retry without one uses the one held. The download's HTTP session
  (`downloader.http_session`) sends the referer and user agent with every
  request, and the cookies from a cookie jar of their own, each to the domain
  and path the browser keeps it for, so a redirect to another host gets none.
  Its `repr` names no value. After a service restart the logins are gone, so a
  download that needs one resumes after one more hand-over.

## 9. The interactive app (`src/forgedl/interactive/`)

The interactive app is what `forgedl` opens with no arguments. It runs on one asyncio
loop, prompt_toolkit's, and starts no thread beside it:

- `ServiceProducer` (`producer.py`) owns the app's service I/O, as tasks on that loop,
  through the client API's async form (section 8). Its stream task holds one
  subscription: it publishes each change to the app's state, asks for a fresh snapshot
  after a gap, and when the service goes it shows the app disconnected and reconnects
  with a backoff that doubles from 0.25 s up to 5 s, rebuilding the list from the new
  snapshot.
- Each command that needs the service (`app.py`, `CommandExecutor`) is a task of its
  own (`ServiceProducer.spawn`), sent on the subscribed connection. Enter, and a key
  that acts on the selected download, return at once and the answer shows in the
  output area when it comes, so a slow or hung request blocks neither the keys nor
  redrawing, and commands run side by side. `help`,
  `clear` and `exit` need no service and answer at once.
- The app's state (`AppState`, `app_state.py`) is changed only on the loop, by the
  stream task; its publish and subscribe drive the redraw.
- `CommandInterface` (`command_interface.py`) holds the prompt's text, its history (100
  commands) and its completion, and parses a command; a bare `http://` or `https://`
  URL is a `download`, and so is the path of a file of URLs typed alone
  (`is_file_input`: text that names a file, or is written as a path: it starts with
  `/`, `./`, `../` or `~`, holds a backslash, ends in `.txt`, or holds a slash after
  a folder that is there), which `download` reads as `-i` reads it, as it reads such
  a path given as its argument. A URL is never a path: one of another scheme
  (`ftp://`), typed alone or given to `download`, and one with no scheme
  (`example.com/file.bin`) given to `download` go to the service, which refuses all
  but HTTP and HTTPS and says so (#141). Text too long for a file's name (over 255
  bytes) names no file (#185).
  `_words` splits a command's arguments at the spaces, a part in quotes kept whole
  without them, as the CLI gets it from the shell (#180). A quote opens a part only
  where a word starts, after a `/` or right after another such part, and never in a
  word that starts as a URL, so an apostrophe in a name or a pasted URL is text; a
  backslash is text too. A quote never closed is an error (`open_quote`), and nothing
  is sent. `_typed_alone` reads a line with no command by the same rule, so
  `~/'my urls.txt'` is `~/my urls.txt` and `'urls.txt` has a quote never closed; text
  that names a file as it is typed, quotes and all, is that file, and a path with
  spaces out of quotes is one argument (#182).
  Up and Down in the command line put a command from the history in it with
  `set_text`, the cursor at its end (#117). It never writes to the terminal.
- `InteractiveDashboard` (`app.py`) is the terminal's one owner: one full-screen
  prompt_toolkit `Application`, its keys (below), its key bar and its one renderer.
  It is driven from the keyboard as htop is (#174). What has the keyboard is
  `_keys`: the list (`_LIST`, when the app opens), the command line (`_COMMAND`, open
  only then), the Output area (`_OUTPUT`) or `c`'s question (`_CONFIRM`). Its key
  bindings are one `KeyBindings`, each filtered by it. While the command line is
  closed, the key bar's window (`_KeyBar`) has the focus, so prompt_toolkit's own
  keys edit no buffer, and the command line's window is in a `ConditionalContainer`
  that shows it only while it is open. The list's keys: Up/Down (k/j) move the
  selected row, PageUp/PageDown move it and the list's window by a page (the rows the
  last draw showed, `_Drawn`), Home/End go to the ends; Space, `t`, `v` and `i` run
  `pause` (`resume` for a paused download), `retry`, `verify` and `info` on the
  selected download through the executor, as if typed with its number (`_act`); `c`
  asks y/n on the key bar and `y` runs `cancel`, any other key does not, and a
  paste answers no and opens the command line as at the list (#185); `a` opens
  the command line with `download ` typed, `:` empty, and a paste (prompt_toolkit's
  bracketed paste) with what `_pasted` makes of it: its lines joined by spaces, after
  `download ` unless it starts with a command or is the path of a file of URLs;
  Tab gives the keyboard to the Output area; `?` shows every key (`_KEY_SECTIONS`,
  which `help` shows after the commands); `q` leaves. In the command line, Enter runs
  the command and gives the keyboard back to the list, Esc goes back without running
  it, and a paste is one line. Its Esc is not eager, so Esc and a key after it are
  still a count or a Meta key; the app's `ttimeoutlen` and `timeoutlen` are 0.05 s
  and 0.5 s (prompt_toolkit's are 0.5 s and 1 s), so a lone Esc acts in about half a
  second. The Output area's keys scroll it (`_output_back`, lines back from its
  newest; a new answer goes back to the newest), a paste opens the command line as at
  the list (#182), and Tab or Esc gives the keyboard back to the list. Ctrl+L and
  Ctrl+C work anywhere. The selected download is kept by its id, so a download added
  or gone takes no selection from it, and by its place, for when it is gone; the newest is selected when the app opens. The key
  bar (`_key_bar`) names each key and what it does, in bold, two spaces between
  them; in a window too narrow for all of the list's keys (under 113 columns), those
  of the lowest rank go first: Tab, `v`, `:`, `a` and on, `?` and `q` last. The
  command line's keys are Tab, Up, Down, Esc and Enter; Left, Right,
  Backspace and Delete, which take an emoji with its skin tone, what a ZWJ joins to it
  or its keycap mark as one character, `_left_of` and `_right_of`, by `_characters`,
  which takes a letter's signs of no cell with it too (#171): one
  code point at a time, Left stepped into ☝🏽, and a letter typed there left a skin
  tone that tmux 3.4 draws in 2 cells of its own after it, #169; and their Emacs
  keys Ctrl+B, Ctrl+F and Ctrl+D, bound to the same, as prompt_toolkit's own stepped
  one code point and brought that back, #171). Each row is a
  download's id, file name, status, a 20-cell bar, its percentage and, while it is
  downloading, its speed; the selected row is drawn in reverse video without its
  colours, as the command line is, to the window's edge (`_to_edge`). The status,
  the bar's empty part, the hidden-rows line, the count line and the `No downloads`
  hint have no colour, so they take the terminal's own text colour, and the reason
  after `DISCONNECTED` is in its red: they were black, which prompt_toolkit draws as
  #000000, not the terminal's black, the background of a dark terminal (#175). With no size known
  (`total_bytes` is None), whatever its status, the bar is blank and the percentage
  reads `?%` (`_progress_pct` gives None); a running one had 99.0%, a full bar, also
  with no byte in (#169). A file of 0 bytes is all in, at 100%. The file names take
  one column, as wide as the longest name shown and at most 30 cells (`_name_column`); a
  name is padded to it or cut with an ellipsis (a wide character counts two), so the
  columns after it line up in every row (#117) and short names leave room for the
  speed in an 80-column terminal (#121). The rows are made for the window's width
  (`_download_rows`, called by `_ScreenControl`): while a download runs, the column
  also leaves room for the widest speed, ` 1023.9 KB/s` (`SPEED_WIDTH`), whatever the
  speed shown, so its speed ends its row and the columns do not move as it changes;
  at 80 columns a name is cut at 20 cells then. The column is not cut under 10 cells
  (`FILENAME_MIN_WIDTH`): under 70 columns it leaves room for the row but the speed,
  which goes on the next line, and under 58, where no row fits on a line, it is not
  cut for the window. Before, at 80 columns a name over 21 cells put each running
  row's speed alone on the next line (#157). Below the rows, the Output area: the
  last 60 answers of the commands, which `clear` and Ctrl+L empty (#66). The `forgedl`
  logger's warnings show there too while the app runs. Each answer's markup is parsed
  when it comes, with its style as the base of its text, so no closing tag follows its
  last value (#58). Rich lays the screen's text out at the width prompt_toolkit gives
  its window (`_ScreenControl`), not at the console's (`COLUMNS`, else the
  terminal's), so a line wider than the window goes on to the next one; a word too
  long for a line, as a path or a SHA-256, is broken at its edge. Should
  prompt_toolkit count a text's cells otherwise than Rich, as a control character,
  which it shows as `^A`, 2 cells, where Rich counts none (a woman technologist, 👩‍💻,
  was 4 cells to prompt_toolkit and 2 to Rich 15 until #169), the rest of the line
  goes on the next, so none is cut (#141). It is split there, where the window would
  wrap it (`_wrapped`), so each line the output area counts is one line of the
  window (#154).
- A flag (🇯🇵) is two regional indicators (#157). prompt_toolkit counted each as 2
  cells, through the wcwidth package, where Rich, Unicode (East Asian Width N) and the
  C library count 1, and its screen diff moves the cursor to the cells that changed by
  the cells it counts: past a flag, the terminal's cursor was elsewhere, and a row's
  new text went into another column and left old text. The app puts the regional
  indicators in prompt_toolkit's table of widths as 1 cell when it is imported
  (`_count_as_rich_does`), so a flag counts 2 cells as it does to Rich.
  Terminals do not agree either. tmux 3.4 joins a regional indicator written with
  the cursor right after a character of them into that character, whatever moved the
  cursor there, while it holds fewer than 5: 1 to 6 flags written in a row take 2, 2,
  4, 4, 4 and 6 cells, and a flag written beside one prompt_toolkit did not write
  again went into its cells. Once `help` moved row #3 to row #2's line,
  `🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-b.bin` read `🇯🇵🇯🇵  🇯🇵🇫🇷🇯🇵🇯🇵  🇯🇵-b.bin`, 🇫🇷 left from
  `mid-🇯🇵🇫🇷-a.bin`. So the output area's window and the input line's
  (`_FlagWindow`) go over the screen prompt_toolkit drew them on (`_anchor_flags`).
  In each line, each cell from
  its first regional indicator on is written after a zero-width escape that moves the
  cursor to its column (CHA). A run of regional indicators, paired into flags from its
  start, is written from its last flag to its first (`_write_backwards`): its cells
  hold the flags in that order, the escape before each flag moves the cursor to the
  flag's own column, and the first one first erases the run's cells (ECH), so no flag
  is written beside another's regional indicators. A flag's two regional indicators
  are one character of the screen, in its first cell, as prompt_toolkit puts a wide
  character, so it writes them one after the other: written apart, the second one in
  the window's last column came after a carriage return and a move to that column,
  which prompt_toolkit writes before that column. prompt_toolkit writes a cell, and
  the escape before it, only when the cell changed; the run's cells and the cell
  after it take a style class named after the run's place and text, so when one
  changed all are written, and the escape before the cell after the run moves the
  cursor back after it. A blank cell there takes the default colour, which is written
  as no colour at all, so prompt_toolkit writes it also where it ends the line. A
  terminal that draws a flag narrower leaves the rest of its cells blank; one that
  draws it wider loses it under the text or the flag written after it, not that
  text. tmux 3.4 shows only the first regional indicator of a flag in a line's last
  two columns: prompt_toolkit turns wrapping off, and tmux then keeps its cursor in
  the last column and joins nothing there. A run of regional indicators pairs into
  flags from its start in the text, and a line's edge may cut it between a flag's
  two: where Rich folds a word too long for a line, where `_wrapped` splits a line,
  or where the input line's sideways scroll hides the first. Paired from the line's
  start, every flag after the cut paired wrong: in tmux 3.4, `info` of
  `🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵🇯🇵-b.bin` at 18 columns read `🇵🇯🇵🇯 -b.bin` on its Destination's
  next line. So each flag's second regional indicator is marked in the text: `_lines`
  marks the output area's Rich text (`_marked`), whose segment keeps the mark and
  takes the class `flag-second` (`_fragment_style`), and a processor marks the input
  line's (`_MarkSeconds`). A run that starts with one (`_second`) starts at the next,
  and that one is written as a blank cell in its style: tmux 3.4 draws a regional
  indicator alone in 2 cells, over the flag after it. The table of widths is not prompt_toolkit's API: in a release without it, or
  with one that cannot be updated, the app changes nothing there, a flag takes the
  cells prompt_toolkit counts, and `_anchor_flags`, which counts as prompt_toolkit
  does, still writes each cell past it at its own column.
- A skin tone (🏽, an emoji modifier) after an emoji makes one character of them, 👍🏽
  (#157). Rich 15 counts a skin tone as no cell and prompt_toolkit counted 2, so 👍🏽
  was 4 cells to prompt_toolkit, 2 to Rich and tmux 3.4: with a running download
  named `👍🏽👍🏽👍🏽-ok-long-name.bin` at 80x24, its row's speed went alone on the
  next line, and its new text went 2 cells off per 👍🏽. `_count_as_rich_does` puts
  the 5 skin tones in prompt_toolkit's table as Rich counts them: as no cell since
  Rich 15, so prompt_toolkit merges each into the emoji before it, as it does a
  character of no cell; as 2 with Rich 13, as prompt_toolkit already counted them.
  `_anchor_flags` takes a cell with a skin tone as a run of its own: written whole
  after its cells are erased, with the cell after it, and each cell past it at its own
  column. A terminal that draws a skin tone in cells of its own loses one counted as
  no cell under the text after it, not that text; tmux 3.4, which joins a skin tone
  into its emoji, leaves the 2 cells Rich 13 counts blank. prompt_toolkit's window
  puts a character of no cell in a cell of its own before it merges it into the cell
  before, and the next character is written over that cell; after a line's last one
  nothing is, so in tmux 3.4 `info` of a download named `end👍🏽` read
  `/downloads/end👍🏽🏽`. `_FlagWindow` empties such a cell first (`_drop_strays`).
  An emoji that takes a skin tone and that Unicode, Rich and prompt_toolkit count as 1
  cell (☝ ⛹ ✌ ✍ 🏋 🏌 🕴 🕵 🖐, `_NARROW_BASES`) is drawn in 2 by tmux 3.4, also with
  its skin tone, and the cell after it, written at its counted column, erased it: a
  slow download named `☝🏽-up-long-name-for-row.bin` at 80x24 read
  ` -up-long-name-for-…`. Such an emoji with a skin tone now takes 2 cells. To Rich,
  through a variation selector 16 between them (`_widened`), which Rich 15 counts as a
  cell more: `_lines` widens each text it lays out (`_widened_text`, which keeps its
  styles), and `_name_column` and `_fit` the names they measure and cut, so the rows
  line up. To prompt_toolkit, through a cell after it of the class `emoji-second`
  (`_padded`), which `_anchor_flags` joins to it as its second cell
  (`_join_seconds`); the selector is dropped, so a terminal is sent the emoji as
  Unicode writes it. Rich 13 counts a skin tone as 2 cells of its own and the selector
  as none, so nothing is widened; a skin tone in a cell of its own is written with the
  character before it, as one character of the screen in the cells counted, and tmux
  3.4 leaves the last of them blank.
  A ZWJ (zero-width joiner) joins emoji into one: 🏋🏽‍♀️ is 🏋🏽, a ZWJ and ♀️. Rich
  15 counts it as 2 cells, and tmux 3.4 draws it in 2: it puts the character after a
  ZWJ into the one before, whatever moved the cursor there. A cell after 🏋🏽 put each
  later column of its row 1 right: at 80x24 in tmux 3.4, the row of a slow download
  `-o 🏋🏽‍♀️-mine.bin` had its `downloading` 1 column right of a plain row's (#167).
  So `_widened` leaves an emoji a ZWJ goes on from as it is, and `_join_seconds` makes
  a cell that ends with a ZWJ, which prompt_toolkit merged into it, take in the
  character after it: the emoji is one character of the screen in the cells counted,
  written whole, so ♀️ does not go into the second cell of 🏋🏽. Rich 13 counts
  🏋🏽‍♀️ as 4 cells; tmux 3.4 leaves the last 2 blank.
  On an emoji of 2 cells, or joined to one, a ZWJ sequence is 2 cells to Rich 15 and
  tmux 3.4 too, but prompt_toolkit counted each emoji in it: 👨‍💻 took 4 cells,
  🏳️‍🌈 and ❤️‍🔥 3, a family of three 6, and at 80x24 in tmux 3.4 the row of a slow
  download kept by `download -o` showed old digits, as `71.4%39177 0B/s` (#169). So
  `_emoji` finds each emoji that Rich counts in fewer cells than prompt_toolkit, and
  what its first ZWJ joins on is not given to prompt_toolkit's window to count: it is
  carried in a class of the cell before (`_written_with`, as
  `class:emoji-joined-200d-1f4bb` for 👨‍💻's), in the output area (`_padded`) and in
  the input line (`_PadEmoji`, which leaves it out of the line shown and maps the
  cursor past it). `_join_seconds` writes it in that cell and drops the class, so the
  emoji is one character of the screen in the cells Rich counts, with a cell after it
  where its first emoji is 1 cell, as 🏳️ is. `_anchor_flags` takes a cell with a ZWJ
  as a run of its own, as a cell with a skin tone, so the cells after it are written
  at their own columns however a terminal draws it: tmux 3.4 draws a family of four
  (👨‍👩‍👧‍👦, 25 bytes) in 4 cells, its last emoji apart, since one of its characters
  holds 21 bytes at most, and the text after it is written over that emoji. Rich 13
  counts each emoji of a ZWJ sequence, as prompt_toolkit does, so nothing changes
  there.
  A ZWJ joins letters too: in Indic text it follows a virama, a sign of no cell, as in
  क्‍ष and ශ්‍රී, which Rich 15 counts as 1 cell and tmux 3.4 draws in 1. What the ZWJ
  joins on was carried in the class of the virama's cell, which prompt_toolkit merges
  into the cell before it, so the class was lost: `download -o 'क्‍ष-hindi.bin'`
  showed `क्-hindi.bin` in its row and in `info` (#171). So a character of the screen
  takes each character of no cell after it, as a virama, an accent that combines or a
  vowel sign (`_characters`), and `_carrier` puts the class on क. `_left_of` and
  `_right_of` split the text by the same characters, so Left, Right, Backspace and
  Delete take कि, क् or क्‍ष whole: Backspace after one deleted only its last sign
  (ि, ्, ्‍ष). tmux 3.4 joins no printable ASCII character after a ZWJ, as it writes
  one through a path of its own: ന്‍x is 2 cells there and 1 to Rich 15, and carried
  in the class of ന's cell its x went under the cell after it. So a ZWJ joins no
  such character to a character of the screen
  (`_EMOJI`, `_JOINS`), and `_cell_len` counts the cells tmux 3.4 draws a text in:
  those Rich counts, and a cell for each such character after a ZWJ that Rich 15
  counts as joined (`_UNJOINED`). `_name_column` measures the names by it, and `_fit`
  cuts and pads them by it (`_sized`, which keeps Rich's `set_cell_size` for a text
  Rich counts alike), so the row of `ന്‍x-malayalam.bin` lines up.
  Rich 13 counts the letter joined after a virama too, so क्‍ष took 2 cells there and
  tmux 3.4 left the second blank, `क्‍ष -hindi.bin` (#180). `_cell_len` leaves out the
  cells of such a letter (`_overcounted`), so क्‍ष takes 1 with every Rich. `_lines`
  has Rich lay the text out with a ZWJ, no cell to every Rich, in the letter's place
  (`_stood_in`) and then puts the letter back, so a row that fills the window is not
  folded, and one wider than it is folded where a plain name's row is: at 58 to 69
  columns Rich 13 put a running row's percentage on the next line (#182).
  A spacing mark, as the vowel signs ा ि ी (Hindi) and ා (Sinhala), is 1 cell to the
  C library and tmux 3.4, none to Rich 15 and prompt_toolkit; Rich 13 counts it as
  the C library does. So नाम was 3 cells to tmux 3.4 and 2 to the app: at 80x24 the
  row of a slow download named `नाम-हिंदी.bin` had its columns 3 cells right of a
  plain row's, and the screen diff wrote its new digits 3 cells off (#171). A letter
  with a spacing mark now takes the cells tmux 3.4 draws it in: `_cell_len` counts
  them too (`_spacing` gives a mark's cells), so the names are measured and cut so.
  `_emoji` finds such a letter, as ना, as one a cell more than prompt_toolkit counts
  for each mark, so `_padded` and `_PadEmoji` put a cell of the class `emoji-second`
  after it, which `_join_seconds` joins to it: ना takes 2 cells, ကော (Myanmar, with 2
  marks) 3.
  A character of 1 cell with a variation selector 16 after it, as ❤️ or ♀️, is 2
  cells to Rich 15 and tmux 3.4, 1 to prompt_toolkit. In a line with a flag or a skin
  tone, the cell after it, written at its counted column, went into its second cell:
  in tmux 3.4, downloads named `👍🏽❤️love.bin`, `🇯🇵❤️tokyo.bin` and
  `🏋🏽♀️-lift.bin` read `👍🏽❤️ ove.bin`, `🇯🇵❤️ okyo.bin` and `🏋🏽♀️ lift.bin`
  (#167). It takes a cell after it too: `_emoji` finds each emoji, with the selectors,
  skin tones and characters a ZWJ joins to it, that Rich counts, as `_widened` widens
  it, as a cell more than prompt_toolkit, and `_padded` puts the cell after it. The
  cell after a run of flags keeps the cells it takes when the run's class is put on
  it. Rich 13 counts the selector as no cell, so ❤️ takes 1 cell there, which tmux
  3.4 draws over the cell after it. A keycap (1️⃣ #️⃣ *️⃣) is a digit, `#` or `*`,
  the selector and the keycap mark (U+20E3): `_EMOJI` ended it at the selector, so
  the cell after it came before the mark, which prompt_toolkit merged into that cell,
  and `_join_seconds` emptied it. A terminal was never sent the mark, and showed a
  bare digit in 2 cells (#169). The mark now goes with its emoji, as a skin tone does.
- The output area, all of the window but the input line and the key bar, shows what
  its height holds (#150). `_screen` gives its parts (`_Screen`: the title, the
  service line, the rows, the count line and the answers, with the selected row,
  the list's window and the Output area's scroll), `_ScreenControl` lays each out at
  the window's width, and `_shown` takes the first of `_giving_way`'s that fits.
  There the parts give way in one order, each step once the one before is spent: the
  rows farthest from the selected one, a line that says how many are not shown in
  their place (`_hidden_rows`), down to 5 rows (`_KEPT`); the older answers, then the start of the
  newest, down to 5 lines; the rows, down to the selected row; the answers, down to
  the newest answer's last line; the blank lines and the Output heading; the title
  and the service line; the hidden-rows line, the selected row and the count line;
  last, the newest answer's last line. The rows and the answers each keep 5 lines
  while the other gives way (#174): before, the rows gave way down to one before any
  answer did, so a long answer, as `help`'s, left one row to move in, and now the
  Output area scrolls back to an answer's start. The input line and the key bar never
  give way, and a resize redraws by the same order. Of the rows and the answers, only
  those that can show in the window are laid out.
- The rows shown are a window of the list (#174, `_list_window`): from its top
  (`_list_top`), or its last rows while that is None, moved as little as holds the
  selected row, so a row moved down a window moves down it and the window scrolls
  once the row reaches its edge, as in htop. Each window holds the next smaller one,
  so the rows give way in one order (`_giving_order`), the selected row's last; with
  the last rows shown, as when the app opens, the oldest give way first, as before.
  The window the last draw showed is kept (`_on_drawn`), from the window's own
  draw, not its preferred height's: one that shows the last row keeps showing the
  last rows, so a new download shows. The hidden-rows line says how many earlier
  rows are not shown, later ones (`N later downloads not shown`, under the rows) or
  both. The answers shown end as many lines back as the Output area is scrolled,
  within its lines; the scroll the draw kept is the one the next key starts from.
- The input line (`_InputLine`) scrolls sideways, so the cursor shows, by no more
  than its text and the cell after it (the cursor's, at its end) need past the
  window's width: a window wide enough shows the text from its start. prompt_toolkit
  keeps a window's sideways scroll while the cursor shows, so a window that grew, or a
  short command from the history after a long one, hid the text's start (#154). Its
  window is a `_FlagWindow` too, whose flags are anchored once it is drawn, at the
  columns its scroll leaves them in (#157). It wrote its flags one after the other,
  and tmux 3.4 drew two in 2 cells: `download http://127.0.0.1:PORT/f/🇯🇵🇫🇷-in.bin`
  at 30 columns, after Home then End, read `...-in.bin89`, 2 old cells past the text,
  and the cursor was 2 cells after its end. Where its scroll hides a flag's first
  regional indicator, the flags after it pair as the text does (`_MarkSeconds`);
  paired from the cut, `🇯🇵🇫🇷🇩🇪` and 24 letters typed at 30 columns read
  `🇵🇫🇷🇩 abc...` in tmux 3.4. An emoji of 1 cell with a skin tone, as ☝🏽, takes 2
  cells there too (#167): `download http://127.0.0.1:PORT/f/☝🏽-in✌🏽x.bin` typed at
  80x24 read `.../f/ -in x.bin`, each erased by the cell after it. A processor
  (`_PadEmoji`) puts the cell of the class `emoji-second` after each emoji `_pads`
  finds, which `_padded` pads in the output area too, and maps the cursor after the
  emoji past that cell; the scroll counts it. ❤️ takes its 2 cells there the same
  way (#167).
- The service is started, when it is not running, before the loop starts (starting it
  waits for its socket). Then the producer connects (waiting up to 2 s for the
  snapshot) and the prompt_toolkit app runs. On exit, also while it reconnects or a
  command waits, every task of the producer is cancelled and awaited and the
  connection closed, so no task is left pending. The service goes on.

The app redraws when its state is published, so on each event (up to 10 progress
updates a second per running download); it has no timer of its own, and nothing is
redrawn while nothing changes. It keeps the chunks each update carries but does not
draw them yet.

The app's commands are those of [README.md](README.md#the-interactive-app):
`download` (with `-o`/`--output` and `-i`/`--input`), `list`, `info`, `pause`,
`resume`, `cancel`, `retry`, `verify`, `flush`, `help`, `clear` and `exit` (`quit`,
`q`). Its `download` sends nothing when `-i` or `-o` has nothing after it, or when
it is given an option it does not take, and its answer names the option (#157);
text read as a path (`-urls.txt`, `is_file_input`) is not an option, and what
follows `-i` or `-o` is its value. Given `-i FILE` and a URL or a path beside it, it
sends nothing and answers `Error: Provide a URL or -i FILE, not both.`, as the CLI's
`download` refuses a URL with `--input-file` (#157): it added the file's URLs and
dropped the URL without a word. Its `flush` only counts the records a flush would
delete; it deletes none.
It counts the list `forgedl flush` deletes, from the API's `flushable`.

## 10. Storage

### 10.1 The database (`database.py`)

`DownloadDatabase` keeps the records in SQLite, at `downloads.db` in the data folder
(`utils.get_data_dir()`: `$XDG_DATA_HOME/forgedl`, by default
`~/.local/share/forgedl`; a relative `XDG_DATA_HOME` is ignored). The CLI and the app
never open it; only the service does. It opens it in WAL mode with foreign keys on,
and its schema version is 2 (`PRAGMA user_version`; version 1 gains the verification
columns, and a newer version is refused).

```sql
CREATE TABLE downloads (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL,
    output_path TEXT NOT NULL,
    total_bytes INTEGER,
    downloaded_bytes INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    error TEXT,
    etag TEXT,
    last_modified TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    -- Verification fields
    actual_size INTEGER,
    verified_size INTEGER,
    sha256 TEXT,
    expected_sha256 TEXT,
    verified_at INTEGER,
    verification_error TEXT
);

CREATE TABLE chunks (
    download_id INTEGER NOT NULL,
    id INTEGER NOT NULL,
    start_byte INTEGER NOT NULL,
    end_byte INTEGER NOT NULL,
    downloaded_bytes INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    retries INTEGER NOT NULL DEFAULT 0,
    checksum TEXT,
    error TEXT,
    temp_path TEXT,
    etag TEXT,
    last_modified TEXT,
    PRIMARY KEY (download_id, id),
    FOREIGN KEY (download_id) REFERENCES downloads(id) ON DELETE CASCADE
);
```

- A download is written with its chunks in one transaction, and a chunk plan is
  replaced whole (`replace_chunks`); deleting a download deletes its chunks.
- A save that changes a download's status (`update_download`) writes the time now as
  its `updated_at`, whichever path saves it: the downloader as it starts it, the
  service's commands, its record of a completion or a failure, and a verify. Every
  change of status is saved there, so none is missed. Any other save writes the later
  of the record's `updated_at` and the saved copy's, so it never goes back: a task
  stopped by a pause then saves, paused, the copy it held before the pause, whose
  time is older than the pause's (#176). The saved copy takes the time written. The time comes from
  the database's `clock` (`time.time` unless given), which recovery uses too.
- At the service's start, every download that was pending, downloading or verifying,
  and each of its chunks that was downloading or verifying, is marked paused
  (`recover_interrupted_downloads`). Nothing resumes it until a `resume`. A pending
  one waited for its turn (`max_concurrent_files`) when the service ended without a
  stop, which would have left it paused; it was left pending with no task, and no
  `resume` took it (#140). A service that crashed (`kill -9`) left those records
  with the bytes the last pause wrote, or 0, since a chunk's record gets its bytes
  only when the chunk stops: each unfinished chunk is given the bytes its file holds,
  at most its size (`count_bytes_on_disk`), as a pause gives them (#103). A download
  in one stream is given its file's size, unless the file is bigger than its total:
  a resume takes a partial file it cannot resume (no ranges, no ETag or
  Last-Modified) for its own only when its record holds that size, and refused it
  after a crash as `File already exists and cannot be safely resumed` (#103). Its
  total is the one the server gave, which its record holds from its first byte
  (section 5.1).
- `held_destinations` gives the id, destination and status of every download that
  may still write its file (`HOLDING_STATUSES`), for the service's check that no two
  save to one (section 6.3, #41).
- `find_resumable_download` and `compact` exist, but nothing calls them yet.
- A row with more `downloaded_bytes` than its `total_bytes` breaks the model's rule,
  and loading it as it is would fail every read that meets it. It is read with
  `downloaded_bytes` capped at `total_bytes`, and a warning is logged once for it;
  its next write stores the capped value. So one such row blocks no other in a list,
  the stream's snapshot or a flush (#35).

### 10.2 The chunk files

A download's unfinished chunks are files in the data folder too, in
`chunks/download_<id>_<destination>/` (the destination with every character but
letters, digits, `-` and `_` made `_`), one file `chunk_<start>_<end>.tmp` per chunk.
The folder is removed once the file is assembled; it is kept while the download is
paused, cancelled or failed, and removed with its record (`flush`,
`downloader.remove_chunk_files`), with each chunk file the record names elsewhere and
the folder holding it when that folder is named as a chunk folder (an old home one,
below). Before, a deleted record left its chunk files, and nothing named them (#50).

Chunk files were kept in `~/.local/share/forgedl/chunks` whatever `XDG_DATA_HOME` said.
A download paused then and resumed now first moves the files its saved chunks name
there into its current chunk folder, keeping their bytes, and removes that old folder
(`DownloadManager._adopt_home_chunk_files`); the cleanup after assembly removes only
the current one. It then removes `~/.local/share/forgedl/chunks`, and the `forgedl`
folder above it, when each is left empty; one that still holds something (another
paused download's chunks, a database) is kept, and nothing above it is touched (#54).

### 10.3 The configuration (`config.py`)

`ConfigManager` reads `config.toml` in `$XDG_CONFIG_HOME/forgedl` (by default
`~/.config/forgedl`) with `tomllib` (`tomli` before Python 3.11) and writes it with
`tomli-w`. Keys it does not know are ignored; the old `max_concurrent` is read as
`max_concurrent_files`. A file it cannot read, or a value `DownloadConfig` refuses (one
out of its range, or TOML's `nan` or `inf`, which no comparison refuses), is logged as
an error and every default applies. The service reads it once, at its
start. `SET_CONFIG` writes it, leaving out `bandwidth_limit` when there is none (TOML
has no null), and keeping `download_dir`, ForgeDL's folder (its `output-dir`
setting), which the browser extension's helper reads (`load_download_dir`).

## 11. Lifecycle

### 11.1 Starting the service

`forgedl` with no arguments, and `forgedl download`, start the service when it is not
running (`api.ensure_service`); `forgedl service start` and `restart` start it on
their own (`api.start_service`). The launcher (`ServiceLifecycle.start_detached_service`):

1. does nothing when the service's socket already accepts a connection;
2. starts `python -m forgedl.service --runtime-dir DIR [--log-level LEVEL]` with the
   same interpreter, detached (`start_new_session=True`), with no standard input, its
   standard output and error appended to `service.log` in the runtime folder;
3. waits until the socket accepts a connection, up to the timeout (`service start`'s
   `--timeout`; for `download` and the app, `START_TIMEOUT`, 10 s, the `--timeout`'s
   default), and reports the service's own error when it exits or does not answer in
   time (section 11.5). A service that does not answer in time is killed. On a busy
   machine a start takes seconds (up to 4.8 s at a load of 16 to 19 on 20 CPUs), and
   the 5 s that `download` and the app waited before killed some (#135).

A service that exits with code 3 found another one holding the lock (section 6.1):
commands, or the browser's helpers (one for each hand-over; section 8, "The browser
extension"), started together while no service runs each start one, and only one
takes the lock. That exit is not a failure: the launcher goes on waiting, up to the
same timeout, for the socket of the service that holds the lock, and returns as
started once it accepts (#125). When it does not accept in time, the start fails with
the exited service's own error, `Service exited with code 3: [Service] Warning:
Another instance is already running, exiting`. A service that exits with any other
code fails the start at once, as before.

The launcher removes no file: a stale socket is removed by the service once it holds
its lock.

### 11.2 Is it running?

- The front ends ask whether the socket accepts a connection
  (`ServiceLifecycle.is_service_running`, `socket_accepts`).
- `service status` then sends `HEALTH`: it says `STOPPING` when the service's stop
  waits for its running downloads (section 6.1), and `UNRESPONSIVE` when no reply
  comes.
- The service's lock (`forgedl-service.lock`, `flock`) makes sure only one runs: a
  second one exits at once, with code 3 (section 11.1).

### 11.3 Leaving the app, stopping the service

These are apart:

- Leaving the app (`exit`, `quit`, `q`, Ctrl+C) closes its connection and nothing
  more. The service and its downloads go on.
- `forgedl service stop` sends `SHUTDOWN` with its `--timeout` (5 s), the service's
  wait for running downloads (section 6.1), and waits for the service to let its lock
  go: that long and up to 30 seconds more (`STOP_GRACE`), so it never gives up while
  the service still waits or pauses the rest, which takes seconds on a busy machine
  (nine downloads took up to 7 s at a load of 11, #69). It tries a shared lock on
  `forgedl-service.lock` and lets it go at once (`ServiceLifecycle.is_service_alive`),
  and connects to the socket only once the lock is free: a service that accepts
  nothing (stopped, or its loop busy) kept each connect in its socket's backlog of
  100, and once that was full a connect timed out as if it had gone (#103). The
  service closes its socket a moment before it lets its lock go, and a new one cannot
  start before that. `service restart` does the same with its own `--timeout` (10 s)
  before it starts a new service, whose start waits that long too, and at least
  `START_TIMEOUT` (10 s, `service start`'s). A download the stop paused stays paused
  until `forgedl resume` (#39).

Only the service removes its runtime files. The pid file is for information only;
nothing is killed by its pid.

### 11.4 Socket paths

`ServiceLifecycle` resolves the IPC socket's path (`resolve_socket_path`), so the
service and every client (CLI, `download --watch`, interactive app) agree on it:

1. It is in the runtime folder (`$XDG_RUNTIME_DIR`, or `~/.cache/forgedl`), as
   `forgedl.sock`, when its path fits the Unix limit: `sun_path` holds 108 bytes on
   Linux (104 on macOS and the BSDs), the terminating NUL byte included.
2. When it would not fit, it goes to a short fallback folder, `forgedl-<uid>` under
   `/tmp` (under `$TMPDIR` if `/tmp` cannot be used), as `<hash>.sock`, where `<hash>`
   is taken from the runtime folder's real path. The folder is created 0700; an
   existing one must be a real folder (not a link) owned by the user, and is made 0700
   if its mode is anything else.
3. When no fallback folder can be used, `socket_path_error` names the path, its
   length, the limit and why each folder was refused. The launcher reports it without
   starting a service, and the service exits with it.

The lock and pid files (`forgedl-service.lock`, `forgedl-db.lock`, `forgedl.pid`), and
the service's standard error (`service.log`), stay in the runtime folder; the service's
own log is in the state folder (section 11.6).

### 11.5 Start errors

The launcher writes the service's standard output and error to `service.log` in the
runtime folder. The service logs its warnings and errors there as well as in its log
file (section 11.6), one line each: `[Service] Warning: ...`, `[Service] Error: ...`. A
start that fails logs `[Service] Error: <cause>` and its traceback, removes its socket
and pid files and exits with code 1. The launcher reads what this start wrote to that
file when the service exits or does not answer in time (`read_start_error`), and
returns that cause in its error, which `forgedl service start` prints. A service that
exits with code 3, because another one holds the lock, is a failed start only when
that other service does not answer in time (section 11.1).

### 11.6 Logging and error handling

Every module of the library and the service logs to a logger of its own,
`logging.getLogger(__name__)`, under the `forgedl` logger; `print()` is left only for
the CLI's output to its user. Where the records go is up to the program
(`forgedl.logs`):

- The service sends every record from its level up to its log file, `service.log` in
  the state folder (`$XDG_STATE_HOME/forgedl`, by default `~/.local/state/forgedl`),
  rotated at 1 MiB with five old files kept, and its warnings and errors also to its
  standard error (section 11.5). Its level is `info` unless `--log-level` says
  otherwise (`forgedl service start --log-level debug`, and `service restart`); other
  libraries log their warnings and errors only. The file is opened once the service
  holds its lock, so an instance that finds another running writes nothing to the
  other's log; one that cannot open it says so on standard error and goes on.
- The CLI sets nothing up: Python prints a warning or an error on standard error.
- The interactive app shows the `forgedl` warnings in its output area while it runs.

No error is swallowed. A broad `except Exception` is left only at a boundary that must
not end on any error (a download's task, a request of the IPC server, an item of a
bulk command, a progress callback, a subscriber, the service's start) and logs what it
caught with its context and traceback, or re-raises it (a database rollback). The
failures a download expects (`downloader.EXPECTED_FAILURES`: the server's or the
network's, a timeout, the disk's, a refused request) are logged as a warning with
their message, any other with its traceback. Elsewhere the catch names the exceptions
it expects. Where the app or the CLI shows the error to its user (a command's error in
the app's output area, a watch that stopped), its traceback is logged at `debug`.
Ruff's `BLE001` and `S110` hold every broad catch to this.

Nothing is dropped silently: an event the service drops for a client that does not
keep up, a frame a client cannot read, an event a client skips or loses: each is
counted and logged as a warning, and the client asks for a fresh snapshot where the
stream allows (section 7.2).

## 12. Versions

The version is written only in `pyproject.toml`; `api.client_version` reads it from
the installed package (`importlib.metadata`), for `forgedl --version` and `service
status`. [RELEASING.md](RELEASING.md) says how it is raised, and
[CHANGELOG.md](CHANGELOG.md) lists every change.

## 13. Tests (`tests/`)

The tests run with pytest and pytest-asyncio (`asyncio_mode = "auto"`), each with a
60-second limit (pytest-timeout). CI runs ruff and every test on each pull request and
push to `main` ([README.md](README.md#continuous-integration)).

- Every test gets its own data, configuration, runtime and state folders
  (`isolate_forgedl_environment` in `tests/conftest.py`), so it never touches the
  user's.
- A download test runs against a local aiohttp server in the test, never a third-party
  site; servers that ignore ranges, compress, drop connections or change the file are
  simulated there.
- The service's, the CLI's and the lifecycle's tests start real services
  (`python -m forgedl.service`); the async client's and the app's loop tests talk to a
  stand-in for the service's socket on the test's own loop (`tests/async_service.py`).
- `tests/test_interactive_pty.py` runs the interactive app in a pseudo-terminal of its
  own, against a real service.
- `tests/test_browser_extension_e2e.py` loads the browser extension in Firefox and in
  Chromium, with the real helper and service, against a local server
  (`tests/browser_server.py`). It starts browsers, so it runs only with
  `FORGEDL_BROWSER_E2E=1`: in CI's `browser` job, and locally only in the same Debian
  container (`browser/e2e.sh`, `browser/README.md`).
- Service cleanup (`tests/conftest.py`): every process a test starts inherits a mark of
  that test in its environment; when the test ends, each live `forgedl.service` process
  that carries it is stopped by its pid (SIGTERM, then SIGKILL), also when its start
  failed. At the end of the session any service still carrying the run's mark is
  stopped and the run fails.

[DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md) gives the number of tests.

## 14. Planned

Not built yet, though the code or the configuration has a place for it:

- **The remaining settings.** `min_file_size` (no chunking below a size) and
  `max_redirects` are read and checked, not used; `bandwidth_limit` applies only to a
  download in one stream.
- **Changing the settings while the service runs.** `SET_CONFIG` checks, saves and
  applies new settings (section 6.2), but no command sends it.
- **Checksums per chunk.** `Chunk.checksum` and the chunk states `verifying` and
  `verified` have no code behind them yet: a chunk is checked by its length only, and
  the file by its total length. Nothing is `fsync`ed before assembly.
- **Drawing the chunks in the app.** The app receives each chunk's progress but draws
  only the download's bar.
