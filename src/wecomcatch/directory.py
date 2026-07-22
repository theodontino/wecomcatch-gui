"""Minimal, read-only Student Track directory access."""

import hashlib
import json
import sqlite3
from abc import ABC, abstractmethod
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote


class StudentDirectoryProvider(ABC):
    @abstractmethod
    def snapshot(self, semester_id: str = "", class_id: str = "") -> dict:
        """Return only students, classes, semesters and class sessions."""


class StudentTrackSQLiteProvider(StudentDirectoryProvider):
    def __init__(self, database_path: Path, busy_timeout_ms: int = 250):
        self.database_path = Path(database_path).resolve()
        self.busy_timeout_ms = max(1, min(int(busy_timeout_ms), 2000))

    @contextmanager
    def connect(self):
        uri = f"file:{quote(str(self.database_path), safe='/')}?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=self.busy_timeout_ms / 1000)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA query_only=ON")
            connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            yield connection
        finally:
            connection.close()

    def snapshot(self, semester_id: str = "", class_id: str = "") -> dict:
        with self.connect() as connection:
            classes = [dict(row) for row in connection.execute(
                'SELECT id, code, name FROM "Class" ORDER BY code'
            )]
            semesters = [dict(row) for row in connection.execute(
                'SELECT id, name, startDate, endDate FROM "Semester" '
                'ORDER BY startDate DESC, name'
            )]
            student_sql = (
                'SELECT id, name, studentId, classId FROM "Student" '
                + ('WHERE classId=? ' if class_id else '')
                + 'ORDER BY studentId'
            )
            students = [dict(row) for row in connection.execute(
                student_sql, (class_id,) if class_id else ()
            )]
            conditions = []
            parameters = []
            if semester_id:
                conditions.append("semesterId=?")
                parameters.append(semester_id)
            if class_id:
                conditions.append("(classId=? OR classId IS NULL)")
                parameters.append(class_id)
            session_sql = (
                'SELECT id, code, semesterId, semesterNumber, date, classId '
                'FROM "ClassSession" '
                + ("WHERE " + " AND ".join(conditions) + " " if conditions else "")
                + 'ORDER BY date, semesterNumber, code'
            )
            sessions = [dict(row) for row in connection.execute(session_sql, parameters)]

        payload = {
            "source": "student-track-sqlite",
            "scope": {"semesterId": semester_id or None, "classId": class_id or None},
            "classes": classes,
            "semesters": semesters,
            "students": students,
            "sessions": sessions,
        }
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        payload["version"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:20]
        return payload
