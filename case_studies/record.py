"""Run one case with a real server and record it. Started by run.py with the Python of one version.

    python record.py CASE VERSION [ATTEMPTS]

Stops at the first attempt in which the bug shows up. Without ATTEMPTS: one attempt.
"""

import asyncio
import importlib
import socket
import sys
import threading
import time
from pathlib import Path

import httpx
import uvicorn
from ghostbug import Recorder
from ghostbug.failure import expected_failure
from ghostbug.replay import requests_from_events


def attempt(case, path: Path, app: str):
    path.unlink(missing_ok=True)
    recorder = Recorder(path, app=app)
    listening = socket.socket()
    listening.bind(("127.0.0.1", 0))  # any free port
    port = listening.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(case.create_app(recorder), log_level="critical"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listening]})
    thread.start()
    while not server.started and thread.is_alive():
        time.sleep(0.02)

    async def visit():
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=30) as client:
            await case.traffic(client)
    try:
        asyncio.run(visit())
    finally:
        server.should_exit = True
        thread.join()
        listening.close()
    recorder.close()
    requests = requests_from_events(recorder.events())
    return len(requests), expected_failure(requests)


def main():
    name, version, attempts = sys.argv[1], sys.argv[2], int((sys.argv[3:] or ["1"])[0])
    case = importlib.import_module(name)
    path = Path("recordings", f"{name}-{version}.jsonl")
    path.parent.mkdir(exist_ok=True)
    for n in range(1, attempts + 1):
        count, failure = attempt(case, path, f"{name}-{version}")
        if failure:
            print(f"{version}: the bug showed up in attempt {n}, {count} requests: {failure.describe()}")
            return
    print(f"{version}: {attempts} attempt(s) of {count} requests, no bug")


if __name__ == "__main__":
    main()
