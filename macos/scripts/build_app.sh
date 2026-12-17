#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
MACOS_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd -- "$MACOS_ROOT/.." && pwd)"
BUILD_ROOT="${WCG_BUILD_ROOT:-$REPO_ROOT/build/wcg-app}"
OUTPUT_APP="${1:-$BUILD_ROOT/WCGApp.app}"
IDENTITY="${CODESIGN_IDENTITY:--}"
APP_VERSION="${WCG_APP_VERSION:-$(sed -n 's/^version = "\([^"]*\)"/\1/p' "$REPO_ROOT/pyproject.toml" | head -n 1)}"
MARKETING_VERSION="${APP_VERSION%%-*}"
DEFAULT_BUILD_VERSION=1
if [[ "$APP_VERSION" =~ \.([0-9]+)$ ]]; then
    DEFAULT_BUILD_VERSION="${BASH_REMATCH[1]}"
fi
APP_BUILD_VERSION="${WCG_BUILD_VERSION:-$DEFAULT_BUILD_VERSION}"
if [[ -n "${WCG_BUILD_TIME:-}" ]]; then
    BUILD_TIME="$WCG_BUILD_TIME"
elif [[ -n "${SOURCE_DATE_EPOCH:-}" ]]; then
    BUILD_TIME="$(date -u -r "$SOURCE_DATE_EPOCH" '+%Y-%m-%dT%H:%M:%SZ')"
else
    BUILD_TIME="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
fi
PYINSTALLER="${WCG_PYINSTALLER:-$REPO_ROOT/build/venv/bin/pyinstaller}"
NATIVE_HELPER_BUILD_DIR="$BUILD_ROOT/native-helpers"
BUNDLE_IDENTIFIER="local.wecomcatch.wcg"
PREVIEW_DATA_ROOT="${WCG_PREVIEW_DATA_ROOT:-}"
PREVIEW_PORT="${WCG_PREVIEW_PORT:-3337}"
PREVIEW_WORKFLOW="${WCG_PREVIEW_SYNTHETIC_WORKFLOW:-0}"
if [[ "$PREVIEW_WORKFLOW" == "1" && -z "$PREVIEW_DATA_ROOT" ]]; then
    echo "synthetic workflow requires the isolated preview data root" >&2
    exit 2
fi
if [[ -n "$PREVIEW_DATA_ROOT" ]]; then
    if [[ "$PREVIEW_DATA_ROOT" != /* || ! "$PREVIEW_PORT" =~ ^[0-9]+$ ]] ||
        (( PREVIEW_PORT < 1024 || PREVIEW_PORT > 65535 || PREVIEW_PORT == 3210 )); then
        echo "preview requires an absolute data root and an isolated loopback port" >&2
        exit 2
    fi
    BUNDLE_IDENTIFIER="local.wecomcatch.wcg.preview.office"
fi

if [[ -z "$APP_VERSION" || -z "$MARKETING_VERSION" ]]; then
    echo "could not determine WCG version from pyproject.toml" >&2
    exit 1
fi

if [[ ! "$BUILD_TIME" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]]; then
    echo "WCG build time must be an ISO-8601 UTC timestamp, got: $BUILD_TIME" >&2
    exit 1
fi

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "WCG .app packaging requires macOS" >&2
    exit 2
fi

mkdir -p "$BUILD_ROOT"

if [[ ! -x "$PYINSTALLER" ]]; then
    echo "PyInstaller is required at $PYINSTALLER; run make gui-install first" >&2
    exit 1
fi

"$PYINSTALLER" \
    --noconfirm \
    --clean \
    --onedir \
    --name WCGBackend \
    --paths "$REPO_ROOT/src" \
    --collect-submodules uvicorn \
    --collect-all sqlite_vec \
    --distpath "$BUILD_ROOT/backend-dist" \
    --workpath "$BUILD_ROOT/pyinstaller-work" \
    --specpath "$BUILD_ROOT/pyinstaller-spec" \
    "$REPO_ROOT/src/wecomcatch/backend_main.py"

# Accessibility executables are compiled once into the signed app. Packaged
# builds must never create replacements in ~/Library/Caches/WCG because TCC
# tracks the helper's signed identity, not just its filename.
if [[ -e "$NATIVE_HELPER_BUILD_DIR" ]]; then
    find "$NATIVE_HELPER_BUILD_DIR" -depth -delete
fi
mkdir -p "$NATIVE_HELPER_BUILD_DIR" "$BUILD_ROOT/native-module-cache"

compile_native_helper() {
    local helper_name="$1"
    local source_name="$2"
    clang \
        -fobjc-arc \
        -fmodules \
        -fmodules-cache-path="$BUILD_ROOT/native-module-cache" \
        -mmacosx-version-min=14.0 \
        -framework Foundation \
        -framework AppKit \
        -framework ApplicationServices \
        "$REPO_ROOT/native/$source_name" \
        -o "$NATIVE_HELPER_BUILD_DIR/$helper_name"
}

compile_native_helper axdump AXDump.m
compile_native_helper axnavigate AXNavigate.m
compile_native_helper axscrollmessages AXScrollMessages.m
compile_native_helper axvisiblemessages AXVisibleMessages.m
compile_native_helper axdraft AXDraft.m

swift build \
    --package-path "$MACOS_ROOT" \
    --scratch-path "$BUILD_ROOT/swift-build" \
    -c release \
    -Xswiftc -warnings-as-errors

EXECUTABLE="$(find "$BUILD_ROOT/swift-build" -type f -ipath '*/release/WCGApp' -perm -111 -print -quit)"
AGENT_EXECUTABLE="$(find "$BUILD_ROOT/swift-build" -type f -ipath '*/release/WCGAgentCLI' -perm -111 -print -quit)"
if [[ ! -x "$EXECUTABLE" ]]; then
    echo "Swift release executable was not produced" >&2
    exit 1
fi
if [[ ! -x "$AGENT_EXECUTABLE" ]]; then
    echo "Swift agent executable was not produced" >&2
    exit 1
fi

if [[ -e "$OUTPUT_APP" ]]; then
    if [[ "$OUTPUT_APP" != /* ]] || [[ "$OUTPUT_APP" == "/" ]] || [[ "$OUTPUT_APP" == "$REPO_ROOT" ]]; then
        echo "refusing to replace an unsafe app path: $OUTPUT_APP" >&2
        exit 2
    fi
    find "$OUTPUT_APP" -depth -delete
fi
mkdir -p \
    "$OUTPUT_APP/Contents/MacOS" \
    "$OUTPUT_APP/Contents/Resources" \
    "$OUTPUT_APP/Contents/Library/Helpers"
cp "$EXECUTABLE" "$OUTPUT_APP/Contents/MacOS/WCGApp"
chmod +x "$OUTPUT_APP/Contents/MacOS/WCGApp"
cp "$AGENT_EXECUTABLE" "$OUTPUT_APP/Contents/MacOS/wcg-agent"
cp "$(dirname "$EXECUTABLE")/WCGMedia" "$OUTPUT_APP/Contents/Library/Helpers/WCGMedia"
cp "$(dirname "$EXECUTABLE")/WCGDingTalk" "$OUTPUT_APP/Contents/Library/Helpers/WCGDingTalk"
cp "$(dirname "$EXECUTABLE")/WCGTransfer" "$OUTPUT_APP/Contents/Library/Helpers/WCGTransfer"
chmod +x "$OUTPUT_APP/Contents/MacOS/wcg-agent"
cp -R "$BUILD_ROOT/backend-dist/WCGBackend" "$OUTPUT_APP/Contents/Resources/Backend"
cp "$REPO_ROOT/config.example.json" "$OUTPUT_APP/Contents/Resources/config.example.json"
mkdir -p "$OUTPUT_APP/Contents/Resources/docs"
cp -R "$REPO_ROOT/docs/contracts" "$OUTPUT_APP/Contents/Resources/docs/contracts"
mkdir -p "$OUTPUT_APP/Contents/Resources/AgentSkill"
cp "$REPO_ROOT/skills/wcg-local-evidence/SKILL.md" "$OUTPUT_APP/Contents/Resources/AgentSkill/SKILL.md"
cp -R "$REPO_ROOT/native" "$OUTPUT_APP/Contents/Resources/native"
cp "$NATIVE_HELPER_BUILD_DIR"/* "$OUTPUT_APP/Contents/Library/Helpers/"

cat > "$OUTPUT_APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDisplayName</key>
    <string>WCG</string>
    <key>CFBundleExecutable</key>
    <string>WCGApp</string>
    <key>CFBundleIdentifier</key>
    <string>$BUNDLE_IDENTIFIER</string>
    <key>CFBundleName</key>
    <string>WCG</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>$MARKETING_VERSION</string>
    <key>CFBundleVersion</key>
    <string>$APP_BUILD_VERSION</string>
    <key>WCGFullVersion</key>
    <string>$APP_VERSION</string>
    <key>WCGBuildTime</key>
    <string>$BUILD_TIME</string>
    <key>LSMinimumSystemVersion</key>
    <string>14.0</string>
    <key>NSRemindersFullAccessUsageDescription</key>
    <string>为你创建工作提醒、核对到期时间和完成状态。仅管理 WCG 创建的提醒。</string>
    <key>NSHighResolutionCapable</key>
    <true/>
</dict>
</plist>
PLIST

if [[ -n "$PREVIEW_DATA_ROOT" ]]; then
    /usr/libexec/PlistBuddy -c "Add :WCGPreviewMode bool true" "$OUTPUT_APP/Contents/Info.plist"
    /usr/libexec/PlistBuddy -c "Add :WCGPreviewDataRoot string $PREVIEW_DATA_ROOT" "$OUTPUT_APP/Contents/Info.plist"
    /usr/libexec/PlistBuddy -c "Add :WCGPreviewPort integer $PREVIEW_PORT" "$OUTPUT_APP/Contents/Info.plist"
    if [[ "$PREVIEW_WORKFLOW" == "1" ]]; then
        /usr/libexec/PlistBuddy -c "Add :WCGPreviewSyntheticWorkflow bool true" "$OUTPUT_APP/Contents/Info.plist"
    fi
    /usr/libexec/PlistBuddy -c "Set :CFBundleDisplayName WCG Office Preview" "$OUTPUT_APP/Contents/Info.plist"
    /usr/libexec/PlistBuddy -c "Set :CFBundleName WCG Office Preview" "$OUTPUT_APP/Contents/Info.plist"
fi

for helper in "$OUTPUT_APP"/Contents/Library/Helpers/*; do
    helper_name="$(basename "$helper")"
    codesign \
        --force \
        --sign "$IDENTITY" \
        --identifier "$BUNDLE_IDENTIFIER.helper.$helper_name" \
        "$helper"
done

# Keep the explicit helper identifiers when the outer bundle recursively signs
# PyInstaller's nested Mach-O files. Stable identifiers plus a stable Developer
# ID produce stable designated requirements across releases.
codesign \
    --force \
    --deep \
    --preserve-metadata=identifier,requirements \
    --sign "$IDENTITY" \
    "$OUTPUT_APP"
codesign --verify --deep --strict "$OUTPUT_APP"

for helper_name in axdump axnavigate axscrollmessages axvisiblemessages axdraft WCGMedia WCGDingTalk WCGTransfer; do
    helper_path="$OUTPUT_APP/Contents/Library/Helpers/$helper_name"
    if [[ ! -x "$helper_path" ]]; then
        echo "packaged native helper is missing or not executable: $helper_name" >&2
        exit 1
    fi
    helper_identifier="$(
        codesign -dvv "$helper_path" 2>&1 | sed -n 's/^Identifier=//p'
    )"
    expected_identifier="$BUNDLE_IDENTIFIER.helper.$helper_name"
    if [[ "$helper_identifier" != "$expected_identifier" ]]; then
        echo "unexpected helper identifier for $helper_name: $helper_identifier" >&2
        exit 1
    fi
done

if [[ "$IDENTITY" == "-" ]]; then
    echo "Built version $APP_VERSION at $BUILD_TIME and ad-hoc signed: $OUTPUT_APP"
    echo "Set CODESIGN_IDENTITY to a Developer ID identity for distribution signing."
else
    echo "Built and signed with identity '$IDENTITY': $OUTPUT_APP"
fi
codesign -dv --verbose=2 "$OUTPUT_APP" 2>&1 | sed -n '1,8p'
