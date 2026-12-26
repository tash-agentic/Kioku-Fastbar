#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Standard-library flat-zip `.ankiaddon` packager for Kioku Fastbar v3.0.0+.

Emits ``dist/kioku_fastbar_v<version>.ankiaddon`` with archive root equal to
the contents of ``src/`` (no ``src/`` prefix) using an explicit allowlist.
"""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
DIST_DIR = REPO_ROOT / "dist"

ALLOWLIST: tuple[str, ...] = (
    "__init__.py",
    "fastbar.py",
    "config.py",
    "platform.py",
    "actions.py",
    "toolbar.py",
    "settings_dialog.py",
    "manifest.json",
    "config.json",
    "config.md",
    "LICENSE__AGPL.txt",
    "qtawesome/__init__.py",
    "qtawesome/_version.py",
    "qtawesome/animation.py",
    "qtawesome/iconic_font.py",
    "qtawesome/LICENSE__qtawesome.txt",
    "qtawesome/fonts/fontawesome4.7-webfont.ttf",
    "qtawesome/fonts/fontawesome4.7-webfont-charmap.json",
    "qtawesome/fonts/elusiveicons-webfont.ttf",
    "qtawesome/fonts/elusiveicons-webfont-charmap.json",
    "qtawesome/fonts/LICENSE__OFL.txt",
)

FORBIDDEN_PREFIXES: tuple[str, ...] = (
    "AnKing/",
    "__pycache__/",
    "user_files/",
    "tests/",
    ".agents/",
    ".git/",
    "screenshots/",
    "dist/",
    "src/",
)
FORBIDDEN_NAMES: frozenset[str] = frozenset({".DS_Store", "Thumbs.db", "meta.json"})
FORBIDDEN_SUFFIXES: tuple[str, ...] = (".pyc", ".pyo")


def resolve_version(manifest_path: Path) -> str:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    version = manifest.get("human_version") or manifest.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ValueError(f"Missing human_version/version in {manifest_path}")
    return version.strip()


def build_package(*, src_dir: Path = SRC_DIR, dist_dir: Path = DIST_DIR) -> Path:
    version = resolve_version(src_dir / "manifest.json")
    dist_dir.mkdir(parents=True, exist_ok=True)
    out_path = dist_dir / f"kioku_fastbar_v{version}.ankiaddon"

    seen: set[str] = set()
    with zipfile.ZipFile(out_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in ALLOWLIST:
            assert rel not in seen, f"Duplicate allowlist entry: {rel}"
            seen.add(rel)
            if any(rel.startswith(p) for p in FORBIDDEN_PREFIXES):
                raise ValueError(f"Forbidden prefix in allowlist: {rel}")
            if Path(rel).name in FORBIDDEN_NAMES or rel.endswith(FORBIDDEN_SUFFIXES):
                raise ValueError(f"Forbidden file in allowlist: {rel}")
            src_file = src_dir / rel
            if not src_file.is_file():
                raise FileNotFoundError(f"Required package file missing: {src_file}")
            zf.write(src_file, arcname=rel)

    return out_path


def main() -> int:
    out = build_package()
    print(f"Packaged {out} ({len(ALLOWLIST)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
