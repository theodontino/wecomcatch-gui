"""Semantic triage and conservative Student Track name alignment."""

from __future__ import annotations

import json
import socket
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .keychain import ModelKeychain


TRIAGE_VERSION = "semantic-triage-v1"
DECISIONS = {"student_related", "other_important", "low_value", "uncertain"}

SYSTEM_PROMPT = """You triage a continuous segment of WeCom messages.
Return JSON only with: decision, studentNames, relevantMessageIds, reasonCodes.
decision must be student_related, other_important, low_value, or uncertain.
Use student_related only when the segment contains information about a concrete student.
Use other_important for useful operational or system information unrelated to one student.
studentNames may contain only exact names from the supplied roster and must never guess aliases,
misspellings or identities. relevantMessageIds may contain only supplied message IDs.
Do not summarize, infer lessons, or create Student Track business records."""


def exact_name_candidates(package: dict, directory: dict, remembered_student_ids: list = None) -> dict:
    """Return only exact, unique roster names; duplicate names remain ambiguous."""
    remembered_student_ids = set(remembered_student_ids or [])
    students = directory.get("students") or []
    text_parts = [package.get("conversation", {}).get("title") or ""]
    for message in package.get("messages") or []:
        text_parts.extend([message.get("sender") or "", message.get("content") or ""])
    text = "\n".join(text_parts)
    by_name = {}
    for student in students:
        name = str(student.get("name") or "").strip()
        if name:
            by_name.setdefault(name, []).append(student)
    exact = []
    ambiguous = []
    for name, matches in by_name.items():
        remembered = [item for item in matches if item.get("id") in remembered_student_ids]
        selected = remembered or matches
        if name in text and len(selected) == 1:
            exact.append(selected[0])
        elif name in text:
            ambiguous.append(name)
    for student in students:
        if student.get("id") in remembered_student_ids and student not in exact:
            exact.append(student)
    return {"students": exact, "ambiguousNames": sorted(set(ambiguous))}


def run_semantic_triage(profile: dict, package: dict, roster_candidates: list) -> dict:
    if not profile.get("enabled", True):
        return _uncertain("model_disabled")
    base_url = str(profile.get("baseUrl") or "").rstrip("/")
    model = str(profile.get("model") or "").strip()
    if not base_url or not model:
        return _uncertain("model_not_configured")
    secret = ModelKeychain(profile.get("id") or "default").load()
    roster = [
        {
            "id": item.get("id"), "name": item.get("name"),
            "studentId": item.get("studentId"), "classId": item.get("classId"),
        }
        for item in roster_candidates
    ]
    messages = [
        {
            "id": item.get("id"), "sender": item.get("sender"),
            "sentAt": item.get("sentAt"), "content": item.get("content"),
        }
        for item in package.get("messages") or []
    ]
    payload = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps({
                "conversation": package.get("conversation"),
                "rosterCandidates": roster,
                "messages": messages,
            }, ensure_ascii=False)},
        ],
    }
    last_error = None
    for _attempt in range(2):
        try:
            request = Request(
                base_url + "/chat/completions",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request, timeout=max(5, min(int(profile.get("timeoutSeconds") or 60), 120))) as response:
                body = json.loads(response.read().decode("utf-8"))
            raw = json.loads(body["choices"][0]["message"]["content"])
            return validate_triage_result(raw, package, roster_candidates, profile)
        except (HTTPError, URLError, socket.timeout, KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
            last_error = error
    result = _uncertain("model_failed")
    result["errorType"] = type(last_error).__name__ if last_error else "unknown"
    return result


def validate_triage_result(raw: dict, package: dict, roster_candidates: list, profile: dict) -> dict:
    decision = str(raw.get("decision") or "")
    if decision not in DECISIONS:
        raise ValueError("invalid triage decision")
    allowed_names = {str(item.get("name") or "") for item in roster_candidates}
    allowed_ids = {str(item.get("id") or "") for item in package.get("messages") or []}
    names = list(dict.fromkeys(str(item).strip() for item in raw.get("studentNames") or [] if str(item).strip()))
    message_ids = list(dict.fromkeys(str(item).strip() for item in raw.get("relevantMessageIds") or [] if str(item).strip()))
    if any(name not in allowed_names for name in names):
        raise ValueError("model returned a student outside exact-name candidates")
    if any(message_id not in allowed_ids for message_id in message_ids):
        raise ValueError("model returned a message outside the segment")
    if decision == "student_related" and not message_ids:
        raise ValueError("student-related triage requires source messages")
    reason_codes = [str(item)[:80] for item in raw.get("reasonCodes") or []][:8]
    return {
        "decision": decision,
        "studentNames": names,
        "relevantMessageIds": message_ids,
        "reasonCodes": reason_codes,
        "classifier": TRIAGE_VERSION,
        "modelProfileId": profile.get("id"),
        "modelName": profile.get("model"),
    }


def _uncertain(reason: str) -> dict:
    return {
        "decision": "uncertain", "studentNames": [], "relevantMessageIds": [],
        "reasonCodes": [reason], "classifier": TRIAGE_VERSION,
        "modelProfileId": None, "modelName": None,
    }
