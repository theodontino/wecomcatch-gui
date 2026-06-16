import re


def conversation_filter(candidate: dict, config: dict) -> dict:
    settings = config.get("conversation_filter", {})
    if not settings.get("enabled", False):
        return {"excluded": False, "reason": None}

    title = candidate.get("title") or ""
    subtitle = candidate.get("subtitle") or ""
    include_patterns = settings.get("include_title_patterns", [])
    if include_patterns and not _matches_any(title, include_patterns):
        return {"excluded": True, "reason": "title_not_included"}
    if _matches_any(title, settings.get("exclude_title_patterns", [])):
        return {"excluded": True, "reason": "title_pattern"}
    if _matches_any(subtitle, settings.get("exclude_subtitle_patterns", [])):
        return {"excluded": True, "reason": "subtitle_pattern"}
    return {"excluded": False, "reason": None}


def annotate_candidates(candidates: list, config: dict) -> list:
    annotated = []
    for candidate in candidates:
        item = dict(candidate)
        item["archive_filter"] = conversation_filter(item, config)
        annotated.append(item)
    return annotated


def _matches_any(value: str, patterns: list) -> bool:
    try:
        return any(re.search(pattern, value, flags=re.IGNORECASE) for pattern in patterns)
    except re.error as error:
        raise RuntimeError(f"invalid conversation filter pattern: {error}") from error
