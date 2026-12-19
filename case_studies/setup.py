"""Make one Python environment for each case and version, in .envs (about 100 MB each is normal).

    python setup.py [CASE ...]        needs the internet: PyPI and GitHub
"""

import subprocess
import sys
import venv
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATASETTE = "datasette @ git+https://github.com/simonw/datasette@"
SERVER = ["uvicorn", "httpx", "fastapi"]
# Helper packages of that time. With today's versions the old releases do not even start.
IN_2021 = ["uvicorn", "httpx<0.28", "setuptools<80", "asgiref<3.5", "click<8.1", "click-default-group", "Jinja2<3.1", "markupsafe<2.1",
           "hupper", "pint<0.18", "pluggy<1", "aiofiles<0.8", "janus<0.7", "asgi-csrf", "mergedeep", "itsdangerous<2.1", "python-baseconv",
           "PyYAML"]  # Datasette 0.58 asks for PyYAML 5, which cannot be built for Python 3.12, so it is installed without its requirements

# case: packages that do not matter for the bug, then the affected and the fixed version
CASES = {
    "strawberry_defaults": (SERVER, ["strawberry-graphql==0.330.0"], ["strawberry-graphql==0.330.1"]),
    "datasette_schema": (SERVER, [DATASETTE + "0c9c59f5b34183d59202d7c2046e59674a1e2f31"], [DATASETTE + "7c26c6a0587f0d93c2d4f2d3bd18a75b0332d41a"]),
    "strawberry_extensions": ([*SERVER, "graphql-core<3.3"], ["strawberry-graphql==0.298.0"], ["strawberry-graphql==0.298.1"]),
    "datasette_refresh": (IN_2021, ["--no-deps", DATASETTE + "dd5ee8e66882c94343cd3f71920878c6cfd0da41"],
                          ["--no-deps", DATASETTE + "c00f29affcafce8314366852ba1a0f5a7dd25690"]),
}


def python_of(case: str, version: str) -> Path:
    folder = HERE / ".envs" / f"{case}-{version}"
    return folder / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def main() -> None:
    for case in sys.argv[1:] or CASES:
        helpers, *versions = CASES[case]
        for version, packages in zip(("affected", "fixed"), versions):
            python = python_of(case, version)
            print(f"{case}, {version}: {packages[-1]}", flush=True)
            venv.create(python.parents[1], with_pip=True)
            pip = [str(python), "-m", "pip", "install", "-q", "--disable-pip-version-check"]
            subprocess.run([*pip, *helpers, "-e", str(HERE.parent)], check=True)
            subprocess.run([*pip, *packages], check=True)


if __name__ == "__main__":
    main()
