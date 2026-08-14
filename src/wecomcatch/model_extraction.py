"""Grounded OpenAI-compatible candidate extraction with an explicit cloud gate."""

import json
import re
import socket
from typing import Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from .keychain import ModelKeychain
from .openai_compat import (
    EXTRACTION_SCHEMA,
    SUMMARY_SCHEMA,
    load_api_secret,
    request_headers,
    structured_payload_variants,
)

SYSTEM_PROMPT = """You summarize supplied WeCom messages into one factual candidate.
Return JSON only with keys summary, confidence, evidence. confidence is high, medium, or low.
evidence is an array of {messageId, quote}; every quote must be an exact substring of that
message. Use only the supplied M### references. Do not infer identity, intent, diagnosis, or
facts absent from the messages."""

SUMMARY_SYSTEM_PROMPT = """Maintain an evidence-backed cumulative summary of one WeCom
conversation. Return JSON only with keys summary, deltaSummary, evidence, valuableFragments,
candidateActions. summary is the updated cumulative factual summary. deltaSummary covers only
the supplied new messages. evidence and valuableFragments cite supplied messages exactly.
candidateActions are display-only suggestions for unresolved, evidence-backed follow-up actions;
do not create tasks, assign business state, or invent dates. Use responsibleParty teacher only
when the teacher is explicitly responsible, other only when another party is explicit, otherwise
unclear. Use only the supplied M### references. Direction 'unknown' must never be used to infer
who said something. Do not infer identity, intent, diagnosis, or absent facts."""


def validate_grounded_evidence(messages: list, evidence: list, seen: Optional[set] = None) -> list:
    indexed = {str(item["id"]): str(item.get("content") or "") for item in messages}
    normalized = []
    seen = seen if seen is not None else set()
    for item in evidence:
        message_id = str(item.get("messageId") or "").strip()
        quote = str(item.get("quote") or "").strip()
        if not message_id or message_id not in indexed:
            raise ValueError("evidence references a message outside the selected batch")
        if not quote or quote not in indexed[message_id]:
            raise ValueError("evidence quote does not match the cited message")
        key = (message_id, quote)
        if key in seen:
            raise ValueError("evidence contains a duplicate reference")
        seen.add(key)
        normalized.append({"messageId": message_id, "quote": quote})
    if not normalized:
        raise ValueError("at least one grounded evidence item is required")
    return normalized


def _validate_valuable_fragments(messages: list, fragments: list) -> list:
    normalized = []
    for item in fragments or []:
        if not isinstance(item, dict):
            raise ValueError("valuable fragment must be an object")
        message_id = str(item.get("messageId") or "").strip()
        reason = str(item.get("reason") or "").strip()
        quote = str(item.get("quote") or "").strip()
        if not message_id or not reason or not quote:
            raise ValueError("valuable fragment is incomplete")
        validate_grounded_evidence(messages, [{"messageId": message_id, "quote": quote}])
        normalized.append({"messageId": message_id, "reason": reason, "quote": quote})
    return normalized


def _validate_candidate_actions(messages: list, actions: list) -> list:
    normalized = []
    for item in actions or []:
        if not isinstance(item, dict):
            raise ValueError("candidate action must be an object")
        action = str(item.get("action") or "").strip()
        due_at = item.get("dueAt")
        responsible = str(item.get("responsibleParty") or "unclear").strip()
        if not action or responsible not in {"teacher", "other", "unclear"}:
            raise ValueError("candidate action is invalid")
        if due_at is not None:
            due_at = str(due_at).strip() or None
        evidence = validate_grounded_evidence(messages, item.get("evidence") or [])
        normalized.append(
            {
                "action": action,
                "dueAt": due_at,
                "responsibleParty": responsible,
                "evidence": evidence,
            }
        )
    return normalized


def _model_references(messages: list) -> tuple[list[dict], dict[str, str]]:
    """Give the model short-lived references and keep real IDs server-side."""
    references = {}
    formatted = []
    for index, item in enumerate(messages, 1):
        reference = f"M{index:03d}"
        references[reference] = str(item["id"])
        formatted.append({**item, "model_reference": reference})
    return formatted, references


