#!/usr/bin/env bash
# Build 7 percent.app and distributable 7 percent.dmg on macOS.
# MUST be executed on macOS (cannot cross-compile macOS bundles from Windows/Linux).
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Error: macOS packaging must be run on macOS." >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT_DIR"

echo "Building 7 percent for macOS from: $ROOT_DIR"

if [[ ! -d ".venv" ]]; then
  python3 -m venv .venv
fi
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt

# Generate PNG icon set and convert to 7 percent.icns using macOS iconutil
python assets/generate_icons.py
ICONSET_DIR="$ROOT_DIR/assets/7 percent.iconset"
rm -rf "$ICONSET_DIR"
mkdir -p "$ICONSET_DIR"
cp "$ROOT_DIR/assets/icon_16.png"  "$ICONSET_DIR/icon_16x16.png"
cp "$ROOT_DIR/assets/icon_32.png"  "$ICONSET_DIR/icon_16x16@2x.png"
cp "$ROOT_DIR/assets/icon_32.png"  "$ICONSET_DIR/icon_32x32.png"
cp "$ROOT_DIR/assets/icon_64.png"  "$ICONSET_DIR/icon_32x32@2x.png"
cp "$ROOT_DIR/assets/icon_128.png" "$ICONSET_DIR/icon_128x128.png"
cp "$ROOT_DIR/assets/icon_256.png" "$ICONSET_DIR/icon_128x128@2x.png"
cp "$ROOT_DIR/assets/icon_256.png" "$ICONSET_DIR/icon_256x256.png"
cp "$ROOT_DIR/assets/icon_512.png" "$ICONSET_DIR/icon_256x256@2x.png"
cp "$ROOT_DIR/assets/icon_512.png" "$ICONSET_DIR/icon_512x512.png"
iconutil -c icns "$ICONSET_DIR" -o "$ROOT_DIR/assets/7 percent.icns"
rm -rf "$ICONSET_DIR"

# Build 7 percent.app with PyInstaller
pyinstaller --clean --noconfirm "$ROOT_DIR/packaging/macos/7Percent.spec"

APP_PATH="$ROOT_DIR/dist/7 percent.app"

# Optional code signing (set SIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)")
if [[ -n "${SIGN_IDENTITY:-}" ]]; then
  echo "Signing $APP_PATH with $SIGN_IDENTITY..."
  codesign --force --deep --options runtime \
    --entitlements "$ROOT_DIR/packaging/macos/entitlements.plist" \
    --sign "$SIGN_IDENTITY" \
    "$APP_PATH"
  codesign --verify --deep --strict --verbose=2 "$APP_PATH"
fi

# Create styled distributable DMG using macOS hdiutil + Finder AppleScript layout
if [[ ! -d "$APP_PATH" ]]; then
  echo "Error: App bundle not found at $APP_PATH" >&2
  exit 1
fi

DMG_STAGING="$ROOT_DIR/dist/dmg_staging"
RW_DMG="$ROOT_DIR/dist/7-percent-temp.dmg"
DMG_PATH="$ROOT_DIR/dist/7-percent-1.0.0.dmg"
VOL_NAME="7 percent"
BG_IMAGE="$ROOT_DIR/assets/dmg_background.png"

rm -rf "$DMG_STAGING" "$RW_DMG" "$DMG_PATH"

# Detach any leftover mounted volume with the same name so Finder doesn't rename it
if [[ -d "/Volumes/$VOL_NAME" ]]; then
  hdiutil detach "/Volumes/$VOL_NAME" -quiet || hdiutil detach "/Volumes/$VOL_NAME" -force -quiet || true
fi

mkdir -p "$DMG_STAGING"
cp -R "$APP_PATH" "$DMG_STAGING/"
ln -s /Applications "$DMG_STAGING/Applications"

if [[ -f "$BG_IMAGE" ]]; then
  mkdir -p "$DMG_STAGING/.background"
  cp "$BG_IMAGE" "$DMG_STAGING/.background/dmg_background.png"
fi

# Give the mounted DMG volume itself the custom green battery icon when available
if [[ -f "$ROOT_DIR/assets/7 percent.icns" ]]; then
  cp "$ROOT_DIR/assets/7 percent.icns" "$DMG_STAGING/.VolumeIcon.icns"
fi

# Compute staging size and add 64 MB headroom so Finder always has space to save .DS_Store
STAGING_MB="$(du -sm "$DMG_STAGING" | awk '{print $1}')"
DMG_SIZE_MB="$((STAGING_MB + 64))"

# Create writable HFS+ DMG so Finder can save window size, background, and icon positions
hdiutil create \
  -volname "$VOL_NAME" \
  -srcfolder "$DMG_STAGING" \
  -fs HFS+ \
  -size "${DMG_SIZE_MB}m" \
  -ov -format UDRW \
  "$RW_DMG"
rm -rf "$DMG_STAGING"

# Attach and parse the real device + mount path (handles spaces and "7 percent 1" suffixes)
ATTACH_OUT="$(hdiutil attach -readwrite -noverify -noautoopen "$RW_DMG")"
echo "$ATTACH_OUT"
DEVICE="$(echo "$ATTACH_OUT" | awk '/^\/dev\// {print $1; exit}')"
MOUNT_DIR="$(echo "$ATTACH_OUT" | sed -n 's/.*\(\/Volumes\/.*\)$/\1/p' | tail -n 1)"

