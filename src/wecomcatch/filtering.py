import re

# 企微侧边栏中的系统二级折叠文件夹：点击会切进子列表、顶掉主会话列表，必须始终跳过不点开。
SYSTEM_FOLDER_TITLES = frozenset(
    {
        "应用提醒",
        "App Notifications",
        "App Reminders",
        "折叠置顶聊天",
        "折叠的群聊",
        "折叠的聊天",
    }
)


def conversation_filter(candidate: dict, config: dict) -> dict:
    title = (candidate.get("title") or "").strip()
    if title in SYSTEM_FOLDER_TITLES:
        return {"excluded": True, "reason": "system_folder_navigation"}

    settings = config.get("conversation_filter", {})
    if not settings.get("enabled", False):
        return {"excluded": False, "reason": None}

    subtitle = candidate.get("subtitle") or ""
    conversation_id = candidate.get("id") or candidate.get("conversation_id") or ""
    mode = settings.get("mode") or (
        "allowlist_only" if settings.get("include_title_patterns") else "all_except_denylist"
    )
    allow_ids = set(settings.get("allow_conversation_ids") or [])
    deny_ids = set(settings.get("deny_conversation_ids") or [])
    if conversation_id in deny_ids:
        return {"excluded": True, "reason": "conversation_id_denied"}
    if mode == "allowlist_only" and conversation_id not in allow_ids:
        if not _matches_any(title, settings.get("include_title_patterns", [])):
            return {"excluded": True, "reason": "conversation_not_allowed"}
    include_patterns = settings.get("include_title_patterns", [])
    if (
        mode == "allowlist_only"
        and include_patterns
        and conversation_id not in allow_ids
        and not _matches_any(title, include_patterns)
    ):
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
