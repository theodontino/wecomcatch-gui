"""Compact formatting and multi-conversation read helpers for wcg-agent."""

from __future__ import annotations


def _chronological_messages(items: list[dict], *, tail: int = 0) -> list[dict]:
    """Stably order messages by sent timestamp, carrying forward last seen date."""
    carried = ""
    indexed: list[tuple[str, int, dict]] = []
    for pos, item in enumerate(items):
        key = item.get("sent_at") or item.get("time_context") or carried
        if item.get("sent_at"):
            carried = item["sent_at"]
        elif item.get("time_context"):
            carried = item["time_context"]
        indexed.append((key, pos, item))
    ordered = [entry[2] for entry in sorted(indexed, key=lambda row: (row[0], row[1]))]
    if tail > 0:
        return ordered[-tail:]
    return ordered


def _resolve_titles(client, conversation_ids: list[str]) -> dict[str, str]:
    """Fetch conversation titles up front using the read-only search endpoint."""
    titles: dict[str, str] = {}
    targets = set(conversation_ids)
    offset = 0
    while len(titles) < len(targets):
        page = client.request("search", limit=250, offset=offset)
        for item in page.get("items") or []:
            conv = item.get("conversation") or {}
            cid = conv.get("id")
            if cid in targets:
                titles[cid] = conv.get("title") or cid
        next_offset = page.get("nextOffset")
        if next_offset is None:
            break
        offset = int(next_offset)
    return titles


def _fetch_filtered_messages(
    client,
    cid: str,
    *,
    query: str,
    start_date: str,
    end_date: str,
    limit: int,
    offset: int,
    tail: int,
) -> dict:
    has_filters = bool(query or start_date or end_date)
    if not has_filters and tail <= 0:
        return client.request(
            "messages",
            cid,
            query=query,
            startDate=start_date,
            endDate=end_date,
            limit=limit,
            offset=offset,
        )
    all_items: list[dict] = []
    matching_ids: list[str] = []
    page_offset = 0
    last_page: dict = {}
    while True:
        page = client.request(
            "messages",
            cid,
            query=query,
            startDate=start_date,
            endDate=end_date,
            limit=300,
            offset=page_offset,
        )
        last_page = page
        all_items.extend(page.get("items") or [])
        if not matching_ids and page.get("matchingMessageIds"):
            matching_ids = list(page["matchingMessageIds"])
        if page.get("nextOffset") is None:
            break
        page_offset = int(page["nextOffset"])
    if has_filters:
        allowed = set(matching_ids)
        all_items = [item for item in all_items if item.get("id") in allowed]
    ordered = _chronological_messages(all_items, tail=tail)
    return {
        "items": ordered,
        "total": len(all_items),
        "offset": 0,
        "nextOffset": None,
        "matchingMessageIds": matching_ids,
        "unknownDirectionCount": last_page.get("unknownDirectionCount", 0),
        "replyAssessment": last_page.get("replyAssessment", "unverified"),
    }


def fetch_messages_command(
    client,
    conversation_ids: list[str],
    *,
    query: str = "",
    start_date: str = "",
    end_date: str = "",
    limit: int = 300,
    offset: int = 0,
    tail: int = 0,
) -> dict:
    """Fetch one or multiple conversations cleanly, supporting filters and --tail."""
    client.verify_identity()
    unique_ids = list(dict.fromkeys(conversation_ids))
    if len(unique_ids) == 1:
        return _fetch_filtered_messages(
            client,
            unique_ids[0],
            query=query,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            offset=offset,
            tail=tail,
        )
    titles = _resolve_titles(client, unique_ids)
    conversations = []
    for cid in unique_ids:
        payload = _fetch_filtered_messages(
            client,
            cid,
            query=query,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            offset=offset,
            tail=tail,
        )
        conversations.append({"conversationId": cid, "title": titles.get(cid, cid), **payload})
    return {"conversations": conversations, "total": len(conversations)}


def _format_message_lines(items: list[dict]) -> list[str]:
    lines = []
    for item in items:
        when = item.get("time_context") or item.get("sent_at") or item.get("sentAt") or "未知时间"
        direction = item.get("direction") or "unknown"
        mtype = item.get("message_type") or "text"
        tag = direction if mtype == "text" else f"{direction}/{mtype}"
        body = (item.get("content") or "").replace("\n", " ")
        lines.append(f"[{when}] ({tag}) {body}")
    return lines


