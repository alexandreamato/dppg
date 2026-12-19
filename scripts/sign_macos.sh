#!/bin/bash
# Build, sign and notarize the macOS application, so that it opens with a
# double click on any Mac (no "unidentified developer" warning).
#
#   scripts/sign_macos.sh [--upload vX.Y.Z]
#
# Needs, on this Mac:
#   - a "Developer ID Application" certificate in the Keychain;
#   - an App Store Connect API key for the notary service, given by the
#     variables ASC_KEY_PATH, ASC_KEY_ID and ASC_ISSUER_ID, or by a file that
#     sets them, named in DPPG_NOTARY_ENV;
#   - a Python with the requirements and PyInstaller (PYTHON, default python3).
#
# --upload replaces the macOS zip of that GitHub release with the signed one.
set -euo pipefail
cd "$(dirname "$0")/.."

UPLOAD=""
if [ "${1:-}" = "--upload" ]; then UPLOAD="${2:?release tag}"; fi
PYTHON="${PYTHON:-python3}"
OUT="${DPPG_BUILD_DIR:-$(mktemp -d)}"
APP="$OUT/dist/DPPG Manager.app"
ZIP="$OUT/DPPG-Manager-macOS.zip"

if [ -n "${DPPG_NOTARY_ENV:-}" ]; then set -a; . "$DPPG_NOTARY_ENV"; set +a; fi
: "${ASC_KEY_PATH:?notary key}" "${ASC_KEY_ID:?notary key id}" "${ASC_ISSUER_ID:?notary issuer}"

# Two certificates with the same name may exist: pick one by its hash.
IDENTITY=$(security find-identity -v -p codesigning | awk '/Developer ID Application/{print $2; exit}')
[ -n "$IDENTITY" ] || { echo "No Developer ID Application certificate in the Keychain"; exit 1; }

echo "== build =="
DPPG_CODESIGN_IDENTITY="$IDENTITY" "$PYTHON" -m PyInstaller dppg_manager.spec \
    --clean --noconfirm --distpath "$OUT/dist" --workpath "$OUT/work" >"$OUT/build.log" 2>&1 \
    || { tail -30 "$OUT/build.log"; exit 1; }

echo "== signature =="
codesign --verify --strict --deep "$APP"
codesign -dv "$APP" 2>&1 | grep -E "flags|TeamIdentifier"

echo "== self-test of the signed application =="
"$APP/Contents/MacOS/DPPG Manager" --self-test

echo "== notarization (Apple) =="
ditto -c -k --keepParent "$APP" "$ZIP"
xcrun notarytool submit "$ZIP" --key "$ASC_KEY_PATH" --key-id "$ASC_KEY_ID" \
    --issuer "$ASC_ISSUER_ID" --wait | grep -E "status:|id:" | sort -u
xcrun stapler staple "$APP"
rm "$ZIP"; ditto -c -k --keepParent "$APP" "$ZIP"
spctl --assess --type execute -v "$APP"

echo "== $ZIP =="
if [ -n "$UPLOAD" ]; then
    gh release upload "$UPLOAD" "$ZIP" --clobber
    echo "Uploaded to release $UPLOAD"
fi
