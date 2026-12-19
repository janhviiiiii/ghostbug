"""``ghostbug.toml``: how to replay an app that lives in its own project.

.. code-block:: toml

    [app.library]
    factory = "library.main:create_app"      # builds the app
    reset   = "library.testing:reset_db"     # optional: run before each replay
    version = "git"                          # optional: "git" or any text
    python  = ".venv/Scripts/python.exe"     # optional: the app's own environment
    path    = "."                            # optional: its folder, seen from this file
    recordings = ["library*.jsonl"]          # optional: for recordings that do not name their app

    [app.library.replay]
    test_environment = "SQLite file in the temp folder"   # required, see below
    environment      = { DATABASE = "replay.db" }         # variables for the replayed app
    pass_environment = ["LANG"]                           # variables to hand over from this shell
    credentials      = { Authorization = "env:LIBRARY_TEST_TOKEN", password = "synthetic" }
    timeout_seconds  = 10
    fresh_process    = false                 # true: a new process for every replay (slow, forgets everything)

**Replay runs recorded writes again.** Against a real database or payment service that would
be a disaster, so GhostBug refuses to replay an app until ``test_environment`` says in words
what is used instead. The app also does not inherit this shell's variables, so a production
``DATABASE_URL`` that happens to be set cannot reach it.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

DEFAULT_FILE = "ghostbug.toml"

_APP_KEYS = {"factory": str, "reset": str, "version": str, "python": str, "path": str, "recordings": list, "replay": dict}
_REPLAY_KEYS = {"test_environment": str, "environment": dict, "pass_environment": list, "credentials": dict,
                "timeout_seconds": (int, float), "fresh_process": bool}

# What any program needs to start. Nothing else of this shell reaches the app.
_SYSTEM = ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL")


class ConfigError(Exception):
    """ghostbug.toml cannot be used as it is."""


@dataclass(frozen=True)
class AppConfig:
    name: str
    factory: str
    path: Path
    python: Path
    reset: str | None = None
    version: str | None = None
    recordings: tuple[str, ...] = ()
    test_environment: str = ""
    environment: dict[str, str] = field(default_factory=dict, repr=False)
    pass_environment: tuple[str, ...] = ()
    credentials: dict[str, str] = field(default_factory=dict, repr=False)
    timeout: float | None = None
    fresh_process: bool = False

    def current_version(self) -> str | None:
        return app_version(self.version, self.path)

    def for_test(self) -> dict[str, Any]:
        """What a generated regression test needs to build this app (see ghostbug.testing)."""
        return {"app_target": self.factory, "reset_target": self.reset, "environment": self.environment,
                "credentials": self.credentials, "test_environment": self.test_environment}

    def require_test_environment(self) -> None:
        if not self.test_environment.strip():
            raise ConfigError(
                f"replaying {self.name} runs its recorded writes again. Say in ghostbug.toml what they go to instead of "
                f"real data:\n\n  [app.{self.name}.replay]\n  test_environment = \"for example: SQLite in memory\"\n"
            )

    def child_environment(self) -> dict[str, str]:
        passed = {*_SYSTEM, *(k.upper() for k in self.pass_environment)}
        kept = {k: v for k, v in os.environ.items() if k.upper() in passed}
        return {**kept, **{k: read_secret(v, f"app {self.name}") for k, v in self.environment.items()}}

    def secrets(self) -> dict[str, str]:
        return {k: read_secret(v, f"app {self.name}") for k, v in self.credentials.items()}


def read_secret(value: str, who: str) -> str:
    """"env:NAME" stands for the variable NAME, so that no secret has to be written in the file."""
    if not value.startswith("env:"):
        return value
    name = value[4:]
    if name not in os.environ:
        raise ConfigError(f"{who} needs the environment variable {name}, which is not set")
    return os.environ[name]


def app_version(spec: str | None, folder: Path | str = ".") -> str | None:
    """"git" becomes the commit, plus a mark of the uncommitted changes: ``181b0eb+3fa9c1``."""
    if spec != "git":
        return spec
    try:
        def git(*args: str) -> bytes:
            return subprocess.run(["git", *args], cwd=folder, capture_output=True, check=True, timeout=10).stdout
        commit = git("rev-parse", "--short", "HEAD").decode().strip()
        changes = git("diff", "HEAD", "--", ".")
        return commit + (f"+{hashlib.sha1(changes).hexdigest()[:6]}" if changes else "")
    except (OSError, subprocess.SubprocessError):
        return None


def _checked(table: Any, allowed: dict[str, Any], where: str) -> dict[str, Any]:
    if not isinstance(table, dict):
        raise ConfigError(f"[{where}] must be a table")
    for key, value in table.items():
        if key not in allowed:
            raise ConfigError(f"[{where}] has no setting {key!r}. It knows: {', '.join(allowed)}")
        if not isinstance(value, allowed[key]) or (isinstance(value, bool) and allowed[key] is not bool):
            raise ConfigError(f"[{where}] {key} has the wrong type: {value!r}")
        inner = value.values() if isinstance(value, dict) and key != "replay" else value if isinstance(value, list) else ()
        if not all(isinstance(v, str) for v in inner):
            raise ConfigError(f"[{where}] {key}: every value must be text in quotes")
    return table


def load_config(file: str | Path = DEFAULT_FILE) -> dict[str, AppConfig]:
    """The apps described in a ghostbug.toml, by name."""
    file = Path(file)
    try:
        data = tomllib.loads(file.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read {file}: {exc.strerror}") from exc
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{file} is not valid TOML: {exc}") from exc
    if set(data) != {"app"} or not isinstance(data["app"], dict):
        raise ConfigError(f"{file} must describe apps in tables called [app.NAME], and nothing else")
    apps = {}
    for name, table in data["app"].items():
        where = f"app.{name}"
        table = _checked(table, _APP_KEYS, where)
        replay = _checked(table.get("replay", {}), _REPLAY_KEYS, f"{where}.replay")
        if ":" not in table.get("factory", ""):
            raise ConfigError(f'[{where}] needs factory = "package.module:function" that builds the app')
        path = (file.parent / table.get("path", ".")).resolve()
        python = table.get("python")
        apps[name] = AppConfig(
            name=name,
            factory=table["factory"],
            reset=table.get("reset"),
            version=table.get("version"),
            path=path,
            # Not resolve(): in a virtual environment python may be a link, and following it leaves the environment.
            python=path / python if python else Path(sys.executable),
            recordings=tuple(table.get("recordings", ())),
            test_environment=replay.get("test_environment", ""),
            environment=replay.get("environment", {}),
            pass_environment=tuple(replay.get("pass_environment", ())),
            credentials=replay.get("credentials", {}),
            timeout=replay.get("timeout_seconds"),
            fresh_process=replay.get("fresh_process", False),
        )
    return apps
