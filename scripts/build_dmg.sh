#!/usr/bin/env bash
# Build, sign, test and package Freefall. Must run on an Intel macOS machine (or the CI runner).
set -euo pipefail
cd "$(dirname "$0")/.."
export MACOSX_DEPLOYMENT_TARGET=12.3
[ "$(uname -s)" = "Darwin" ] && [ "$(uname -m)" = "x86_64" ] || { echo "Run this on an Intel Mac."; exit 1; }
PY="${PYTHON:-python3}"
APP="dist/Freefall.app"
BIN="$APP/Contents/MacOS/Freefall"

"$PY" -m pytest -q tests
[ -x build/llama-server ] || bash scripts/build_llama.sh
rm -rf dist build/pyinstaller build/stage
"$PY" -m PyInstaller --noconfirm --clean --workpath build/pyinstaller --distpath dist packaging/Freefall.spec

# Signing: Developer ID when provided, otherwise ad-hoc (and the report says so).
if [ -n "${SIGN_IDENTITY:-}" ]; then
  codesign --force --deep --timestamp --options runtime --entitlements packaging/entitlements.plist -s "$SIGN_IDENTITY" "$APP"
  SIGNING="Developer ID: $SIGN_IDENTITY"
else
  codesign --force --deep -s - "$APP"
  SIGNING="ad-hoc (not identified by Apple)"
fi
codesign --verify --deep --strict "$APP"
"$PY" scripts/check_bundle.py "$APP"

# Real-model smoke test against the PACKAGED brain.
MODEL="${SMOKE_MODEL:-build/smoke.gguf}"
[ -f "$MODEL" ] || curl -fL --retry 3 -o "$MODEL" \
  https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf
"$PY" scripts/smoke_test.py --model "$MODEL" -- "$BIN" --brain
FREEFALL_HOME="$(mktemp -d)" "$BIN" --ui-smoke

mkdir -p build/stage
cp -R "$APP" build/stage/
ln -s /Applications build/stage/Applications
hdiutil create -volname Freefall -srcfolder build/stage -ov -format UDZO dist/Freefall.dmg

NOTARIZED="skipped (no Developer ID / Apple credentials)"
if [ -n "${SIGN_IDENTITY:-}" ] && [ -n "${APPLE_ID:-}" ] && [ -n "${APPLE_TEAM_ID:-}" ] && [ -n "${APPLE_APP_PASSWORD:-}" ]; then
  xcrun notarytool submit dist/Freefall.dmg --apple-id "$APPLE_ID" --team-id "$APPLE_TEAM_ID" --password "$APPLE_APP_PASSWORD" --wait
  xcrun stapler staple dist/Freefall.dmg
  xcrun stapler validate dist/Freefall.dmg
  NOTARIZED="yes (stapled)"
fi

# Verify what users will actually open.
hdiutil verify dist/Freefall.dmg
MOUNT="$(mktemp -d)"
hdiutil attach dist/Freefall.dmg -nobrowse -readonly -mountpoint "$MOUNT"
trap 'hdiutil detach "$MOUNT" >/dev/null 2>&1 || true' EXIT
test -L "$MOUNT/Applications"
"$PY" scripts/check_bundle.py "$MOUNT/Freefall.app"
"$PY" scripts/smoke_test.py --model "$MODEL" -- "$MOUNT/Freefall.app/Contents/MacOS/Freefall" --brain

(cd dist && shasum -a 256 Freefall.dmg > SHA256SUMS)
{
  echo "Freefall build report"
  echo "Commit:        ${GITHUB_SHA:-$(git rev-parse HEAD 2>/dev/null || echo unknown)}"
  echo "Built on:      macOS $(sw_vers -productVersion) $(uname -m)"
  echo "Architecture:  x86_64"
  echo "Minimum macOS: 12.3 (every bundled binary checked)"
  echo "Signing:       $SIGNING"
  echo "Notarization:  $NOTARIZED"
  echo "DMG size:      $(du -h dist/Freefall.dmg | cut -f1)"
  echo "SHA256:        $(cut -d' ' -f1 dist/SHA256SUMS)"
  echo "Smoke test:    PASS (packaged and mounted app, real model, 25*16=400; app<->brain ping)"
  echo "NOT TESTED:    running on macOS 12.7.6 hardware, permissions, GUI control, voice. See README."
} | tee dist/BUILD_REPORT.txt
