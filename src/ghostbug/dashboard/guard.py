"""Who may use the dashboard.

The dashboard can read recordings, delete them and run the app, and it has no accounts.
Listening only on this computer is not enough protection: any web page open in the same
browser can send requests to 127.0.0.1. Two checks stop that:

* **Origin.** A browser says which page a request comes from. Only the dashboard's own
  page may send requests.
* **Host.** In a DNS-rebinding attack a foreign page pretends to *be* the dashboard by
  pointing its own name at 127.0.0.1. The name is then still in the ``Host`` header, so
  only the names of this computer are accepted.

To open the dashboard to other computers a token is required. The first visit brings it
in the link (``/?token=...``); it then moves to a cookie. With a token any host name is
fine, because a foreign page does not have the cookie.
"""

from __future__ import annotations

import hmac
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from fastapi.responses import JSONResponse, RedirectResponse
from starlette.requests import HTTPConnection

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
COOKIE = "ghostbug_token"
MIN_TOKEN = 16


class Guard:
    def __init__(self, app: Any, token: str | None = None):
        self.app = app
        self.token = token

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        answer = self._refuse(HTTPConnection(scope)) if scope["type"] == "http" else None
        await (answer or self.app)(scope, receive, send)

    def _refuse(self, request: HTTPConnection) -> Any:
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if origin is not None and urlsplit(origin).netloc.lower() != host.lower():
            return JSONResponse({"detail": "requests from other web pages are refused"}, 403)
        if self.token is None:
            try:
                name = urlsplit(f"//{host}").hostname
            except ValueError:
                name = None
            if name not in LOCAL_HOSTS:
                return JSONResponse({"detail": f"unknown host {host!r}: open the dashboard as http://127.0.0.1"}, 403)
            return None

        query = parse_qsl(request.scope["query_string"].decode("latin-1"), keep_blank_values=True)
        from_link = dict(query).get("token", "")
        if _is_page(request.scope) and self._is_token(from_link):
            # Move the token out of the address bar, the history and later links.
            rest = urlencode([(k, v) for k, v in query if k != "token"])
            answer = RedirectResponse("/" + request.scope["path"].lstrip("/") + (f"?{rest}" if rest else ""), 303)
            answer.set_cookie(COOKIE, self.token, httponly=True, samesite="lax")
            return answer
        scheme, _, sent = request.headers.get("authorization", "").partition(" ")
        if self._is_token(request.cookies.get(COOKIE, "")) or (scheme.lower() == "bearer" and self._is_token(sent)):
            return None
        return JSONResponse({"detail": "a token is needed: open the link that ghostbug printed"}, 401)

    def _is_token(self, value: str) -> bool:
        return hmac.compare_digest(value.encode("utf-8", "replace"), self.token.encode())


def _is_page(scope: dict[str, Any]) -> bool:
    return scope["method"] == "GET" and not scope["path"].startswith("/api/")
