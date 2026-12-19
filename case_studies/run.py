"""Record one case, shrink it, and check that the fixed version does not have the bug.

    python setup.py strawberry_defaults
    ..\\.venv\\Scripts\\python run.py strawberry_defaults

The recording of the affected version comes from a real server. See ../REAL_WORLD_CASE_STUDIES.md.
"""

import subprocess
import sys

from setup import CASES, python_of

GHOSTBUG = [sys.executable, "-m", "ghostbug"]
# How often a real server is tried, and options for GhostBug. The Datasette bug is unstable and needs many replays.
OPTIONS = {"datasette_schema": (["--runs-per-test", "20", "--verify-runs", "100"], "200")}


def main() -> None:
    case = sys.argv[1] if len(sys.argv) == 2 else ""
    if case not in CASES:
        sys.exit(f"usage: run.py CASE, where CASE is one of {', '.join(CASES)}")
    options, replays = OPTIONS.get(case, ([], "20"))
    recording = f"recordings/{case}-affected.jsonl"
    for version in ("affected", "fixed"):
        print(f"\n--- a real server, {version} version", flush=True)
        subprocess.run([str(python_of(case, version)), "record.py", case, version, "40"], check=version == "affected")
    print("\n--- GhostBug, affected version", flush=True)
    subprocess.run([*GHOSTBUG, "minimize", recording, *options])
    print("\n--- the same requests, fixed version", flush=True)
    subprocess.run([*GHOSTBUG, "replay", recording, "--app", f"{case}-fixed", "--runs", replays])
    if case == "strawberry_extensions":  # needs two handlers to interrupt each other, see interleave.py
        for version in ("affected", "fixed"):
            print(f"\n--- the checkpoint experiment, {version} version", flush=True)
            subprocess.run([str(python_of(case, version)), "-m", "ghostbug", "interleave", recording, "--app", f"{case}:create_app"])


if __name__ == "__main__":
    main()
