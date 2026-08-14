"""Compatibility helpers for structured OpenAI-style chat completions."""

from __future__ import annotations

from copy import deepcopy
from urllib.parse import urlparse

REASONING_EFFORTS = {"auto", "none", "low", "medium", "high"}


def is_loopback_http(base_url: str) -> bool:
    parsed = urlparse(str(base_url or ""))
    return parsed.scheme == "http" and parsed.hostname in {
        "127.0.0.1",
        "localhost",
        "::1",
    }


def authentication_required(base_url: str) -> bool:
    return not is_loopback_http(base_url)


def load_api_secret(keychain, base_url: str) -> str:
    """Allow unauthenticated loopback inference but require remote credentials."""
    try:
        return keychain.load()
    except RuntimeError:
        if is_loopback_http(base_url):
            return ""
        raise


def request_headers(secret: str) -> dict:
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    return headers


def structured_payload_variants(
    payload: dict,
    schema_name: str,
    schema: dict,
    reasoning_effort: str = "none",
) -> list[dict]:
    """Build strict-schema requests with safe fallbacks for older providers.

    LM Studio accepts ``json_schema`` but not the legacy ``json_object`` mode.
    Some older OpenAI-compatible servers have the opposite limitation.  A
    reasoning setting can also be provider-specific, so every output format is
    attempted first with the requested setting and then without it.
    """
    effort = str(reasoning_effort or "none").lower()
    if effort not in REASONING_EFFORTS:
        effort = "none"
    formats = [
        {
            "type": "json_schema",
            "json_schema": {
                "name": schema_name,
                "strict": True,
                "schema": schema,
            },
        },
        {"type": "json_object"},
    ]
    variants = []
    for response_format in formats:
        with_reasoning = deepcopy(payload)
        with_reasoning["response_format"] = response_format
        if effort != "auto":
            with_reasoning["reasoning_effort"] = effort
            variants.append(with_reasoning)
        without_reasoning = deepcopy(payload)
        without_reasoning["response_format"] = response_format
        variants.append(without_reasoning)
    return variants


EVIDENCE_SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "messageId": {"type": "string"},
            "quote": {"type": "string"},
        },
        "required": ["messageId", "quote"],
        "additionalProperties": False,
    },
}


TRIAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {
            "type": "string",
            "enum": ["student_related", "other_important", "low_value", "uncertain"],
        },
        "studentNames": {"type": "array", "items": {"type": "string"}},
        "relevantMessageIds": {"type": "array", "items": {"type": "string"}},
        "reasonCodes": {
            "type": "array",
            "items": {
                "type": "string",
                "enum": [
                    "student_specific_fact",
                    "student_academic_update",
                    "student_attendance",
                    "student_assignment",
                    "feedback_category_learning_progress",
                    "feedback_category_learning_difficulty",
                    "feedback_category_learning_habit",
                    "feedback_category_learning_method",
                    "feedback_category_learning_confidence",
                    "feedback_category_parent_concern",
                    "feedback_category_feedback_preference",
                    "feedback_category_teacher_commitment",
                    "feedback_category_temporary_learning_context",
                    "feedback_priority_high",
                    "feedback_priority_medium",
                    "operational_notice",
                    "system_notice",
                    "advertising",
                    "generic_acknowledgement",
                    "scheduling_only",
                    "payment_only",
                    "pickup_only",
                    "ordinary_leave_only",
                    "file_or_notice_only",
                    "empty_or_attachment",
                    "ambiguous_context",
                    "name_not_in_directory",
                ],
            },
            "maxItems": 8,
        },
    },
    "required": ["decision", "studentNames", "relevantMessageIds", "reasonCodes"],
    "additionalProperties": False,
}


EXTRACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "evidence": EVIDENCE_SCHEMA,
    },
    "required": ["summary", "confidence", "evidence"],
    "additionalProperties": False,
}


SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "deltaSummary": {"type": "string"},
        "evidence": EVIDENCE_SCHEMA,
        "valuableFragments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "messageId": {"type": "string"},
                    "reason": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": ["messageId", "reason", "quote"],
                "additionalProperties": False,
            },
        },
        "candidateActions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "action": {"type": "string"},
                    "dueAt": {"type": ["string", "null"]},
                    "responsibleParty": {
                        "type": "string",
                        "enum": ["teacher", "other", "unclear"],
                    },
                    "evidence": EVIDENCE_SCHEMA,
                },
                "required": ["action", "dueAt", "responsibleParty", "evidence"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "deltaSummary", "evidence", "valuableFragments", "candidateActions"],
    "additionalProperties": False,
}
