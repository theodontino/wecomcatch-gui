"""Shared Student Track feedback-value triage helpers.

WCC keeps the full local archive. These helpers only decide whether a reviewed
segment is useful enough to cross the Student Track integration boundary.
"""

from __future__ import annotations

import re
from typing import Optional

FEEDBACK_CATEGORIES = (
    "learning-progress",
    "learning-difficulty",
    "learning-habit",
    "learning-method",
    "learning-confidence",
    "parent-concern",
    "feedback-preference",
    "teacher-commitment",
    "temporary-learning-context",
)
FEEDBACK_PRIORITIES = ("high", "medium")

CATEGORY_REASON_CODES = {
    category: f"feedback_category_{category.replace('-', '_')}" for category in FEEDBACK_CATEGORIES
}
PRIORITY_REASON_CODES = {
    priority: f"feedback_priority_{priority}" for priority in FEEDBACK_PRIORITIES
}

_LEGACY_REASON_CATEGORIES = {
    "student_academic_update": "learning-progress",
    "student_assignment": "learning-habit",
    "student_specific_fact": "temporary-learning-context",
}

_CATEGORY_PATTERNS = (
    (
        "learning-confidence",
        re.compile(r"没信心|没有信心|不自信|自我否定|畏难|害怕.{0,8}(题|考试|化学)|不敢"),
    ),
    (
        "parent-concern",
        re.compile(
            r"家长.{0,12}(担心|焦虑|着急)|妈妈.{0,12}(担心|焦虑|着急)|"
            r"爸爸.{0,12}(担心|焦虑|着急)|担心孩子"
        ),
    ),
    (
        "feedback-preference",
        re.compile(r"多鼓励|少批评|希望.{0,12}(反馈|沟通|提醒|鼓励)|反馈.{0,8}(详细|简短|及时)"),
    ),
    (
        "teacher-commitment",
        re.compile(
            r"下次.{0,12}(复测|检查|关注|再看)|我会.{0,12}(关注|跟进|复测|补发)|"
            r"之后.{0,12}(跟进|观察)"
        ),
    ),
    (
        "learning-progress",
        re.compile(r"进步|提高|改善|比以前|逐渐|开始会|已经会|掌握得更|正确率.{0,6}(升|提高)"),
    ),
    (
        "learning-difficulty",
        re.compile(r"不会|不理解|没掌握|跟不上|困难|吃力|卡在|错误较多|经常错|薄弱|难以"),
    ),
    (
        "learning-method",
        re.compile(r"学习方法|解题方法|解题思路|步骤|审题方法|复盘方法|先.{0,8}再"),
    ),
    (
        "learning-habit",
        re.compile(
            r"学习习惯|作业.{0,8}(完成|拖延|订正|漏)|笔记|复习|预习|错题整理|"
            r"专注|走神|粗心"
        ),
    ),
    (
        "temporary-learning-context",
        re.compile(r"身体不适|生病|发烧|头疼|睡眠|没睡好|疲惫|状态低迷|情绪波动"),
    ),
)

_LOW_VALUE_ONLY = re.compile(
    r"^(收到|好的|好哒|谢谢|感谢|辛苦了|知道了|明白了|可以|没问题|"
    r"周[一二三四五六日天].*见|请假|今天请假|明天请假|几点上课|"
    r"什么时候上课|已缴费|报名了|接送|文件已发)[！!。.\s～~]*$"
)


def feedback_use_from_reason_codes(
    reason_codes: list[str],
    decision: str = "student_related",
) -> Optional[dict]:
    """Decode the feedback-use decision stored in existing reason-code JSON."""
    if decision != "student_related":
        return None
    normalized = [str(item) for item in reason_codes]
    category = next(
        (candidate for candidate, code in CATEGORY_REASON_CODES.items() if code in normalized),
        None,
    )
    if category is None:
        category = next(
            (mapped for code, mapped in _LEGACY_REASON_CATEGORIES.items() if code in normalized),
            None,
        )
    if category is None:
        return None
    priority = next(
        (candidate for candidate, code in PRIORITY_REASON_CODES.items() if code in normalized),
        "medium",
    )
    return {"relevant": True, "category": category, "priority": priority}


def infer_legacy_feedback_use(text: str) -> Optional[dict]:
    """Conservatively classify manually confirmed legacy candidate summaries."""
    normalized = str(text or "").strip()
    if not normalized or _LOW_VALUE_ONLY.fullmatch(normalized):
        return None
    for category, pattern in _CATEGORY_PATTERNS:
        if pattern.search(normalized):
            priority = (
                "high"
                if category
                in {
                    "learning-confidence",
                    "parent-concern",
                    "teacher-commitment",
                }
                else "medium"
            )
            return {"relevant": True, "category": category, "priority": priority}
    return None
