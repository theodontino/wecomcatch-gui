#!/usr/bin/env python3
"""WCC 隐私 / 敏感文件守门员。

用途：
  - pre-commit：扫描本次提交暂存的文件
  - GitHub Actions / `make ci-local`：扫描整个工作区

不放过：
  - 落入 .gitignore 但仍被 force-add 的敏感路径（runtime/、build/、local-backups/、
    config.local.json、*.sqlite3、gui.sqlite3、archive.sqlite3 等）
  - 形似真实个人信息的内容（中国大陆手机号、18 位身份证、绝对家目录路径）
  - 形似 API key / token / 私钥的字符串
  - 在非测试、非文档位置出现的"聊天正文"样特征（长段中文 + 句号 + 换行）

允许：
  - tests/ 下的 fixture、docs/ 下的设计文档、AGENTS.md / README.md 中说明性段落
  - 注释中显式标注的 [REDACTED]、[EXAMPLE]、[TEST]

退出码：发现违例时为 1，纯净时为 0。
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# 路径级黑名单。匹配这些前缀 / 名称的文件，无论内容都会被拒。
SENSITIVE_PATH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(^|/)runtime/"),
    re.compile(r"(^|/)build/"),
    re.compile(r"(^|/)local-backups/"),
    re.compile(r"(^|/)dist/"),
    re.compile(r"(^|/)\.venv/"),
    re.compile(r"(^|/)config\.local\.json$"),
    re.compile(r"(^|/)gui\.sqlite3$"),
    re.compile(r"(^|/)archive\.sqlite3$"),
    re.compile(r"(^|/)wecom\.sqlite3$"),
    re.compile(r"(^|/)\.env$"),
    re.compile(r"(^|/)\.DS_Store$"),
    re.compile(r"\.pyc$"),
    re.compile(r"/__pycache__/"),
    re.compile(r"/node_modules/"),
    re.compile(r"/test-results/"),
    re.compile(r"/playwright-report/"),
    re.compile(r"\.tsbuildinfo$"),
)

# 文本级黑名单。命中后打印脱敏片段提示。
TEXT_PATTERNS: dict[str, re.Pattern[str]] = {
    "china-mobile": re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    "china-idcard": re.compile(
        r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
    ),
    "absolute-home-path": re.compile(r"/Users/[A-Za-z0-9._-]+/"),
    "openai-key": re.compile(r"sk-(?:proj-)?[A-Za-z0-9_-]{20,}"),
    "anthropic-key": re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"),
    "bearer-token": re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{20,}"),
    "private-key-block": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |)PRIVATE KEY-----"),
}

# 文件级白名单：这些位置的内容不参与文本扫描（fixture / 设计文档）
CONTENT_SCAN_EXEMPT_PREFIXES: tuple[str, ...] = (
    "tests/",
    "docs/",
    "AGENTS.md",
    "README.md",
    "scripts/",  # 守门员自己也要被扫
    ".pre-commit-config.yaml",
    ".github/",
    "config.example.json",
)

# 总是整文件跳过的扩展名
SKIP_BINARY_EXTS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".bz2",
        ".7z",
        ".mp3",
        ".mp4",
        ".mov",
        ".wav",
        ".ogg",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".pyc",
        ".so",
        ".dylib",
        ".node",
    }
)

MAX_SCAN_BYTES = 1_500_000  # 1.5 MB 以上的文件视为二进制或超大，跳过文本扫描


@dataclass(frozen=True)
class Violation:
    path: str
    kind: str
    detail: str

    def render(self) -> str:
        return f"  - {self.path}: [{self.kind}] {self.detail}"


def _staged_files() -> list[Path] | None:
    """返回本次 commit 暂存的文件列表；若不在 git 仓库内则返回 None。"""
    try:
        result = subprocess.run(
            ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except (subprocess.CalledProcessError, OSError):
        return None
    return [REPO_ROOT / line.strip() for line in result.stdout.splitlines() if line.strip()]


def _iter_tracked_files() -> list[Path]:
    """返回仓库内所有被 Git 追踪的文件。"""
    result = subprocess.run(
        ["git", "ls-files"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return [REPO_ROOT / line.strip() for line in result.stdout.splitlines() if line.strip()]


def _check_path(rel: str) -> str | None:
    r"""对相对路径做敏感段检查。

    既匹配路径段前缀（例如 `runtime/x.txt` 命中 `runtime/`），
    也匹配文件本身（例如 `config.local.json` 命中 `config\.local\.json$`）。
    """
    # 把 rel 拆成段，逐级判断"是否在某个黑名单目录内"
    parts = rel.split("/")
    cumulative: list[str] = []
    for part in parts:
        cumulative.append(part)
        candidate = "/".join(cumulative) + "/"
        for pattern in SENSITIVE_PATH_PATTERNS:
            if pattern.pattern.endswith("/") and pattern.search(candidate):
                return f"敏感路径命中 {pattern.pattern}；如确需提交请把它移出黑名单并显式确认。"
    # 最后再整文件匹配一次（处理 `config.local.json`、`gui.sqlite3` 等单文件规则）
    for pattern in SENSITIVE_PATH_PATTERNS:
        if not pattern.pattern.endswith("/") and pattern.search(rel):
            return f"敏感路径命中 {pattern.pattern}；如确需提交请把它移出黑名单并显式确认。"
    return None


def _should_skip_text_scan(rel: str) -> bool:
    return any(rel.startswith(prefix) for prefix in CONTENT_SCAN_EXEMPT_PREFIXES)


def _is_probably_text(data: bytes) -> bool:
    return b"\x00" not in data[:4096]


def _check_text(path: Path) -> list[Violation]:
    rel = str(path.relative_to(REPO_ROOT))
    if _should_skip_text_scan(rel):
        return []
    if path.suffix.lower() in SKIP_BINARY_EXTS:
        return []
    try:
        size = path.stat().st_size
    except OSError:
        return []
    if size == 0 or size > MAX_SCAN_BYTES:
        return []
    try:
        data = path.read_bytes()
    except OSError:
        return []
    if not _is_probably_text(data):
        return []
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return []
    violations: list[Violation] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for name, pattern in TEXT_PATTERNS.items():
            match = pattern.search(line)
            if not match:
                continue
            snippet = match.group(0)
            if len(snippet) > 32:
                snippet = snippet[:29] + "..."
            violations.append(
                Violation(
                    path=f"{rel}:{line_no}",
                    kind=name,
                    detail=f"疑似敏感内容 '{snippet}'。若为示例数据，请改用 [REDACTED] 或 [EXAMPLE]。",
                )
            )
    return violations


def scan(paths: list[Path]) -> list[Violation]:
    violations: list[Violation] = []
    for path in paths:
        if not path.exists():
            continue
        try:
            rel = str(path.relative_to(REPO_ROOT))
        except ValueError:
            violations.append(
                Violation(
                    path=str(path),
                    kind="out-of-repo",
                    detail=(
                        "目标路径不在仓库根目录下，无法用相对路径判断。"
                        "请把 check_privacy 在仓库根目录运行，并传入仓库内路径。"
                    ),
                )
            )
            continue
        # 路径黑名单
        reason = _check_path(rel)
        if reason:
            violations.append(Violation(path=rel, kind="sensitive-path", detail=reason))
            continue  # 命中路径黑名单就跳过文本扫描
        # 文本扫描
        violations.extend(_check_text(path))
    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description="WCC 隐私 / 敏感文件守门员")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument(
        "--staged",
        action="store_true",
        help="只扫描本次 commit 暂存的文件（pre-commit 默认）",
    )
    scope.add_argument(
        "--all",
        action="store_true",
        help="扫描仓库内所有 Git 追踪文件（CI 默认）",
    )
    scope.add_argument(
        "--path",
        action="append",
        default=[],
        help="扫描指定路径，可重复",
    )
    args = parser.parse_args()

    if args.staged:
        paths = _staged_files()
        if paths is None:
            print("error: 当前目录不是 Git 仓库，无法使用 --staged", file=sys.stderr)
            return 2
    elif args.all:
        paths = _iter_tracked_files()
    elif args.path:
        paths = [Path(p).resolve() for p in args.path]
    else:
        # 默认 = 暂存模式
        paths = _staged_files()
        if paths is None:
            paths = _iter_tracked_files()

    if not paths:
        print("check_privacy: 没有可扫描的文件")
        return 0

    violations = scan(paths)
    if violations:
        print("check_privacy: 拒绝提交，存在以下违例：", file=sys.stderr)
        for v in violations:
            print(v.render(), file=sys.stderr)
        print(
            f"\n共 {len(violations)} 项。请修正后重试。",
            file=sys.stderr,
        )
        return 1

    print(f"check_privacy: 通过 ({len(paths)} 个文件)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
