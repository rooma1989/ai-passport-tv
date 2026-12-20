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
