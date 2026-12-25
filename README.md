# Forge-DL

A high-performance HTTP/HTTPS download manager with concurrent download support,
pause/resume, persistent state, and a live CLI dashboard.

## Project Overview

Forge-DL is a command-line download manager that supports concurrent HTTP/HTTPS
downloads with chunk-based parallel transfer, pause and resume, persistent download
state recovery, bandwidth limiting, and real-time progress monitoring via a CLI
dashboard or web interface.

### Architecture

- **CLI**: Typer-based command-line interface for download management
- **Background service**: AsyncIO-driven service manager with IPC socket for
  communication between CLI/dashboard and download processes
- **Dashboard**: Rich-based CLI dashboard with Rich Live rendering for real-time
  monitoring; also serves a WebSocket-based web UI at http://127.0.0.1:8090
- **Telemetry**: Dedicated Unix-domain-socket server for live progress streaming,
  completely independent from the IPC channel

### CLI Commands

- forgedl download <URL> — Add a new download
- forgedl list — List all downloads with status
- forgedl info <ID> — Show detailed information for a download
- forgedl pause <ID> — Pause a downloading download
- forgedl resume <ID> — Resume a paused download
- forgedl cancel <ID> — Cancel a download
- forgedl retry <ID> — Retry a failed/cancelled download
- forgedl verify <ID> — Verify a completed download's integrity
- forgedl flush [-c|--completed | -a|--all] — Delete download records

## Features

- **Concurrent downloads**: Multiple downloads can run simultaneously with
  configurable max_concurrent_files (default: 4). Per-file chunk concurrency
  is controlled by max_concurrent_chunks_per_file.
- **HTTP range/chunk downloading**: Files are split into chunks that download in
  parallel. Supports If-Range/ETag and Last-Modified validators for
  safe resume.
- **Pause and resume**: Any download can be paused and later resumed. Partially
  downloaded chunks are preserved across pause/resume cycles. Download state is
  persisted to SQLite so paused downloads survive service restarts.
- **Persistent download state and recovery**: Download records, chunk state, and
  output file positions are stored in SQLite. On service startup, interrupted
  downloads are recovered from the database.
- **Retry and error handling**: Configurable retry_attempts with exponential
  backoff retry_backoff_base (default: 1.5) and retry_backoff_max (default:
  30.0). Transient HTTP errors (429, 500, 502, 503, 504) are retried.
- **Bandwidth limiting**: bandwidth_limit caps the maximum transfer rate.
  Takes effect immediately for new downloads; existing running downloads are
  unaffected.
- **Progress and throughput monitoring**: Real-time speed display (MB/s) in the
  CLI dashboard and via a dedicated Unix-domain-socket telemetry endpoint.
- **Download history and management**: All downloads are persisted in SQLite with
  status, bytes downloaded, error information, SHA-256 hash, and verification
  state. History can be queried via CLI or IPC.
- **Chunk resume**: Partially downloaded chunks are reused on retry. Only the
  missing bytes are re-requested. Retries that kept new bytes do not count
  against retry_attempts.

## Installation

### Prerequisites

- Python 3.12 or newer
- aiohttp library for async HTTP operations

### Install

