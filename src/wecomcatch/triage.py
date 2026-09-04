"""Semantic triage and conservative Student Track name alignment."""

from __future__ import annotations

import json
import socket
from copy import deepcopy
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .feedback_triage import (
    CATEGORY_REASON_CODES,
    PRIORITY_REASON_CODES,
    explicit_feedback_preference_message_ids,
    feedback_use_from_reason_codes,
)
from .keychain import ModelKeychain
from .openai_compat import (
    TRIAGE_SCHEMA,
    load_api_secret,
    request_headers,
    structured_payload_variants,
)

TRIAGE_VERSION = "semantic-feedback-triage-v3"
EXPLICIT_PREFERENCE_GUARD_VERSION = "explicit-feedback-preference-guard-v1"
ROSTER_GATE_VERSION = "roster-whitelist-v1"
DECISIONS = {"student_related", "other_important", "low_value", "uncertain"}


class TriageSystemError(RuntimeError):
    """A batch-level model failure that must not become a review item.

    The error deliberately carries only a small, privacy-safe classification.
    Message bodies and provider responses stay out of API/task state.
    """

    scope = "system"

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool,
        profile_id: str = "",
        model_name: str = "",
    ):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.profile_id = str(profile_id or "")
        self.model_name = str(model_name or "")


SYSTEM_PROMPT = """You prefilter a continuous segment of WeCom messages for Student Track
after-class feedback. WCC keeps the full local archive; only medium/high-value evidence should
cross this integration boundary.
Return JSON only with: decision, studentNames, relevantMessageIds, reasonCodes.
decision must be student_related, other_important, low_value, or uncertain.
Use student_related only when the segment contains a concrete, evidence-backed fact that can
improve a later after-class feedback message: learning progress, a specific learning difficulty,
learning habit, learning method, learning confidence, a parent's concern, a feedback preference,
an unfulfilled teacher commitment, or temporary context that directly affects learning.
For student_related, reasonCodes must contain exactly one feedback_category_* code and one
feedback_priority_high or feedback_priority_medium code. Prefer high for a recent unresolved
fact with direct impact; prefer medium for useful background. When facts conflict or are updated,
retain the newest supported state and cite only the messages needed to understand it.
Acknowledgements, thanks, scheduling, registration/payment, pickup, ordinary leave, file sending,
group notices and greetings without a new learning fact are low_value even if a student is named.
When an outgoing teacher message explicitly asks how the family wants to receive feedback and the
next incoming message answers that question, classify the exchange as student_related with
feedback_category_feedback_preference even when the answer is brief or only makes sense together
with the question. Cite both the question and the answer so downstream extraction retains context.
Use other_important for useful operational or system information unrelated to one student.
studentNames may contain only exact names from the supplied roster and must never guess aliases,
misspellings or identities. If a student is clearly mentioned but no roster candidate is supplied,
keep studentNames empty and still choose student_related. relevantMessageIds may contain only supplied
short message references such as M001. Never reconstruct or guess an original message ID.
For student_related, relevantMessageIds must contain only the minimum messages supporting the
retained learning or communication fact, not the whole conversation segment.
reasonCodes must use only the schema values.
Do not summarize, infer lessons, or create Student Track business records."""


def exact_name_candidates(
    package: dict, directory: dict, remembered_student_ids: list = None
) -> dict:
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
            str(item.get("id") or "") for item in package.get("messages") or [] if item.get("id")
        ],
        "reasonCodes": ["not_in_current_roster"],
        "classifier": ROSTER_GATE_VERSION,
        "modelProfileId": None,
        "modelName": None,
        "archiveByRosterWhitelist": True,
    }


def message_reference_map(package: dict) -> dict[str, str]:
    """Build deterministic model-facing references without exposing opaque source IDs."""
    return {
        f"M{index:03d}": str(item.get("id") or "")
        for index, item in enumerate(package.get("messages") or [], start=1)
        if item.get("id")
    }


def _corrective_payload(request_payload: dict) -> dict:
    corrected = deepcopy(request_payload)
    corrected["messages"] = list(corrected.get("messages") or []) + [
        {
            "role": "user",
            "content": (
                "The previous response failed validation. Return one complete JSON object only. "
                "Copy relevantMessageIds exclusively from the supplied short references "
                "(M001, M002, ...); do not output or invent any other identifier."
            ),
        }
    ]
    return corrected


