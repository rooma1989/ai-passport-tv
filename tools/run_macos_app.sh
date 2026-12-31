#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
APP_SOURCE_DIR="$REPO_ROOT/macos/RooTVApp"
BUILD_OUT="$REPO_ROOT/build-macos"
APP_BUNDLE="$BUILD_OUT/RooTV.app"
APP_BIN="$APP_BUNDLE/Contents/MacOS/RooTV"

CHECK_ONLY=0
EXTRA_ARGS=()

for arg in "$@"; do
    if [[ "$arg" == "--check" ]]; then
        CHECK_ONLY=1
    else
        EXTRA_ARGS+=("$arg")
    fi
done

if ! command -v swiftc >/dev/null 2>&1; then
    echo "Error: swiftc not found. Install Xcode or Command Line Tools." >&2
    exit 1
fi

if [[ ! -x "$APP_SOURCE_DIR/build.sh" ]]; then
    echo "Error: $APP_SOURCE_DIR/build.sh is missing or not executable." >&2
    exit 1
fi

if [[ "$CHECK_ONLY" -eq 1 ]]; then
    RAW_ARCH="$(uname -m)"
    case "$RAW_ARCH" in
        arm64|aarch64) ARCH="arm64" ;;
        x86_64|amd64)  ARCH="x86_64" ;;
        *) ARCH="$RAW_ARCH" ;;
    esac
    swiftc -typecheck \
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
        "$APP_SOURCE_DIR/main.swift" \
        "$APP_SOURCE_DIR/AppDelegate.swift" \
        "$APP_SOURCE_DIR/ControlClient.swift" \
        "$APP_SOURCE_DIR/MainWindowController.swift" \
        "$APP_SOURCE_DIR/WebSniffWindowController.swift" \
        "$APP_SOURCE_DIR/CNPlatformWindowController.swift" \
        "$APP_SOURCE_DIR/PhoneQRWindowController.swift" \
        "$APP_SOURCE_DIR/SpotlightIndexer.swift"
    echo "run_macos_app.sh --check: PASS (swiftc typecheck ok)"
    exit 0
fi

NEEDS_BUILD=0
if [[ ! -x "$APP_BIN" ]]; then
    NEEDS_BUILD=1
else
    for src in "$APP_SOURCE_DIR"/*.swift "$APP_SOURCE_DIR/build.sh"; do
        if [[ "$src" -nt "$APP_BIN" ]]; then
            NEEDS_BUILD=1
            break
        fi
    done
fi

if [[ "$NEEDS_BUILD" -eq 1 ]]; then
    "$APP_SOURCE_DIR/build.sh" --out "$BUILD_OUT"
fi

export ROOTV_REPO="$REPO_ROOT"
export ROOTV_DEV_CORE="${ROOTV_DEV_CORE:-1}"

if [[ ${#EXTRA_ARGS[@]} -gt 0 ]]; then
    exec "$APP_BIN" --dev "${EXTRA_ARGS[@]}"
else
    exec "$APP_BIN" --dev
fi
