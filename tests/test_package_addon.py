# -*- coding: utf-8 -*-
"""PR 4 packaging and B5 archive license regression tests."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from tools.package_addon import (
    ALLOWLIST,
    FORBIDDEN_NAMES,
    FORBIDDEN_PREFIXES,
    FORBIDDEN_SUFFIXES,
    build_package,
    compute_nightly_tag,
    release,
    resolve_version,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

# Fixed canonical reference digests (never derived from files under test).
CANONICAL_AGPL_V3_LF_SHA256 = "8486a10c4393cee1c25392769ddd3b2d6c242d6ec7928e1414efff7dfb2f07ef"
CANONICAL_AGPL_V3_LINES = 661
CANONICAL_OFL_1_1_LF_SHA256 = "8eea8287e5876b539670cadb82e99f9a7afddec6f6730811be1daf25d2e9bcfd"


class TestPackageAddonB5(unittest.TestCase):
    def test_delivery_is_isolated_and_never_overwrites_a_previous_build(self) -> None:
        from tools.package_addon import deliver_for_testing

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "Testing"
            archive = deliver_for_testing(folder)
            self.assertEqual(list(folder.iterdir()), [archive])
            self.check_archive(archive)
            previous = archive.read_bytes()
            with self.assertRaises(FileExistsError):
                deliver_for_testing(folder)
            self.assertEqual(archive.read_bytes(), previous)
            other = folder.parent / "occupied"
            other.mkdir()
            (other / "notes.txt").write_text("keep", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                deliver_for_testing(other)
            self.assertEqual(list(other.iterdir()), [other / "notes.txt"])

    def test_version_must_match_and_follow_stable_or_numbered_beta_format(self) -> None:
        from tools.package_addon import resolve_version

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            for version in ("3.0.1", "3.0.1-beta.14", "3.1.0-dev.1", "3.1.0-nightly.1"):
                path.write_text(json.dumps(dict(version=version, human_version=version)), encoding="utf-8")
                self.assertEqual(resolve_version(path), version)
            for version in ("3.0", "3.0.1-beta.0", "3.0.1-beta.01", "3.1.0-nightly.0", "3.1.0-nightly.01", "../3.0.1", None):
                path.write_text(json.dumps(dict(version=version, human_version=version)), encoding="utf-8")
                with self.assertRaises(ValueError):
                    resolve_version(path)
            path.write_text('{"version":"3.0.1","human_version":"3.0.0"}', encoding="utf-8")
            with self.assertRaises(ValueError):
                resolve_version(path)

    def test_flat_zip_allowlist_exclusions_and_licenses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            archive = build_package(dist_dir=folder)
            self.assertEqual(list(folder.iterdir()), [archive])
            self.check_archive(archive)

    def check_archive(self, archive: Path) -> None:
        self.assertTrue(archive.is_file())
        self.assertEqual(archive.name, "Kioku-Fastbar-v3.1.0-beta.4.ankiaddon")

        with zipfile.ZipFile(archive, "r") as zf:
            names = zf.namelist()
            # Exactly 21 unique files matching ALLOWLIST; zero src/ prefix or duplicates.
            self.assertEqual(len(names), len(ALLOWLIST))
            self.assertEqual(len(set(names)), len(names))
            self.assertEqual(set(names), set(ALLOWLIST))
            for n in names:
                self.assertFalse(any(n.startswith(p) for p in FORBIDDEN_PREFIXES), f"Forbidden prefix: {n}")
                self.assertNotIn(Path(n).name, FORBIDDEN_NAMES, f"Forbidden name: {n}")
                self.assertFalse(n.endswith(FORBIDDEN_SUFFIXES), f"Forbidden suffix: {n}")

            # Manifest and config JSON are valid.
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            self.assertEqual(manifest["package"], "kioku_fastbar")
            self.assertEqual(manifest["human_version"], "3.1.0-beta.4")
            self.assertEqual(manifest["version"], manifest["human_version"])
            self.assertEqual(archive.name, f"Kioku-Fastbar-v{manifest['version']}.ankiaddon")
            from src.settings_dialog import ADDON_VERSION
            self.assertEqual(ADDON_VERSION, manifest["version"])
            self.assertIn(f"Kioku Fastbar v{ADDON_VERSION}", zf.read("config.md").decode("utf-8"))
            self.assertNotIn("conflicts", manifest)
            cfg = json.loads(zf.read("config.json").decode("utf-8"))
            self.assertEqual(cfg["schema_version"], 2)

            # Exactly one root LICENSE__AGPL.txt matching source bytes AND canonical digest.
            agpl_entries = [n for n in names if n.endswith("LICENSE__AGPL.txt")]
            self.assertEqual(agpl_entries, ["LICENSE__AGPL.txt"])
            archived_agpl_bytes = zf.read("LICENSE__AGPL.txt")
            source_agpl_bytes = (REPO_ROOT / "src" / "LICENSE__AGPL.txt").read_bytes()
            self.assertEqual(archived_agpl_bytes, source_agpl_bytes)
            agpl_norm = archived_agpl_bytes.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
            self.assertEqual(len(agpl_norm.splitlines()), CANONICAL_AGPL_V3_LINES)
            self.assertEqual(hashlib.sha256(agpl_norm.encode("utf-8")).hexdigest(), CANONICAL_AGPL_V3_LF_SHA256)

            # Unchanged QtAwesome MIT license.
            self.assertEqual(
                zf.read("qtawesome/LICENSE__qtawesome.txt"),
                (REPO_ROOT / "src" / "qtawesome" / "LICENSE__qtawesome.txt").read_bytes(),
            )

            # SIL OFL 1.1 with BOTH Font Awesome 4.7.0 AND Elusive Icons notices.
            ofl_norm = zf.read("qtawesome/fonts/LICENSE__OFL.txt").decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
            self.assertIn("Font Awesome 4.7.0", ofl_norm)
            self.assertIn("Dave Gandy", ofl_norm)
            self.assertIn("Elusive Icons", ofl_norm)
            self.assertIn("Team Redux", ofl_norm)
            marker = "SIL OPEN FONT LICENSE\n\nVersion 1.1"
            ofl_body = ofl_norm[ofl_norm.index(marker):]
            self.assertEqual(hashlib.sha256(ofl_body.encode("utf-8")).hexdigest(), CANONICAL_OFL_1_1_LF_SHA256)

            # Archived header retains v3-or-later grant & both notices identify modification and date.
            fastbar_hdr = zf.read("fastbar.py").decode("utf-8")[:2600]
            config_md = zf.read("config.md").decode("utf-8")
            self.assertIn("version 3 or later", fastbar_hdr)
            for doc in (fastbar_hdr, config_md):
                self.assertRegex(doc, r"2026-\d{2}-\d{2}")
                self.assertIn("Kioku Fastbar", doc)
                self.assertIn("LICENSE__AGPL.txt", doc)
                self.assertIn("LICENSE__OFL.txt", doc)


class TestNightlyPackaging(unittest.TestCase):
    def test_resolve_version_accepts_numbered_nightly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            path.write_text(
                json.dumps(dict(version="3.1.0-nightly.4", human_version="3.1.0-nightly.4")),
                encoding="utf-8",
            )
            self.assertEqual(resolve_version(path), "3.1.0-nightly.4")
            path.write_text(
                json.dumps(dict(version="3.1.0-nightly.0", human_version="3.1.0-nightly.0")),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                resolve_version(path)

    def test_nightly_release_stamps_payload_and_writes_checksum(self) -> None:
        source = resolve_version(REPO_ROOT / "src" / "manifest.json")
        tag = "v3.1.0-nightly.3"
        version = tag[1:]
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp)
            asset = release(tag, dist)
            self.assertEqual(asset, dist / "kioku-fastbar.ankiaddon")
            data = asset.read_bytes()
            checksum = (dist / "kioku-fastbar.ankiaddon.sha256").read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            self.assertEqual(checksum, f"{digest}  kioku-fastbar.ankiaddon\n".encode("ascii"))
            with zipfile.ZipFile(asset) as zf:
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                self.assertEqual(manifest["version"], version)
                self.assertEqual(manifest["human_version"], version)
                for name in ("manifest.json", "version.txt", "config.md", "fastbar.py"):
                    expected = (REPO_ROOT / "src" / name).read_bytes().replace(
                        source.encode(), version.encode()
                    )
                    self.assertEqual(zf.read(name), expected)
            with self.assertRaises(ValueError):
                release("v3.1.0-nightly.0", dist)

    def test_compute_nightly_tag_bumps_past_released_stable_versions(self) -> None:
        self.assertEqual(compute_nightly_tag("3.1.0-beta.4", 7), "v3.1.0-nightly.7")
        self.assertEqual(
            compute_nightly_tag("3.1.0", 8, existing_tags=("v3.1.0",)),
            "v3.1.1-nightly.8",
        )
        self.assertEqual(
            compute_nightly_tag("3.1.0", 9, existing_tags=("v3.1.0", "v3.1.1")),
            "v3.1.2-nightly.9",
        )

    def test_compute_nightly_tag_ranks_above_gapped_or_newer_stable_releases(self) -> None:
        self.assertEqual(
            compute_nightly_tag("3.1.0-beta.4", 12, existing_tags=("v3.1.0", "v3.1.2")),
            "v3.1.3-nightly.12",
        )
        self.assertEqual(
            compute_nightly_tag("3.1.0-beta.4", 13, existing_tags=("v3.2.0",)),
            "v3.2.1-nightly.13",
        )
        self.assertEqual(
            compute_nightly_tag("3.1.0-beta.4", 14, existing_tags=("v4.0.0",)),
            "v4.0.1-nightly.14",
        )
        self.assertEqual(
            compute_nightly_tag(
                "3.1.0-beta.4",
                15,
                existing_tags=("v5.0.0-nightly.1", "v5.0.0-beta.1"),
            ),
            "v3.1.0-nightly.15",
        )

    def test_compute_nightly_tag_rejects_invalid_run_numbers(self) -> None:
        for run_number in (0, -1, True):
            with self.assertRaises(ValueError):
                compute_nightly_tag("3.1.0-beta.4", run_number)

    def test_compute_nightly_tag_cli_prints_only_the_tag(self) -> None:
        version = resolve_version(REPO_ROOT / "src" / "manifest.json")
        expected = compute_nightly_tag(version, 12, ())
        proc = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "tools" / "package_addon.py"),
                "--compute-nightly-tag",
                "12",
                "--existing-tags",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, expected + "\n")
        self.assertEqual(proc.stderr, "")


if __name__ == "__main__":
    unittest.main()
