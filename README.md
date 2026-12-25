# Forge-DL

A reliable command-line download manager with concurrent HTTP/HTTPS downloads,
pause/resume, persistent state recovery, and live progress monitoring through a
Rich CLI dashboard, an interactive PTY dashboard, and a web UI.

## Overview

Forge-DL manages files over HTTP(S) using chunked, range-request based
transfer. Downloads are split into chunks that fetch in parallel, support
resumption via `If-Range`/`ETag`/`Last-Modified` validators, and are persisted
to SQLite so interrupted downloads survive service restarts. Progress (bytes
downloaded, speed in MB/s, ETA, chunk state) is streamed to the CLI dashboard,
the interactive terminal UI, the web UI, and a dedicated telemetry socket.

## Features

- **Concurrent downloads** — configurable global concurrency
  (`max_concurrent_files`, default 4) and per-file chunk concurrency
  (`max_concurrent_chunks_per_file`, default 4).
- **Chunked HTTP transfer** — chunk-size, minimum file/chunk size, and
  `max_http_requests` are configurable; transient HTTP errors (429, 500,
  502, 503, 504) are retried with exponential backoff.
- **Pause / resume / cancel / retry / verify** — pause preserves partial
  chunk state; resume reuses completed chunks and only fetches missing
  ranges. Retries that added new bytes do not count against
  `retry_attempts`.
- **Persistent state** — download records, chunk state, and output file
  positions are stored in SQLite and recovered on service startup.
- **Bandwidth limiting** — `bandwidth_limit` caps the transfer rate for new
  downloads.
- **Live monitoring** — speeds are carried internally in bytes/sec and
  rendered as MB/s (1 MB/s = 1024 × 1024 B/s) at the presentation boundary.
- **Multiple interfaces** — Rich CLI dashboard, interactive prompt_toolkit
  dashboard (PTY), and a React + Vite web UI (served by the background
  service).

## Architecture

- **CLI** (`src/forgedl/cli.py`, Typer): download/list/info/flush/pause/
  resume/cancel/retry/verify commands, plus a Rich live progress dashboard.
- **Background service** (`src/forgedl/service/`): asyncio service with a
  Unix-domain IPC socket (`forgedl.sock`) for CLI/dashboard requests, a
  telemetry Unix socket (`forgedl-telemetry.sock`) for progress streaming,
  and an optional aiohttp web server (default `127.0.0.1:8090`). The CLI
  spawns the service automatically (singleton lock, detached process).
- **Interactive UI** (`src/forgedl/interactive/`): prompt_toolkit-based
  dashboard with command history, completion, and paste handling; launched
  when the CLI runs with no arguments.
- **Web UI** (`frontend/`): React + TypeScript + Vite; consumed from
  `frontend/dist` by the service.

## Installation

Requirements: Python 3.10+ (3.12 recommended), Node.js (only for the web UI
build/tests).

```bash
pip install -e ".[dev]"   # or: pip install -e .
```

Runtime dependencies: `typer`, `rich`, `toml`, `aiohttp`.

## CLI Usage

### Download management

```bash
forgedl download <URL> [--output PATH] [--input-file FILE] [--watch]
forgedl list
forgedl info <ID>
forgedl flush [--completed | --all] [--yes]
forgedl pause [<ID>] [--all] [--yes]
forgedl resume [<ID>] [--all] [--yes]
forgedl cancel <ID>
forgedl retry [<ID>] [--all] [--yes]
forgedl verify [<ID>] [--all] [--expected-sha256 <SHA256>] [--yes]
```

`--all` applies the command to every eligible download.

### Interactive mode

Run with no arguments (or `python -m forgedl`) for the interactive
prompt_toolkit dashboard:

```bash
python -m forgedl
```

Supported commands: `download`, `list`, `info`, `pause`, `resume`, `cancel`,
`retry`, `verify`, `flush`, `help`, `clear`, `exit`. A bare URL (or a paste
containing URLs) submits downloads; `quit`/`q` exits.

### Dashboard

The Rich CLI dashboard can be launched directly:

```bash
python -m forgedl.dashboard
```

The dashboard shows service status, download counts by status, per-download
progress, speed (MB/s), ETA, aggregate throughput, and chunk-level progress.

### Web UI

When the background service is running, the web UI is available at
`http://127.0.0.1:8090` (override with `FORGEDL_WEB_HOST`/`FORGEDL_WEB_PORT`
or `--web-host`/`--web-port` on `python -m forgedl.service`).

## Configuration

Stored in `~/.config/forgedl/config.toml` (override with `XDG_CONFIG_HOME`).
Options (with defaults):

| Option | Default |
| --- | --- |
| `chunk_size` | 4194304 (4 MiB) |
| `min_file_size` | 1048576 (1 MiB) |
| `min_chunk_size` | 1048576 (1 MiB) |
| `max_concurrent_files` | 4 |
| `max_concurrent_chunks_per_file` | 4 |
| `max_http_requests` | 8 |
| `timeout` | 30.0 |
| `retry_attempts` | 3 |
| `retry_backoff_base` | 1.5 |
| `retry_backoff_max` | 30.0 |
| `max_redirects` | 5 |
| `bandwidth_limit` | none |

XDG data-directory behavior:

- **Database**: `$XDG_DATA_HOME/forgedl/downloads.db` (default
  `~/.local/share/forgedl/downloads.db`)
- **Runtime (sockets/locks)**: `$XDG_RUNTIME_DIR` (default
  `/run/user/1000`)

## Project structure

```
src/forgedl/
  cli.py               Typer CLI + Rich progress dashboard
  dashboard.py         Rich IPC dashboard client
  downloader.py        chunk/range HTTP download engine
  database.py          SQLite persistence
  models.py            dataclasses + DownloadConfig
  progress.py          progress/callback models
  settings.py
  theme.py
  utils.py
  interactive/         prompt_toolkit interactive dashboard (PTY)
  service/             background service: IPC server, lifecycle, telemetry
  web/                 web API routes (aiohttp)
frontend/              React + TypeScript + Vite web UI (source in src/, build output in dist/)
tests/                 pytest suite
```

## Testing

Run the Python test suite (538 tests):

```bash
python -m pytest -q          # or: python -m pytest tests/test_cli.py -q
```

Frontend unit tests (vitest, e.g. speed formatting):

```bash
cd frontend && node node_modules/vitest/vitest.mjs run
```

Build the web UI:

```bash
cd frontend && node node_modules/vite/bin/vite.js build
```

## Contributing

Contributions are welcome. Please:

1. Fork the repository
2. Create a feature branch
3. Write tests for new behavior
4. Run pytest to ensure nothing breaks
5. Commit with a clear message
6. Push and open a pull request

Testing expectations: all new features must have unit tests; performance
regressions are caught by the suite; no new dependency additions without
justification.

## License

This project uses the [Apache License 2.0](LICENSE) - see the [LICENSE](LICENSE) file for full details.
