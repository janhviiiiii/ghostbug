"""Case 4: Datasette builds its own tables twice when two requests arrive at once.

    https://github.com/simonw/datasette/issues/1231
    https://github.com/simonw/datasette/pull/1397    affected dd5ee8e, fixed c00f29a (version 0.58)

The first requests after a start all begin to fill an internal database. The requests interrupt
each other inside Datasette, where there is no checkpoint, and Datasette is not changed here.
"""

import asyncio
import os
import sqlite3
import tempfile

from datasette.app import Datasette
from ghostbug import Recorder
from ghostbug.integrations.fastapi import GhostBugMiddleware


def create_app(recorder=None):
    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    path = os.path.join(folder.name, "data.db")
    db = sqlite3.connect(path)
    for i in range(20):
        db.execute(f"create table docs{i} (id integer primary key, title text)")
    db.commit()
    db.close()
    app = GhostBugMiddleware(Datasette([path]).app(), recorder=recorder or Recorder())
    app.folder = folder  # lives as long as the app
    return app


async def traffic(client):
    await asyncio.gather(*(client.get(p) for p in ("/", "/data.json", "/data/docs1.json", "/data/docs2.json") * 3))
