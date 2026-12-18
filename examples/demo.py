"""One-command demo: record a ghost bug in each demo app, then open the GhostBug dashboard.

    python -m examples.demo            (or double-click run-demo.bat)

1. Runs the demo shop in-process and sends it busy traffic from seven
   shoppers. One of them, ravi, hits the race: a slow "remove" is overtaken
   by a "coupon", and ravi's checkout crashes. Everything is recorded to
   recordings/shop.jsonl.
2. Does the same for the cinema: priya and karan race for one seat. Recorded to
   recordings/tickets.jsonl.
3. Starts the dashboard on http://127.0.0.1:8001 and opens it in the browser.

Options: --no-record (just open the dashboard), --no-browser, --port N.
"""

from __future__ import annotations

import argparse
import socket
import sys
import tempfile
import threading
import warnings
import webbrowser
from pathlib import Path

sys.stdout.reconfigure(line_buffering=True)  # show progress lines immediately
warnings.filterwarnings("ignore", message=".*deprecated.*")
warnings.filterwarnings("ignore", category=DeprecationWarning)  # keep the demo window clean

from fastapi.testclient import TestClient  # noqa: E402

from examples import busy_client, shop_app, ticket_app, ticket_client  # noqa: E402
from ghostbug import Recorder  # noqa: E402
from ghostbug.cli import main as ghostbug  # noqa: E402

RECORDING = "recordings/shop.jsonl"
APP = "examples.shop_app:replay_app"
RESET = "examples.shop_app:carts.clear"
TICKETS_RECORDING = "recordings/tickets.jsonl"
TICKETS_APP = "examples.ticket_app:replay_app"


def record() -> bool:
    """Record busy traffic until the race happens (it almost always does first time)."""
    for attempt in range(1, 4):
        shop_app.carts.clear()
        shop_app.INVENTORY_LATENCY = 0.3  # the slow inventory service that makes the race possible
        with Recorder(RECORDING) as rec:
            client = TestClient(shop_app.create_app(rec), raise_server_exceptions=False)
            status = busy_client.drive(client)
        shop_app.carts.clear()
        if status == 500:
            return True
        print(f"  attempt {attempt}: the race did not happen this time, trying again…")
    return False


def record_tickets() -> bool:
    """Record the cinema's race: priya and karan want the same seat."""
    for attempt in range(1, 4):
        ticket_app.PAYMENT_LATENCY = 0.3  # the slow payment that makes the race possible
        with tempfile.TemporaryDirectory(prefix="ghostbug-") as folder, Recorder(TICKETS_RECORDING) as rec:
            app = ticket_app.create_app(rec, db_path=Path(folder) / "tickets.db")
            status = ticket_client.drive(TestClient(app, raise_server_exceptions=False))
            app.state.database.close()
        if status == 500:
            return True
        print(f"  attempt {attempt}: the race did not happen this time, trying again…")
    return False


def port_in_use(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m examples.demo")
    parser.add_argument("--no-record", action="store_true", help="skip recording; just open the dashboard")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}"

    print()
    print("  GhostBug demo")
    print("  -------------")
    if not args.no_record:
        print("  [1/3] Running the cinema: two people want the same seat (takes a few seconds)…")
        if not record_tickets():
            print("  Could not trigger the bug. Please run the demo again.")
            return 1
        print(f"        Done: karan's booking crashed, recorded to {TICKETS_RECORDING}")
        # The shop goes last, so it is "the latest crash" on the home page.
        print("  [2/3] Running the demo shop with 7 shoppers (takes a few seconds)…")
        if not record():
            print("  Could not trigger the bug. Please run the demo again.")
            return 1
        print(f"        Done: ravi's checkout crashed, and every request was recorded to {RECORDING}")

    if port_in_use(args.port):
        print(f"  [3/3] The dashboard is already running at {url} (opening it). Press Refresh there to see the new recording.")
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    print(f"  [3/3] Starting the dashboard at {url}")
    print("        In the browser, press  > Start the investigation")
    print("        Keep this window open while you use it. Press Ctrl+C here to stop.")
    print()
    if not args.no_browser:
        threading.Timer(1.5, webbrowser.open, [url]).start()
    try:
        return ghostbug(["dashboard", "--app", APP, "--reset", RESET, "--app-for", "tickets*.jsonl", TICKETS_APP,
                         "--lab", "examples.lab", "--port", str(args.port)])
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
