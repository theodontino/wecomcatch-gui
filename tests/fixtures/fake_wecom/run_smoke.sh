#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/../../.." && pwd)"
TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/wcc-e2e-fake-wecom.XXXXXX")"
FAKE_APP="$TMP_ROOT/WCGFakeWeCom.app"
FAKE_PID=""
export WCG_FAKE_STATE_PATH="$TMP_ROOT/fake-state.json"
if [[ "${WCG_FAKE_REORDER_ONCE:-0}" == "1" ]]; then
    export WCG_FAKE_REORDER_TRIGGER="$TMP_ROOT/reorder.trigger"
fi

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

FAKE_EXECUTABLE="$(find "$TMP_ROOT/swift-build" -type f -path '*/[Dd]ebug/WCGFakeWeCom' -perm -111 -print -quit)"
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
import os
from pathlib import Path

from wecomcatch.drafting import DraftOperationError, fill_current_composer
from wecomcatch.accessibility import conversation_candidates_from_rows
from wecomcatch.navigation import (
    build_navigation_tool,
    read_conversation_rows,
    read_visible_messages,
    scan_conversation_rows,
    select_existing_conversation,
)
from wecomcatch.unread import RestoreUnreadError, restore_conversation_unread

APPLICATIONS = ["WCGFakeWeCom"]
if os.environ.get("WCG_FAKE_REORDER_ONCE") == "1":
    trigger = os.environ.get("WCG_FAKE_REORDER_TRIGGER")
    assert trigger, "reorder trigger path is missing"
    # Compile the native helper before arming the trigger so the reorder occurs
    # during the AX scan rather than before its first fingerprint.
    build_navigation_tool()
    Path(trigger).touch()
    try:
        reorder_scan = scan_conversation_rows(APPLICATIONS, settle_seconds=0.5, max_rows=2)
    except RuntimeError as error:
        assert "identity changed" in str(error), str(error)
        print(json.dumps({"reorderDetected": True, "error": str(error)}, ensure_ascii=False))
    else:
        raise AssertionError(f"same-count conversation reorder was not detected: {reorder_scan}")
    raise SystemExit(0)

rows = read_conversation_rows(APPLICATIONS)
limited_rows = read_conversation_rows(APPLICATIONS, max_rows=2)
bounded_scan = scan_conversation_rows(APPLICATIONS, max_rows=2)
messages = read_visible_messages(APPLICATIONS)
state_path = Path(os.environ["WCG_FAKE_STATE_PATH"])
assert state_path.exists(), "fake WeCom observable state was not created"
state_before_draft = json.loads(state_path.read_text(encoding="utf-8"))

try:
    fill_current_composer("不应写入错误会话", "虚构学生乙家长", APPLICATIONS)
except DraftOperationError as error:
    wrong_conversation_code = error.code
else:
    raise AssertionError("wrong conversation title was unexpectedly accepted")

first = fill_current_composer("虚构草稿，仅供测试", "虚构学生甲家长", APPLICATIONS)
messages_after_draft = read_visible_messages(APPLICATIONS)
state_after_draft = json.loads(state_path.read_text(encoding="utf-8"))

try:
    fill_current_composer("不应覆盖原草稿", "虚构学生甲家长", APPLICATIONS)
except DraftOperationError as error:
    existing_draft_code = error.code
else:
    raise AssertionError("existing draft was unexpectedly overwritten")

initial_candidates = conversation_candidates_from_rows(rows)
assert initial_candidates[1]["unread_count_hint"] == 2
select_existing_conversation(
    1,
    APPLICATIONS,
    expected_title="虚构学生乙家长",
)
selected_candidates = conversation_candidates_from_rows(read_conversation_rows(APPLICATIONS))
assert selected_candidates[1]["unread_count_hint"] == 0
try:
    unread_restore = restore_conversation_unread(
        0,
        APPLICATIONS,
        expected_title="虚构学生乙家长",
    )
except RestoreUnreadError as error:
    print(json.dumps({"unreadRestoreErrorCode": error.code}, ensure_ascii=False))
    raise
restored_candidates = conversation_candidates_from_rows(read_conversation_rows(APPLICATIONS))
assert restored_candidates[1]["unread_count_hint"] == 1
unread_noop = restore_conversation_unread(
    1,
    APPLICATIONS,
    expected_title="虚构学生乙家长",
)
assert unread_noop["already_unread"] is True

summary = {
    "conversationCount": len(rows.get("rows", [])),
    "limitedConversationCount": len(limited_rows.get("rows", [])),
    "boundedScanScope": bounded_scan["scope"],
    "boundedScanObservedRows": bounded_scan["observed_row_count"],
    "boundedScanCoverageComplete": bounded_scan["coverage_complete"],
    "visibleMessageCount": len(messages.get("rows", [])),
    "messageCountAfterDraft": len(messages_after_draft.get("rows", [])),
    "draftLength": first["draft_length"],
    "wrongConversationCode": wrong_conversation_code,
    "existingDraftCode": existing_draft_code,
    "unreadRestored": unread_restore["restored"],
    "unreadSecondRestoreNoop": unread_noop["already_unread"],
    "unreadCommunicationAction": unread_restore["communication_action"],
    "recipientVerification": "teacher_before_send",
    "messageSent": first["message_sent"],
    "sendActionAvailable": first["send_action_available"],
    "sendCountBeforeDraft": state_before_draft["sendCount"],
    "sendCountAfterDraft": state_after_draft["sendCount"],
    "draftStillPresent": existing_draft_code == "existing_draft_present",
}
print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
assert summary["conversationCount"] == 3
assert summary["limitedConversationCount"] == 2
assert summary["boundedScanScope"] == "prefix"
assert summary["boundedScanObservedRows"] == 2
assert summary["boundedScanCoverageComplete"] is True
assert summary["visibleMessageCount"] == 2
assert summary["messageCountAfterDraft"] == summary["visibleMessageCount"]
assert summary["wrongConversationCode"] == "conversation_mismatch"
assert summary["existingDraftCode"] == "existing_draft_present"
assert summary["unreadRestored"] is True
assert summary["unreadSecondRestoreNoop"] is True
assert summary["unreadCommunicationAction"] is False
assert summary["recipientVerification"] == "teacher_before_send"
assert summary["messageSent"] is False
assert summary["sendActionAvailable"] is False
assert summary["sendCountBeforeDraft"] == 0
assert summary["sendCountAfterDraft"] == summary["sendCountBeforeDraft"]
assert summary["draftStillPresent"] is True
PY
