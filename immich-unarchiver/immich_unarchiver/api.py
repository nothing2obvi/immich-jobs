"""Official Immich API transport, with bounded retries and no secret-bearing errors."""

import json
import logging
import math
import random
import socket
import ssl
from http.client import HTTPException
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


LOG = logging.getLogger("immich-unarchiver")


class ApiError(Exception):
    def __init__(self, message, *, status=None, transient=False, retry_after=None):
        super().__init__(message)
        self.status = status
        self.transient = transient
        self.retry_after = retry_after


class Cancelled(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward the API key to another location.


def retry_after_seconds(value):
    try:
        seconds = float(value)
        return min(120, max(0, seconds)) if math.isfinite(seconds) else None
    except (TypeError, ValueError):
        try:
            return min(120, max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()))
        except (TypeError, ValueError, OverflowError):
            return None


class Client:
    def __init__(self, config, user, stop):
        self.config, self.user, self.stop = config, user, stop
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def backoff(self, error, attempt):
        delay = error.retry_after
        if delay is None:
            delay = min(30, 2 ** attempt) + random.uniform(0, 0.25)
        LOG.warning("user=%s transient API failure status=%s retry=%d delay_seconds=%.2f",
                    self.user.name, error.status or "network", attempt + 1, delay)
        if self.stop.wait(delay):
            raise Cancelled()

    def request(self, method, path, body=None):
        # This is the complete allowlist: no delete, tag writes, or other asset writes.
        allowed = (method == "GET" and (path in ("/server/version", "/users/me", "/tags")
                                       or path.startswith("/assets/")))
        allowed |= method == "POST" and path == "/search/metadata"
        allowed |= method == "PATCH" and path == "/assets" and isinstance(body, dict) and set(body) == {"ids", "visibility"} and body["visibility"] == "timeline"
        if not allowed:
            raise ApiError("Disallowed API operation")
        # Writes retry in the runner, which revalidates every asset first.
        attempts = 1 if method == "PATCH" else self.config.retries + 1
        for attempt in range(attempts):
            if self.stop.is_set():
                raise Cancelled()
            try:
                data = None if body is None else json.dumps(body).encode("utf-8")
                req = Request(self.config.url + path, data=data, method=method,
                              headers={"x-api-key": self.user.api_key, "Accept": "application/json",
                                       "Content-Type": "application/json", "User-Agent": "immich-unarchiver/1"})
                with self.opener.open(req, timeout=self.config.timeout_seconds) as response:
                    payload = response.read()
                    if method == "PATCH":
                        if response.status != 204:
                            raise ApiError("Unexpected batch update response")
                        return None
                    try:
                        return json.loads(payload)
                    except (ValueError, UnicodeError):
                        raise ApiError("Invalid JSON response") from None
            except HTTPError as exc:
                error = ApiError(f"HTTP {exc.code}", status=exc.code,
                                 transient=exc.code in (408, 429, 500, 502, 503, 504),
                                 retry_after=retry_after_seconds(exc.headers.get("Retry-After")))
                exc.close()
            except (URLError, OSError, socket.timeout, ssl.SSLError, HTTPException):
                error = ApiError("Network or TLS failure", transient=True)
            if not error.transient or attempt + 1 == attempts:
                raise error from None
            self.backoff(error, attempt)
