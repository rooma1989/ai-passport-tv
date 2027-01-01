"""Tests for the native macOS Swift shell (`macos/RooTVApp`)."""

from __future__ import annotations

import plistlib
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MACOS_APP_DIR = ROOT / "macos" / "RooTVApp"
BUILD_SH = MACOS_APP_DIR / "build.sh"
RUN_SH = ROOT / "tools" / "run_macos_app.sh"
CONTROL_SWIFT = MACOS_APP_DIR / "ControlClient.swift"
MAIN_SWIFT = MACOS_APP_DIR / "main.swift"
MAIN_WINDOW_SWIFT = MACOS_APP_DIR / "MainWindowController.swift"
APP_DELEGATE_SWIFT = MACOS_APP_DIR / "AppDelegate.swift"
CN_WINDOW_SWIFT = MACOS_APP_DIR / "CNPlatformWindowController.swift"
SPOTLIGHT_SWIFT = MACOS_APP_DIR / "SpotlightIndexer.swift"
BUILD_PY = ROOT / "packaging" / "desktop" / "build.py"

sys.path.insert(0, str(ROOT))
from server.selfhost import control as selfhost_control  # noqa: E402

MACHO_MAGICS = {
    b"\xcf\xfa\xed\xfe",
    b"\xce\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"\xbe\xba\xfe\xca",
    b"\xfe\xed\xfa\xcf",
    b"\xfe\xed\xfa\xce",
}


