"""Validate Student Track draft packages without persisting feedback text."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime

from .gui_database import connect_gui, initialize_gui_database

CONTRACT_VERSION = "student-track.wecom-draft-package.v1"
MAX_ITEMS = 100
MAX_TEXT_LENGTH = 5000


class DraftPackageError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.retryable = False


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _require_keys(value: object, keys: set[str], code: str) -> dict:
    if not isinstance(value, dict) or set(value) != keys:
        raise DraftPackageError(code, "企微草稿包字段不兼容")
    return value


def _require_string(value: object, *, maximum: int = 128) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise DraftPackageError("draft_package_invalid", "企微草稿包包含无效文本字段")
    return value


def _require_sha256(value: object) -> str:
    text = _require_string(value, maximum=64)
    if len(text) != 64 or any(character not in "0123456789abcdef" for character in text):
        raise DraftPackageError("draft_package_invalid", "企微草稿包哈希无效")
    return text


def _require_datetime(value: object) -> str:
    text = _require_string(value, maximum=64)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise DraftPackageError("draft_package_invalid", "企微草稿包时间无效") from error
    if parsed.tzinfo is None:
        raise DraftPackageError("draft_package_invalid", "企微草稿包时间缺少时区")
    return text


def validate_draft_package(payload: object) -> dict:
    package = _require_keys(
        payload,
        {"contractVersion", "packageId", "createdAt", "manifestSha256", "plan", "items"},
        "draft_package_incompatible",
    )
    if package["contractVersion"] != CONTRACT_VERSION:
        raise DraftPackageError("draft_package_incompatible", "企微草稿包版本不受支持")
    _require_datetime(package["createdAt"])
    manifest_sha256 = _require_sha256(package["manifestSha256"])
    plan = _require_keys(package["plan"], {"id", "revision", "type"}, "draft_package_invalid")
    plan_id = _require_string(plan["id"])
    plan_type = _require_string(plan["type"], maximum=64)
    if (
        not isinstance(plan["revision"], int)
        or isinstance(plan["revision"], bool)
        or plan["revision"] < 1
    ):
        raise DraftPackageError("draft_package_invalid", "企微草稿包计划修订无效")
    raw_items = package["items"]
    if not isinstance(raw_items, list) or not 1 <= len(raw_items) <= MAX_ITEMS:
        raise DraftPackageError("draft_package_invalid", "企微草稿包条目数量无效")

    items = []
    seen_item_ids = set()
    for raw_item in raw_items:
        item = _require_keys(
            raw_item,
            {"itemId", "studentRef", "text", "textSha256", "approvedAt"},
            "draft_package_invalid",
        )
        item_id = _require_string(item["itemId"])
        if item_id in seen_item_ids:
            raise DraftPackageError("draft_package_invalid", "企微草稿包包含重复条目")
        seen_item_ids.add(item_id)
        student = _require_keys(
            item["studentRef"], {"id", "businessId", "displayName"}, "draft_package_invalid"
        )
        student_id = _require_string(student["id"])
        business_id = _require_string(student["businessId"])
        display_name = _require_string(student["displayName"])
        text = _require_string(item["text"], maximum=MAX_TEXT_LENGTH)
        text_sha256 = _require_sha256(item["textSha256"])
        if _sha256(text) != text_sha256:
            raise DraftPackageError("draft_package_hash_mismatch", "企微草稿正文哈希不一致")
        approved_at = _require_datetime(item["approvedAt"])
        items.append(
            {
                "itemId": item_id,
                "studentRef": {
                    "id": student_id,
                    "businessId": business_id,
                    "displayName": display_name,
                },
                "text": text,
                "textSha256": text_sha256,
                "approvedAt": approved_at,
            }
        )

    manifest = [
        {
            "itemId": item["itemId"],
            "studentId": item["studentRef"]["id"],
            "textSha256": item["textSha256"],
        }
        for item in items
    ]
    if _sha256(_canonical(manifest)) != manifest_sha256:
        raise DraftPackageError("draft_package_hash_mismatch", "企微草稿包清单哈希不一致")
    seed = {
        "contractVersion": CONTRACT_VERSION,
        "planId": plan_id,
        "planRevision": plan["revision"],
        "manifestSha256": manifest_sha256,
    }
    if package["packageId"] != f"st-draft-{_sha256(_canonical(seed))}":
        raise DraftPackageError("draft_package_hash_mismatch", "企微草稿包身份校验失败")
    return {
        "contractVersion": CONTRACT_VERSION,
        "packageId": package["packageId"],
        "createdAt": package["createdAt"],
        "manifestSha256": manifest_sha256,
        "plan": {"id": plan_id, "revision": plan["revision"], "type": plan_type},
        "items": items,
    }


def _conversation_mappings_for_student(
    connection,
    student_id: str,
    source_id: str,
    *,
    excluded_conversation_ids: set[str] = None,
) -> list[dict]:
    rows = connection.execute(
        """SELECT conversation_id, conversation_title, student_business_id, student_name
           FROM source_identity_mappings
           WHERE student_id=? AND source_id=? AND status='valid'
           ORDER BY conversation_id, confirmed_at DESC""",
        (student_id, source_id),
    ).fetchall()
    mappings = {}
    for conversation_id, conversation_title, business_id, student_name in rows:
        if excluded_conversation_ids and str(conversation_id) in excluded_conversation_ids:
            continue
        mappings.setdefault(
            str(conversation_id),
            {
                "conversationId": str(conversation_id),
                "conversationTitle": str(conversation_title),
                "businessId": str(business_id),
                "displayName": str(student_name),
            },
        )
    return list(mappings.values())


def preview_draft_package(
    payload: object,
    *,
    source_id: str,
    excluded_conversation_ids: set[str],
) -> dict:
    package = validate_draft_package(payload)
    initialize_gui_database()
    preview_items = []
    with connect_gui() as connection:
        for item in package["items"]:
            mappings = _conversation_mappings_for_student(
                connection,
                item["studentRef"]["id"],
                source_id,
                excluded_conversation_ids=excluded_conversation_ids,
            )
            status = (
                "ready"
                if len(mappings) == 1
                else "mapping_missing"
                if not mappings
                else "mapping_ambiguous"
            )
            mapping = mappings[0] if len(mappings) == 1 else None
            preview_items.append(
                {
                    "itemId": item["itemId"],
                    "studentId": item["studentRef"]["id"],
                    "businessId": mapping["businessId"]
                    if mapping and mapping["businessId"]
                    else item["studentRef"]["businessId"],
                    "displayName": mapping["displayName"]
                    if mapping and mapping["displayName"]
                    else item["studentRef"]["displayName"],
                    "textSha256": item["textSha256"],
                    "conversationId": mapping["conversationId"] if mapping else None,
                    "conversationCandidates": [
                        {
                            "conversationId": candidate["conversationId"],
                            "conversationTitle": candidate["conversationTitle"],
                        }
                        for candidate in mappings
                    ],
                    "status": status,
                }
            )
    return {
        "contractVersion": CONTRACT_VERSION,
        "packageId": package["packageId"],
        "messageSent": False,
        "items": preview_items,
        "counts": {
            status: sum(item["status"] == status for item in preview_items)
            for status in ("ready", "mapping_missing", "mapping_ambiguous")
        },
    }


def assert_draft_student_mapping(
    student_id: str,
    conversation_id: str,
    *,
    source_id: str,
    allow_explicit_ambiguous: bool = False,
    excluded_conversation_ids: set[str] = None,
) -> None:
    initialize_gui_database()
    with connect_gui() as connection:
        mappings = _conversation_mappings_for_student(
            connection,
            student_id,
            source_id,
            excluded_conversation_ids=excluded_conversation_ids,
        )
    if not mappings:
        raise DraftPackageError("student_mapping_missing", "该学生没有已确认的企微会话映射")
    if len(mappings) != 1:
        if allow_explicit_ambiguous and any(
            item["conversationId"] == conversation_id for item in mappings
        ):
            return
        raise DraftPackageError("student_mapping_ambiguous", "该学生对应多个企微会话，需要人工处理")
    if mappings[0]["conversationId"] != conversation_id:
        raise DraftPackageError("student_mapping_changed", "学生与企微会话的映射已经变化")
