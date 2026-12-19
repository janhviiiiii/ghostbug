"""Case 1: Strawberry GraphQL, list defaults shared between requests.

    https://github.com/strawberry-graphql/strawberry/pull/4660     affected 0.330.0, fixed 0.330.1

The bug is in the released package. This app only uses it, in the way shown in the release notes:
an input has a default list, and the resolver adds to the list it was given.
"""

import asyncio

import strawberry
from fastapi import FastAPI
from ghostbug import Recorder
from ghostbug.integrations.fastapi import GhostBugMiddleware
from strawberry.fastapi import GraphQLRouter

TAGS = ["public"]


@strawberry.input
class Filter:
    tags: list[str] = strawberry.field(default_factory=lambda: list(TAGS))


@strawberry.type
class Result:
    viewer: str
    tags: list[str]


@strawberry.type
class Query:
    @strawberry.field
    def search(self, viewer: str, filter: Filter) -> Result:
        """Everybody may see public things and their own."""
        filter.tags.append(viewer)
        return Result(viewer=viewer, tags=filter.tags)


def only_own_tags(answer):
    if answer.path == "/graphql" and answer.status == 200:
        result = (answer.json().get("data") or {}).get("search")
        if result and "books" not in result["tags"] and result["tags"] != [*TAGS, result["viewer"]]:
            return f"the search of {result['viewer']} also used the tags of somebody else"


def create_app(recorder=None):
    app = FastAPI()
    app.include_router(GraphQLRouter(strawberry.Schema(Query)), prefix="/graphql")

    @app.get("/health")
    async def health():
        return "ok"

    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder(), checks=[only_own_tags])
    return app


async def traffic(client):
    def search(viewer, filter=""):
        query = "query($viewer: String!) { search(viewer: $viewer, filter: {%s}) { viewer tags } }" % filter
        return client.post("/graphql", json={"query": query, "variables": {"viewer": viewer}})

    books = 'tags: ["books"]'  # with a list of its own, a search is not affected
    await client.get("/health")
    await asyncio.gather(search("asha", books), search("ravi", books), client.get("/health"))
    await asyncio.gather(search("meera"), search("john", books), client.get("/health"))
    await asyncio.gather(search("asha"), search("ravi", books))
