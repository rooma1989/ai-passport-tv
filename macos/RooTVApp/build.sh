#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

OUT_DIR="$REPO_ROOT/build-macos"
VERSION="0.5.11"
ICON_PATH="$REPO_ROOT/packaging/desktop/icons/rootv.icns"
ARCH=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --out)
            OUT_DIR="$2"
            shift 2
            ;;
        --version)
            VERSION="$2"
            shift 2
            ;;
        --icon)
            ICON_PATH="$2"
            shift 2
            ;;
        --arch)
            ARCH="$2"
            shift 2
            ;;
        -h|--help)
            cat <<EOF
Usage: $(basename "$0") [--out DIR] [--version VER] [--icon ICNS] [--arch arm64|x86_64]
EOF
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            exit 2
            ;;
    esac
done

if [[ -z "$ARCH" ]]; then
    RAW_ARCH="$(uname -m)"
    case "$RAW_ARCH" in
        arm64|aarch64) ARCH="arm64" ;;
        x86_64|amd64)  ARCH="x86_64" ;;
        *)
            echo "Unsupported macOS architecture: $RAW_ARCH" >&2
            exit 1
            ;;
    esac
fi

NUMERIC_VERSION="${VERSION%%-*}"
if [[ -z "$NUMERIC_VERSION" ]]; then
    NUMERIC_VERSION="0.5.11"
fi

mkdir -p "$OUT_DIR"
APP_DIR="$OUT_DIR/RooTV.app"
CONTENTS_DIR="$APP_DIR/Contents"
MACOS_DIR="$CONTENTS_DIR/MacOS"
RESOURCES_DIR="$CONTENTS_DIR/Resources"

rm -rf "$APP_DIR"
mkdir -p "$MACOS_DIR" "$RESOURCES_DIR"

SWIFT_SOURCES=(
    "$SCRIPT_DIR/main.swift"
    "$SCRIPT_DIR/AppDelegate.swift"
    "$SCRIPT_DIR/ControlClient.swift"
    "$SCRIPT_DIR/MainWindowController.swift"
    "$SCRIPT_DIR/WebSniffWindowController.swift"
    "$SCRIPT_DIR/CNPlatformWindowController.swift"
    "$SCRIPT_DIR/PhoneQRWindowController.swift"
    "$SCRIPT_DIR/SpotlightIndexer.swift"
)

echo "Compiling RooTV.app ($ARCH-apple-macosx12.0)..."
swiftc -O \
    -target "${ARCH}-apple-macosx12.0" \
    -framework Cocoa \
    -framework WebKit \
    -framework MediaPlayer \
    -framework Carbon \
    -framework UserNotifications \
    -framework LocalAuthentication \
    -framework Security \
    -framework CoreSpotlight \
    -framework UniformTypeIdentifiers \
    -o "$MACOS_DIR/RooTV" \
    "${SWIFT_SOURCES[@]}"

ICON_PLIST_ENTRY=""
if [[ -n "$ICON_PATH" && -f "$ICON_PATH" ]]; then
    cp "$ICON_PATH" "$RESOURCES_DIR/rootv.icns"
    ICON_PLIST_ENTRY=$'    <key>CFBundleIconFile</key>\n    <string>rootv.icns</string>'
fi

cat > "$CONTENTS_DIR/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>en</string>
    <key>CFBundleDisplayName</key>
    <string>RooTV</string>
    <key>CFBundleExecutable</key>
    <string>RooTV</string>
    <key>CFBundleIdentifier</key>
    <string>io.github.ai-passport-tv.RooTV</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleLocalizations</key>
    <array>
        <string>en</string>
        <string>zh-Hans</string>
    </array>
    <key>CFBundleName</key>
    <string>RooTV</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleURLTypes</key>
    <array>
        <dict>
            <key>CFBundleURLName</key>
            <string>io.github.ai-passport-tv.RooTV.url</string>
            <key>CFBundleURLSchemes</key>
            <array>
                <string>rootv</string>
            </array>
        </dict>
    </array>
    <key>CFBundleDocumentTypes</key>
    <array>
        <dict>
            <key>CFBundleTypeName</key>
            <string>Video File</string>
            <key>CFBundleTypeRole</key>
            <string>Viewer</string>
            <key>LSHandlerRank</key>
            <string>Alternate</string>
            <key>CFBundleTypeExtensions</key>
            <array>
                <string>mp4</string>
                <string>mkv</string>
                <string>mov</string>
                <string>m4v</string>
                <string>webm</string>
                <string>m3u8</string>
            </array>
            <key>LSItemContentTypes</key>
            <array>
                <string>public.mpeg-4</string>
                <string>com.apple.quicktime-movie</string>
                <string>org.matroska.mkv</string>
                <string>org.webmproject.webm</string>
                <string>public.m3u-playlist</string>
                <string>public.movie</string>
            </array>
        </dict>
    </array>
    <key>CFBundleShortVersionString</key>
    <string>${NUMERIC_VERSION}</string>
    <key>CFBundleVersion</key>
    <string>${NUMERIC_VERSION}</string>
${ICON_PLIST_ENTRY}
    <key>LSApplicationCategoryType</key>
    <string>public.app-category.entertainment</string>
    <key>LSHasLocalizedDisplayName</key>
    <true/>
    <key>LSMinimumSystemVersion</key>
    <string>12.0</string>
    <key>LSUIElement</key>
    <false/>
    <key>NSAppSleepDisabled</key>
    <true/>
    <key>NSAppTransportSecurity</key>
    <dict>
        <key>NSAllowsLocalNetworking</key>
        <true/>
    </dict>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSHumanReadableCopyright</key>
    <string>MIT licence. See NOTICE.txt.</string>
    <key>NSLocalNetworkUsageDescription</key>
    <string>小鼠电视要连接家里网络上的小电视和片源。RooTV connects to the TV devices and video sources on your home network.</string>
</dict>
</plist>
EOF

if command -v codesign >/dev/null 2>&1; then
    echo "Ad-hoc signing $APP_DIR..."
    codesign --force --sign - --timestamp=none "$APP_DIR"
fi

echo "Built $APP_DIR"
