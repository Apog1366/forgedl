"""``download --watch`` of a download that fails, end to end (#134).

The real service runs as its own process, with the real downloader and no
retries, and the URL's port has nothing listening on it. The watch's bar of
the download ended with the first 30 characters of its reason, ``Download
failed after 1 attemp``, and never showed why; it ends with the whole reason,
as ``info`` shows it.
"""

from __future__ import annotations

import os
import socket
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

import forgedl.cli as cli
from forgedl import api


@pytest.fixture
def service():
    """The service, with no retries: its config is written before it
    starts."""
    config = Path(os.environ["XDG_CONFIG_HOME"]) / "forgedl" / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text("retry_attempts = 0\n")
    api.start_service(timeout=15)
    return api.ServiceAPI()


def _closed_port() -> int:
    """A local port nothing listens on."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_watch_ends_a_failed_download_with_its_whole_reason(
    service, tmp_path, monkeypatch
):
    monkeypatch.setattr(cli, "console", Console(width=200, color_system=None))
    port = _closed_port()
    reason = (
        "Download failed after 1 attempt: "
        f"Cannot connect to host 127.0.0.1:{port}: Connection refused"
    )

    watched = CliRunner().invoke(
        cli.app,
        ["download", "-w", f"http://127.0.0.1:{port}/x.bin",
         "-o", str(tmp_path / "x.bin")],
    )

    assert watched.exit_code == 0, watched.output
    assert f"ID 1: FAILED: {reason} " in watched.output, watched.output
    assert service.info(1).error == reason
