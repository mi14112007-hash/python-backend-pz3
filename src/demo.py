"""Submit three inputs over HTTP and verify archives received by WebSocket."""

import argparse
import asyncio
import base64
import bz2
from pathlib import Path

from src.app import DEFAULT_PORT
from src.client import ApiClient

SOURCES = ("text.txt", "bytes.csv", "data.json")


async def show_example(api, person, source):
    """Compare restored bytes and save a verified Bzip2 archive."""
    original = source.read_bytes()
    result = await api.compress_file(person, source)
    archive = base64.b64decode(result["output"], validate=True)
    if bz2.decompress(archive) != original:
        raise ValueError(f"{source.name}: restored bytes differ")
    target = Path("results") / f"{source.name}.bz2"
    target.write_bytes(archive)
    print(
        f"Query {result['query']} {result['state']} (WebSocket) | "
        f"{source.name}: {len(original)} -> {len(archive)} bytes | "
        f"round-trip OK | {target}"
    )


async def demonstrate(api):
    """Use one client to submit three tasks concurrently."""
    row = await asyncio.to_thread(
        api.person_register, locale="ru-RU", user_agent="Python demo"
    )
    Path("results").mkdir(exist_ok=True)
    await asyncio.gather(
        *(
            show_example(api, row["identifier"], Path("examples") / name)
            for name in SOURCES
        )
    )


def main():
    """Connect to the local web application."""
    parser = argparse.ArgumentParser(description="Three Bzip2 examples")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    asyncio.run(demonstrate(ApiClient(f"http://127.0.0.1:{args.port}")))


if __name__ == "__main__":
    main()