def _restore_model_references(result: dict, references: dict[str, str]) -> dict:
    """Translate model-only M### references back to archive IDs before validation."""
    restored = dict(result)
    for item in restored.get("evidence") or []:
        item["messageId"] = references.get(str(item.get("messageId") or ""), "")
    for item in restored.get("valuableFragments") or []:
        item["messageId"] = references.get(str(item.get("messageId") or ""), "")
    for item in restored.get("candidateActions") or []:
        for evidence in item.get("evidence") or []:
            evidence["messageId"] = references.get(str(evidence.get("messageId") or ""), "")
    return restored


def _validate_summary_evidence(messages: list, result: dict) -> dict:
    """Validate every v2 evidence object against one global duplicate set."""
    required_arrays = ("evidence", "valuableFragments", "candidateActions")
    if any(key not in result or not isinstance(result[key], list) for key in required_arrays):
        raise ValueError("summary output is missing a required evidence array")
    seen: set[tuple[str, str]] = set()
    seen_message_ids: set[str] = set()

    def validate_unique(normalized: list) -> None:
        for item in normalized:
            message_id = item["messageId"]
            if message_id in seen_message_ids:
                raise ValueError("evidence contains a duplicate message reference")
            seen_message_ids.add(message_id)

    evidence = validate_grounded_evidence(messages, result["evidence"], seen)
    validate_unique(evidence)
    fragments = []
    for item in result["valuableFragments"]:
        if not isinstance(item, dict):
            raise ValueError("valuable fragment must be an object")
        message_id = str(item.get("messageId") or "").strip()
        reason = str(item.get("reason") or "").strip()
        quote = str(item.get("quote") or "").strip()
        if not message_id or not reason or not quote:
            raise ValueError("valuable fragment is incomplete")
        fragment_evidence = validate_grounded_evidence(
            messages,
            [{"messageId": message_id, "quote": quote}],
            seen,
        )
        validate_unique(fragment_evidence)
        fragments.append({"messageId": message_id, "reason": reason, "quote": quote})
    actions = []
    for item in result["candidateActions"]:
        if not isinstance(item, dict):
            raise ValueError("candidate action must be an object")
        action = str(item.get("action") or "").strip()
        due_at = item.get("dueAt")
        responsible = str(item.get("responsibleParty") or "unclear").strip()
        if not action or responsible not in {"teacher", "other", "unclear"}:
            raise ValueError("candidate action is invalid")
        if due_at is not None:
            due_at = str(due_at).strip() or None
        action_evidence = validate_grounded_evidence(
            messages,
            item.get("evidence") or [],
            seen,
        )
        if due_at:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T[^\s]+)?", due_at):
                raise ValueError("candidate action deadline must use an explicit ISO date")
            cited_text = " ".join(item["quote"] for item in action_evidence)
            if not re.search(
                r"\d{1,4}[年./-]\d{1,2}(?:[月./-]\d{1,2}日?)?|"
                r"\d{1,2}月\d{1,2}日|今天|明天|后天|本周|下周|周[一二三四五六日天]",
                cited_text,
            ):
                raise ValueError("candidate action deadline is not supported by its evidence")
        validate_unique(action_evidence)
        actions.append(
            {
                "action": action,
                "dueAt": due_at,
                "responsibleParty": responsible,
                "evidence": action_evidence,
            }
        )
    return {
        "evidence": evidence,
        "valuableFragments": fragments,
        "candidateActions": actions,
    }


