# Phase 1 — Architecture Diagnosis

> Investigation only. **No source changes in this phase.**

Repository: `/home/apo/forge-dl`, branch `master`.

## 0. Environment & baseline

- `prompt_toolkit` **not installed** by default (the task recommends it and
  allows replacing the custom input layer). It is pip-installable.
- Baseline test run: **111 passed, 1 failed**. The single failure is a
  **pre-existing, deterministic upstream failure** in
  `tests/test_progress.py::TestProgressTracker::test_speed_calculation` — the
  test expects `speed_bytes_per_sec == 200.0` but `SpeedCalculator` applies an
  EMA smoothing (alpha=0.3) and returns `100.0`. This is **not** caused by
  anything I will change. **Rule: do not introduce new failures; do not delete
  or rewrite existing tests to hide it.**
- A full-suite run OOMs ~around 48% (`Killed`, exit 137) due to memory limits —
  run tests in module-grouped chunks.
- Background `forgedl.service` is running; `/tmp`/runtime dirs checked.

## 1. Current component map

- `__main__.py` — entry point; no-args launches dashboard, else Typer CLI.
- `cli.py` — Typer CLI (`download`, `list`, `info`, `pause`, `resume`,
  `cancel`, `retry`, `verify`, `flush`, `service *`), `send_ipc_request`,
  `read_url_file`, `get_database_path`, `filename_from_url`.
- `models.py`, `config.py`, `progress.py` — domain/config/progress primitives.
- `theme.py` — semantic styles (already good; preserve).
- `dashboard.py` — **the monolith** (see §5).
- `database.py` — SQLite persistence (out of scope).
- `downloader.py` — DownloadManager (out of scope).
- `service/__main__.py` — background service entry point.
- `service/download_handler.py` — `DownloadService`: IPC handlers, progress
  broadcast, telemetry collector, lifecycle reconciliation.
- `service/ipc.py` — `IPCProtocol` (framing), `IPCClient` (blocking),
  `IPCServer` (async, request/response/event frames).
- `service/lifecycle.py` — singleton lock, DB coordination locks, process
  control, `send_ipc_request`.
- `service/telemetry.py` — `TelemetryCollector` + `TelemetryServer` (periodic
  snapshots) + `TelemetryClient`.

### IPC contract (authoritative request names, all present in current code)
`ADD_DOWNLOAD, LIST_DOWNLOADS, GET_DOWNLOAD, PAUSE_DOWNLOAD, RESUME_DOWNLOAD,
CANCEL_DOWNLOAD, RETRY_DOWNLOAD, GET_PROGRESS, GET_CONFIG, SET_CONFIG,
GET_HISTORY, DELETE_HISTORY, VERIFY_DOWNLOAD, BULK_*`, plus `HEALTH`, `SHUTDOWN`.
`IPCServer._route_request` looks handlers up by `method.lower()` on the
`DownloadService`, so casing is normalized. The "download submission request is
undefined" symptom is **not reproducible** against the current code — `add_download`
is registered.

### Telemetry transport
`TelemetryServer` sends a full snapshot (all downloads + chunks) on connect and
then at a fixed cadence (`update_interval`, likely 1s). This is a **snapshot
diff** model: progress is recovered by diffing successive snapshots on the
client, not per-chunk pushes. Frame format: `[4B big-endian length][4B
little-endian type=1][JSON payload]`. `read_snapshot(timeout=0.5)` on the
client. **This must remain separate from the IPC channel** (non-negotiable).

## 2. Terminal ownership map (current)

- **Input reader**: `dashboard.py` main loop (`select`/`os.read` on stdin).
- **Paste handling**: custom bracketed-paste detection in the same loop.
- **Terminal writer**: single Rich `Live` — only real screen writer (good).
- **Cursor / alternate screen / tty modes**: Rich `Live` + a custom raw-mode
  loop in the main loop.
- **Single thread** does input + telemetry polling + IPC + rendering
  sequentially. No true multi-writer contention today, but the *logical*
  separation of responsibilities does not exist, and blocking IPC stalls input
  AND rendering at once.

## 3. Input & rendering execution paths (current)

Main loop (dashboard.py):

```
while not should_exit:
    poll telemetry (read_snapshot, 0.5s)        # periodic
    if now - last_load >= 2.0:                  # every ~2s
        load from telemetry / IPC LIST_DOWNLOADS
    select stdin -> custom parse -> CommandInput
    handle keystrokes, submit commands
    live.update(render())                       # Rich render
    sleep(0.05)
```

- Telemetry: `TelemetryClient.read_snapshot(timeout=0.5)` → snapshot diff into
  shared state. Runs inside the same loop.
