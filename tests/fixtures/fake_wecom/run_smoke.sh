#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../../.." && pwd)"
TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/wcc-e2e-fake-wecom.XXXXXX")"
FAKE_APP="$TMP_ROOT/WCGFakeWeCom.app"
FAKE_PID=""

cleanup() {
    if [[ -n "$FAKE_PID" ]] && kill -0 "$FAKE_PID" 2>/dev/null; then
        kill "$FAKE_PID" 2>/dev/null || true
        wait "$FAKE_PID" 2>/dev/null || true
    fi
    if [[ -d "$TMP_ROOT" ]]; then
        find "$TMP_ROOT" -depth -delete
    fi
}
trap cleanup EXIT INT TERM

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "fake WeCom smoke requires macOS Accessibility APIs" >&2
    exit 2
fi

swift build \
    --package-path "$SCRIPT_DIR" \
    --scratch-path "$TMP_ROOT/swift-build" \
    -Xswiftc -warnings-as-errors

FAKE_EXECUTABLE="$(find "$TMP_ROOT/swift-build" -type f -path '*/debug/WCGFakeWeCom' -perm -111 -print -quit)"
if [[ -z "$FAKE_EXECUTABLE" ]]; then
    echo "Swift fake WeCom executable was not produced" >&2
    exit 1
fi

mkdir -p "$FAKE_APP/Contents/MacOS" "$FAKE_APP/Contents/Resources"
cp "$FAKE_EXECUTABLE" "$FAKE_APP/Contents/MacOS/WCGFakeWeCom"
chmod +x "$FAKE_APP/Contents/MacOS/WCGFakeWeCom"
cat > "$FAKE_APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDisplayName</key>
    <string>WCGFakeWeCom</string>
    <key>CFBundleExecutable</key>
    <string>WCGFakeWeCom</string>
    <key>CFBundleIdentifier</key>
    <string>local.wecomcatch.fake-wecom</string>
    <key>CFBundleName</key>
    <string>WCGFakeWeCom</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>0.1.0</string>
    <key>CFBundleVersion</key>
    <string>1</string>
    <key>LSMinimumSystemVersion</key>
    <string>14.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
</dict>
</plist>
PLIST

"$FAKE_APP/Contents/MacOS/WCGFakeWeCom" > "$TMP_ROOT/fake-wecom.log" 2>&1 &
FAKE_PID=$!
# AppKit needs a short turn to lay out table rows; AX helpers perform the actual lookup.
sleep 2

export PYTHONPATH="$REPO_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
export WECOMCATCH_RUNTIME_DIR="$TMP_ROOT/runtime"
export WECOMCATCH_BUILD_DIR="$TMP_ROOT/native-build"
export WECOMCATCH_CONFIG_PATH="$TMP_ROOT/config.json"
cat > "$WECOMCATCH_CONFIG_PATH" <<'JSON'
{
  "application_names": ["WCGFakeWeCom"],
  "safety_mode": "no_outbound_communication"
}
JSON

python_bin="${PYTHON_BIN:-python3}"
"$python_bin" - <<'PY'
import json

from wecomcatch.drafting import DraftOperationError, fill_current_composer
from wecomcatch.navigation import read_conversation_rows, read_visible_messages

APPLICATIONS = ["WCGFakeWeCom"]
rows = read_conversation_rows(APPLICATIONS)
limited_rows = read_conversation_rows(APPLICATIONS, max_rows=2)
messages = read_visible_messages(APPLICATIONS)

try:
    fill_current_composer("不应写入错误会话", "虚构学生乙家长", APPLICATIONS)
except DraftOperationError as error:
    wrong_conversation_code = error.code
else:
    raise AssertionError("wrong conversation title was unexpectedly accepted")

first = fill_current_composer("虚构草稿，仅供测试", "虚构学生甲家长", APPLICATIONS)

try:
    fill_current_composer("不应覆盖原草稿", "虚构学生甲家长", APPLICATIONS)
except DraftOperationError as error:
    existing_draft_code = error.code
else:
    raise AssertionError("existing draft was unexpectedly overwritten")

summary = {
    "conversationCount": len(rows.get("rows", [])),
    "limitedConversationCount": len(limited_rows.get("rows", [])),
    "visibleMessageCount": len(messages.get("rows", [])),
    "draftLength": first["draft_length"],
    "wrongConversationCode": wrong_conversation_code,
    "existingDraftCode": existing_draft_code,
    "recipientVerification": "teacher_before_send",
    "messageSent": False,
}
print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
assert summary["conversationCount"] == 3
assert summary["limitedConversationCount"] == 2
assert summary["visibleMessageCount"] == 2
assert summary["wrongConversationCode"] == "conversation_mismatch"
assert summary["existingDraftCode"] == "existing_draft_present"
assert summary["recipientVerification"] == "teacher_before_send"
PY