class ControlContractTests(unittest.TestCase):
    def test_all_swift_control_paths_exist_in_server_control(self):
        swift_text = CONTROL_SWIFT.read_text(encoding="utf-8")
        used_paths = sorted(set(re.findall(r'"/local/v1/([a-zA-Z0-9_/-]+)"', swift_text)))
        self.assertTrue(used_paths, "ControlClient.swift should call /local/v1/... endpoints")

        known_routes = {route for _, route in selfhost_control.ROUTES}
        for path in used_paths:
            self.assertIn(path, known_routes, f"/local/v1/{path} is missing from server/selfhost/control.py ROUTES")

    def test_build_py_exposes_macos_shell_option(self):
        result = subprocess.run(
            [sys.executable, str(BUILD_PY), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--macos-shell", result.stdout)
        self.assertIn("native", result.stdout)
        self.assertIn("tray", result.stdout)


class HardeningContractTests(unittest.TestCase):
    def test_c2_file_pickers_and_downloads(self):
        main_src = MAIN_WINDOW_SWIFT.read_text(encoding="utf-8")
        self.assertIn("runOpenPanelWith parameters: WKOpenPanelParameters", main_src)
        self.assertIn("NSOpenPanel()", main_src)
        self.assertIn("WKDownloadDelegate", main_src)
        self.assertIn("navigationAction.shouldPerformDownload", main_src)
        self.assertIn("decidePolicyFor navigationResponse: WKNavigationResponse", main_src)
        self.assertIn("!navigationResponse.canShowMIMEType", main_src)
        self.assertIn("content-disposition", main_src)
        self.assertIn("didBecome download: WKDownload", main_src)
        self.assertIn("NSSavePanel()", main_src)
        self.assertIn('nsError.domain == "WebKitErrorDomain" && nsError.code == 102', main_src)

    def test_c5_global_hotkeys_off_by_default_and_non_colliding(self):
        app_src = APP_DELEGATE_SWIFT.read_text(encoding="utf-8")
        self.assertIn('"globalHotKeysEnabled"', app_src)
        self.assertIn("启用全局快捷键 (⌃⌥⌘K/P/H)", app_src)
        self.assertIn("if globalHotKeysEnabled {", app_src)
        self.assertIn("UInt32(controlKey | optionKey | cmdKey)", app_src)
        self.assertNotIn("UInt32(cmdKey | shiftKey)", app_src)
        self.assertIn("unregisterGlobalHotKeys()", app_src)

    def test_h7_app_ready_handshake_and_unicode_keychain_hash(self):
        main_src = MAIN_WINDOW_SWIFT.read_text(encoding="utf-8")
        app_src = APP_DELEGATE_SWIFT.read_text(encoding="utf-8")
        self.assertIn("import CryptoKit", main_src)
        self.assertIn("SHA256.hash", main_src)
        self.assertIn('"acct_" + hex.prefix(24)', main_src)
        self.assertIn('case "appReady":', main_src)
        self.assertIn("private var isAppReady = false", main_src)
        self.assertIn("private var consoleNavigation: WKNavigation?", main_src)
        self.assertIn("isSameOriginTVURL(url)", main_src)
        self.assertIn("pendingLocalFiles.last", main_src)
        self.assertIn("var hasPendingWork: Bool", main_src)
        self.assertIn("mainWindowController.hasPendingWork", app_src)

    def test_h8_sleep_assertion_fullscreen_guards_and_screen_clamp(self):
        main_src = MAIN_WINDOW_SWIFT.read_text(encoding="utf-8")
        app_src = APP_DELEGATE_SWIFT.read_text(encoding="utf-8")
        cn_src = CN_WINDOW_SWIFT.read_text(encoding="utf-8")
        self.assertIn("webViewWebContentProcessDidTerminate", main_src)
        self.assertIn("windowDidFailToExitFullScreen", main_src)
        self.assertIn("isTransitioningFullScreen", main_src)
        self.assertIn("clampedFrameOnVisibleScreen", main_src)
        self.assertIn("restoreNormalFrameBeforeQuit()", main_src)
        self.assertIn("mainWindowController.restoreNormalFrameBeforeQuit()", app_src)
        self.assertIn("pendingPipAfterFullScreen", cn_src)
        self.assertIn("clampedFrameOnVisibleScreen", cn_src)
        self.assertIn("fetchDataRecords(ofTypes: Self.cacheOnlyWebsiteDataTypes)", cn_src)
        self.assertIn("existing.isConnected", cn_src)

    def test_m9_boss_key_and_lock_pause_all_windows(self):
        main_src = MAIN_WINDOW_SWIFT.read_text(encoding="utf-8")
        app_src = APP_DELEGATE_SWIFT.read_text(encoding="utf-8")
        cn_src = CN_WINDOW_SWIFT.read_text(encoding="utf-8")
        self.assertIn("(win.isVisible || win.isMiniaturized)", app_src)
        self.assertIn("func pauseForSystemOrBossHide()", cn_src)
        self.assertIn("cnWindowController?.pauseForSystemOrBossHide()", main_src)
        self.assertIn("pauseSniffWindowIfActive()", main_src)
        self.assertIn("pauseMainPlayerIfActive()", main_src)

    def test_l3_clipboard_url_extraction_and_spotlight_item_route(self):
        app_src = APP_DELEGATE_SWIFT.read_text(encoding="utf-8")
        spot_src = SPOTLIGHT_SWIFT.read_text(encoding="utf-8")
        self.assertIn("extractMediaURL(from:", app_src)
        self.assertIn(r'https?://[^\s<>"]+', app_src)
        self.assertIn("BV[0-9A-Za-z]{10}", app_src)
        self.assertIn("if trimmed.hasPrefix(itemIDPrefix)", spot_src)
        self.assertIn("#/lib/local?open=", spot_src)

    def test_track_d_download_overwrite_and_webcontent_reload(self):
        main_src = MAIN_WINDOW_SWIFT.read_text(encoding="utf-8")
        dl_match = re.search(
            r"extension MainWindowController: WKDownloadDelegate \{(.+)\Z",
            main_src,
            re.DOTALL,
        )
        self.assertIsNotNone(dl_match, "WKDownloadDelegate extension missing")
        dl_body = dl_match.group(1)
        self.assertIn("FileManager.default.fileExists(atPath: dest.path)", dl_body)
        remove_idx = dl_body.find("FileManager.default.removeItem(at: dest)")
        complete_idx = dl_body.find("completionHandler(dest)")
        self.assertGreater(remove_idx, -1, "removeItem(at: dest) missing in WKDownloadDelegate")
        self.assertGreater(complete_idx, remove_idx, "removeItem(at: dest) must precede completionHandler(dest)")

        term_match = re.search(
            r"func webViewWebContentProcessDidTerminate\(_ webView: WKWebView\) \{(.+?)\n    \}",
            main_src,
            re.DOTALL,
        )
        self.assertIsNotNone(term_match, "webViewWebContentProcessDidTerminate missing")
        term_body = term_match.group(1)
        self.assertIn("if hasLoadedConsole, let activeURL = webView.url, isSameOriginTVURL(activeURL)", term_body)
        self.assertIn("consoleNavigation = webView.reload()", term_body)
        self.assertIn("hasLoadedConsole = false", term_body)
        self.assertNotIn("loadConsoleURL(", term_body)

    def test_track_d_fullscreen_mini_pip_transitions_and_hotkey_menu_hints(self):
        main_src = MAIN_WINDOW_SWIFT.read_text(encoding="utf-8")
        cn_src = CN_WINDOW_SWIFT.read_text(encoding="utf-8")
        app_src = APP_DELEGATE_SWIFT.read_text(encoding="utf-8")
        entry_src = MAIN_SWIFT.read_text(encoding="utf-8")
        build_src = BUILD_SH.read_text(encoding="utf-8")

        # CNPlatformWindowController fullscreen transition guards
        self.assertIn("func windowWillExitFullScreen(_ notification: Notification)", cn_src)
        cn_will_enter = re.search(
            r"func windowWillEnterFullScreen\(_ notification: Notification\) \{(.+?)\n    \}",
            cn_src,
            re.DOTALL,
        )
        self.assertIsNotNone(cn_will_enter)
        self.assertIn("isTransitioningFullScreen = true", cn_will_enter.group(1))
        cn_set_pip = re.search(
            r"private func setPipMode\([^\n]+\) \{(.+?)\n        if on \{",
            cn_src,
            re.DOTALL,
        )
        self.assertIsNotNone(cn_set_pip)
        self.assertIn("if animated && isTransitioningFullScreen { return }", cn_set_pip.group(1))
        cn_did_exit = re.search(
            r"if pendingPipAfterFullScreen \{(.+?)\n        \}",
            cn_src,
            re.DOTALL,
        )
        self.assertIsNotNone(cn_did_exit)
        self.assertIn("restoreTheaterAfterFullscreen = nil", cn_did_exit.group(1))

        # MainWindowController exits Mini/PiP synchronously before fullscreen
        mw_will_enter = re.search(
            r"func windowWillEnterFullScreen\(_ notification: Notification\) \{(.+?)\n    \}",
            main_src,
            re.DOTALL,
        )
        self.assertIsNotNone(mw_will_enter)
        self.assertIn("setMiniFloatingMode(false, animate: false)", mw_will_enter.group(1))
        self.assertIn("setNativePip(false, aspect: 16.0 / 9.0, animate: false)", mw_will_enter.group(1))
        mw_fs_case = re.search(
            r'case "fullscreen":(.+?)\n        case "pip":',
            main_src,
            re.DOTALL,
        )
        self.assertIsNotNone(mw_fs_case)
        self.assertIn("setMiniFloatingMode(false, animate: false)", mw_fs_case.group(1))
        self.assertIn("setNativePip(false, aspect: 16.0 / 9.0, animate: false)", mw_fs_case.group(1))

        # AppDelegate status menu dynamic hotkey hints & v0.5.10 version bump
        sync_hk = re.search(
            r"private func syncGlobalHotKeysMenu\(\) \{(.+?)\n    \}",
            app_src,
            re.DOTALL,
        )
        self.assertIsNotNone(sync_hk)
        self.assertIn("[.control, .option, .command]", sync_hk.group(1))
        self.assertIn('nowPlayingToggleItem.keyEquivalent = "p"', sync_hk.group(1))
        self.assertIn('bossKeyItem.keyEquivalent = "h"', sync_hk.group(1))
        self.assertIn('nowPlayingToggleItem.keyEquivalent = ""', sync_hk.group(1))
        self.assertNotIn("nowPlayingToggleItem.keyEquivalentModifierMask = [.command, .shift]", app_src)
        self.assertNotIn("idleToggleHintItem.keyEquivalentModifierMask = [.command, .shift]", app_src)
        self.assertNotIn("bossKeyItem.keyEquivalentModifierMask = [.command, .shift]", app_src)

        from desktop import __version__

        self.assertIn(f'"{__version__}"', entry_src)
        self.assertIn(f'VERSION="{__version__}"', build_src)
        self.assertIn(f'NUMERIC_VERSION="{__version__}"', build_src)

    def test_cn_player_episode_drawer_contract(self):
        cn_src = (ROOT / "macos" / "RooTVApp" / "CNPlatformWindowController.swift").read_text(encoding="utf-8")
        main_src = (ROOT / "macos" / "RooTVApp" / "MainWindowController.swift").read_text(encoding="utf-8")
        console_src = (ROOT / "server" / "relay" / "assets" / "console.js").read_text(encoding="utf-8")

        for token in (
            "struct CNEpisodeItem",
            "episodesButton",
            '"选集"',
            "episodeDrawerView",
            "__rootvCNCollectEpisodes",
            "__rootvCNSelectEpisode",
            "toggle_episodes",
        ):
            self.assertIn(token, cn_src)
        self.assertIn('body["episodes"]', main_src)
        self.assertIn("episodes: parsedEpisodes", main_src)
        self.assertIn('action: "openCNPlayer",\n        site: payload.site,', console_src)
        self.assertIn("episodes: Array.isArray(item.episodes)", console_src)

    def test_main_window_intercepts_transient_502_503(self):
        main_src = (ROOT / "macos" / "RooTVApp" / "MainWindowController.swift").read_text(encoding="utf-8")
        cn_src = (ROOT / "macos" / "RooTVApp" / "CNPlatformWindowController.swift").read_text(encoding="utf-8")
        self.assertIn("http.statusCode == 502 || http.statusCode == 503", main_src)
        self.assertIn("scheduleTransientServerRetry(for: url)", main_src)
        self.assertIn("private static func cleanWebTitle(", cn_src)


@unittest.skipUnless(sys.platform == "darwin", "macOS only")
class MacOSShellBuildTests(unittest.TestCase):
    def test_build_sh_produces_valid_app_bundle(self):
        with tempfile.TemporaryDirectory(prefix="rootv-macos-test-") as tmp:
            out_dir = Path(tmp)
            result = subprocess.run(
                ["bash", str(BUILD_SH), "--out", str(out_dir), "--version", "9.8.7-beta"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(result.returncode, 0, f"build.sh failed:\n{result.stdout}\n{result.stderr}")

            app = out_dir / "RooTV.app"
            binary = app / "Contents" / "MacOS" / "RooTV"
            plist_path = app / "Contents" / "Info.plist"

            self.assertTrue(binary.is_file(), f"Missing executable: {binary}")
            with open(binary, "rb") as handle:
                magic = handle.read(4)
            self.assertIn(magic, MACHO_MAGICS, f"Not a Mach-O binary: {magic!r}")

            self.assertTrue(plist_path.is_file(), f"Missing Info.plist: {plist_path}")
            info = plistlib.loads(plist_path.read_bytes())

            self.assertIs(info.get("LSUIElement"), False)
            self.assertIs(info.get("NSAppSleepDisabled"), True)
            self.assertEqual(info.get("CFBundleIdentifier"), "io.github.ai-passport-tv.RooTV")
            self.assertEqual(info.get("CFBundleShortVersionString"), "9.8.7")
            self.assertTrue(info.get("NSLocalNetworkUsageDescription"))

            ats = info.get("NSAppTransportSecurity")
            self.assertIsInstance(ats, dict)
            self.assertIs(ats.get("NSAllowsLocalNetworking"), True)

            doc_types = info.get("CFBundleDocumentTypes")
            self.assertIsInstance(doc_types, list)
            self.assertTrue(doc_types)
            utis = doc_types[0].get("LSItemContentTypes")
            self.assertIsInstance(utis, list)
            for expected_uti in (
                "public.mpeg-4",
                "com.apple.quicktime-movie",
                "org.matroska.mkv",
                "org.webmproject.webm",
                "public.m3u-playlist",
                "public.movie",
            ):
                self.assertIn(expected_uti, utis)

            sign_check = subprocess.run(
                ["codesign", "--verify", "--strict", str(app)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(sign_check.returncode, 0, f"codesign verify failed:\n{sign_check.stderr}")

            icns = ROOT / "packaging" / "desktop" / "icons" / "rootv.icns"
            if icns.is_file():
                self.assertTrue((app / "Contents" / "Resources" / "rootv.icns").is_file())

            ver = subprocess.run([str(binary), "--version"], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", check=False)
            self.assertEqual(ver.returncode, 0, ver.stderr)
            self.assertIn("9.8.7", ver.stdout)

    def test_run_macos_app_check(self):
        result = subprocess.run(
            ["bash", str(RUN_SH), "--check"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(result.returncode, 0, f"run_macos_app.sh --check failed:\n{result.stdout}\n{result.stderr}")


if __name__ == "__main__":
    unittest.main()
