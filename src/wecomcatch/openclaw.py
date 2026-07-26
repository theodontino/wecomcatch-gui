import json
import subprocess
import time
from pathlib import Path


def summarize_archive(markdown_path: str, output_path: str, config: dict) -> dict:
    if not config.get("enabled"):
        raise RuntimeError("OpenClaw integration is disabled in configuration")
    archive = Path(markdown_path).read_text(encoding="utf-8")
    prompt = (
        "整理下面的企业微信文本归档。严格区分事实和推断，输出 Markdown，包含："
        "核心结论、决策、待办事项（负责人/截止时间）、风险与分歧、附件记录、时间线。"
        "不要补造缺失信息。\n\n" + archive
    )
    command = list(config.get("command") or ["openclaw"])
    if "--deliver" in command:
        raise RuntimeError("OpenClaw --deliver is prohibited")
    command += ["agent", "--json", "--message", prompt]
    max_retries = int(config.get("max_retries", 3))
    timeout = int(config.get("timeout_seconds", 600))
    last_error = None
    for attempt in range(1, max_retries + 1):
        try:
            result = subprocess.run(command, text=True, capture_output=True, timeout=timeout)
            if result.returncode != 0:
                last_error = RuntimeError(result.stderr.strip() or "OpenClaw failed")
                if attempt < max_retries:
                    wait = min(attempt * 15, 60)
                    time.sleep(wait)
                continue
            payload = json.loads(result.stdout)
            text = _find_text(payload)
            if not text:
                last_error = RuntimeError("OpenClaw response did not contain text")
                continue
            Path(output_path).write_text(text.rstrip() + "\n", encoding="utf-8")
            return {"output": output_path, "response_metadata": payload, "attempts": attempt}
        except subprocess.TimeoutExpired:
            last_error = RuntimeError(
                f"OpenClaw timed out after {timeout}s (attempt {attempt}/{max_retries})"
            )
            if attempt < max_retries:
                time.sleep(min(attempt * 15, 60))
        except json.JSONDecodeError:
            last_error = RuntimeError("OpenClaw returned invalid JSON")
            break
    raise last_error or RuntimeError("OpenClaw summarization failed after retries")


def _find_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("text", "content", "message", "response", "output"):
            if key in value:
                found = _find_text(value[key])
                if found:
                    return found
        for item in value.values():
            found = _find_text(item)
            if found:
                return found
    if isinstance(value, list):
        for item in value:
            found = _find_text(item)
            if found:
                return found
    return None