def format_compact(command: str, data: dict) -> str:
    """Render compact human/agent-readable output without SHA256 noise."""
    if command == "packet":
        return data.get("markdown", "")
    if command == "status":
        fresh = data.get("freshness") or {}
        return (
            f"sessions={data.get('conversationCount', 0)} "
            f"messages={data.get('messageCount', 0)} "
            f"unknownDir={data.get('unknownDirectionCount', 0)} "
            f"latestSent={fresh.get('latestMessageSentAt') or 'none'}"
        )
    if command == "sync-status":
        reasons = ",".join(data.get("reasons") or []) or "none"
        return (
            f"recommended={data.get('recommendedMode')} fullRequired={data.get('fullRequired')} "
            f"reasons={reasons} lastFull={data.get('lastFullScanAt') or 'none'} "
            f"lastStatus={data.get('lastScanStatus') or 'none'}"
        )
    if command == "search":
        lines = [f"total={data.get('total', 0)} nextOffset={data.get('nextOffset')}"]
        for item in data.get("items") or []:
            conv = item.get("conversation") or {}
            sub = (conv.get("subtitle") or "").replace("\n", " ")[:70]
            lines.append(
                f"{conv.get('id')} | {conv.get('title')} | msgs={conv.get('message_count', 0)} "
                f"| hits={item.get('matchCount', 0)} | {conv.get('last_seen_at') or ''} | {sub}"
            )
        return "\n".join(lines)
    if command == "messages":
        if "conversations" in data:
            blocks = []
            for conv in data["conversations"]:
                head = f"=== {conv.get('title')} ({conv.get('conversationId')}) total={conv.get('total', 0)} ==="
                lines = _format_message_lines(_chronological_messages(conv.get("items") or []))
                blocks.append("\n".join([head, *(lines or ["(无匹配消息)"])]))
            return "\n\n".join(blocks)
        head = f"total={data.get('total', 0)} nextOffset={data.get('nextOffset')}"
        lines = _format_message_lines(_chronological_messages(data.get("items") or []))
        return "\n".join([head, *lines])
    if command == "files":
        lines = [f"total={data.get('total', 0)} nextOffset={data.get('nextOffset')}"]
        for item in data.get("items") or []:
            finfo = item.get("file") or {}
            matches = ",".join(
                (m.get("conversationTitle") or "") for m in (item.get("chatMatches") or [])
            )
            lines.append(
                f"{finfo.get('id')} | {finfo.get('title')} | {item.get('matchStatus')} "
                f"| {finfo.get('modifiedAt') or ''} | {matches} | {finfo.get('path')}"
            )
        return "\n".join(lines)
    if command == "file":
        finfo = data.get("file") or {}
        lines = [
            f"{finfo.get('id')} | {finfo.get('title')} | {data.get('matchStatus')} | {finfo.get('path')}"
        ]
        for match in data.get("chatMatches") or []:
            lines.append(
                f"@ {match.get('conversationTitle')} ({match.get('conversationId')}) [{match.get('sentAt')}]"
            )
            lines.extend(_format_message_lines(match.get("contextBefore") or []))
            lines.extend(_format_message_lines([match]))
            lines.extend(_format_message_lines(match.get("contextAfter") or []))
        return "\n".join(lines)
    if command == "conversation-files":
        conv = data.get("conversation") or {}
        lines = [f"{conv.get('title')} ({conv.get('id')}) total={data.get('total', 0)}"]
        for item in data.get("items") or []:
            msg = item.get("message") or {}
            when = msg.get("timeContext") or msg.get("sentAt") or ""
            files = [f.get("title") or "" for f in (item.get("localFiles") or []) if f.get("title")]
            if not files:
                files = list(item.get("mentionedFilenames") or [])
            file_part = f" files={','.join(files)}" if files else ""
            body = (msg.get("content") or "").replace("\n", " ")[:80]
            lines.append(f"[{when}] {item.get('matchStatus')}{file_part} | {body}")
        return "\n".join(lines)
    if command == "file-stage":
        return f"{data.get('fileId')} | {data.get('cloneMode')} | {data.get('stagedPath')}"
    if command == "doctor":
        lines = [f"overall={data.get('overallStatus')} observedAt={data.get('observedAt') or ''}"]
        for chk in data.get("checks") or []:
            err = chk.get("error") or {}
            extra = f" ({err.get('code')}: {err.get('cause') or err.get('message')})" if err else ""
            lines.append(f"- {chk.get('id')} [{chk.get('status')}] {chk.get('title')}{extra}")
        return "\n".join(lines)
    return str(data)