- IPC: `AsyncIPCClient.send_request(...)` (blocking) for commands + a periodic
  `LIST_DOWNLOADS`.
- Commands: `CommandParser` dispatches → `AsyncIPCClient.send_request` in the
  main thread (no dedicated executor).
- Rendering: `live.update(render())` builds the full layout every cycle.

## 4. Blocking operations (root causes)

- **Periodic `LIST_DOWNLOADS` (~2s cadence) in the main loop** blocks input and
  rendering together.
- `read_snapshot(timeout=0.5)` telemetry calls in the main loop.
- `send_request(...)` (blocking recv) for every command + initial sync, in the
  main thread.
- Initial sync `read_event(timeout=1.0)` blocks before the loop.
- Custom escape-sequence parsing interleaves with render loop and terminal
  control (`setraw`, 50ms select in `_process_key`).
- **Two readers** on the telemetry socket and IPC from multiple threads with no
  ownership contract → concurrent socket ops.
- Mutable shared `DownloadInfo`/`ChunkInfo` mutated in place.

## 5. Monolith: `dashboard.py`

Contains: `AsyncIPCClient`, `CommandParser`, `CommandHistory`,
`CommandInput`, `CommandInputController`, `CommandExecutor`,
`CommandResult`, `DownloadInfo`, `ChunkInfo`, `Dashboard`.
Single class owns input, command dispatch, IPC, telemetry consumption, and
rendering — violating every "independent component" requirement. This is the
primary target.

## 6. Target architecture

- **Coordinated Terminal UI Layer**: **single** screen owner (Rich `Live` /
  single session), sole control of alt-screen, cursor, tty modes, input.
- **Command Interface**: input collection, line editing, bracketed paste,
  history, completion, parsing, validation, submission, feedback area. Does
  **not** touch the physical terminal.
- **Command Executor**: bounded async queue; submits to IPC; reports results,
  failures, timeouts, service disconnects; preserves command order.
- **Dashboard View**: renders only a **prepared immutable snapshot**; never
  queries SQLite / runs IPC / does network math on the render path.
- **App State**: immutable snapshots, pub/sub, thread-safe; command input state
  kept separate from dashboard state.
- **Telemetry**: dedicated subscriber → app state; IPC + telemetry channels stay
  separate.

### Key non-negotiables (from §2 of the task)
1. One authoritative terminal input owner.
2. One coordinated terminal rendering owner.
3. Independent command processing.
4. Independent dashboard state updates.
5. Independent telemetry consumption.
6. Async communication between components.
7. Explicit lifecycle / shutdown management.

## 7. Input library decision (approved by user)

Add **`prompt_toolkit`** as a runtime dependency (recommended by task; replaces
the fragile custom escape parser). Rationale:
- Correct bracketed paste, history, completion, arrows, Ctrl-A/E, selection,
  large pastes, unicode.
- Safe terminal restoration on normal exit / Ctrl+C / exception / service
  disconnect.
- Avoids "fighting terminal modes" in the main loop.

The coordinated UI layer remains the sole terminal owner: prompt_toolkit drives
input; rendering is driven from the same single session via an update hook
(`Application.update`), so one session controls the terminal end-to-end.

## 8. Migration plan (phased)

1. New modules: `interactive/` package (`__init__.py`,
   `terminal.py`, `command_interface.py`, `command_executor.py`,
   `dashboard_view.py`, `app_state.py`). Preserve `service/`, `downloader.py`,
   `database.py`, `models.py`, `theme.py`, `ipc.py`, `telemetry.py`.
2. Phase 2: coordinated terminal + command interface (input reliability first).
3. Phase 3: command executor + correct IPC integration.
4. Phase 4: dashboard view + snapshot integration.
5. Phase 5: telemetry integration into app state.
6. Phase 6: testing + PTY integration + performance measurements.
7. Phase 7: final audit.

Do **not** add tests by rewriting existing ones — **append**.

## 9. Scope restrictions (reaffirmed)
No download-manager rewrite, no DB rewrite, no background-service rewrite, no
IPC removal, no merging IPC+telemetry, keep `.txt` URL-list, no Textual, no
shortcut-driven interaction, no competing input/render loops, no
unnecessary deps, no deleting tests, no overwriting untracked user files.

## 10. Remaining investigation before Phase 2 (to verify empirically)
- Confirm `Application.update` signature / render pipeline for the single-owner
  wiring (prompt_toolkit has no native Rich integration).
- Confirm terminal restoration API on exception/exit.
- Design PTY-based integration test harness.
