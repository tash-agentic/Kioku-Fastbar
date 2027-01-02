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
import subprocess
import tempfile
import zipfile
from collections.abc import Sequence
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
MANIFEST_VERSION = rf"{BASE_VERSION}(?:-(?:beta|dev|nightly)\.[1-9][0-9]*)?"
RELEASE_TAG = rf"v{BASE_VERSION}(?:-(?:nightly|dev)\.[1-9][0-9]*)?"


def resolve_version(manifest_path: Path) -> str:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    version = manifest.get("version")
    if (not isinstance(version, str) or version != manifest.get("human_version")
            or not re.fullmatch(MANIFEST_VERSION, version)):
        raise ValueError("Expected matching X.Y.Z or numbered beta/dev/nightly versions")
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


def compute_nightly_tag(
    manifest_version: str, run_number: int, existing_tags: Sequence[str] = ()
) -> str:
    """Return the next nightly tag, ranking above every already-released stable."""
    if type(run_number) is not int or run_number < 1:
        raise ValueError("Nightly run number must be an integer >= 1")
    matched = re.fullmatch(
        rf"({NUMBER})\.({NUMBER})\.({NUMBER})(?:-(?:beta|dev|nightly)\.[1-9][0-9]*)?",
        manifest_version,
    )
    if matched is None:
        raise ValueError("Expected matching X.Y.Z or numbered beta/dev/nightly versions")
    base = tuple(int(matched.group(index)) for index in (1, 2, 3))
    stable_tuples: list[tuple[int, int, int]] = []
    for tag in existing_tags:
        stable = re.fullmatch(rf"v({NUMBER})\.({NUMBER})\.({NUMBER})", tag)
        if stable is not None:
            stable_tuples.append(tuple(int(stable.group(index)) for index in (1, 2, 3)))
    target = base
    if stable_tuples:
        max_stable = max(stable_tuples)
        next_after_stable = (max_stable[0], max_stable[1], max_stable[2] + 1)
        target = max(base, next_after_stable)
    return f"v{target[0]}.{target[1]}.{target[2]}-nightly.{run_number}"


def _git_tags() -> list[str]:
    result = subprocess.run(
        ["git", "tag", "-l"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _cli_run_number(raw: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]*", raw):
        raise ValueError("Nightly run number must be an integer >= 1")
    return int(raw)


def release(tag: str, dist_dir: Path = DIST_DIR) -> Path:
    """Validate the entire tag before stamping an isolated copy of the payload."""
    if not re.fullmatch(RELEASE_TAG, tag):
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
    mode.add_argument(
        "--compute-nightly-tag",
        metavar="RUN_NUMBER",
        help="Print the next nightly tag for this run number",
    )
    parser.add_argument(
        "--existing-tags",
        nargs="*",
        default=None,
        help="Optional tags for --compute-nightly-tag; otherwise reads git tag -l",
    )
    args = parser.parse_args()
    if args.compute_nightly_tag is not None:
        version = resolve_version(SRC_DIR / "manifest.json")
        existing = _git_tags() if args.existing_tags is None else args.existing_tags
        print(compute_nightly_tag(version, _cli_run_number(args.compute_nightly_tag), existing))
        return 0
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