def run_semantic_triage(
    profile: dict,
    package: dict,
    roster_candidates: list,
    fallback_profiles: list[dict] | None = None,
) -> dict:
    if not profile.get("enabled", True):
        raise TriageSystemError(
            "model_disabled",
            "semantic triage model is disabled",
            retryable=False,
            profile_id=profile.get("id") or "",
            model_name=profile.get("model") or "",
        )
    if (
        not str(profile.get("baseUrl") or "").rstrip("/")
        or not str(profile.get("model") or "").strip()
    ):
        raise TriageSystemError(
            "model_not_configured",
            "semantic triage model is not configured",
            retryable=False,
            profile_id=profile.get("id") or "",
            model_name=profile.get("model") or "",
        )
    roster = [
        {
            "id": item.get("id"),
            "name": item.get("name"),
            "studentId": item.get("studentId"),
            "classId": item.get("classId"),
        }
        for item in roster_candidates
    ]
    references = message_reference_map(package)
    messages_by_id = {str(item.get("id") or ""): item for item in package.get("messages") or []}
    messages = [
        {
            "id": reference,
            "sender": messages_by_id[message_id].get("sender"),
            "sentAt": messages_by_id[message_id].get("sentAt"),
            "direction": messages_by_id[message_id].get("direction") or "unknown",
            "content": messages_by_id[message_id].get("content"),
        }
        for reference, message_id in references.items()
    ]
    output_budget = max(
        512,
        min(4096, 256 + len(messages) * 8),
    )
    last_error = None
    profiles = [profile]
    for fallback in fallback_profiles or []:
        if (
            fallback.get("id") != profile.get("id")
            and fallback.get("enabled", True)
            and fallback.get("location") == "cloud"
        ):
            profiles.append(fallback)
            break
    used_profile = profile
    for current_profile in profiles:
        used_profile = current_profile
        base_url = str(current_profile.get("baseUrl") or "").rstrip("/")
        model = str(current_profile.get("model") or "").strip()
        if not base_url or not model:
            last_error = ValueError("model not configured")
            continue
        try:
            secret = load_api_secret(
                ModelKeychain(current_profile.get("id") or "default"), base_url
            )
        except RuntimeError:
            last_error = TriageSystemError(
                "model_key_not_configured",
                "semantic triage model credentials are unavailable",
                retryable=False,
                profile_id=current_profile.get("id") or "",
                model_name=model,
            )
            continue
        payload = {
            "model": model,
            "temperature": 0,
            "max_tokens": output_budget,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "conversation": package.get("conversation"),
                            "rosterCandidates": roster,
                            "messages": messages,
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
        }
        payloads = structured_payload_variants(
            payload,
            "wecomcatch_triage",
            TRIAGE_SCHEMA,
            current_profile.get("reasoningEffort", "none"),
        )
        for request_payload in payloads:
            for attempt in range(2):
                try:
                    outgoing = (
                        request_payload if attempt == 0 else _corrective_payload(request_payload)
                    )
                    request = Request(
                        base_url + "/chat/completions",
                        data=json.dumps(outgoing, ensure_ascii=False).encode("utf-8"),
                        headers=request_headers(secret),
                        method="POST",
                    )
                    with urlopen(
                        request,
                        timeout=max(
                            5,
                            min(int(current_profile.get("timeoutSeconds") or 60), 120),
                        ),
                    ) as response:
                        body = json.loads(response.read().decode("utf-8"))
                    raw = json.loads(body["choices"][0]["message"]["content"])
                    return validate_triage_result(
                        raw,
                        package,
                        roster_candidates,
                        current_profile,
                        references,
                    )
                except HTTPError as error:
                    last_error = error
                    error.close()
                    break
                except (URLError, socket.timeout) as error:
                    last_error = error
                    break
                except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
                    last_error = error
            if not isinstance(last_error, HTTPError) or last_error.code not in {400, 422}:
                break
    if isinstance(last_error, TriageSystemError):
        raise last_error
    raise _system_error(last_error, used_profile)


