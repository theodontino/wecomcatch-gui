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

_PREFERENCE_QUESTION = re.compile(
    r"[？?]|能不能|是否|还是|倾向.{0,8}(什么|哪种|语音.{0,4}文字)|"
    r"希望.{0,10}(详细.{0,4}还是|简短.{0,4}还是)|方便.{0,6}(告诉|说一下)"
)
_FEEDBACK_PREFERENCE_QUESTION = re.compile(
    r"(?:反馈|沟通).{0,24}(?:方式|形式|频率|详细|简短|语音|文字|电话|微信|多|少)|"
    r"(?:语音|文字|电话|微信|详细|简短).{0,18}(?:哪种|哪个|还是|倾向|方便)"
)
_EXPLICIT_PREFERENCE_ANSWER = re.compile(
    r"(?:语音|文字).{0,10}(?:都|均)(?:可|可以|接受)|"
    r"(?:都|均)(?:可|可以|接受).{0,10}(?:语音|文字)|"
    r"(?:倾向|偏好|希望).{0,8}(?:文字|语音)(?:反馈)?|"
    r"(?:详细|简短).{0,8}(?:文字|语音|反馈|阅读)|"
    r"(?:文字|语音)反馈.{0,8}(?:方便|即可|为主|优先)|"
    r"(?:可以|可|接受|不接受|不要|不方便).{0,8}(?:微信)?电话|"
    r"(?:微信|电话).{0,12}(?:都|均)?(?:可|可以|接受|方便)|"
    r"(?:长短|篇幅|长|短).{0,8}(?:都|均)?(?:可|可以|接受|随意)|"
    r"反馈方式.{0,8}(?:都|均)(?:能|可|接受)"
)
_TERSE_PREFERENCE_ANSWER = re.compile(
    r"^(?:都可以|均可|都行|无所谓|随意|可以|可以的|"
    r"文字(?:即可|方便|为主|优先)?|语音(?:即可|方便|为主|优先)?|"
    r"简短(?:些|一点|即可)?|详细(?:些|一点|即可)?|"
    r"微信(?:即可|方便|为主|优先)?|电话(?:即可|方便|为主|优先)?)"
    r"[。.!！~～]*$"
)
_FLEXIBLE_PREFERENCE_ANSWER = re.compile(
    r"(?:我)?都(?:可|可以|行|能接受)|均可|怎么方便怎么来|看老师方便|"
    r"反馈方式.{0,8}都能接受|随时.{0,16}(?:微信|电话).{0,16}反馈|"
    r"(?:微信|电话).{0,16}随时.{0,16}(?:反馈|沟通)"
)
_ACKNOWLEDGEMENT_ONLY = re.compile(
    r"^(?:收到|好的|好哒|谢谢|感谢|辛苦了|老师辛苦了|收到老师辛苦了)[！!。.\s～~]*$"
)


def explicit_feedback_preference_message_ids(package: dict) -> list[str]:
    """Return only direct inbound answers about how a family receives feedback.

    This is a narrow safety net after semantic triage, not a general sentiment
    classifier. Teacher questions, unknown-direction text and ordinary learning
    observations deliberately do not qualify.
    """
    message_ids = []
    feedback_question_seen = False
    for message in package.get("messages") or []:
        direction = str(message.get("direction") or "").lower()
        content = re.sub(r"\s+", "", str(message.get("content") or ""))
        if direction == "outgoing":
            feedback_question_seen = bool(content and _FEEDBACK_PREFERENCE_QUESTION.search(content))
            continue
        if direction != "incoming":
            continue
        message_id = str(message.get("id") or "")
        if (
            not content
            or not message_id
            or _PREFERENCE_QUESTION.search(content)
            or not (
                _EXPLICIT_PREFERENCE_ANSWER.search(content)
                or (feedback_question_seen and _TERSE_PREFERENCE_ANSWER.fullmatch(content))
            )
        ):
            continue
        message_ids.append(message_id)
    return list(dict.fromkeys(message_ids))


def feedback_preference_question_answer_pairs(package: dict) -> list[tuple[str, str]]:
    """Find direct replies to an explicit teacher feedback-preference question.

    The answer text is deliberately not classified here.  This helper only
    reconstructs a narrow, auditable conversational unit for semantic triage:
    one explicit outgoing question followed by the next non-empty incoming
    message.  Ordinary conversations without that question anchor never enter
    preference recovery.
    """
    pairs = []
    pending_question_id = ""
    for message in package.get("messages") or []:
        direction = str(message.get("direction") or "").lower()
        content = re.sub(r"\s+", "", str(message.get("content") or ""))
        message_id = str(message.get("id") or "")
        if direction == "outgoing":
            if content and message_id and _FEEDBACK_PREFERENCE_QUESTION.search(content):
                pending_question_id = message_id
            continue
        if direction != "incoming" or not content or not message_id:
            continue
        if pending_question_id:
            pairs.append((pending_question_id, message_id))
            pending_question_id = ""
    return list(dict.fromkeys(pairs))


def is_grounded_feedback_preference_answer(question: dict, answer: dict) -> bool:
    """Conservative evidence gate before a contextual reply reaches the LLM."""
    question_text = re.sub(r"\s+", "", str(question.get("content") or ""))
    answer_text = re.sub(r"\s+", "", str(answer.get("content") or ""))
    if (
        not question_text
        or not answer_text
        or not _FEEDBACK_PREFERENCE_QUESTION.search(question_text)
        or _ACKNOWLEDGEMENT_ONLY.fullmatch(answer_text)
    ):
        return False
    # OCR can occasionally assign a repeated teacher template to the incoming
    # side.  A copied questionnaire is not evidence of the family's answer.
    if "下面的信息需要您与我同步" in answer_text or answer_text == question_text:
        return False
    return bool(
        _EXPLICIT_PREFERENCE_ANSWER.search(answer_text)
        or _FLEXIBLE_PREFERENCE_ANSWER.search(answer_text)
        or re.search(r"^(?:可以|可以的)[。！!]?(?:辛苦老师)?[。！!]?$", answer_text)
        or re.search(r"[：:]可以(?:的)?(?:[。！!]|$)", answer_text)
        or re.search(
            r"(?:详细|简短|更短|文字|语音|电话|微信).{0,24}(?:反馈|均可|可以|接受)", answer_text
        )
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
