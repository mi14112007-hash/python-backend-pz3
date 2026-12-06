"""Start the real CLI entry points and verify a two-process job lifecycle."""

import asyncio
import base64
import bz2
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.compress import examples
from src.demo import SOURCES, show_example

ROOT = Path(__file__).resolve().parents[1]
PROCESS_TIMEOUT = 15
STATES_PER_QUERY = 3
DISTINCT_PROCESSES = 2


def await_port(server, log_path):
    deadline = monotonic() + PROCESS_TIMEOUT
    while server.poll() is None and monotonic() < deadline:
        progress = log_path.read_text(encoding="utf-8")
        match = re.search(r"Running on http://127\.0\.0\.1:(\d+)", progress)
        if match:
            return match.group(1)
        sleep(0.02)
    raise RuntimeError(log_path.read_text(encoding="utf-8"))


def run_demo(tmp_path):
    log_path = tmp_path / "server.log"
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    command = [
        sys.executable,
        "-m",
        "src.app",
        "--port",
        "0",
        "--interval",
        "0.1",
    ]
    with (
        log_path.open("w") as log,
        subprocess.Popen(
            command,
            cwd=tmp_path,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        ) as server,
    ):
        try:
            port = await_port(server, log_path)
            demo = subprocess.run(
                [sys.executable, "-m", "src.demo", "--port", port],
                cwd=tmp_path,
                env=env,
                capture_output=True,
                text=True,
                timeout=PROCESS_TIMEOUT,
                check=True,
            )
        finally:
            server.send_signal(signal.SIGINT)
            server.wait(timeout=PROCESS_TIMEOUT)
    assert server.returncode == 0
    return demo.stdout, log_path.read_text(encoding="utf-8")


def test_demo_through_distinct_processes(tmp_path):
    shutil.copytree(ROOT / "examples", tmp_path / "examples")
    demo, journal = run_demo(tmp_path)
    assert demo.count("round-trip OK") == len(SOURCES)
    for name in SOURCES:
        restored = bz2.decompress(
            (tmp_path / "results" / f"{name}.bz2").read_bytes()
        )
        assert restored == (tmp_path / "examples" / name).read_bytes()
    events = re.findall(r"pid=(\d+) query=(\d+) state=(\w+)", journal)
    assert len(events) == len(SOURCES) * STATES_PER_QUERY
    assert len({pid for pid, _, _ in events}) == DISTINCT_PROCESSES
    for _, query, state in events:
        if state == "queued":
            assert [s for _, q, s in events if q == query] == [
                "queued",
                "running",
                "done",
            ]


@pytest.mark.parametrize("interval", ["0", "nan"])
def test_invalid_interval(interval):
    result = subprocess.run(
        [sys.executable, "-m", "src.app", "--interval", interval],
        capture_output=True,
        text=True,
        timeout=PROCESS_TIMEOUT,
    )
    assert result.returncode
    assert "Expected a finite positive interval" in result.stderr


def test_cli_examples(tmp_path, monkeypatch):
    shutil.copytree(ROOT / "examples", tmp_path / "examples")
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    monkeypatch.chdir(tmp_path)
    examples()
    assert len(list((tmp_path / "results").glob("*.bz2"))) == len(
        list((ROOT / "examples").iterdir())
    )


def test_demo_rejects_mismatched_bytes(tmp_path):
    path = tmp_path / "source.txt"
    path.write_bytes(b"original")
    archive = base64.b64encode(bz2.compress(b"another file"))
    api = SimpleNamespace(
        compress_file=AsyncMock(return_value={"output": archive})
    )
    with pytest.raises(ValueError, match="restored bytes differ"):
        asyncio.run(show_example(api, 1, path))
