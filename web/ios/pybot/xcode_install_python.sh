#!/bin/bash
# Xcode "Install Python (pybot)" build phase: copies the Python stdlib, the
# bot payload (shengji package, fly.toml, weights), offline_bot.py and the
# SDK's numpy into App.app/python, then turns every .so into a signed framework
# (Python-Apple-support's utils.sh), the layout the App Store accepts.
# build_payload.sh and build_fast_ext.sh must have run, from the sources of
# this checkout: the build stops here, before packaging anything, when a part
# is missing or was built from inputs that have since changed (inputs.sh).
set -euo pipefail
PYBOT="$PROJECT_DIR/../pybot"
if [ ! -d "$PYBOT/Python.xcframework" ] || [ ! -d "$PYBOT/payload" ]; then
  echo "error: the offline bot payload is not built; run web/ios/pybot/build_payload.sh <weights dir> (its header lists the steps)"
  exit 1
fi
case "$EFFECTIVE_PLATFORM_NAME" in
  -iphonesimulator) SITE=iphonesimulator ;;
  -iphoneos) SITE=iphoneos ;;
  *) echo "error: unsupported platform $EFFECTIVE_PLATFORM_NAME"; exit 1 ;;
esac
if [ ! -d "$PYBOT/fast/$SITE" ]; then
  echo "error: the compiled engine for $SITE is not built; run web/ios/pybot/build_fast_ext.sh <cython>"
  exit 1
fi
if ! "$PYBOT/inputs.sh" check payload "$PYBOT/payload"; then
  echo "error: rerun web/ios/pybot/build_payload.sh (with no argument it reuses the built weights)"
  exit 1
fi
if ! "$PYBOT/inputs.sh" check fast "$PYBOT/fast"; then
  echo "error: rerun web/ios/pybot/build_fast_ext.sh <cython>"
  exit 1
fi
IDENTITY="$("$PYBOT/inputs.sh" identity "$PYBOT/payload" "$PYBOT/fast" "$PYBOT/offline_bot.py")"
echo "pybot bundle: inputs $IDENTITY (payload $("$PYBOT/inputs.sh" identity "$PYBOT/payload"), fast $("$PYBOT/inputs.sh" identity "$PYBOT/fast"))"
# A simulator build with signing off still needs ad-hoc signatures on arm64.
export EXPANDED_CODE_SIGN_IDENTITY="${EXPANDED_CODE_SIGN_IDENTITY:--}"
[ -n "$EXPANDED_CODE_SIGN_IDENTITY" ] || EXPANDED_CODE_SIGN_IDENTITY=-
set +u  # utils.sh reads unset Xcode variables
export EXPANDED_CODE_SIGN_IDENTITY_NAME="${EXPANDED_CODE_SIGN_IDENTITY_NAME:-ad-hoc}"
source "$PYBOT/Python.xcframework/build/utils.sh"
set -u
# utils.sh resolves the xcframework relative to PROJECT_DIR
REL="../pybot/Python.xcframework"
install_stdlib "$REL"
DEST="$CODESIGNING_FOLDER_PATH/python"
PYVER=$(ls -1 "$DEST/lib" | grep -E "^python3\.[0-9]+$")
# the stdlib's own tests and the GUI and installer packages are never imported
for d in test idlelib tkinter turtledemo ensurepip; do
  rm -rf "$DEST/lib/$PYVER/$d"
done
rsync -a --delete --exclude '__pycache__' "$PYBOT/payload/" "$DEST/app/"
cp "$PYBOT/offline_bot.py" "$DEST/app/offline_bot.py"
echo "$IDENTITY" > "$DEST/app/BUNDLE_INPUTS"
# Only the build host compiles extensions and checks types. Sender-only
# filters also retire development files from incremental app bundles.
rsync -a --delete --exclude '__pycache__' --exclude 'tests/' \
  --filter='-s *.a' --filter='-s *.pyi' --filter='-s *.pxd' --filter='-s *.h' \
  "$PYBOT/site/$SITE/" "$DEST/app_packages/"
rsync -a "$PYBOT/fast/$SITE/" "$DEST/app/"
process_dylibs "$REL" "python/lib/$PYVER/lib-dynload"
process_dylibs "$REL" python/app_packages
process_dylibs "$REL" python/app
# App Store validation refuses static libraries anywhere in the bundle and a
# framework whose binary needs a later iOS than its Info.plist declares.
STRAY=$(find "$CODESIGNING_FOLDER_PATH" -name '*.a' -print)
[ -z "$STRAY" ] || { echo "error: static libraries in the bundle: $STRAY"; exit 1; }
# The min-OS check covers device bundles only: those are what the App Store
# validates. The arm64 simulator's floor is iOS 14, so BeeWare's simulator
# slice is built for 14.0 while the shared framework plist template says 13.0.
[ "$SITE" = iphoneos ] || exit 0
for fw in "$CODESIGNING_FOLDER_PATH"/Frameworks/*.framework; do
  [ -f "$fw/Info.plist" ] || continue
  exe=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$fw/Info.plist")
  want=$(/usr/libexec/PlistBuddy -c 'Print :MinimumOSVersion' "$fw/Info.plist" 2>/dev/null || true)
  got=$(xcrun vtool -show-build "$fw/$exe" 2>/dev/null | awk '/minos/{print $2; exit}')
  [ -z "$want" ] || [ -z "$got" ] || [ "$(printf '%s\n%s\n' "$got" "$want" | sort -V | tail -1)" = "$want" ] \
    || { echo "error: $(basename "$fw") binary needs iOS $got but declares $want"; exit 1; }
done
