"""Teacher-selected local WeCom image handoff for Student Track pull import."""

from __future__ import annotations

import base64
import hashlib
import mimetypes
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .attachment_index import refresh_attachment_index
from .local_file_stage import stage_local_file
from .local_files import scan_local_wecom_files

_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic"}
_MAX_IMAGE_BYTES = 20 * 1024 * 1024


class StudentPhotoSelection(BaseModel):
    fileId: str = Field(min_length=1, max_length=100)
    studentId: str = Field(min_length=1, max_length=200)
    teacherConfirmedSelection: bool


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message, "retryable": False})


class StudentPhotoHandoffService:
    def __init__(
        self,
        gui_database_path: Callable[[], Path],
        archive_path: Callable[[], Path],
        wecom_root: Callable[[], Path],
    ):
        self.gui_database_path = gui_database_path
        self.archive_path = archive_path
        self.wecom_root = wecom_root

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.gui_database_path())
        connection.row_factory = sqlite3.Row
        connection.execute(
            """CREATE TABLE IF NOT EXISTS student_photo_handoffs (
                   id TEXT PRIMARY KEY,
                   file_id TEXT NOT NULL,
                   student_id TEXT NOT NULL,
                   title TEXT NOT NULL,
                   mime_type TEXT NOT NULL,
                   size_bytes INTEGER NOT NULL,
                   sha256 TEXT NOT NULL,
                   staged_path TEXT NOT NULL,
                   created_at TEXT NOT NULL
               )"""
        )
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    @staticmethod
    def _view(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "fileId": row["file_id"],
            "studentId": row["student_id"],
            "title": row["title"],
            "mimeType": row["mime_type"],
            "sizeBytes": row["size_bytes"],
            "sha256": row["sha256"],
            "createdAt": row["created_at"],
            "state": "ready_for_student_track",
        }

    def create(self, selection: StudentPhotoSelection) -> dict:
        if not selection.teacherConfirmedSelection:
            raise _error(
                400, "photo_selection_confirmation_required", "须由教师确认图片和学生对应关系"
            )
        scan = scan_local_wecom_files(self.wecom_root())
        refresh_attachment_index(self.gui_database_path(), self.archive_path(), scan)
        record = next((item for item in scan["files"] if item["id"] == selection.fileId), None)
        if record is None:
            raise _error(404, "evidence_file_not_found", "未找到对应的本机企微文件")
        if record.get("extension") not in _IMAGE_EXTENSIONS or record.get("category") != "image":
            raise _error(400, "student_photo_image_required", "只有图片可以作为学生照片候选")
        if int(record.get("sizeBytes") or 0) > _MAX_IMAGE_BYTES:
            raise _error(400, "student_photo_too_large", "图片超过 20MB，不能交给 Student Track")

        staged = stage_local_file(record, self.archive_path().parent / "exports")
        staged_path = Path(staged["stagedPath"])
        content = staged_path.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        identity = hashlib.sha256(
            f"{selection.fileId}\0{selection.studentId}\0{digest}".encode()
        ).hexdigest()[:32]
        handoff_id = f"student-photo-{identity}"
        mime_type = mimetypes.guess_type(record["title"])[0] or "application/octet-stream"
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connect() as connection:
            connection.execute(
                """INSERT OR IGNORE INTO student_photo_handoffs
                   (id, file_id, student_id, title, mime_type, size_bytes, sha256, staged_path, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    handoff_id,
                    selection.fileId,
                    selection.studentId,
                    record["title"],
                    mime_type,
                    len(content),
                    digest,
                    str(staged_path),
                    created_at,
                ),
            )
            row = connection.execute(
                "SELECT * FROM student_photo_handoffs WHERE id=?", (handoff_id,)
            ).fetchone()
        return self._view(row)

    def list(self) -> dict:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM student_photo_handoffs ORDER BY created_at DESC, id DESC LIMIT 200"
            ).fetchall()
        return {"items": [self._view(row) for row in rows], "total": len(rows)}

    def content(self, handoff_id: str) -> dict:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM student_photo_handoffs WHERE id=?", (handoff_id,)
            ).fetchone()
        if row is None:
            raise _error(404, "student_photo_handoff_not_found", "学生照片候选不存在")
        path = Path(row["staged_path"])
        exports_root = (self.archive_path().parent / "exports").resolve()
        try:
            resolved = path.resolve(strict=True)
            resolved.relative_to(exports_root)
        except (OSError, ValueError) as exc:
            raise _error(
                409, "student_photo_handoff_file_missing", "学生照片候选文件已不可用"
            ) from exc
        content = resolved.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        if digest != row["sha256"] or len(content) != row["size_bytes"]:
            raise _error(409, "student_photo_handoff_changed", "学生照片候选内容已变化")
        return {
            **self._view(row),
            "imageBase64": base64.b64encode(content).decode("ascii"),
        }


def register_student_photo_handoff_routes(
    app: FastAPI,
    gui_database_path: Callable[[], Path],
    archive_path: Callable[[], Path],
    wecom_root: Callable[[], Path],
) -> None:
    service = StudentPhotoHandoffService(gui_database_path, archive_path, wecom_root)
    app.get("/api/v1/student-photo-handoffs")(service.list)
    app.post("/api/v1/student-photo-handoffs")(service.create)
    app.get("/api/v1/student-photo-handoffs/{handoff_id}/content")(service.content)
