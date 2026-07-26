"""Resolve WeCom time labels into timezone-aware absolute timestamps."""

import re
from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

WECOM_TIMEZONE = ZoneInfo("Asia/Shanghai")

_WEEKDAY_MAP = {
    "星期一": 0,
    "周一": 0,
    "星期二": 1,
    "周二": 1,
    "星期三": 2,
    "周三": 2,
    "星期四": 3,
    "周四": 3,
    "星期五": 4,
    "周五": 4,
    "星期六": 5,
    "周六": 5,
    "星期日": 6,
    "周日": 6,
    "星期天": 6,
    "周天": 6,
}

_AMPM_OFFSET = {
    "凌晨": 0,
    "早上": 0,
    "上午": 0,
    "中午": 12,
    "下午": 12,
    "晚上": 12,
}

_AMPM = r"(凌晨|早上|上午|中午|下午|晚上)?"
_CLOCK = r"(\d{1,2}):(\d{2})"
_WEEKDAY = r"(星期[一二三四五六日天]|周[一二三四五六日天])"


def _reference_in_wecom_timezone(reference_time: Optional[datetime]) -> datetime:
    if reference_time is None:
        return datetime.now(WECOM_TIMEZONE)
    if reference_time.tzinfo is None:
        return reference_time.replace(tzinfo=WECOM_TIMEZONE)
    return reference_time.astimezone(WECOM_TIMEZONE)


def _to_24h(hour: int, ampm: Optional[str]) -> Optional[int]:
    if not ampm:
        return hour if 0 <= hour <= 23 else None
    if not 1 <= hour <= 12:
        return None
    offset = _AMPM_OFFSET[ampm]
    if hour == 12:
        return 12 if offset == 12 else 0
    return hour + offset


def _replace(reference: datetime, **values) -> Optional[datetime]:
    try:
        return reference.replace(second=0, microsecond=0, **values)
    except ValueError:
        return None


def _valid_minute(value: str) -> bool:
    return 0 <= int(value) <= 59


def _clean(text: str) -> str:
    return re.sub(r"\s+", "", text.strip())


def resolve_time_context(
    text: str,
    reference_time: Optional[datetime] = None,
) -> Optional[datetime]:
    """Resolve a WeCom label using Asia/Shanghai as the UI timezone."""
    if not text or not text.strip():
        return None

    reference = _reference_in_wecom_timezone(reference_time)
    cleaned = _clean(text)

    match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})" + _CLOCK, cleaned)
    if match:
        year, month, day, hour, minute = match.groups()
        if not _valid_minute(minute):
            return None
        return (
            _replace(
                reference,
                year=int(year),
                month=int(month),
                day=int(day),
                hour=int(hour),
                minute=int(minute),
            )
            if 0 <= int(hour) <= 23
            else None
        )

    match = re.fullmatch(
        r"(\d{4})年(\d{1,2})月(\d{1,2})日" + _AMPM + _CLOCK,
        cleaned,
    )
    if match:
        year, month, day, ampm, hour, minute = match.groups()
        hour24 = _to_24h(int(hour), ampm)
        if hour24 is None or not _valid_minute(minute):
            return None
        return _replace(
            reference,
            year=int(year),
            month=int(month),
            day=int(day),
            hour=hour24,
            minute=int(minute),
        )

    match = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日", cleaned)
    if match:
        year, month, day = map(int, match.groups())
        return _replace(reference, year=year, month=month, day=day, hour=0, minute=0)

    match = re.fullmatch(r"(\d{1,2})月(\d{1,2})日" + _AMPM + _CLOCK, cleaned)
    if match:
        month, day, ampm, hour, minute = match.groups()
        hour24 = _to_24h(int(hour), ampm)
        if hour24 is None or not _valid_minute(minute):
            return None
        result = _replace(
            reference,
            month=int(month),
            day=int(day),
            hour=hour24,
            minute=int(minute),
        )
        if result and (int(month), int(day)) > (reference.month, reference.day):
            result = _replace(result, year=reference.year - 1)
        return result

    match = re.fullmatch(r"(\d{1,2})月(\d{1,2})日", cleaned)
    if match:
        month, day = map(int, match.groups())
        result = _replace(reference, month=month, day=day, hour=0, minute=0)
        if result and (month, day) > (reference.month, reference.day):
            result = _replace(result, year=reference.year - 1)
        return result

    match = re.fullmatch(r"(昨天|前天)" + _AMPM + _CLOCK, cleaned)
    if match:
        day_label, ampm, hour, minute = match.groups()
        hour24 = _to_24h(int(hour), ampm)
        if hour24 is None or not _valid_minute(minute):
            return None
        day = reference.date() - timedelta(days=1 if day_label == "昨天" else 2)
        return _replace(
            reference,
            year=day.year,
            month=day.month,
            day=day.day,
            hour=hour24,
            minute=int(minute),
        )

    match = re.fullmatch(r"(今天|昨天|前天)", cleaned)
    if match:
        offsets = {"今天": 0, "昨天": 1, "前天": 2}
        day = reference.date() - timedelta(days=offsets[match.group(1)])
        return _replace(
            reference,
            year=day.year,
            month=day.month,
            day=day.day,
            hour=0,
            minute=0,
        )

    match = re.fullmatch(_WEEKDAY + _AMPM + _CLOCK, cleaned)
    if match:
        weekday_label, ampm, hour, minute = match.groups()
        hour24 = _to_24h(int(hour), ampm)
        if hour24 is None or not _valid_minute(minute):
            return None
        day = _weekday_date(reference, _WEEKDAY_MAP[weekday_label])
        return _replace(
            reference,
            year=day.year,
            month=day.month,
            day=day.day,
            hour=hour24,
            minute=int(minute),
        )

    match = re.fullmatch(_WEEKDAY, cleaned)
    if match:
        day = _weekday_date(reference, _WEEKDAY_MAP[match.group(1)])
        return _replace(
            reference,
            year=day.year,
            month=day.month,
            day=day.day,
            hour=0,
            minute=0,
        )

    match = re.fullmatch(r"(凌晨|早上|上午|中午|下午|晚上)" + _CLOCK, cleaned)
    if match:
        ampm, hour, minute = match.groups()
        hour24 = _to_24h(int(hour), ampm)
        if hour24 is None or not _valid_minute(minute):
            return None
        return _replace(reference, hour=hour24, minute=int(minute))

    match = re.fullmatch(_CLOCK, cleaned)
    if match:
        hour, minute = match.groups()
        if not 0 <= int(hour) <= 23 or not _valid_minute(minute):
            return None
        return _replace(reference, hour=int(hour), minute=int(minute))

    return None


def _weekday_date(reference: datetime, target_weekday: int):
    days_back = (reference.weekday() - target_weekday) % 7
    if days_back == 0:
        days_back = 7
    return reference.date() - timedelta(days=days_back)


def time_label_precision(
    text: str,
    reference_time: Optional[datetime] = None,
) -> Optional[str]:
    """Return ``minute`` or ``day`` for a recognized label."""
    if resolve_time_context(text, reference_time) is None:
        return None
    return "minute" if ":" in text else "day"


def is_time_label(text: str) -> bool:
    if not text or not text.strip():
        return False
    lowered = text.strip().lower()
    if lowered.endswith((".pdf", ".zip", ".docx", ".png", ".jpg", ".jpeg", ".xlsx", ".doc")):
        return False
    return resolve_time_context(text) is not None
