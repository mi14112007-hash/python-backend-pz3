"""HTTP client with table_action method names and injectable transport."""

import asyncio
import base64
import json
from http import HTTPStatus
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from websockets.asyncio.client import connect

from src.app import DEFAULT_PORT, HEADERS
from src.xmlio import encode, unpack


def network(method, url, data, headers):
    """Send an HTTP request and return status and response bytes."""
    request = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=10) as reply:
            return reply.status, reply.read()
    except HTTPError as error:
        return error.code, error.read()


WAIT_SECONDS = 40
SOCKET_CLOSE_TIMEOUT = 1.0
SCHEMES = {"http": "ws", "https": "wss"}


class ApiClient:
    """Use the same client in production and model-based tests."""

    def __init__(
        self, url=f"http://127.0.0.1:{DEFAULT_PORT}", transport=network
    ):
        self.url = url.rstrip("/")
        self.transport = transport
        self.headers = {**HEADERS, "Content-Type": "text/xml"}

    def call(self, method, path, values=None, entity=None):
        """Encode parameters and reject HTTP or XML application errors."""
        data = None
        if entity:
            data = encode(entity, values)
        elif values:
            path += "?" + urlencode(values)
        status, body = self.transport(
            method, self.url + path, data, self.headers
        )
        if status != HTTPStatus.OK:
            raise ValueError(f"HTTP {status}: {body.decode('utf-8')}")
        return unpack(body)

    def person_register(self, **values):
        """Create a person."""
        return self.call("POST", "/api/register/person", values, "person")

    def person_browse(self, **values):
        """Find people by field values."""
        return self.call("GET", "/api/browse/person", values)

    def person_adjust(self, identifier, **changes):
        """Change the supplied person fields."""
        return self.call(
            "POST",
            "/api/adjust/person",
            dict(identifier=identifier, **changes),
            "person",
        )

    def query_register(self, **values):
        """Persist a query whose content is Base64."""
        return self.call("POST", "/api/register/query", values, "query")

    def query_browse(self, person, **values):
        """Find queries belonging to a person."""
        return self.call("GET", f"/api/browse/query/{person}", values)

    def query_adjust(self, identifier, **changes):
        """Edit query fields without rerunning a completed task."""
        return self.call(
            "POST",
            "/api/adjust/query",
            dict(identifier=identifier, **changes),
            "query",
        )

    def result_browse(self, query, **values):
        """Read execution state and base64-encoded Bzip2 output."""
        return self.call("GET", f"/api/browse/result/{query}", values)

    def report_browse(self):
        """Read distinct locale/content pairs for the last nine minutes."""
        return self.call("GET", "/api/browse/report")

    def submit_file(self, person, path):
        """Read a local binary file and submit it as an XML-safe string."""
        content = base64.b64encode(Path(path).read_bytes()).decode("ascii")
        return self.query_register(person=person, content=content)

    async def compress_file(self, person, path, *, timeout=WAIT_SECONDS):
        """Submit a file and await its terminal result without blocking."""
        async with asyncio.timeout(timeout):
            query = await asyncio.to_thread(self.submit_file, person, path)
            return await self.wait_result(query["identifier"])

    async def wait_result(self, query):
        """Listen for state changes and return the successful result."""
        parts = urlsplit(self.url)
        path = f"{parts.path}/ws/result/{query}"
        address = parts._replace(scheme=SCHEMES[parts.scheme], path=path)
        async with connect(
            address.geturl(),
            additional_headers=self.headers,
            max_size=None,
            close_timeout=SOCKET_CLOSE_TIMEOUT,
            proxy=None,
        ) as socket:
            result = json.loads(await socket.recv())
            while result["state"] == "queued":
                result = json.loads(await socket.recv())
        if result["state"] != "done":
            raise RuntimeError(result["failure"])
        return result
