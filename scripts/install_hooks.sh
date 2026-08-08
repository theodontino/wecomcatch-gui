#!/bin/sh
# 一键安装 WCC 本地提交钩子。
# 同时把仓库自带 Git 安全网（防误 push 到 main）写进 .git/hooks/。

set -eu

REPO_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$REPO_ROOT"

if ! command -v python3 >/dev/null 2>&1; then
  echo "error: 需要 python3" >&2
  exit 1
fi

if ! python3 -c "import pre_commit" >/dev/null 2>&1; then
  echo "未检测到 pre-commit，正在安装 dev 依赖..."
  python3 -m pip install -e '.[dev]'
fi

echo "安装 pre-commit 钩子..."
python3 -m pre_commit install

echo
echo "可选：跑一次全量检查（不修改文件，只汇报）"
echo "      python3 -m pre_commit run --all-files"
echo
echo "已启用："
echo "  - check_privacy.py --staged   每次 commit 拦截敏感路径与内容"
echo "  - ruff check --fix            Python lint 自动修复"
echo "  - ruff format                 Python 格式化"
echo "  - prettier                    当前 markdown 格式化（冻结 WebUI 不改写）"
echo "  - check-yaml / check-toml / check-json / end-of-file-fixer / trailing-whitespace / mixed-line-ending"