if [[ -z "$DEVICE" || -z "$MOUNT_DIR" || ! -d "$MOUNT_DIR" ]]; then
  echo "Error: Failed to attach writable DMG ($RW_DMG)." >&2
  exit 1
fi

ACTUAL_VOL_NAME="$(basename "$MOUNT_DIR")"
if [[ -f "$MOUNT_DIR/.background/dmg_background.png" ]]; then
  BG_FILE_PATH="$MOUNT_DIR/.background/dmg_background.png"
else
  BG_FILE_PATH=""
fi

# Ensure Finder styling always detaches cleanly on exit if something fails mid-way
cleanup_mount() {
  if [[ -n "${DEVICE:-}" ]]; then
    hdiutil detach "$DEVICE" -quiet 2>/dev/null || hdiutil detach "$DEVICE" -force -quiet 2>/dev/null || true
  fi
}
trap cleanup_mount EXIT

# Apply custom volume icon before Finder opens the window
if command -v SetFile >/dev/null 2>&1 && [[ -f "$MOUNT_DIR/.VolumeIcon.icns" ]]; then
  SetFile -c icnC "$MOUNT_DIR/.VolumeIcon.icns" || true
  SetFile -a C "$MOUNT_DIR" || true
fi

# Give Finder a moment to mount the volume, then apply layout and icon positions.
# Background picture is isolated in try/on error so icon placement always succeeds.
sleep 2
AS_ERR="$(mktemp)"
if ! osascript <<APPLESCRIPT 2>"$AS_ERR"
set volName to "$ACTUAL_VOL_NAME"
set bgPosixPath to "$BG_FILE_PATH"

tell application "Finder"
  repeat with i from 1 to 10
    if exists disk volName then exit repeat
    delay 0.5
  end repeat

  tell disk volName
    open
    delay 1
    set current view of container window to icon view
    set toolbar visible of container window to false
    set statusbar visible of container window to false
    try
      set pathbar visible of container window to false
    end try
    try
      set sidebar width of container window to 0
    end try
    set the bounds of container window to {260, 180, 920, 608}

    set viewOptions to the icon view options of container window
    set arrangement of viewOptions to not arranged
    set icon size of viewOptions to 104
    set text size of viewOptions to 13
    try
      set label position of viewOptions to bottom
    end try

    -- Center icons in the 660x400 content area (app slightly left, Applications slightly right)
    set position of item "7 percent.app" of container window to {210, 185}
    set position of item "Applications" of container window to {450, 185}

    -- Set background picture (try relative HFS path first, then POSIX alias fallback)
    if bgPosixPath is not "" then
      try
        set background picture of viewOptions to file ".background:dmg_background.png"
      on error
        try
          set background picture of viewOptions to (POSIX file bgPosixPath as alias)
        end try
      end try
    end if

    -- Re-assert positions and flush .DS_Store
    set position of item "7 percent.app" of container window to {210, 185}
    set position of item "Applications" of container window to {450, 185}
    update without registering applications
    delay 2
    close
    open
    delay 1
    set position of item "7 percent.app" of container window to {210, 185}
    set position of item "Applications" of container window to {450, 185}
    update without registering applications
    delay 2
    close
  end tell
end tell
APPLESCRIPT
then
  echo "Warning: Finder layout styling did not complete:" >&2
  cat "$AS_ERR" >&2
  if grep -q -- "-1743" "$AS_ERR"; then
    echo "Tip: Allow Terminal to control Finder in System Settings -> Privacy & Security -> Automation." >&2
  fi
fi
rm -f "$AS_ERR"

# Hide .background AFTER Finder has referenced it and written .DS_Store
if [[ -d "$MOUNT_DIR/.background" ]]; then
  chflags hidden "$MOUNT_DIR/.background" 2>/dev/null || true
  if command -v SetFile >/dev/null 2>&1; then
    SetFile -a V "$MOUNT_DIR/.background" 2>/dev/null || true
  fi
fi

if [[ -f "$MOUNT_DIR/.DS_Store" ]]; then
  echo "Verified: Finder .DS_Store layout saved."
else
  echo "Warning: .DS_Store was not found on mounted DMG; Finder layout may not have been saved." >&2
fi

chmod -Rf go-w "$MOUNT_DIR" 2>/dev/null || true
sync
sleep 2

# Detach with retry so Finder releases the volume cleanly
for attempt in 1 2 3; do
  if hdiutil detach "$DEVICE" -quiet; then
    DEVICE=""
    break
  fi
  sleep 2
done
if [[ -n "$DEVICE" ]]; then
  hdiutil detach "$DEVICE" -force -quiet || true
  DEVICE=""
fi
trap - EXIT

# Convert to final compressed read-only DMG
hdiutil convert "$RW_DMG" -format UDZO -imagekey zlib-level=9 -ov -o "$DMG_PATH"
rm -f "$RW_DMG"


echo ""
echo "Build complete!"
echo "  App bundle: $APP_PATH"
echo "  DMG image:  $DMG_PATH"
echo ""
echo "For notarization after Developer ID signing:"
echo "  xcrun notarytool submit \"$DMG_PATH\" --apple-id YOUR_ID --team-id TEAMID --password APP_PW --wait"
echo "  xcrun stapler staple \"$DMG_PATH\""
