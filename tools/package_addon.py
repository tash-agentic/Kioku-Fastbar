#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Standard-library flat-zip `.ankiaddon` packager for Kioku Fastbar v3.0.0+.

Emits ``dist/Kioku-Fastbar-v<version>.ankiaddon`` with archive root equal to
the contents of ``src/`` (no ``src/`` prefix) using an explicit allowlist.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import runpy
import tempfile
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
DIST_DIR = REPO_ROOT / "dist"

# Read the same file list as the updater without importing the add-on.
ALLOWLIST = runpy.run_path(str(SRC_DIR / "package_files.py"))["ALLOWLIST"]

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


NUMBER = r"(?:0|[1-9][0-9]*)"
BASE_VERSION = rf"{NUMBER}\.{NUMBER}\.{NUMBER}"


def resolve_version(manifest_path: Path) -> str:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    version = manifest.get("version")
    if (not isinstance(version, str) or version != manifest.get("human_version")
            or not re.fullmatch(rf"{BASE_VERSION}(?:-(?:beta|dev)\.[1-9][0-9]*)?", version)):
        raise ValueError("Expected matching X.Y.Z or numbered beta/dev versions")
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


def release(tag: str, dist_dir: Path = DIST_DIR) -> Path:
    """Validate the entire tag before stamping an isolated copy of the payload."""
    if not re.fullmatch(rf"v{BASE_VERSION}(?:-dev\.[1-9][0-9]*)?", tag):
        raise ValueError("Invalid release tag")
    version = tag[1:]
    source = resolve_version(SRC_DIR / "manifest.json")
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / "src"
        for name in ALLOWLIST:
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            data = (SRC_DIR / name).read_bytes()
            if name in {"manifest.json", "version.txt", "config.md", "fastbar.py"}:
                if source.encode() not in data:
                    raise ValueError(f"Missing version in {name}")
                data = data.replace(source.encode(), version.encode())
            target.write_bytes(data)
        package = build_package(src_dir=stage, dist_dir=Path(tmp))
        data = package.read_bytes()
    dist_dir.mkdir(parents=True, exist_ok=True)
    asset = dist_dir / "kioku-fastbar.ankiaddon"
    asset.write_bytes(data)
    (dist_dir / (asset.name + ".sha256")).write_bytes(
        f"{hashlib.sha256(data).hexdigest()}  {asset.name}\n".encode("ascii")
    )
    return asset


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--tag")
    mode.add_argument("--testing", action="store_true", help="Create a new single-file testing folder")
    args = parser.parse_args()
    if args.tag is not None:
        out = release(args.tag)
    elif args.testing:
        version = resolve_version(SRC_DIR / "manifest.json")
        out = deliver_for_testing(DIST_DIR / "Testing" / version)
    else:
        out = build_package()
    print(f"Packaged {out} ({len(ALLOWLIST)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
