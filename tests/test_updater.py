import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

import src
from src import config, updater as u
from tools.package_addon import release


class Updates(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "addon"
        self.root.mkdir()
        self.enterContext(patch.object(u, "ROOT", self.root))
        self.meta = self.root / "meta.json"
        (self.root / "version.txt").write_text("3.0.0")

    def build(self, version):
        package = release("v" + version, self.root.parent / "dist")
        return Path(str(package) + ".sha256").read_bytes(), package.read_bytes()

    def test_tag_contract_and_install(self):
        for tag in ("3.1.0", "v3.1.0-beta.1", "v3.1.0-dev.0", "v3.1.0-nightly.0", "v03.1.0", "v3.1.0\n"):
            with self.assertRaises(ValueError):
                release(tag, self.root.parent / "dist")
        settings = b'{"config":{"update_channel":"dev","profiles":{}},"enabled":true}'
        self.meta.write_bytes(settings)
        for version in ("3.1.0-nightly.1", "3.1.0"):
            assets = self.build(version)
            with patch.object(u, "fetch", side_effect=assets):
                u.install(u.download(version))
            self.assertEqual(self.meta.read_bytes(), settings)
            self.assertIn(version, (self.root / "version.txt").read_text(encoding="utf8"))
            self.assertEqual(json.loads((self.root / "manifest.json").read_bytes())["version"], version)
        cfg = config.normalize_config({"auto_update": False, "update_channel": "dev"})
        self.assertFalse(cfg["auto_update"])
        self.assertEqual(cfg["update_channel"], "nightly")

    def test_version_rank_order(self):
        ordered = ("3.1.0-beta.1", "3.1.0-dev.1", "3.1.0-nightly.1", "3.1.0-nightly.2", "3.1.0")
        ranks = [u.rank(version) for version in ordered]
        self.assertEqual(ranks, sorted(ranks))
        for version in ("3.1.0-nightly.0", "3.1.0-nightly.01", "3.1.0-rc.1", "v3.1.0"):
            with self.assertRaises(ValueError):
                u.rank(version)

    def test_unexpected_response_is_not_a_successful_check(self):
        for channel, response in (("nightly", {}), ("nightly", None), ("stable", []), ("stable", {})):
            with patch.object(u, "fetch", return_value=json.dumps(response)):
                with self.assertRaises(ValueError):
                    u.candidate(channel, "3.0.0")

    def test_channels(self):
        releases = [
            dict(tag_name="v3.1.0-nightly.9", prerelease=True),
            None, {}, dict(tag_name=None), dict(tag_name=123),
            dict(tag_name="v3.1.0-nightly.10", prerelease=True),
            dict(tag_name="v3.1.0-dev.99", prerelease=True),
            dict(tag_name="v4.0.0", prerelease=True),
            dict(tag_name="v5.0.0", prerelease=False, draft=True),
            dict(tag_name="v6.0.0-beta.1", prerelease=True),
            dict(tag_name="v3.1.0-nightly.11", prerelease=False),
        ]
        with patch.object(u, "fetch", return_value=json.dumps(releases[0])) as request:
            self.assertEqual(u.candidate("stable", "3.0.0"), "3.0.0")
            request.assert_called_once_with(u.API + "/latest", u.LIMIT)
        with patch.object(u, "fetch", return_value=json.dumps(dict(tag_name="v3.1.0", prerelease=False))) as request:
            self.assertEqual(u.candidate("stable", "3.0.0"), "3.1.0")
            request.assert_called_once_with(u.API + "/latest", u.LIMIT)
        with patch.object(u, "fetch", return_value=json.dumps(releases)) as request:
            self.assertEqual(u.candidate("nightly", "3.0.0"), "3.1.0-nightly.10")
            request.assert_called_with(u.API + "?per_page=100", u.LIMIT)
            releases.append(dict(tag_name="v3.1.0", prerelease=False))
            request.return_value = json.dumps(releases)
            self.assertEqual(u.candidate("nightly", "3.1.0-nightly.10"), "3.1.0")
            self.assertEqual(u.candidate("nightly", "3.2.0"), "3.2.0")

    def test_corruption_traversal_and_wrong_version(self):
        checksum, data = self.build("3.1.0")
        buf = io.BytesIO(data)
        with zipfile.ZipFile(buf, "a") as archive:
            archive.writestr("../meta.json", "bad")
        bad = buf.getvalue()
        digest = (hashlib.sha256(bad).hexdigest() + "  " + u.ASSET).encode()
        for pair in ((checksum, data + b"!"), (digest, bad), (checksum, data)):
            with patch.object(u, "fetch", side_effect=pair), self.assertRaises(ValueError):
                u.download("3.2.0")
        self.assertFalse(self.meta.exists())

    def test_lock_and_interrupted_recovery(self):
        first, second, third = u.ALLOWLIST[:3]
        (self.root / first).write_bytes(b"original")
        files = dict.fromkeys(u.ALLOWLIST, b"new")
        replace = os.replace

        def locked(source, dest):
            if dest.name == third or "old" in source.parts:
                raise PermissionError()
            replace(source, dest)

        with patch.object(os, "replace", locked), self.assertRaises(PermissionError):
            u.install(files)
        self.assertFalse((self.root / second).exists())
        u.recover()
        self.assertEqual((self.root / first).read_bytes(), b"original")
        self.assertFalse((self.root / ".fastbar-rollback").exists())

    @unittest.skipUnless(os.name == "nt", "Windows sharing violation")
    def test_real_windows_lock(self):
        files = dict.fromkeys(u.ALLOWLIST, b"new")
        for name in u.ALLOWLIST[:3]:
            (self.root / name).write_bytes(b"original")
        with (self.root / u.ALLOWLIST[2]).open("rb"), self.assertRaises(PermissionError):
            u.install(files)
        for name in u.ALLOWLIST[:3]:
            self.assertEqual((self.root / name).read_bytes(), b"original")
        self.assertFalse((self.root / ".fastbar-rollback").exists())

    def test_interrupted_boot_reads_restored_version_without_manifest(self):
        journal = self.root / ".fastbar-rollback" / "old"
        journal.mkdir(parents=True)
        (journal / "version.txt").write_text("3.0.0")
        (self.root / "version.txt").write_text("3.1.0")
        u.recover()
        with patch.object(u, "candidate", return_value="3.0.0") as select:
            u.check(True)
            select.assert_called_once_with("stable", "3.0.0")

    def test_startup_checks_every_launch_opt_out_and_manual(self):
        with patch.object(u, "candidate", side_effect=lambda channel, current: current) as select:
            u.check(False)
            u.check(False)
            self.assertEqual(select.call_count, 2)
            self.assertFalse((self.root / ".fastbar-last-check").exists())
            self.meta.write_text('{"config":{"auto_update":false,"update_channel":"nightly"}}')
            self.assertIsNone(u.check(False))
            self.assertEqual(select.call_count, 2)
            u.check(True)
            select.assert_called_with("nightly", "3.0.0")

    def test_legacy_dev_channel_normalizes_to_nightly(self):
        self.meta.write_text('{"config":{"update_channel":"dev"}}')
        self.assertEqual(u.preferences(), (True, "nightly"))
        self.assertEqual(config.normalize_config({"update_channel": "dev"})["update_channel"], "nightly")
        self.meta.write_text('{"config":{"update_channel":"nightly"}}')
        self.assertEqual(u.preferences(), (True, "nightly"))

    def test_missing_or_unknown_preferences(self):
        for config in (None, [], {"update_channel": "other"}):
            self.meta.write_text(json.dumps({"config": config}))
            self.assertEqual(u.preferences(), (True, "stable"))

    def test_invalid_root_or_flag_cannot_enable_background_install(self):
        for root in (None, [], "bad"):
            self.meta.write_text(json.dumps(root))
            self.assertEqual(u.preferences(), (False, "stable"))
        for flag in (None, 1, "false", []):
            cfg = {"auto_update": flag}
            self.meta.write_text(json.dumps({"config": cfg}))
            self.assertEqual(u.preferences(), (False, "stable"))
            self.assertFalse(config.normalize_config(cfg)["auto_update"])

    def test_busy_manual_check_gives_feedback(self):
        mw, utils = Mock(), Mock()
        with u.LOCK, patch.dict(sys.modules, {"aqt.utils": utils}):
            u.launch(mw)
            mw.taskman.run_on_main.assert_not_called()
            u.launch(mw, manual=True)
            mw.taskman.run_on_main.call_args.args[0]()
            utils.tooltip.assert_called_once_with("Fastbar update check already in progress.")

    def test_menu_and_silent_failure(self):
        mw = Mock()
        with patch.object(u, "launch") as launch:
            u.start(mw, Mock())
            menu = mw.form.menuTools.addAction
            menu.assert_called_once_with("Check for Updates (Kioku Fastbar)")
            menu.return_value.triggered.connect.call_args.args[0](False)
            launch.assert_called_with(mw, manual=True)
        with patch.object(u, "check", side_effect=OSError), patch.object(u.threading, "Thread") as thread:
            u.launch(mw)
            with self.assertLogs(u.__name__, level="DEBUG"):
                thread.call_args.kwargs["target"]()
            self.assertFalse(u.LOCK.locked())
            mw.taskman.run_on_main.assert_not_called()

    def test_automatic_launch_notifies_only_after_install(self):
        mw, utils = Mock(), Mock()
        with patch.dict(sys.modules, {"aqt.utils": utils}), patch.object(u.threading, "Thread") as thread:
            with patch.object(u, "check", return_value="Fastbar 3.1.0 installed. Restart to finish."):
                u.launch(mw, manual=False)
                thread.call_args.kwargs["target"]()
            mw.taskman.run_on_main.assert_called_once()
            mw.taskman.run_on_main.call_args.args[0]()
            utils.tooltip.assert_called_once_with("Fastbar 3.1.0 installed. Restart to finish.")

            mw.taskman.run_on_main.reset_mock()
            utils.tooltip.reset_mock()
            with patch.object(u, "check", return_value="No newer Fastbar release available."):
                u.launch(mw, manual=False)
                thread.call_args.kwargs["target"]()
            mw.taskman.run_on_main.assert_not_called()
            utils.tooltip.assert_not_called()

            with patch.object(u, "check", return_value=None):
                u.launch(mw, manual=False)
                thread.call_args.kwargs["target"]()
            mw.taskman.run_on_main.assert_not_called()

            with patch.object(u, "check", side_effect=OSError), self.assertLogs(u.__name__, level="DEBUG"):
                u.launch(mw, manual=False)
                thread.call_args.kwargs["target"]()
            self.assertFalse(u.LOCK.locked())
            mw.taskman.run_on_main.assert_not_called()

    def test_manual_channel_override_and_result_callback(self):
        mw, utils = Mock(), Mock()
        seen = []
        with patch.object(u, "candidate", return_value="3.0.0") as select:
            self.assertEqual(u.check(True, channel="nightly"), "No newer Fastbar release available.")
            select.assert_called_once_with("nightly", "3.0.0")
        with patch.object(u, "candidate", return_value="3.0.0") as select:
            self.assertEqual(u.check(True, channel="dev"), "No newer Fastbar release available.")
            select.assert_called_once_with("nightly", "3.0.0")
        with patch.dict(sys.modules, {"aqt.utils": utils}), \
                patch.object(u.threading, "Thread") as thread, \
                patch.object(u, "check", return_value="No newer Fastbar release available.") as check_mock:
            u.launch(mw, manual=True, channel="nightly", on_result=seen.append)
            thread.call_args.kwargs["target"]()
            check_mock.assert_called_once_with(True, channel="nightly")
            mw.taskman.run_on_main.call_args.args[0]()
            self.assertEqual(seen, ["No newer Fastbar release available."])
            utils.tooltip.assert_called_once_with("No newer Fastbar release available.")

    def test_automatic_check_ignores_channel_override(self):
        self.meta.write_text('{"config":{"auto_update":true,"update_channel":"stable"}}')
        with patch.object(u, "candidate", return_value="3.0.0") as select:
            self.assertEqual(u.check(False, channel="nightly"), "No newer Fastbar release available.")
            select.assert_called_once_with("stable", "3.0.0")
        with patch.object(u, "candidate", return_value="3.0.0") as select:
            self.assertEqual(u.check(False, channel="dev"), "No newer Fastbar release available.")
            select.assert_called_once_with("stable", "3.0.0")

        self.meta.write_text('{"config":{"auto_update":true,"update_channel":"nightly"}}')
        with patch.object(u, "candidate", return_value="3.0.0") as select:
            self.assertEqual(u.check(False, channel="stable"), "No newer Fastbar release available.")
            select.assert_called_once_with("nightly", "3.0.0")

        self.meta.write_text('{"config":{"auto_update":true,"update_channel":"stable"}}')
        mw = Mock()
        with patch.object(u.threading, "Thread") as thread, \
                patch.object(u, "candidate", return_value="3.0.0") as select:
            u.launch(mw, manual=False, channel="nightly")
            thread.call_args.kwargs["target"]()
            select.assert_called_once_with("stable", "3.0.0")
            mw.taskman.run_on_main.assert_not_called()

    def test_boot_isolation(self):
        calls = []
        ui = Mock()
        ui.init_addon.side_effect = RuntimeError("UI")
        with patch.dict(sys.modules, {"aqt": Mock()}), patch.object(src, "fastbar", ui, create=True), \
                patch.object(u, "start", side_effect=lambda mw, ready: calls.append(ready)), \
                patch("traceback.print_exc"):
            importlib.reload(src)
            self.assertTrue(calls[0].is_set())
            ui.init_addon.assert_called_once()
            ui.init_addon.side_effect = lambda: self.assertFalse(calls[-1].is_set())
            importlib.reload(src)
            self.assertTrue(calls[-1].is_set())
            u.start.side_effect = RuntimeError("updater")
            ui.init_addon.side_effect = None
            with self.assertLogs("src", level="ERROR"):
                importlib.reload(src)
            self.assertEqual(ui.init_addon.call_count, 3)
