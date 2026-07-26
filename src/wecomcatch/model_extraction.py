"""Grounded OpenAI-compatible candidate extraction with an explicit cloud gate."""

import json
import socket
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
message. Do not infer identity, intent, diagnosis, or facts absent from the messages."""

SUMMARY_SYSTEM_PROMPT = """Maintain an evidence-backed cumulative summary of one WeCom
conversation. Return JSON only with keys summary, deltaSummary, evidence. summary is the
updated cumulative factual summary. deltaSummary covers only the supplied new messages.
evidence is an array of {messageId, quote} from the new messages and every quote must be an
exact substring. Do not infer identity, intent, diagnosis, or absent facts."""


def validate_grounded_evidence(messages: list, evidence: list) -> list:
    indexed = {str(item["id"]): str(item.get("content") or "") for item in messages}
    normalized = []
    for item in evidence:
        message_id = str(item.get("messageId") or "").strip()
        quote = str(item.get("quote") or "").strip()
        if not message_id or message_id not in indexed:
            raise ValueError("evidence references a message outside the selected batch")
        if not quote or quote not in indexed[message_id]:
            raise ValueError("evidence quote does not match the cited message")
        normalized.append({"messageId": message_id, "quote": quote})
    if not normalized:
        raise ValueError("at least one grounded evidence item is required")
    return normalized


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
    secret = load_api_secret(keychain or ModelKeychain(), base_url)
    message_text = "\n".join(f"[{item['id']}] {item.get('content') or ''}" for item in messages)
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
                candidate = json.loads(content)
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
    raise RuntimeError("model extraction failed after one retry") from last_error


def run_openai_compatible_summary(
    settings: dict,
    previous_summary: str,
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
    secret = load_api_secret(keychain or ModelKeychain(), base_url)
    message_text = "\n".join(f"[{item['id']}] {item.get('content') or ''}" for item in messages)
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
                result = json.loads(content)
                summary = str(result.get("summary") or "").strip()
                delta_summary = str(result.get("deltaSummary") or "").strip()
                if not summary or not delta_summary:
                    raise ValueError("model returned an empty incremental summary")
                evidence = validate_grounded_evidence(messages, result.get("evidence") or [])
                return {
                    "summary": summary,
                    "deltaSummary": delta_summary,
                    "evidence": evidence,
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
    raise RuntimeError("incremental summary failed after one retry") from last_error


def _validate_base_url(base_url: str) -> None:
    parsed = urlparse(base_url)
    if parsed.scheme == "https" and parsed.netloc:
        return
    if parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}:
        return
    raise RuntimeError("model base URL must use HTTPS or a loopback HTTP address")
