"""Case 2: Datasette forgets that a new table points to another one.

    https://github.com/simonw/datasette/issues/2356  (first seen as a flaky test; also issue 1919)
    https://github.com/simonw/datasette/pull/3103    affected 0c9c59f, fixed 7c26c6a

This is Datasette itself on a small database file; no plugin, no change. A column that points to a
document should be shown with the title of the document. Sometimes only the number is shown, and it
stays that way. It depends on what each of Datasette's reading threads did before, so the same
requests in the same order do not always fail.
"""

import asyncio
import os
import sqlite3
import tempfile

from datasette.app import Datasette
from ghostbug import Recorder
from ghostbug.integrations.fastapi import GhostBugMiddleware

EVERYBODY = {"permissions": {"create-table": True, "insert-row": True}}


def title_is_shown(answer):
    if answer.path == "/data/notes.json" and answer.status == 200:
        rows = answer.json()["rows"]
        if rows and not isinstance(rows[0]["doc_id"], dict):
            return "the title of the document is missing"


def create_app(recorder=None):
    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    path = os.path.join(folder.name, "data.db")
    db = sqlite3.connect(path)
    db.execute("create table docs (id integer primary key, title text)")
    db.execute("insert into docs values (1, 'Guide')")
    db.commit()
    db.close()
    threads = int(os.environ.get("CASE_THREADS", "3"))  # 3 is Datasette's default
    datasette = Datasette([path], config=EVERYBODY, settings={"num_sql_threads": threads})
    app = datasette.app()

    async def with_folder(scope, receive, send):
        try:
            await app(scope, receive, send)
        finally:
            if scope["type"] == "lifespan":
                folder.cleanup()

    return GhostBugMiddleware(with_folder, recorder=recorder or Recorder(), checks=[title_is_shown])


async def traffic(client):
    async def read(path, times):
        for _ in range(times):
            await client.get(path)

    await asyncio.gather(read("/data/docs", 4), read("/data.json", 3), read("/data/docs/1.json", 4))
    columns = [{"name": "id", "type": "integer"}, {"name": "doc_id", "type": "integer", "fk_table": "docs"}]
    await client.post("/data/-/create", json={"table": "notes", "pk": "id", "columns": columns})
    await client.post("/data/notes/-/insert", json={"rows": [{"id": 1, "doc_id": 1}]})
    await asyncio.gather(read("/data/notes.json?_labels=on", 2), read("/data/docs.json", 2))
