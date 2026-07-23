"""Semantic triage and conservative Student Track name alignment."""

from __future__ import annotations

import json
import socket
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .keychain import ModelKeychain
from .openai_compat import (
    TRIAGE_SCHEMA,
    load_api_secret,
    request_headers,
    structured_payload_variants,
)


TRIAGE_VERSION = "semantic-triage-v1"
ROSTER_GATE_VERSION = "roster-whitelist-v1"
DECISIONS = {"student_related", "other_important", "low_value", "uncertain"}

SYSTEM_PROMPT = """You triage a continuous segment of WeCom messages.
Return JSON only with: decision, studentNames, relevantMessageIds, reasonCodes.
decision must be student_related, other_important, low_value, or uncertain.
Use student_related only when the segment contains information about a concrete student.
Use other_important for useful operational or system information unrelated to one student.
studentNames may contain only exact names from the supplied roster and must never guess aliases,
misspellings or identities. If a student is clearly mentioned but no roster candidate is supplied,
keep studentNames empty and still choose student_related. relevantMessageIds may contain only supplied message IDs.
reasonCodes must use only: student_specific_fact, student_academic_update,
student_attendance, student_assignment, operational_notice, system_notice, advertising,
generic_acknowledgement, empty_or_attachment, ambiguous_context.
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


def roster_whitelist_gate(package: dict, candidates: dict) -> dict | None:
    """Archive non-roster segments before any semantic model call."""
    if candidates.get("students") or candidates.get("ambiguousNames"):
        return None
    return {
        "decision": "low_value",
        "studentNames": [],
        "unmatchedStudentNames": [],
        "relevantMessageIds": [
            str(item.get("id") or "")
            for item in package.get("messages") or []
            if item.get("id")
        ],
        "reasonCodes": ["not_in_current_roster"],
        "classifier": ROSTER_GATE_VERSION,
        "modelProfileId": None,
        "modelName": None,
        "archiveByRosterWhitelist": True,
    }


def run_semantic_triage(profile: dict, package: dict, roster_candidates: list) -> dict:
    if not profile.get("enabled", True):
        return _uncertain("model_disabled")
    base_url = str(profile.get("baseUrl") or "").rstrip("/")
    model = str(profile.get("model") or "").strip()
    if not base_url or not model:
        return _uncertain("model_not_configured")
    secret = load_api_secret(
        ModelKeychain(profile.get("id") or "default"), base_url
    )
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
    output_budget = max(
        512,
        min(8192, 256 + sum(len(str(item.get("id") or "")) for item in messages)),
    )
    payload = {
        "model": model,
        "temperature": 0,
        "max_tokens": output_budget,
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
    payloads = structured_payload_variants(
        payload,
        "wecomcatch_triage",
        TRIAGE_SCHEMA,
        profile.get("reasoningEffort", "none"),
    )
    stop_fallbacks = False
    for request_payload in payloads:
        for attempt in range(2):
            try:
                request = Request(
                    base_url + "/chat/completions",
                    data=json.dumps(request_payload, ensure_ascii=False).encode("utf-8"),
                    headers=request_headers(secret),
                    method="POST",
                )
                with urlopen(
                    request,
                    timeout=max(5, min(int(profile.get("timeoutSeconds") or 60), 120)),
                ) as response:
                    body = json.loads(response.read().decode("utf-8"))
                raw = json.loads(body["choices"][0]["message"]["content"])
                return validate_triage_result(raw, package, roster_candidates, profile)
            except HTTPError as error:
                last_error = error
                if error.code not in {400, 422}:
                    stop_fallbacks = True
                break
            except (URLError, socket.timeout) as error:
                last_error = error
                stop_fallbacks = True
                break
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
                last_error = error
                if attempt == 1:
                    stop_fallbacks = True
        if stop_fallbacks:
            break
    error_type = type(last_error).__name__ if last_error else "unknown"
    result = _uncertain(_failure_reason(last_error))
    result["errorType"] = error_type
    result["modelProfileId"] = profile.get("id")
    result["modelName"] = profile.get("model")
    return result


def validate_triage_result(raw: dict, package: dict, roster_candidates: list, profile: dict) -> dict:
    decision = str(raw.get("decision") or "")
    if decision not in DECISIONS:
        raise ValueError("invalid triage decision")
    allowed_names = {str(item.get("name") or "") for item in roster_candidates}
    allowed_ids = {str(item.get("id") or "") for item in package.get("messages") or []}
    names = list(dict.fromkeys(str(item).strip() for item in raw.get("studentNames") or [] if str(item).strip()))
    message_ids = list(dict.fromkeys(str(item).strip() for item in raw.get("relevantMessageIds") or [] if str(item).strip()))
    unmatched_names = [name for name in names if name not in allowed_names]
    names = [name for name in names if name in allowed_names]
    if any(message_id not in allowed_ids for message_id in message_ids):
        raise ValueError("model returned a message outside the segment")
    if decision == "student_related" and not message_ids:
        raise ValueError("student-related triage requires source messages")
    reason_codes = [str(item)[:80] for item in raw.get("reasonCodes") or []][:8]
    if unmatched_names and "name_not_in_directory" not in reason_codes:
        reason_codes.append("name_not_in_directory")
    return {
        "decision": decision,
        "studentNames": names,
        "unmatchedStudentNames": unmatched_names,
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


def _failure_reason(error: Exception | None) -> str:
    if isinstance(error, HTTPError):
        return f"model_failed:http_{error.code}"
    if isinstance(error, (socket.timeout, TimeoutError)):
        return "model_failed:timeout"
    if isinstance(error, URLError):
        return "model_failed:connection"
    if isinstance(error, json.JSONDecodeError):
        return "model_failed:invalid_json"
    if isinstance(error, ValueError):
        message = str(error)
        if "message outside the segment" in message:
            return "model_failed:invalid_message_reference"
        if "source messages" in message:
            return "model_failed:missing_evidence"
        return "model_failed:invalid_output"
    return f"model_failed:{type(error).__name__.lower()}" if error else "model_failed:unknown"
