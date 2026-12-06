"""Exercise the XML transport, WebSockets, SQLite and real Bzip2 together."""

import asyncio
import base64
import bz2
from threading import Event, Thread

import pytest
from werkzeug.serving import make_server

from src import worker
from src.app import create_app
from src.client import ApiClient
from src.db import SQLiteStore

TEST_TIMEOUT = 5
EXPECTED_QUEUE_SIZE = 1
OUTSIDE_SQLITE_RANGE = 1 << 63


@pytest.fixture
def live(tmp_path):
    """Serve the actual HTTP and WebSocket routes on a local socket."""
    database = tmp_path / "jobs.sqlite"
    store = SQLiteStore(database)
    server = make_server("127.0.0.1", 0, create_app(store), threaded=True)
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        yield ApiClient(f"http://127.0.0.1:{server.server_port}"), database
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
        store.close()


def register(api):
    """Create a person with markup in the User-Agent field."""
    return api.person_register(locale="ru-RU", user_agent="integration <>&")


def test_async_client(live, tmp_path, monkeypatch):
    api, database = live
    source = tmp_path / "payload.data"
    payload = bytes(range(256)) * 8
    source.write_bytes(payload)
    person = register(api)["identifier"]
    waiting = Event()
    latest_terminal = SQLiteStore.latest_terminal

    def trace(store, query):
        result = latest_terminal(store, query)
        waiting.set()
        return result

    monkeypatch.setattr(SQLiteStore, "latest_terminal", trace)

    async def scenario():
        task = asyncio.create_task(api.compress_file(person, source))
        assert await asyncio.to_thread(waiting.wait, TEST_TIMEOUT)
        store = SQLiteStore(database)
        try:
            queries = store.browse("query", {})
            assert len(queries) == EXPECTED_QUEUE_SIZE
            query = queries[0]["identifier"]
            assert not task.done()
            assert api.result_browse(query) == []
            await asyncio.to_thread(worker.scan, store, 0, 0.01)
            result = await asyncio.wait_for(task, TEST_TIMEOUT)
            return result, await api.wait_result(query)
        finally:
            store.close()

    result, late_result = asyncio.run(scenario())
    assert result == late_result == api.result_browse(result["query"])[0]
    assert result["failure"] == ""
    assert bz2.decompress(base64.b64decode(result["output"])) == payload


def test_failed_and_missing(live):
    api, database = live
    person = register(api)["identifier"]
    query = api.query_register(person=person, content="invalid!")["identifier"]
    store = SQLiteStore(database)
    try:
        worker.scan(store, 0, 0.01)
    finally:
        store.close()
    with pytest.raises(RuntimeError, match="base64|Base64"):
        asyncio.run(api.wait_result(query))
    with pytest.raises(RuntimeError, match="No query"):
        asyncio.run(api.wait_result(query + 1))
    row = api.result_browse(query)[0]
    assert row["state"] == "failed"
    assert row["output"] == ""


def test_results_survive_restart(live):
    api, database = live
    person = register(api)["identifier"]
    query = api.query_register(person=person, content="", time=0)
    store = SQLiteStore(database)
    try:
        checked = worker.scan(store, 100, 0.01)
    finally:
        store.close()
    restored = SQLiteStore(database)
    try:
        assert restored.pending(checked) == []
        assert worker.scan(restored, checked, 0.01) == checked
        result = restored.latest_terminal(query["identifier"])
        assert bz2.decompress(base64.b64decode(result["output"])) == b""
    finally:
        restored.close()


def test_http_error_over_network(live):
    api, _ = live
    api.headers.pop("Accept")
    with pytest.raises(ValueError, match="HTTP 406"):
        api.person_browse()


def test_query_update_foreign_key(live):
    api, _ = live
    person = register(api)["identifier"]
    query = api.query_register(person=person, content="")
    with pytest.raises(ValueError, match="Related record does not exist"):
        api.query_adjust(query["identifier"], person=person + 1)
    assert api.query_browse(person) == [query]


@pytest.mark.parametrize(
    "time", [OUTSIDE_SQLITE_RANGE, -OUTSIDE_SQLITE_RANGE - 1]
)
def test_time_outside_sqlite_range(live, time):
    api, _ = live
    person = register(api)["identifier"]
    with pytest.raises(ValueError, match="SQLite integer out of range: time"):
        api.query_register(person=person, content="", time=time)
    assert api.query_browse(person) == []
