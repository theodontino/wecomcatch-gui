#!/usr/bin/env bash
# Build an installable local candidate and a self-contained Agent kit from an existing app.
set -euo pipefail
root="$(cd -- "$(dirname -- "$0")/../.." && pwd)"
app="$1"
out="$2"
version="$(/usr/libexec/PlistBuddy -c 'Print :WCGFullVersion' "$app/Contents/Info.plist")"
if [[ ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+-beta\.[0-9]+$ ]]; then
    echo 'Expected a local beta build' >&2
    exit 2
fi
codesign --verify --deep --strict "$app"
mkdir -p "$out"
scratch="$(mktemp -d "$out/.wcg-dmg.XXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
name="WCG-$version-$(uname -m)"
kit="$scratch/$name"
volume="$scratch/volume"
mkdir -p "$volume" "$kit/wcg-local-evidence"
ditto --norsrc --noextattr "$app" "$volume/WCGApp.app"
codesign --verify --deep --strict "$volume/WCGApp.app"
ln -s /Applications "$volume/Applications"
cp "$root/docs/QUICKSTART.md" "$kit/先读我.md"
cp "$root/LICENSE" "$kit/LICENSE"
cp "$app/Contents/Resources/AgentSkill/SKILL.md" "$kit/wcg-local-evidence/"
cp "$root/docs/AGENT_FIRST.md" "$kit/Agent与钉钉.md"
cp "$root/docs/LOCAL_WORKSPACE.md" "$kit/本地资料与提醒.md"
"$root/build/venv/bin/python" - "$kit/ThirdParty.txt" <<'PY'
from pathlib import Path
import sys
from importlib.metadata import distributions
with Path(sys.argv[1]).open("w",encoding="utf-8") as target:
    print("WCG build and runtime components. SQLite is in the public domain. sqlite-vec is distributed under Apache-2.0 (see LICENSE).",file=target)
    for d in sorted(distributions(), key=lambda item:item.name.lower()):
        if d.name.lower() in {"pip","wecomcatch","ruff"}:
            continue
        print("\n\n"+d.name+" "+d.version,file=target)
        for path in d.files or []:
            if path.name.upper().startswith(("LICENSE","LICENCE","NOTICE","COPYING")):
                print(path.locate().read_text(errors="replace"),file=target)
    for key in ["python@3.14/LICENSE","openssl@3/LICENSE.txt","xz/COPYING","xz/COPYING.0BSD","mpdecimal/COPYRIGHT.txt","zstd/LICENSE"]:
        path=Path("/opt/homebrew/opt")/key
        if path.is_file():
            print("\n"+key+"\n"+path.read_text(errors="replace"),file=target)
PY
cp "$kit/先读我.md" "$kit/LICENSE" "$kit/ThirdParty.txt" "$volume/"
hdiutil create -srcfolder "$volume" -volname "WCG $version" -format UDZO -fs HFS+ "$kit/$name.dmg"
hdiutil verify -quiet "$kit/$name.dmg"
"$root/build/venv/bin/python" -m zipfile -c "$scratch/$name-kit.zip" "$kit"
unzip -tq "$scratch/$name-kit.zip"
cp "$kit/$name.dmg" "$scratch/$name-kit.zip" "$out/"
shasum -a 256 "$out/$name.dmg" "$out/$name-kit.zip"