def run_openai_compatible_extraction(
    settings: dict,
    messages: list,
    acknowledge_external_data: bool,
    keychain: ModelKeychain = None,
) -> dict:
    if not settings.get("cloudModelEnabled"):
        raise RuntimeError("cloud model is disabled")
    if not acknowledge_external_data:
        raise RuntimeError("external data boundary acknowledgement is required")
    base_url = str(settings.get("baseUrl") or "").rstrip("/")
    model = str(settings.get("model") or "").strip()
    _validate_base_url(base_url)
    if not model:
        raise RuntimeError("model name is not configured")
    secret = load_api_secret(
        keychain or ModelKeychain(str(settings.get("profileId") or "default")), base_url
    )
    formatted_messages, references = _model_references(messages)
    message_text = "\n".join(_format_message(item) for item in formatted_messages)
    payload = {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": message_text},
        ],
    }
    last_error = None
    payloads = structured_payload_variants(
        payload,
        "wecomcatch_extraction",
        EXTRACTION_SCHEMA,
        settings.get("reasoningEffort", "none"),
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
                with urlopen(request, timeout=60) as response:
                    body = json.loads(response.read().decode("utf-8"))
                content = body["choices"][0]["message"]["content"]
                candidate = _restore_model_references(json.loads(content), references)
                summary = str(candidate.get("summary") or "").strip()
                if not summary:
                    raise ValueError("model returned an empty summary")
                confidence = candidate.get("confidence")
                if confidence not in {"high", "medium", "low"}:
                    raise ValueError("model returned an invalid confidence")
                evidence = validate_grounded_evidence(messages, candidate.get("evidence") or [])
                return {"summary": summary, "confidence": confidence, "evidence": evidence}
            except HTTPError as error:
                last_error = error
                if error.code not in {400, 422}:
                    stop_fallbacks = True
                break
            except (URLError, socket.timeout) as error:
                last_error = error
                stop_fallbacks = True
                break
            except (KeyError, TypeError, json.JSONDecodeError, ValueError) as error:
                last_error = error
                if attempt == 1:
                    stop_fallbacks = True
        if stop_fallbacks:
            break
    if isinstance(last_error, (HTTPError, URLError, OSError, socket.timeout)):
        raise RuntimeError("extraction model service unavailable") from last_error
    raise RuntimeError("model extraction output invalid") from last_error


def run_openai_compatible_summary(
    settings: dict,
    previous_summary: str,
    messages: list,
    acknowledge_external_data: bool,
    keychain: ModelKeychain = None,
    focus: str = "",
) -> dict:
    if not settings.get("cloudModelEnabled"):
        raise RuntimeError("cloud model is disabled")
    if not acknowledge_external_data:
        raise RuntimeError("external data boundary acknowledgement is required")
    base_url = str(settings.get("baseUrl") or "").rstrip("/")
    model = str(settings.get("model") or "").strip()
    _validate_base_url(base_url)
    if not model:
        raise RuntimeError("model name is not configured")
    secret = load_api_secret(
        keychain or ModelKeychain(str(settings.get("profileId") or "default")), base_url
    )
    formatted_messages, references = _model_references(messages)
    message_text = "\n".join(_format_message(item) for item in formatted_messages)
    payload = {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": SUMMARY_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    "Previous cumulative summary:\n"
                    + (previous_summary or "(none)")
                    + "\n\nTeacher focus:\n"
                    + (focus or "默认关注教学反馈、家长关切、待跟进、时间安排和未解决问题")
                    + "\n\nNew messages:\n"
                    + message_text
                ),
            },
        ],
    }
    last_error = None
    payloads = structured_payload_variants(
        payload,
        "wecomcatch_incremental_summary",
        SUMMARY_SCHEMA,
        settings.get("reasoningEffort", "none"),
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
                with urlopen(request, timeout=60) as response:
                    body = json.loads(response.read().decode("utf-8"))
                content = body["choices"][0]["message"]["content"]
                result = _restore_model_references(json.loads(content), references)
                summary = str(result.get("summary") or "").strip()
                delta_summary = str(result.get("deltaSummary") or "").strip()
                if not summary or not delta_summary:
                    raise ValueError("model returned an empty incremental summary")
                grounded = _validate_summary_evidence(messages, result)
                return {
                    "summary": summary,
                    "deltaSummary": delta_summary,
                    **grounded,
                }
            except HTTPError as error:
                last_error = error
                if error.code not in {400, 422}:
                    stop_fallbacks = True
                break
            except (URLError, socket.timeout) as error:
                last_error = error
                stop_fallbacks = True
                break
            except (KeyError, TypeError, json.JSONDecodeError, ValueError) as error:
                last_error = error
                if attempt == 1:
                    stop_fallbacks = True
        if stop_fallbacks:
            break
    if isinstance(last_error, (HTTPError, URLError, OSError, socket.timeout)):
        raise RuntimeError("summary model service unavailable") from last_error
    raise RuntimeError("incremental summary output invalid") from last_error


def _validate_base_url(base_url: str) -> None:
    parsed = urlparse(base_url)
    if parsed.scheme == "https" and parsed.netloc:
        return
    if parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}:
        return
    raise RuntimeError("model base URL must use HTTPS or a loopback HTTP address")


def _format_message(item: dict) -> str:
    reference = item.get("model_reference") or item.get("id")
    direction = item.get("direction") or "unknown"
    sender = item.get("sender") or ""
    sent_at = item.get("sent_at") or item.get("sentAt") or item.get("time_context") or ""
    return (
        f"[{reference}] direction={direction} sender={sender or 'unknown'} "
        f"time={sent_at or 'unknown'} content={item.get('content') or ''}"
    )
