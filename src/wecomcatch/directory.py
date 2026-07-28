"""Authenticated, read-only Student Track directory access."""

import json
from abc import ABC, abstractmethod
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen


class StudentDirectoryProvider(ABC):
    @abstractmethod
    def snapshot(self, semester_id: str = "", class_id: str = "") -> dict:
        """Return only students, classes, semesters and class sessions."""


def validate_student_track_base_url(value: str) -> str:
    """Return a canonical local Student Track URL or reject unsafe endpoints."""
    raw = str(value or "").strip()
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError as error:
        raise ValueError("Student Track integration must use a loopback HTTP address") from error
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed.username is not None
        or parsed.password is not None
        or not port
        or not 1 <= port <= 65535
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Student Track integration must use a loopback HTTP address")
    return raw.rstrip("/")


class StudentTrackApiDirectoryProvider(StudentDirectoryProvider):
    """Read the minimal roster from Student Track without touching its database."""

    def __init__(self, base_url: str, token: str, timeout_seconds: int = 5):
        self.base_url = validate_student_track_base_url(base_url)
        self.token = str(token or "")
        self.timeout_seconds = max(1, min(int(timeout_seconds), 30))

    def snapshot(self, semester_id: str = "", class_id: str = "") -> dict:
        query = []
        if semester_id:
            query.append("semesterId=" + quote(semester_id, safe=""))
        if class_id:
            query.append("classId=" + quote(class_id, safe=""))
        url = self.base_url + "/api/integrations/wecomcatch/v1/directory"
        if query:
            url += "?" + "&".join(query)
        request = Request(url, headers={"Authorization": f"Bearer {self.token}"})
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as error:
            raise RuntimeError("Student Track directory API is unavailable") from error
        if not isinstance(payload, dict) or not payload.get("version"):
            raise RuntimeError("Student Track directory API returned an invalid snapshot")
        return payload
