# -*- coding: utf-8 -*-
"""Tests for headless package imports and src/platform.py."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from src.platform import (
    MOBILE_BREAKPOINT_PT,
    EnvironmentInfo,
    detect_environment,
    is_mobile_environment,
    resolve_profile,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestHeadlessImports(unittest.TestCase):
    def test_fresh_interpreter_imports_without_aqt_or_pyqt6(self) -> None:
        code = (
            "import sys; "
            "import src, src.config, src.platform; "
            "assert 'aqt' not in sys.modules, 'aqt imported'; "
            "assert 'PyQt6' not in sys.modules, 'PyQt6 imported'; "
            "print('HEADLESS_OK')"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr!r} stdout={proc.stdout!r}")
        self.assertIn("HEADLESS_OK", proc.stdout)

    def test_headless_import_does_not_load_discoverable_aqt(self) -> None:
        code = (
            "import importlib.util, sys; "
            "sys.path.insert(0, sys.argv[1]); "
            "assert importlib.util.find_spec('aqt') is not None; "
            "import src, src.config, src.platform; "
            "assert 'aqt' not in sys.modules, 'aqt imported'; "
            "assert 'PyQt6' not in sys.modules, 'PyQt6 imported'"
        )
        with TemporaryDirectory() as module_path:
            (Path(module_path) / "aqt.py").write_text(
                "raise SystemExit('aqt module executed during headless import')\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, "-c", code, module_path],
                cwd=REPO_ROOT,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr!r} stdout={proc.stdout!r}")

    def test_platform_module_never_calls_platform_system(self) -> None:
        import ast

        source = (REPO_ROOT / "src" / "platform.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotEqual(alias.name, "platform")
            elif isinstance(node, ast.ImportFrom):
                self.assertNotEqual(node.module, "platform")
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                self.assertFalse(node.value.id == "platform" and node.attr == "system")


class TestPlatformDetection(unittest.TestCase):
    def test_ios_and_android_are_mobile(self) -> None:
        self.assertTrue(is_mobile_environment(EnvironmentInfo("ios", False, 1200)))
        self.assertTrue(is_mobile_environment(EnvironmentInfo("android", False, 1200)))

    def test_kioku_module_is_mobile(self) -> None:
        env = detect_environment(available_width=1024, sys_platform="win32", modules={"kioku": object()})
        self.assertTrue(env.kioku_loaded)
        self.assertTrue(is_mobile_environment(env))

    def test_width_breakpoint_boundary(self) -> None:
        self.assertTrue(is_mobile_environment(EnvironmentInfo("win32", False, MOBILE_BREAKPOINT_PT - 1)))
        self.assertTrue(is_mobile_environment(EnvironmentInfo("win32", False, 599.9)))
        self.assertFalse(is_mobile_environment(EnvironmentInfo("win32", False, MOBILE_BREAKPOINT_PT)))
        self.assertFalse(is_mobile_environment(EnvironmentInfo("win32", False, 1280)))
        self.assertFalse(is_mobile_environment(EnvironmentInfo("darwin", False, None)))

    def test_resolve_profile_honors_explicit_overrides(self) -> None:
        mobile_env = EnvironmentInfo("ios", True, 390)
        desktop_env = EnvironmentInfo("win32", False, 1440)
        self.assertEqual(resolve_profile("desktop", mobile_env), "desktop")
        self.assertEqual(resolve_profile("mobile", desktop_env), "mobile")
        self.assertEqual(resolve_profile("auto", mobile_env), "mobile")
        self.assertEqual(resolve_profile("auto", desktop_env), "desktop")


if __name__ == "__main__":
    unittest.main()