def validate_triage_result(
    raw: dict,
    package: dict,
    roster_candidates: list,
    profile: dict,
    references: dict[str, str] | None = None,
) -> dict:
    decision = str(raw.get("decision") or "")
    if decision not in DECISIONS:
        raise ValueError("invalid triage decision")
    allowed_names = {str(item.get("name") or "") for item in roster_candidates}
    allowed_ids = (
        set(references)
        if references is not None
        else {str(item.get("id") or "") for item in package.get("messages") or []}
    )
    names = list(
        dict.fromkeys(
            str(item).strip() for item in raw.get("studentNames") or [] if str(item).strip()
        )
    )
    raw_message_ids = [
        str(item).strip() for item in raw.get("relevantMessageIds") or [] if str(item).strip()
    ]
    if len(raw_message_ids) != len(set(raw_message_ids)):
        raise ValueError("model returned duplicate message references")
    message_ids = raw_message_ids
    unmatched_names = [name for name in names if name not in allowed_names]
    names = [name for name in names if name in allowed_names]
    if any(message_id not in allowed_ids for message_id in message_ids):
        raise ValueError("model returned a message outside the segment")
    if references is not None:
        message_ids = [references[message_id] for message_id in message_ids]
    if decision == "student_related" and not message_ids:
        raise ValueError("student-related triage requires source messages")
    reason_codes = [str(item)[:80] for item in raw.get("reasonCodes") or []][:8]
    if unmatched_names and "name_not_in_directory" not in reason_codes:
        reason_codes.append("name_not_in_directory")
    feedback_use = feedback_use_from_reason_codes(reason_codes, decision)
    if decision == "student_related":
        category_codes = [code for code in CATEGORY_REASON_CODES.values() if code in reason_codes]
        priority_codes = [code for code in PRIORITY_REASON_CODES.values() if code in reason_codes]
        if len(category_codes) != 1 or len(priority_codes) != 1 or feedback_use is None:
            raise ValueError("student-related triage requires one feedback category and priority")
    validated = {
        "decision": decision,
        "studentNames": names,
        "unmatchedStudentNames": unmatched_names,
        "relevantMessageIds": message_ids,
        "reasonCodes": reason_codes,
        "classifier": TRIAGE_VERSION,
        "modelProfileId": profile.get("id"),
        "modelName": profile.get("model"),
        "feedbackUse": feedback_use,
    }
    explicit_preference_ids = explicit_feedback_preference_message_ids(package)
    if decision == "low_value" and len(roster_candidates) == 1 and explicit_preference_ids:
        validated.update(
            {
                "decision": "student_related",
                "studentNames": [str(roster_candidates[0].get("name") or "")],
                "unmatchedStudentNames": [],
                "relevantMessageIds": explicit_preference_ids,
                "reasonCodes": [
                    CATEGORY_REASON_CODES["feedback-preference"],
                    PRIORITY_REASON_CODES["medium"],
                ],
                "classifier": f"{TRIAGE_VERSION}+{EXPLICIT_PREFERENCE_GUARD_VERSION}",
                "feedbackUse": {
                    "relevant": True,
                    "category": "feedback-preference",
                    "priority": "medium",
                },
            }
        )
    return validated


def _uncertain(reason: str) -> dict:
    return {
        "decision": "uncertain",
        "studentNames": [],
        "relevantMessageIds": [],
        "reasonCodes": [reason],
        "classifier": TRIAGE_VERSION,
        "modelProfileId": None,
        "modelName": None,
    }


def _system_error(error: Exception | None, profile: dict) -> TriageSystemError:
    """Normalize provider/configuration failures without retaining raw output."""
    code = "model_invalid_response"
    message = "semantic triage model returned an invalid response"
    retryable = True
    if isinstance(error, HTTPError):
        if error.code in {401, 403}:
            code = "model_authentication_failed"
            message = "semantic triage model rejected its credentials"
            retryable = False
        elif error.code == 429:
            code = "model_rate_limited"
            message = "semantic triage model is temporarily rate limited"
        elif error.code >= 500:
            code = "model_service_unavailable"
            message = "semantic triage model service is unavailable"
        elif error.code in {400, 422}:
            code = "model_protocol_rejected"
            message = "semantic triage model rejected the structured request"
            retryable = False
        else:
            code = "model_http_error"
            message = "semantic triage model request was rejected"
    elif isinstance(error, (socket.timeout, TimeoutError)):
        code = "model_timeout"
        message = "semantic triage model request timed out"
    elif isinstance(error, URLError):
        code = "model_service_unavailable"
        message = "semantic triage model service is unavailable"
    elif isinstance(error, json.JSONDecodeError):
        code = "model_invalid_response"
    elif isinstance(error, ValueError):
        normalized = str(error)
        if "outside the segment" in normalized:
            code = "model_invalid_message_reference"
            message = "semantic triage model returned an unknown message reference"
        elif "source messages" in normalized:
            code = "model_missing_evidence"
            message = "semantic triage model omitted required evidence"
        else:
            code = "model_invalid_response"
    elif isinstance(error, (KeyError, TypeError)):
        code = "model_invalid_response"
    elif error is None:
        code = "model_unknown_failure"
        message = "semantic triage model did not produce a result"
    return TriageSystemError(
        code,
        message,
        retryable=retryable,
        profile_id=profile.get("id") or "",
        model_name=profile.get("model") or "",
    )