Requirement already satisfied: forgedl in ./.venv/lib/python3.14/site-packages (0.1.0)
Requirement already satisfied: typer>=0.12 in ./.venv/lib/python3.14/site-packages (from forgedl) (0.29.5)
Requirement already satisfied: rich>=13.0 in ./.venv/lib/python3.14/site-packages (from forgedl) (15.0.0)
Requirement already satisfied: toml>=0.10 in ./.venv/lib/python3.14/site-packages (from forgedl) (0.10.2)
Requirement already satisfied: aiohttp>=3.9 in ./.venv/lib/python3.14/site-packages (from forgedl) (3.14.5)
Requirement already satisfied: aiohappyeyeballs>=2.5.0 in ./.venv/lib/python3.14/site-packages (from aiohttp>=3.9->forgedl) (2.7.1)
Requirement already satisfied: aiosignal>=1.4.0 in ./.venv/lib/python3.14/site-packages (from aiohttp>=3.9->forgedl) (1.4.0)
Requirement already satisfied: attrs>=17.3.0 in ./.venv/lib/python3.14/site-packages (from aiohttp>=3.9->forgedl) (26.1.0)
Requirement already satisfied: frozenlist>=1.1.1 in ./.venv/lib/python3.14/site-packages (from aiohttp>=3.9->forgedl) (1.8.0)
Requirement already satisfied: multidict<8.0,>=4.5 in ./.venv/lib/python3.14/site-packages (from aiohttp>=3.9->forgedl) (7.3.0)
Requirement already satisfied: propcache>=0.2.0 in ./.venv/lib/python3.14/site-packages (from aiohttp>=3.9->forgedl) (0.5.4)
Requirement already satisfied: yarl<2.0,>=1.25.1 in ./.venv/lib/python3.14/site-packages (from aiohttp>=3.9->forgedl) (1.25.1)
Requirement already satisfied: idna>=2.0 in ./.venv/lib/python3.14/site-packages (from yarl<2.0,>=1.25.1->aiohttp>=3.9->forgedl) (3.22)
Requirement already satisfied: markdown-it-py>=2.2.0 in ./.venv/lib/python3.14/site-packages (from rich>=13.0->forgedl) (4.4.0)
Requirement already satisfied: pygments<3.0.0,>=2.13.0 in ./.venv/lib/python3.14/site-packages (from rich>=13.0->forgedl) (2.21.0)
Requirement already satisfied: mdurl~=0.1 in ./.venv/lib/python3.14/site-packages (from markdown-it-py>=2.2.0->rich>=13.0->forgedl) (0.1.2)
Requirement already satisfied: pydantic>=2.5.3 in ./.venv/lib/python3.14/site-packages (from typer>=0.12->forgedl) (2.14.4)
Requirement already satisfied: shellingham>=1.3.0 in ./.venv/lib/python3.14/site-packages (from typer>=0.12->forgedl) (1.5.4)
Requirement already satisfied: annotated-doc>=0.0.2 in ./.venv/lib/python3.14/site-packages (from typer>=0.12->forgedl) (0.0.7)
Requirement already satisfied: annotated-types>=0.6.0 in ./.venv/lib/python3.14/site-packages (from pydantic>=2.5.3->typer>=0.12->forgedl) (0.8.0)
Requirement already satisfied: pydantic-core==2.50.5 in ./.venv/lib/python3.14/site-packages (from pydantic>=2.5.3->typer>=0.12->forgedl) (2.50.5)
Requirement already satisfied: typing-extensions>=4.16.0 in ./.venv/lib/python3.14/site-packages (from pydantic>=2.5.3->typer>=0.12->forgedl) (4.16.0)
Requirement already satisfied: typing-inspection>=0.4.4 in ./.venv/lib/python3.14/site-packages (from pydantic>=2.5.3->typer>=0.12->forgedl) (0.4.5)

### Development installation



## CLI Usage

### Download management

Submitting 1 download(s) to background service.

Submitted  ID 9: https://example.com/file.zip  →  None

Submitted: 1  Failed: 0

Use forgedl list to view download status, or forgedl info <ID> for details.
Use forgedl pause <ID>, forgedl resume <ID>[], or forgedl cancel <ID> to manage 
downloads.
Submitting 1 download(s) to background service.

Submitted  ID 10: https://example.com/file.zip  →  /home/apo/Downloads/file.zip

Submitted: 1  Failed: 0

Use forgedl list to view download status, or forgedl info <ID> for details.
Use forgedl pause <ID>, forgedl resume <ID>[], or forgedl cancel <ID> to manage 
downloads.
Submitting 2 download(s) to background service.

Submitted  ID 11: https://www.w3.org/TR/PNG/iso_8859-1.txt  →  None
Submitted  ID 12: https://www.gnu.org/graphics/heckert_gnu.png  →  None

Submitted: 2  Failed: 0

Use forgedl list to view download status, or forgedl info <ID> for details.
Use forgedl pause <ID>, forgedl resume <ID>[], or forgedl cancel <ID> to manage 
downloads.
                           Forge-DL Download History                            
┏━━━━┳━━━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━┓
┃ ID ┃ Status      ┃ Integrity ┃    Downloaded ┃         Total ┃ Destination   ┃
┡━━━━╇━━━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━┩
│ 12 │ downloading │         - │             0 │             0 │ /home/apo/Do… │
│ 11 │ downloading │         - │             0 │             0 │ /home/apo/Do… │
│ 10 │ downloading │         - │             0 │             0 │ /home/apo/Do… │
│  9 │ downloading │         - │             0 │             0 │ /home/apo/Do… │
│  8 │ failed      │         - │             0 │             0 │ /tmp/downloa… │
│  7 │ failed      │         - │             0 │             0 │ /tmp/downloa… │
│  6 │ failed      │         - │             0 │             0 │ /tmp/downloa… │
│  5 │ failed      │         - │             0 │             0 │ /tmp/downloa… │
│  4 │ verified    │         ✓ │   835,304,330 │   835,304,330 │ /home/apo/Do… │
│  3 │ verified    │         ✓ │ 3,221,225,472 │ 3,221,225,472 │ /home/apo/Do… │
│  2 │ verified    │         ✓ │ 3,221,225,472 │ 3,221,225,472 │ /home/apo/Do… │
│  1 │ verified    │         ✓ │ 3,221,225,472 │ 3,221,225,472 │ /home/apo/Do… │
└────┴─────────────┴───────────┴───────────────┴───────────────┴───────────────┘
Download ID: 1
URL: 
https://dl7.dlhas.ir/Game/December2026/18/Updates/Nioh.3.Update.v2.02.00_to_v3.0
0.01-ElAmigos_www.Downloadha.com_.part1.rar
Destination: 
/home/apo/Downloads/Nioh.3.Update.v2.02.00_to_v3.00.01-ElAmigos_www.Downloadha.c
om_.part1.rar
Status: verified
Downloaded: 3,221,225,472 bytes
Total: 3,221,225,472 bytes
Error: None
Created: 1798217500
Updated: 1798217500

