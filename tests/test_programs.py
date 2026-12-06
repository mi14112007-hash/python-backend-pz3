"""Start the real CLI entry points and verify a two-process job lifecycle."""

import asyncio
import base64
import bz2
import os
import re
import signal
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep

import pytest

from src.client import ApiClient

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("text.txt", "bytes.csv", "data.json")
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


async def verify_examples(port):
    api = ApiClient(f"http://127.0.0.1:{port}")
    person = api.person_register(locale="ru-RU", user_agent="integration")
    for name in SOURCES:
        path = ROOT / "examples" / name
        original = path.read_bytes()
        result = await api.compress_file(person["identifier"], path)
        archive = base64.b64decode(result["output"], validate=True)
        assert bz2.decompress(archive) == original
        print(f"{name}: {len(original)} -> {len(archive)} bytes")


def run_server_check(tmp_path):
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
            asyncio.run(verify_examples(port))
        finally:
            server.send_signal(signal.SIGINT)
            server.wait(timeout=PROCESS_TIMEOUT)
    assert server.returncode == os.EX_OK
    return log_path.read_text(encoding="utf-8")


def test_three_files_through_distinct_processes(tmp_path):
    journal = run_server_check(tmp_path)
    events = re.findall(r"pid=(\d+) query=(\d+) state=(\w+)", journal)
    assert len(events) == len(SOURCES) * STATES_PER_QUERY
    assert len({pid for pid, _, _ in events}) == DISTINCT_PROCESSES
    for query in {identifier for _, identifier, _ in events}:
        states = [
            state for _, identifier, state in events if identifier == query
        ]
        states.remove("queued")
        assert states == ["running", "done"]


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


@pytest.mark.parametrize("database", ["", ":memory:"])
def test_database_must_be_a_file(database):
    result = subprocess.run(
        [sys.executable, "-m", "src.app", "--database", database],
        capture_output=True,
        text=True,
        timeout=PROCESS_TIMEOUT,
    )
    assert result.returncode
    assert "Expected a SQLite database file" in result.stderr
