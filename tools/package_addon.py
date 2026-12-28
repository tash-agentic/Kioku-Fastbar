#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Standard-library flat-zip `.ankiaddon` packager for Kioku Fastbar v3.0.0+.

Emits ``dist/Kioku-Fastbar-v<version>.ankiaddon`` with archive root equal to
the contents of ``src/`` (no ``src/`` prefix) using an explicit allowlist.
"""

from __future__ import annotations

import argparse
import json
import re
import tempfile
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
    version = manifest.get("version")
    number = r"(?:0|[1-9][0-9]*)"
    if (not isinstance(version, str) or version != manifest.get("human_version")
            or not re.fullmatch(rf"{number}\.{number}\.{number}(?:-beta\.[1-9][0-9]*)?", version)):
        raise ValueError("Expected matching X.Y.Z or X.Y.Z-beta.N versions")
    return version


def build_package(*, src_dir: Path = SRC_DIR, dist_dir: Path = DIST_DIR) -> Path:
    version = resolve_version(src_dir / "manifest.json")
    dist_dir.mkdir(parents=True, exist_ok=True)
    out_path = dist_dir / f"Kioku-Fastbar-v{version}.ankiaddon"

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


def deliver_for_testing(folder: Path) -> Path:
    """Publish one verified package to a fresh folder. Never replace an earlier delivery."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        staging = Path(tmp) / "package"
        archive = build_package(dist_dir=staging)
        with zipfile.ZipFile(archive) as zf:
            if zf.testzip() is not None or tuple(zf.namelist()) != ALLOWLIST:
                raise ValueError("Invalid test package")
        if folder.exists():
            raise FileExistsError(folder)
        staging.rename(folder)
    return folder / archive.name


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--testing", action="store_true", help="Create a new single-file testing folder")
    args = parser.parse_args()
    if args.testing:
        version = resolve_version(SRC_DIR / "manifest.json")
        out = deliver_for_testing(DIST_DIR / "Testing" / version)
    else:
        out = build_package()
    print(f"Packaged {out} ({len(ALLOWLIST)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
