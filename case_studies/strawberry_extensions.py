"""Case 3: Strawberry GraphQL, one extension object used by several requests at once.

    https://github.com/strawberry-graphql/strawberry/pull/4256     affected 0.298.0, fixed 0.298.1

Here the two requests must interrupt each other *inside* their handlers, so replaying whole requests
one after another cannot show it. The resolver, which belongs to this app, waits for something and
marks that place with a checkpoint. Strawberry itself is not changed.
"""

import asyncio

import strawberry
from fastapi import FastAPI
from ghostbug import Recorder, checkpoint
from ghostbug.integrations.fastapi import GhostBugMiddleware
from strawberry.extensions import SchemaExtension
from strawberry.fastapi import GraphQLRouter

SLOW = 0.0  # seconds; set while recording


class WhoAsked(SchemaExtension):
    """Adds the caller's name to the answer, taken from the query the extension belongs to."""

    def get_results(self):
        return {"asked_by": (self.execution_context.variables or {}).get("viewer")}


@strawberry.type
class Query:
    @strawberry.field
    async def hello(self, viewer: str) -> str:
        await checkpoint("before the slow part")
        await asyncio.sleep(SLOW)
        return viewer


def same_person(answer):
    if answer.path == "/graphql" and answer.status == 200:
        body = answer.json()
        if body.get("data") and body["data"]["hello"] != body["extensions"]["asked_by"]:
            return f"the answer for {body['data']['hello']} carries another person's name"


def create_app(recorder=None):
    app = FastAPI()
    schema = strawberry.Schema(Query, extensions=[WhoAsked])
    app.include_router(GraphQLRouter(schema), prefix="/graphql")
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder(), checks=[same_person])
    return app


async def traffic(client):
    global SLOW
    SLOW = 0.1

    def hello(viewer):
        query = "query($viewer: String!) { hello(viewer: $viewer) }"
        return client.post("/graphql", json={"query": query, "variables": {"viewer": viewer}})

    async def later(seconds, request):
        await asyncio.sleep(seconds)
        await request

    await hello("asha")
    await asyncio.gather(hello("meera"), later(0.03, hello("ravi")))
    await hello("john")