Verification:
  Status: VERIFIED
  Verified at: 2026-12-25 20:25:01
  SHA-256: 2689e5e04434625a94a9b0638bbb6eb66c7286ae3877d23c17305c8cb0039ff0
  Actual size: 3,221,225,472 bytes
Paused download 1
Resumed download 1
Cancelled download 1
Scheduled retry for download 1
Verification Error: Cannot verify download in downloading state; verify the 
on-disk file once the download is finished or failed
About to delete 10 download records.
  ID 11: failed
  ID 10: failed
  ID 9: failed
  ID 8: failed
  ID 7: failed
  ... and 5 more
Use --yes to skip confirmation.
Deleted 10 download records.
No downloads to delete.
WARNING: This will delete ALL download records, including active downloads.
About to delete 2 download records.
  ID 12: downloading
  ID 1: downloading
Use --yes to skip confirmation.
Deleted 2 download records.

### Service lifecycle

Service is already running.
Service status: RUNNING
  PID: 29046
  Singleton lock: Held
  Active downloads: 2
  IPC health: Connected
  CLI version: 0.1.0
[red]Error:[/] Service did not stop within timeout.[/]

## Dashboard

Launch the Rich-based CLI dashboard:



The dashboard is also accessible via a WebSocket UI at:



The dashboard shows:

- Service status (running/stopped)
- Download count by status (active, completed, paused, failed, queued)
- Per-download details: status, progress percentage, downloaded/total bytes,
  speed (MB/s), ETA
- Aggregate throughput: sum of all active download speeds
- Chunk-level progress for chunked downloads

## Configuration

Configuration is stored in ~/.config/forgedl/config.toml (TOML format).

See the full configuration options in the file with sensible defaults.

## XDG data-directory behavior

Forge-DL respects the XDG_DATA_HOME and XDG_RUNTIME_DIR environment
variables. By default:

- **Database**: ~/.local/share/forgedl/downloads.db
- **Chunk files**: ~/.local/share/forgedl/chunks/
- **Runtime (socket/lock)**: /run/user/1000/forgedl/ (or ~/.cache/forgedl/
  if XDG_RUNTIME_DIR is not set)
- **Configuration**: ~/.config/forgedl/config.toml

When XDG_DATA_HOME is set, data paths shift to
/forgedl/.

## Development

### Virtual environment



### Test command

============================= test session starts ==============================
platform linux -- Python 3.14.10, pytest-9.2.0, pluggy-1.7.0
rootdir: /home/apo/forge-dl
configfile: pyproject.toml
testpaths: tests
plugins: asyncio-1.5.0, platformdirs-4.16.0
asyncio: mode=Mode.AUTO, debug=False, asyncio_default_fixture_loop_scope=function, asyncio_default_test_loop_scope=function
collected 538 items

tests/test_cli.py ...................................................... [ 10%]
......                                                                   [ 11%]
tests/test_concurrency_integration.py ..                                 [ 11%]
tests/test_config.py ............                                        [ 13%]
tests/test_dashboard.py ................................................ [ 22%]
...................                                                      [ 26%]
tests/test_database.py ........................                          [ 30%]
tests/test_downloader.py ............                                    [ 32%]
tests/test_interactive_pty.py ..................................         [ 39%]
tests/test_lifecycle.py .............................                    [ 44%]
tests/test_models.py ...............................................     [ 53%]
tests/test_performance_validation.py ..                                  [ 53%]
tests/test_persistent_resume.py .......                                  [ 55%]
tests/test_progress.py ........................                          [ 59%]
tests/test_progress_latency.py ...                                       [ 60%]
tests/test_rich_progress.py ......................                       [ 64%]
tests/test_service.py .................................................. [ 73%]
.............................................................            [ 84%]
tests/test_telemetry_e2e.py .....                                        [ 85%]
tests/test_theme.py ............................                         [ 90%]
tests/test_utils.py .............                                        [ 93%]
tests/test_verification.py ...........................                   [ 98%]
tests/test_web_stage1.py ....                                            [ 99%]
tests/test_web_stage2.py .                                               [ 99%]
tests/test_web_stage3.py ...                                             [ 99%]
tests/test_web_stage4.py .                                               [100%]

======================= 538 passed in 107.21s (0:01:47) ========================

### Linting and formatting



### Project structure



## Contributing

Contributions are welcome. Please:

1. Fork the repository
2. Create a feature branch ()
3. Write tests for new behavior
4. Run pytest to ensure nothing breaks
5. Commit with a clear message
6. Push and open a pull request

### Testing expectations

- All new features must have unit tests
- All new code paths must be covered by tests
- Performance regressions are caught by the test suite
- No new dependency additions without justification

## License

This project uses the [Apache License 2.0](LICENSE) - see the [LICENSE](LICENSE) file for full details.
