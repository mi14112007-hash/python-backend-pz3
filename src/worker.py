"""Read unfinished queries and execute the existing Bzip2 CLI."""

import base64
import os
import signal
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep, time

from src.db import SQLiteStore

CLI_PATH = Path(__file__).with_name("compress.py")
TIMEOUT_SECONDS = 30
MILLISECONDS = 1000


def journal(event, identifier):
    """Write a task lifecycle event to stdout immediately."""
    print(f"pid={os.getpid()} query={identifier} state={event}", flush=True)


def compress(content):
    """Pass the original bytes in a temporary file and read CLI stdout."""
    with TemporaryDirectory() as folder:
        source = Path(folder) / "input"
        source.write_bytes(base64.b64decode(content, validate=True))
        process = subprocess.run(
            [sys.executable, str(CLI_PATH), str(source)],
            capture_output=True,
            timeout=TIMEOUT_SECONDS,
            check=True,
        )
        return base64.b64encode(process.stdout).decode("ascii")


def execute(store, query):
    """Compress one query and persist one terminal result."""
    identifier = query["identifier"]
    started = monotonic()
    journal("running", identifier)
    try:
        output = compress(query["content"])
        values = dict(state="done", output=output, failure="")
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        values = dict(state="failed", output="", failure=str(error))
    values.update(
        query=identifier,
        time=int(time()),
        duration=int((monotonic() - started) * MILLISECONDS),
    )
    store.add("result", values)
    journal(values["state"], identifier)


def scan(store, checked, interval):
    """Process a database snapshot or sleep when the queue is empty."""
    queries = store.pending(checked)
    if not queries:
        sleep(interval)
        return checked
    started = time()
    for query in queries:
        execute(store, query)
    return started


def run(database, interval):
    """Own a separate SQLite connection for the worker process."""
    store = SQLiteStore(database)
    try:
        checked = 0.0
        while True:
            checked = scan(store, checked, interval)
    finally:
        store.close()


def stop(_number, _frame):
    """Stop the worker and let its database cleanup complete."""
    raise SystemExit


def main():
    """Read arguments passed by the server and handle shutdown signals."""
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    run(sys.argv[1], float(sys.argv[2]))


if __name__ == "__main__":
    main()
