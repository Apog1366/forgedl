
# Forge-DL

A simple, reliable HTTP/HTTPS command-line download manager for Linux.

## Features

- HTTP and HTTPS downloads
- Resume support with HTTP range requests
- Automatic retries with exponential backoff
- Optional bandwidth limiting
- SQLite download history
- TOML configuration
- Rich terminal interface

## Installation

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

## Usage

Download a file:

```bash
forgedl download https://example.com/file.zip
```

Specify an output path:

```bash
forgedl download https://example.com/file.zip -o ~/Downloads/file.zip
```

List downloads:

```bash
forgedl list
```

Show download information:

```bash
forgedl info 1
```

## Configuration

Configuration:
`~/.config/forgedl/config.toml`

Database:
`~/.local/share/forgedl/downloads.db`

## Web interface

The service can also serve the built frontend:

```bash
python -m forgedl.service
```

Default host and port: `127.0.0.1:8090`. Override with `--web-host` /
`--web-port`, or the `FORGEDL_WEB_HOST` / `FORGEDL_WEB_PORT` environment
variables. Frontend assets are read from `frontend/dist` by default, or
from the directory given by `FORGEDL_WEB_DIST`.

Runtime directory for the IPC socket and lock files:
`--runtime-dir` (default `$XDG_RUNTIME_DIR`, else `~/.cache/forgedl`).

## Development

Run tests:

```bash
pytest
```

Check code quality:

```bash
ruff check .
```

## License

MIT
