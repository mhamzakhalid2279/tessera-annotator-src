#!/usr/bin/env bash
# Build Tessera.app and a .dmg on macOS (Apple Silicon or Intel — builds for the
# machine it runs on).
#
#   bash packaging/build_macos.sh [--with-models <folder>]
#
# Unsigned builds open with right-click → Open the first time. To sign and
# notarize, set MACOS_SIGN_ID (and NOTARY_PROFILE for notarytool).
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}
if [ "${1:-}" = "--with-models" ]; then export TESSERA_BUNDLE_MODELS="$(cd "$2" && pwd)"; fi

VERSION=$($PY -c "import sys; sys.path.insert(0,'tessera'); import config; print(config.VERSION)")
ARCH=$(uname -m)
echo "Building Tessera $VERSION for macOS $ARCH"

$PY -m PyInstaller packaging/tessera.spec --noconfirm --distpath dist --workpath build

APP=dist/Tessera.app
if [ -n "${MACOS_SIGN_ID:-}" ]; then
  codesign --deep --force --options runtime --timestamp --sign "$MACOS_SIGN_ID" "$APP"
fi

DMG=dist/Tessera-$VERSION-macos-$ARCH.dmg
rm -f "$DMG"
STAGE=$(mktemp -d)
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "Tessera $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
rm -rf "$STAGE"

if [ -n "${MACOS_SIGN_ID:-}" ] && [ -n "${NOTARY_PROFILE:-}" ]; then
  xcrun notarytool submit "$DMG" --keychain-profile "$NOTARY_PROFILE" --wait
  xcrun stapler staple "$DMG"
fi
echo "Built $DMG"
