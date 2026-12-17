"""Single-flight, memory-only dispatch to the foreground WCG EventKit owner."""

from __future__ import annotations

import os
import secrets
import threading
import time
from datetime import datetime
from typing import Literal, Optional

from fastapi import FastAPI
from pydantic import BaseModel, Field

from .evidence_browser import _error


class ReminderRequest(BaseModel):
    action: Literal["list", "create", "complete", "reopen", "reschedule"]
    key: str = Field("", max_length=64, pattern=r"^[a-zA-Z0-9_-]*$")
    title: str = Field("", max_length=180)
    due: str = Field("", max_length=40)
    revision: str = Field("", max_length=64)
    apply: bool = False
    confirmation: str = ""

    def validate_action(self):
        if self.action == "list":
            if self.apply:
                raise _error(400, "reminder_invalid", "只读操作")
            return
        if not self.key or (self.action == "create" and not self.title.strip()):
            raise _error(400, "reminder_invalid", "缺少标识或标题")
        if self.action != "create" and not self.revision:
            raise _error(400, "reminder_invalid", "请先获取提醒的最新版本")
        if self.action == "reschedule" or self.due:
            try:
                value = datetime.fromisoformat(self.due.replace("Z", "+00:00"))
                if not value.tzinfo:
                    raise ValueError
                self.due = value.isoformat(timespec="seconds")
            except ValueError as error:
                raise _error(400, "reminder_invalid", "请使用带时区的时间") from error
        if self.apply and self.confirmation != f"REMINDER:{self.action}:{self.key}":
            raise _error(400, "confirmation_required", "请确认操作和提醒标识")


class NativeReply(BaseModel):
    secret: str
    ticket: str = ""
    result: Optional[dict] = None


class ReminderBridge:
    def __init__(self, secret):
        self.secret = secret
        self.lock = threading.Condition()
        self.pending = None
        self.alive = 0.0

    def request(self, body: ReminderRequest):
        body.validate_action()
        if body.action != "list" and not body.apply:
            return {"dryRun": True, "action": body.action, "key": body.key, "due": body.due}
        with self.lock:
            if not self.secret or time.monotonic() - self.alive > 12 or not self.alive:
                raise _error(409, "reminder_disabled", "请在 WCG 提醒事项中开启 Agent")
            if self.pending:
                raise _error(409, "reminder_busy", "提醒事项正在处理")
            job = {"ticket": secrets.token_hex(16), "request": body.model_dump(), "claimed": False}
            self.pending = job
            self.lock.notify_all()
            try:
                if not self.lock.wait_for(lambda: "result" in job, timeout=12):
                    raise _error(409, "reminder_unknown", "未收到回执，请先刷新核对")
                if job["result"].get("error"):
                    raise _error(409, "reminder_conflict", "请核对提醒权限、列表和最新版本")
                return job["result"]
            finally:
                self.pending = None

    def poll(self, reply: NativeReply):
        if not self.secret or not secrets.compare_digest(
            reply.secret.encode(), self.secret.encode()
        ):
            raise _error(403, "reminder_disabled", "仅限当前原生客户端")
        with self.lock:
            self.alive = time.monotonic()
            self.lock.notify_all()
            if reply.ticket:
                if (
                    self.pending
                    and self.pending["ticket"] == reply.ticket
                    and self.pending["claimed"]
                ):
                    self.pending["result"] = reply.result or {"error": "missing"}
                    self.lock.notify_all()
                return {}
            if self.lock.wait_for(lambda: self.pending and not self.pending["claimed"], timeout=6):
                self.pending["claimed"] = True
                return {"ticket": self.pending["ticket"], "request": self.pending["request"]}
            return {}


def register_reminders(app: FastAPI):
    bridge = ReminderBridge(os.environ.get("WCG_REMINDER_BRIDGE", ""))
    app.post("/api/v1/reminders")(bridge.request)
    app.post("/api/v1/reminders/native")(bridge.poll)
