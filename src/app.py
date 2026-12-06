"""Asynchronous Bzip2 jobs, XML HTTP handlers and Flask server."""

import argparse
import json
import subprocess
import sys
from http import HTTPStatus
from math import isfinite
from time import time
from xml.etree.ElementTree import ParseError

from flask import Flask, Response, request
from flask_sock import Sock

from src.db import SCHEMAS, SQLiteStore
from src.worker import journal
from src.xmlio import decode, encode

DEFAULT_PORT = 5006
DEFAULT_INTERVAL = 1.0
FILTER_VALUE_COUNT = 1
MIN_INTERVAL = 0.0
STATUS_INTERVAL = 0.1
SOCKET_CLOSE_WAIT = 2.0

HEADERS = {"Accept": "text/xml", "Accept-Language": "ru-RU"}


def response(tag, data, status=200):
    """Return UTF-8 XML, including application-level errors."""
    return Response(
        encode(tag, data),
        status=status,
        content_type="text/xml; charset=utf-8",
    )


def create_app(store, clock=time):
    """Assemble XML endpoints around the SQLite data layer."""
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
    app.extensions["store"] = store
    app.before_request(check_headers)
    app.register_error_handler(ValueError, application_error)
    app.register_error_handler(ParseError, application_error)
    register_people(app, store, clock)
    register_queries(app, store, clock)
    register_results(app, store, clock)
    register_socket(app, store)
    return app


def check_headers():
    """Check required header values in the order of the assignment."""
    for name, value in HEADERS.items():
        if request.headers.get(name) != value:
            return response(
                "error",
                {"message": f"Required: {name}"},
                HTTPStatus.NOT_ACCEPTABLE,
            )
    return None


def application_error(error):
    """Keep status 200 when headers are valid, per the specification."""
    return response("error", {"message": str(error)})


def filters(entity, fixed=None):
    """Convert query-string filters using the entity field types."""
    values = {}
    for key in request.args:
        if (
            key not in SCHEMAS[entity]
            or len(request.args.getlist(key)) != FILTER_VALUE_COUNT
        ):
            raise ValueError("Unknown or repeated search field")
        values[key] = SCHEMAS[entity][key](request.args[key])
    if fixed:
        values.update(fixed)
    return values


def register_people(app, store, clock):
    """Bind all handlers without runtime route construction."""

    @app.post("/api/register/person")
    def person_register():
        values = decode(request.data, "person")
        values.setdefault("time", int(clock()))
        return response("person", store.add("person", values))

    @app.get("/api/browse/person")
    def person_browse():
        return response("people", store.browse("person", filters("person")))

    @app.post("/api/adjust/person")
    def person_adjust():
        return adjust(store, "person")


def register_queries(app, store, clock):
    """Register creation, lookup and modification of queries."""

    @app.post("/api/register/query")
    def query_register():
        values = decode(request.data, "query")
        values.setdefault("time", int(clock()))
        query = store.add("query", values)
        journal("queued", query["identifier"])
        return response("query", query)

    @app.get("/api/browse/query/<int:person>")
    def query_browse(person):
        return response(
            "queries",
            store.browse("query", filters("query", {"person": person})),
        )

    @app.post("/api/adjust/query")
    def query_adjust():
        return adjust(store, "query")


def register_results(app, store, clock):
    """Register result lookup and the relational report."""

    @app.get("/api/browse/result/<int:query>")
    def result_browse(query):
        return response(
            "results",
            store.browse("result", filters("result", {"query": query})),
        )

    @app.get("/api/browse/report")
    def report_browse():
        return response("report", store.report(int(clock())))


def register_socket(app, store):
    """Send queued and terminal states over one WebSocket subscription."""
    socket_api = Sock(app)

    @socket_api.route("/ws/result/<int:query>")
    def result_updates(socket, query):
        result = await_result(socket, store, query)
        socket.send(json.dumps(result))
        socket.receive(timeout=SOCKET_CLOSE_WAIT)


def await_result(socket, store, query):
    """Wait for a final record while allowing the observer to disconnect."""
    if not store.browse("query", {"identifier": query}):
        return dict(state="missing", failure="No query")
    result = store.latest_terminal(query)
    if result is None:
        socket.send(json.dumps(dict(state="queued", query=query)))
    while result is None:
        socket.receive(timeout=STATUS_INTERVAL)
        result = store.latest_terminal(query)
    return result


def adjust(store, entity):
    """Extract the immutable identifier from the XML update."""
    values = decode(request.data, entity)
    if "identifier" not in values:
        raise ValueError("Identifier is required")
    identifier = values.pop("identifier")
    return response(entity, store.adjust(entity, identifier, values))


def positive_interval(value):
    """Parse a finite, positive worker interval in seconds."""
    interval = float(value)
    if not isfinite(interval) or interval <= MIN_INTERVAL:
        raise argparse.ArgumentTypeError("Expected a finite positive interval")
    return interval


def database_path(value):
    """Require a database file shared by both processes."""
    if value in ("", ":memory:"):
        raise argparse.ArgumentTypeError("Expected a SQLite database file")
    return value


def main():
    """Start the HTTP server and supervise a separate worker process."""
    parser = argparse.ArgumentParser(description="Bzip2 HTTP API")
    parser.add_argument(
        "--database", type=database_path, default="data.sqlite"
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--interval",
        type=positive_interval,
        default=DEFAULT_INTERVAL,
        metavar="N",
    )
    args = parser.parse_args()
    store = SQLiteStore(args.database)
    try:
        serve(create_app(store), args)
    finally:
        store.close()


def serve(app, args):
    """Reap the worker on normal shutdown and on server startup failures."""
    with subprocess.Popen(
        [sys.executable, "-m", "src.worker", args.database, str(args.interval)]
    ) as worker:
        try:
            app.run(host="127.0.0.1", port=args.port, use_reloader=False)
        finally:
            worker.terminate()


if __name__ == "__main__":
    main()
