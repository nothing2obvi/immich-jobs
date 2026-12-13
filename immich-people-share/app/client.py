import json
import logging
import socket
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from app.config import ConfigError, uuid_field


LOGGER = logging.getLogger(__name__)
REQUIRED_PERMISSIONS = {"user.read", "clusterGroup.read", "person.update"}


class ApiError(RuntimeError):
    pass


class Stopped(RuntimeError):
    pass


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ImmichClient:
    def __init__(self, base_url, api_key, stop, *, timeout=30, attempts=3):
        self.base_url = base_url
        self.api_key = api_key
        self.stop = stop
        self.timeout = timeout
        self.attempts = attempts
        self.opener = build_opener(NoRedirects())

    def request(self, method, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = Request(
            self.base_url + path, data=data, method=method,
            headers={"x-api-key": self.api_key, "Accept": "application/json", "Content-Type": "application/json"},
        )
        for attempt in range(self.attempts):
            if self.stop.is_set():
                raise Stopped
            try:
                with self.opener.open(request, timeout=self.timeout) as response:
                    if method == "PUT":
                        return None
                    try:
                        return json.load(response)
                    except (ValueError, UnicodeError, RecursionError):
                        raise ApiError(f"{method} request returned invalid JSON; check Immich version and URL") from None
            except HTTPError as error:
                status = error.code
                error.close()
                if status == 401:
                    raise ApiError("Authentication failed (HTTP 401); check the source user's API key") from None
                if status == 403:
                    raise ApiError("Access denied (HTTP 403); check API key permissions and cluster-group membership") from None
                if status == 400:
                    raise ApiError("Request rejected (HTTP 400); check cluster-group membership and API compatibility") from None
                if status == 404:
                    raise ApiError("Endpoint not found (HTTP 404); check IMMICH_URL and use Immich 3.3.0 or newer") from None
                if status not in (408, 429, 500, 502, 503, 504):
                    raise ApiError(f"Request failed (HTTP {status}); check Immich URL and API compatibility") from None
                failure = f"HTTP {status}"
            except (URLError, TimeoutError, socket.timeout, OSError, HTTPException):
                failure = "connection or timeout error"
            if attempt + 1 == self.attempts:
                raise ApiError(f"Immich unavailable after {self.attempts} attempts ({failure})")
            delay = 2 ** attempt
            LOGGER.warning("Temporary Immich failure (%s); retrying in %s seconds", failure, delay)
            if self.stop.wait(delay):
                raise Stopped

    def validate(self, job, *, require_person_read=False):
        key_info = self.request("GET", "/api-keys/me")
        permissions = key_info.get("permissions") if isinstance(key_info, dict) else None
        if not isinstance(permissions, list) or not all(isinstance(p, str) for p in permissions):
            raise ApiError("API key response is incompatible; expected a permissions list")
        missing = REQUIRED_PERMISSIONS - set(permissions)
        if require_person_read and "person.read" not in permissions:
            missing.add("person.read")
        if "all" not in permissions and missing:
            raise ApiError("API key is missing permissions: " + ", ".join(sorted(missing)))
        user = self.request("GET", "/users/me")
        if (not isinstance(user, dict) or not isinstance(user.get("id"), str)
                or user["id"].lower() != job.source_user_id):
            raise ApiError("API key owner does not match source_user_id; no sharing performed")
        group_id = user.get("clusterGroupId")
        try:
            group_id = uuid_field(group_id, "clusterGroupId")
        except ConfigError:
            raise ApiError("Source has no valid cluster group; check membership and Immich version") from None
        members = self.request("GET", f"/cluster-groups/{group_id}/users")
        if not isinstance(members, list) or any(
            not isinstance(member, dict) or not isinstance(member.get("id"), str) for member in members
        ):
            raise ApiError("Invalid cluster-group users response")
        member_ids = {member["id"].lower() for member in members}
        if not set(job.recipients).issubset(member_ids):
            raise ApiError("All recipients must be existing users in the source user's cluster group")

    def share(self, job):
        self.request("PUT", "/people/users", job.payload())

    def get_person_ids(self):
        ids = set()
        page = 1
        while True:
            data = self.request("GET", f"/people?withHidden=true&page={page}&size=1000")
            if not isinstance(data, dict) or not isinstance(data.get("people"), list):
                raise ApiError("Invalid people response; expected a paginated people list")
            people = data["people"]
            page_ids = set()
            for person in people:
                try:
                    page_ids.add(uuid_field(person.get("id") if isinstance(person, dict) else None, "person.id"))
                except ConfigError:
                    raise ApiError("Invalid person ID in people response") from None
            has_next = data.get("hasNextPage")
            if has_next is not None and not isinstance(has_next, bool):
                raise ApiError("Invalid pagination flag in people response")
            more = has_next if has_next is not None else len(people) == 1000
            if more and (not page_ids or not page_ids - ids):
                raise ApiError("People pagination made no progress; no sharing performed")
            ids.update(page_ids)
            if not more:
                return ids
            page += 1
