"""Anonymous GitHub updates. No Fastbar or Qt imports on the repair path."""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import threading
import urllib.request
import zipfile

from .package_files import ALLOWLIST

ROOT = Path(__file__).resolve().parent
REPO = "tash-agentic/Kioku-Fastbar"
API = f"https://api.github.com/repos/{REPO}/releases"
ASSET = "kioku-fastbar.ankiaddon"
LIMIT = 8 * 1024 * 1024
LOCK = threading.Lock()
NUMBER = r"(0|[1-9][0-9]*)"
VERSION = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}(?:-(beta|dev|nightly)\.([1-9][0-9]*))?")


def rank(version):
    match = VERSION.fullmatch(version)
    if not match:
        raise ValueError("Invalid version")
    major, minor, patch, channel, sequence = match.groups()
    return (int(major), int(minor), int(patch),
            {"beta": 0, "dev": 1, "nightly": 2, None: 3}[channel], int(sequence or 0))


def fetch(url, limit):
    request = urllib.request.Request(url, headers={"User-Agent": "Kioku-Fastbar"})
    with urllib.request.urlopen(request, timeout=12) as response:
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Oversized download")
        return data


def candidate(channel, current):
    best = current
    if channel == "stable":
        latest = json.loads(fetch(API + "/latest", LIMIT))
        if not isinstance(latest, dict) or not isinstance(latest.get("tag_name"), str):
            raise ValueError("Unexpected latest release")
        releases = [latest]
    else:
        releases = json.loads(fetch(API + "?per_page=100", LIMIT))
        if not isinstance(releases, list):
            raise ValueError("Unexpected release list")
    for release in releases:
        if not isinstance(release, dict):
            continue
        tag = release.get("tag_name")
        if not isinstance(tag, str):
            continue
        if release.get("draft") or not tag.startswith("v"):
            continue
        version = tag[1:]
        match = VERSION.fullmatch(version)
        if not match:
            continue
        kind = match.group(4)
        if channel == "stable":
            if kind is not None or release.get("prerelease") is not False:
                continue
        elif kind in ("beta", "dev"):
            continue
        elif kind is None:
            if release.get("prerelease") is not False:
                continue
        elif kind == "nightly":
            if release.get("prerelease") is not True:
                continue
        else:
            continue
        if rank(version) > rank(best):
            best = version
    return best


def download(version):
    url = f"https://github.com/{REPO}/releases/download/v{version}/{ASSET}"
    checksum = fetch(url + ".sha256", 256).decode("ascii").strip()
    data = fetch(url, LIMIT)
    if checksum != hashlib.sha256(data).hexdigest() + "  " + ASSET:
        raise ValueError("Bad checksum")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sorted(archive.namelist()) != sorted(ALLOWLIST):
            raise ValueError("Unexpected package contents")
        if sum(item.file_size for item in archive.infolist()) > LIMIT * 2:
            raise ValueError("Oversized archive")
        for item in archive.infolist():
            if stat.S_ISLNK(item.external_attr >> 16):
                raise ValueError("Archive link")
        files = {name: archive.read(name) for name in ALLOWLIST}
    manifest = json.loads(files["manifest.json"])
    if (files["version.txt"].decode("ascii").strip() != version or
            manifest["package"] != "kioku_fastbar" or
            manifest["version"] != version or manifest["human_version"] != version):
        raise ValueError("Wrong package or version")
    for name, data in files.items():
        if name.endswith(".py"):
            compile(data, name, "exec")
    return files


def target(name):
    path = ROOT / name
    if path.resolve() != path or path.is_symlink():
        raise ValueError("Unexpected link in installation")
    return path


def recover():
    """Restore only files already swapped. Keep failed restores for next boot."""
    work = target(".fastbar-rollback")
    if not work.exists():
        return
    errors = []
    for name in reversed(ALLOWLIST):
        if (work / "new" / name).exists():
            continue
        try:
            backup = target(".fastbar-rollback/old/" + name)
            if backup.exists():
                os.replace(backup, target(name))
            elif (work / "absent" / name).exists():
                target(name).unlink(missing_ok=True)
        except OSError as exc:
            errors.append(exc)
    if errors:
        raise errors[0]
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        work.rename(Path(tmp) / "restored")


def install(files):
    """Publish a rollback journal before changing any live file on this volume."""
    work = target(".fastbar-rollback")
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        stage = Path(tmp) / "pending"
        for name in ALLOWLIST:
            live = target(name)
            live.parent.mkdir(parents=True, exist_ok=True)
            new = stage / "new" / name
            new.parent.mkdir(parents=True, exist_ok=True)
            new.write_bytes(files[name])
            if live.exists():
                old = stage / "old" / name
                old.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(live, old)
            else:
                marker = stage / "absent" / name
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.touch()
        stage.rename(work)
        try:
            for name in ALLOWLIST:
                os.replace(work / "new" / name, target(name))
            work.rename(Path(tmp) / "done")
        except Exception:
            recover()
            raise


def preferences():
    meta = ROOT / "meta.json"
    data = json.loads(meta.read_bytes()) if meta.exists() else {}
    if not isinstance(data, dict):
        # An unreadable preference must not authorize a background install.
        return False, "stable"
    config = data.get("config", {})
    if not isinstance(config, dict):
        config = {}
    raw_channel = config.get("update_channel")
    channel = "nightly" if raw_channel in ("nightly", "dev") else "stable"
    return config.get("auto_update", True) is True, channel


def check(manual, channel=None):
    enabled, saved_channel = preferences()
    if not manual and not enabled:
        return None
    normalized = "nightly" if channel == "dev" else channel
    override = normalized if (manual and normalized in ("stable", "nightly")) else None
    active_channel = override or saved_channel
    if target(".fastbar-rollback").exists():
        raise RuntimeError("Restart to recover previous installation")
    # Desktop installers may consume manifest.json. Read the restored version
    # from disk after recovery, never from a module cached during bootstrap.
    current = (ROOT / "version.txt").read_text(encoding="ascii").strip()
    version = candidate(active_channel, current)
    if version == current:
        return "No newer Fastbar release available."
    files = download(version)
    if override is None and preferences() != (enabled, saved_channel):
        return "Update settings changed. Check again."
    install(files)
    return f"Fastbar {version} installed. Restart to finish."


def launch(mw, manual=False, ready=None, channel=None, on_result=None):
    def notify(message):
        def show():
            if callable(on_result):
                try:
                    on_result(message)
                except Exception:
                    logging.getLogger(__name__).debug("Fastbar update callback failed", exc_info=True)
            from aqt.utils import tooltip
            tooltip(message)

        mw.taskman.run_on_main(show)

    if not LOCK.acquire(blocking=False):
        if manual:
            notify("Fastbar update check already in progress.")
        return

    def worker():
        try:
            if ready is not None:
                ready.wait()  # Never replace modules during the initial UI import.
            message = check(manual, channel=channel)
        except Exception:
            logging.getLogger(__name__).debug("Fastbar update check failed", exc_info=True)
            message = "Could not update Fastbar. Try again after restarting."
        finally:
            LOCK.release()
        if manual:
            notify(message)
        elif isinstance(message, str) and message.startswith("Fastbar ") and message.endswith(" installed. Restart to finish."):
            notify(message)

    try:
        threading.Thread(target=worker, daemon=True).start()
    except Exception:
        LOCK.release()
        raise


def start(mw, ready):
    recover()
    launch(mw, ready=ready)
    action = mw.form.menuTools.addAction("Check for Updates (Kioku Fastbar)")
    action.triggered.connect(lambda *_: launch(mw, manual=True))
