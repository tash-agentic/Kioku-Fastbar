# -*- coding: utf-8 -*-
"""Regression tests for src/config.py (B1, B5, S2, migration, stale writes, callback rules)."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable, Optional

from src.config import (
    ACTION_IDS,
    ACTION_SPECS,
    GROUP_IDS,
    LEGACY_ACTION_MAP,
    LEGACY_PACKAGE_ID,
    META_ABSENT,
    META_OK_DICT,
    META_UNREADABLE,
    PACKAGE_ID,
    PR1_BUILTIN_ACTION_IDS,
    PR2_DEFERRED_ACTION_IDS,
    ButtonSlot,
    GroupDropdownSlot,
    ReplaceConfirmation,
    classify_config_state,
    default_config,
    inspect_current_state,
    inspect_meta_file,
    load_startup_config,
    migrate_legacy_config,
    parse_and_save_json_config,
    resolve_toolbar_slots,
    save_config,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

# Fixed canonical reference digests (never derived from files under test).
CANONICAL_AGPL_V3_LF_SHA256 = "8486a10c4393cee1c25392769ddd3b2d6c242d6ec7928e1414efff7dfb2f07ef"
CANONICAL_AGPL_V3_LINES = 661
CANONICAL_OFL_1_1_LF_SHA256 = "8eea8287e5876b539670cadb82e99f9a7afddec6f6730811be1daf25d2e9bcfd"


class FakeAddonManager:
    def __init__(self, root: Path, *, before_write: Optional[Callable[[], None]] = None, raise_oserror: bool = False) -> None:
        self.root = root
        self.write_calls: list[tuple[str, Any]] = []
        self._before_write = before_write
        self._raise_oserror = raise_oserror
        self._config_action: Optional[Callable[[], bool]] = None

    def addonsFolder(self, addon_id: str) -> str:
        return str(self.root / addon_id)

    def writeConfig(self, addon_id: str, config: dict[str, Any]) -> None:
        if self._before_write is not None:
            self._before_write()
        if self._raise_oserror:
            raise OSError("disk full")
        self.write_calls.append((addon_id, config))
        folder = self.root / addon_id
        folder.mkdir(parents=True, exist_ok=True)
        meta_path = folder / "meta.json"
        if meta_path.exists():
            try:
                existing = json.loads(meta_path.read_text(encoding="utf-8"))
                if not isinstance(existing, dict):
                    existing = {}
            except Exception:
                existing = {}
        else:
            existing = {}
        existing["config"] = config
        meta_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")

    def getConfig(self, addon_id: str) -> Any:
        # Simulate Anki 26.09.4 addons.py:713-723 behavior on non-dict configs.
        meta_path = self.root / addon_id / "meta.json"
        if not meta_path.exists():
            return default_config()
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        base = default_config()
        base.update(meta.get("config", {}))
        return base

    def setConfigAction(self, _module: str, fn: Callable[[], bool]) -> None:
        self._config_action = fn

    def invoke_tools_config(self, addon_id: str) -> str:
        """Simulate Anki Tools > Add-ons > Config selection order."""
        # Host calls getConfig() BEFORE registered callback (aqt/addons.py:713-723, 930-935).
        try:
            _ = self.getConfig(addon_id)
        except (TypeError, ValueError) as exc:
            return f"host_error:{type(exc).__name__}"
        if self._config_action is None:
            return "host_builtin_editor"
        consumed = self._config_action()
        return "callback_consumed" if consumed else "host_builtin_editor"


def _write_meta(root: Path, addon_id: str, content: Any) -> Path:
    folder = root / addon_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "meta.json"
    if isinstance(content, (bytes, bytearray)):
        path.write_bytes(bytes(content))
    elif isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_text(json.dumps(content, indent=2), encoding="utf-8")
    return path


class TestSchemaAndManifest(unittest.TestCase):
    def test_manifest_identity_and_no_conflicts(self) -> None:
        manifest = json.loads((REPO_ROOT / "src" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["package"], PACKAGE_ID)
        self.assertEqual(manifest["name"], "Kioku Fastbar")
        self.assertEqual(manifest["human_version"], "3.0.0")
        self.assertEqual(manifest["version"], "3.0.0")
        self.assertNotIn("conflicts", manifest)

    def test_action_and_legacy_mapping_counts(self) -> None:
        self.assertEqual(len(GROUP_IDS), 5)
        self.assertEqual(len(ACTION_IDS), 33)
        self.assertEqual(len(PR1_BUILTIN_ACTION_IDS), 19)
        self.assertEqual(len(PR2_DEFERRED_ACTION_IDS), 12)
        self.assertEqual(len(LEGACY_ACTION_MAP), 25)
        self.assertEqual(len(set(LEGACY_ACTION_MAP.values())), 21)
        for target in LEGACY_ACTION_MAP.values():
            self.assertIn(target, ACTION_SPECS)

    def test_shipped_config_json_matches_complete_v2_defaults(self) -> None:
        shipped = json.loads((REPO_ROOT / "src" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(shipped, default_config())
        for pname in ("desktop", "mobile"):
            self.assertEqual(len(shipped["profiles"][pname]["item_states"]), 33)
            self.assertEqual(len(shipped["profiles"][pname]["order"]), 38)

    def test_all_icons_exist_in_bundled_charmaps(self) -> None:
        fa = json.loads((REPO_ROOT / "src" / "qtawesome" / "fonts" / "fontawesome4.7-webfont-charmap.json").read_text(encoding="utf-8"))
        ei = json.loads((REPO_ROOT / "src" / "qtawesome" / "fonts" / "elusiveicons-webfont-charmap.json").read_text(encoding="utf-8"))
        for spec in ACTION_SPECS.values():
            prefix, glyph = spec.icon.split(".", 1)
            table = fa if prefix == "fa" else ei
            self.assertIn(glyph, table, f"Missing icon {spec.icon} for {spec.action_id}")


class TestLicenseCoverageB5(unittest.TestCase):
    def test_source_agpl_matches_canonical_digest(self) -> None:
        raw = (REPO_ROOT / "src" / "LICENSE__AGPL.txt").read_bytes().decode("utf-8")
        norm = raw.replace("\r\n", "\n").replace("\r", "\n")
        self.assertEqual(len(norm.splitlines()), CANONICAL_AGPL_V3_LINES)
        digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()
        self.assertEqual(digest, CANONICAL_AGPL_V3_LF_SHA256)
        self.assertIn("How to Apply These Terms to Your New Programs", norm)

    def test_source_ofl_contains_both_font_notices_and_canonical_ofl_text(self) -> None:
        raw = (REPO_ROOT / "src" / "qtawesome" / "fonts" / "LICENSE__OFL.txt").read_bytes().decode("utf-8")
        norm = raw.replace("\r\n", "\n").replace("\r", "\n")
        self.assertIn("Font Awesome 4.7.0", norm)
        self.assertIn("Dave Gandy", norm)
        self.assertIn("Elusive Icons", norm)
        self.assertIn("Team Redux", norm)
        marker = "SIL OPEN FONT LICENSE\n\nVersion 1.1"
        idx = norm.index(marker)
        ofl_body = norm[idx:]
        self.assertEqual(hashlib.sha256(ofl_body.encode("utf-8")).hexdigest(), CANONICAL_OFL_1_1_LF_SHA256)

    def test_modification_notices_and_attributions(self) -> None:
        fastbar_header = (REPO_ROOT / "src" / "fastbar.py").read_text(encoding="utf-8")[:2600]
        config_md = (REPO_ROOT / "src" / "config.md").read_text(encoding="utf-8")
        for text in (fastbar_header, config_md):
            self.assertRegex(text, r"2026-\d{2}-\d{2}")
            self.assertIn("Luminous Spice", text)
            self.assertIn("ijgnd", text)
            self.assertIn("The AnKing", text)
            self.assertIn("Glutanimate", text)
            self.assertIn("QtAwesome 1.1.1", text)
            self.assertIn("Font Awesome 4.7.0", text)
            self.assertIn("Elusive Icons", text)
            self.assertIn("LICENSE__AGPL.txt", text)
            self.assertIn("LICENSE__OFL.txt", text)
            self.assertIn("version 3 or later", text)
        self.assertNotIn("/_addons/46611790/AnKing/", config_md)


class TestClassificationAndHostBoundariesS2(unittest.TestCase):
    def test_meta_inspection_states(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertEqual(inspect_meta_file(str(root / "missing.json"), addon_id=PACKAGE_ID).state, META_ABSENT)
            for bad in (b"{not json", b"\xff\xfe", b"[]", b"null", b"42", b'"str"', b"true"):
                p = _write_meta(root, "bad", bad)
                self.assertEqual(inspect_meta_file(str(p), addon_id="bad").state, META_UNREADABLE)
            p_ok = _write_meta(root, "ok", {"config": {"schema_version": 2}})
            ins = inspect_meta_file(str(p_ok), addon_id="ok")
            self.assertEqual(ins.state, META_OK_DICT)
            self.assertTrue(ins.has_config_key)

    def test_all_rules_0_through_5(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mgr = FakeAddonManager(root)

            # Rule 0: unreadable
            _write_meta(root, PACKAGE_ID, b"{broken")
            c0 = inspect_current_state(mgr, PACKAGE_ID)
            self.assertEqual((c0.tier, c0.reason), ("hard_protected", "unreadable_meta"))

            # Rule 1: legacy package ID
            _write_meta(root, LEGACY_PACKAGE_ID, {"config": default_config()})
            c1 = inspect_current_state(mgr, LEGACY_PACKAGE_ID)
            self.assertEqual((c1.tier, c1.reason), ("hard_protected", "legacy_package_id"))

            # Rule 2: absent / missing config key / empty dict
            (root / PACKAGE_ID / "meta.json").unlink()
            (root / LEGACY_PACKAGE_ID / "meta.json").unlink()
            c2 = inspect_current_state(mgr, PACKAGE_ID)
            self.assertEqual((c2.tier, c2.reason), ("writable", "defaults"))

            # Rule 3 + S2: non-dict config values including ones Anki getConfig() accepts!
            for raw_val in (None, [1], [], "", [["schema_version", 2]], "invalid", 42, True, False, 3.14):
                _write_meta(root, PACKAGE_ID, {"config": raw_val})
                c3 = inspect_current_state(mgr, PACKAGE_ID)
                self.assertEqual((c3.tier, c3.reason), ("protected", "unrecognized_config"), f"val={raw_val!r}")

            # Rule 4a: malformed schema_version
            for bad_sv in ("2", None, True, False, 2.0, [], {}):
                _write_meta(root, PACKAGE_ID, {"config": {"schema_version": bad_sv}})
                c4a = inspect_current_state(mgr, PACKAGE_ID)
                self.assertEqual((c4a.tier, c4a.reason), ("protected", "malformed_schema_version"), f"sv={bad_sv!r}")

            # Rule 4b: current v2
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            c4b = inspect_current_state(mgr, PACKAGE_ID)
            self.assertEqual((c4b.tier, c4b.reason), ("writable", "v2"))

            # Rule 4c: future schema
            _write_meta(root, PACKAGE_ID, {"config": {"schema_version": 99}})
            c4c = inspect_current_state(mgr, PACKAGE_ID)
            self.assertEqual((c4c.tier, c4c.reason), ("protected", "future_schema"))

            # Rule 4d: older int WITH legacy key
            _write_meta(root, PACKAGE_ID, {"config": {"schema_version": 1, "enable compact mode": True}})
            c4d = inspect_current_state(mgr, PACKAGE_ID)
            self.assertEqual((c4d.tier, c4d.reason, c4d.migration_pending), ("writable", "migrated_in_place", True))

            # Rule 4e: older int WITHOUT legacy key
            _write_meta(root, PACKAGE_ID, {"config": {"schema_version": 1, "custom": True}})
            c4e = inspect_current_state(mgr, PACKAGE_ID)
            self.assertEqual((c4e.tier, c4e.reason), ("protected", "unsupported_older_schema"))

            # Rule 5a: no schema_version WITH legacy key
            _write_meta(root, PACKAGE_ID, {"config": {"do not show by default": True}})
            c5a = inspect_current_state(mgr, PACKAGE_ID)
            self.assertEqual((c5a.tier, c5a.reason, c5a.migration_pending), ("writable", "migrated_in_place", True))

            # Rule 5b: no schema_version WITHOUT legacy key
            _write_meta(root, PACKAGE_ID, {"config": {"unknown_key": 123}})
            c5b = inspect_current_state(mgr, PACKAGE_ID)
            self.assertEqual((c5b.tier, c5b.reason), ("protected", "unrecognized_config"))

    def test_host_getconfig_non_dict_outcomes_remain_protected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mgr = FakeAddonManager(root)
            mgr.setConfigAction("kioku_fastbar", lambda: True)
            # Raising in Anki getConfig():
            for raising_val in (None, True, 42, "invalid", [1]):
                _write_meta(root, PACKAGE_ID, {"config": raising_val})
                outcome = mgr.invoke_tools_config(PACKAGE_ID)
                self.assertTrue(outcome.startswith("host_error:"), f"val={raising_val!r} got {outcome}")
                # Fastbar Browser recovery bypasses getConfig() and stays protected:
                cls = inspect_current_state(mgr, PACKAGE_ID)
                self.assertEqual((cls.tier, cls.reason), ("protected", "unrecognized_config"))
            # Silently accepted by Anki getConfig():
            for accepted_val in ([], "", [["schema_version", 2]]):
                _write_meta(root, PACKAGE_ID, {"config": accepted_val})
                self.assertEqual(mgr.invoke_tools_config(PACKAGE_ID), "callback_consumed")
                cls = inspect_current_state(mgr, PACKAGE_ID)
                self.assertEqual((cls.tier, cls.reason), ("protected", "unrecognized_config"))

    def test_callback_registration_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mgr = FakeAddonManager(root)
            # Safe mode / disabled / pre-registration: no callback registered.
            self.assertEqual(mgr.invoke_tools_config(PACKAGE_ID), "host_builtin_editor")
            # Once registered, always returns True on success, cancel, read-only, or handled error.
            for return_path in ("success", "cancel", "read_only", "error"):
                mgr.setConfigAction("kioku_fastbar", lambda _p=return_path: True)
                self.assertEqual(mgr.invoke_tools_config(PACKAGE_ID), "callback_consumed")


class TestMigrationAndLayout(unittest.TestCase):
    def test_full_v213_migration_preserves_legacy_bytes_and_mobile_defaults(self) -> None:
        shipped_v213 = {
            "do not show by default": True,
            "switch to dark theme when add-on night mode is enabled": True,
            "enable compact mode": True,
            "sidebar_actions": [
                ["actionToggle_Fastbar", "ei.remove-sign"],
                ["actionToggle_Sidebar", "fa.exchange"],
                ["actionAdd", "fa.plus-square"],
                ["action_Info", "fa.info-circle"],
                ["actionToggle_Mark", "fa.star"],
                ["actionToggle_Suspend", "fa.pause-circle"],
                ["actionToggle_Bury", "fa.step-backward"],
                ["actionChange_Deck", "fa.inbox"],
                ["actionChangeModel", "fa.leanpub"],
                ["actionAdd_Tags", "fa.tag"],
                ["actionRemove_Tags", "fa.eraser"],
                ["actionClear_Unused_Tags", "fa.magic"],
                ["actionDelete", "fa.trash-o"],
                ["addon_extended_tag", "fa.tags"],
                ["addon_bettersearch", "fa.search-plus"],
                ["action_reschedule_set_due_date", "fa.history"],
                ["actionReposition", "fa.sign-in"],
            ],
        }
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            legacy_path = _write_meta(root, LEGACY_PACKAGE_ID, {"config": shipped_v213})
            legacy_before = legacy_path.read_bytes()
            mgr = FakeAddonManager(root)

            res = load_startup_config(mgr, PACKAGE_ID)
            self.assertEqual(res.reason, "migrated_from_46611790")
            self.assertEqual(len(mgr.write_calls), 1)
            self.assertEqual(legacy_path.read_bytes(), legacy_before)
            self.assertEqual(res.config["profiles"]["desktop"]["visible_by_default"], False)
            self.assertEqual(res.config["profiles"]["desktop"]["density"], "compact")
            self.assertEqual(res.config["profiles"]["mobile"], default_config()["profiles"]["mobile"])
            # Absent flags stay grouped; other absent actions (e.g. undo, preview) move to more.
            d_states = res.config["profiles"]["desktop"]["item_states"]
            self.assertEqual(d_states["flag_1"], "grouped")
            self.assertEqual(d_states["flag_clear"], "grouped")
            self.assertEqual(d_states["undo"], "more")
            self.assertEqual(d_states["preview"], "more")
            self.assertEqual(d_states["set_due_date"], "pinned")

            # Repeated startup is idempotent (zero extra writes).
            res2 = load_startup_config(mgr, PACKAGE_ID)
            self.assertEqual(res2.reason, "v2")
            self.assertEqual(len(mgr.write_calls), 1)

    def test_all_25_legacy_spellings_map(self) -> None:
        raw = {"sidebar_actions": [[k, "fa.star"] for k in LEGACY_ACTION_MAP]}
        migrated = migrate_legacy_config(raw)
        d_states = migrated["profiles"]["desktop"]["item_states"]
        for target in set(LEGACY_ACTION_MAP.values()):
            self.assertEqual(d_states[target], "pinned")

    def test_scalar_only_and_malformed_and_empty_sidebar_actions(self) -> None:
        scalar_only = migrate_legacy_config({"enable compact mode": True, "do not show by default": True})
        self.assertEqual(scalar_only["profiles"]["desktop"]["density"], "compact")
        self.assertEqual(scalar_only["profiles"]["desktop"]["item_states"], default_config()["profiles"]["desktop"]["item_states"])

        malformed = migrate_legacy_config({"sidebar_actions": "not-a-list", "enable compact mode": False})
        self.assertEqual(malformed["profiles"]["desktop"]["density"], "full_labels")
        self.assertEqual(malformed["profiles"]["desktop"]["item_states"], default_config()["profiles"]["desktop"]["item_states"])

        empty = migrate_legacy_config({"sidebar_actions": []})
        d_states = empty["profiles"]["desktop"]["item_states"]
        self.assertFalse(any(v == "pinned" for v in d_states.values()))
        presence = {aid: (aid in PR1_BUILTIN_ACTION_IDS) for aid in ACTION_IDS}
        slots = resolve_toolbar_slots(empty["profiles"]["desktop"], presence)
        self.assertEqual(len(slots), 1)
        self.assertIsInstance(slots[0], GroupDropdownSlot)
        self.assertEqual(slots[0].group_id, "group_more")
        self.assertEqual(len(slots[0].member_ids), 19)

        # Unknown legacy action names are skipped safely without crashing.
        unknown = migrate_legacy_config({"sidebar_actions": [["actionDoesNotExist", "fa.star"], ["actionUndo", "fa.undo"]]})
        self.assertEqual(unknown["profiles"]["desktop"]["item_states"]["undo"], "pinned")

    def test_coexistence_with_legacy_46611790_never_alters_legacy_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            legacy_p = _write_meta(root, LEGACY_PACKAGE_ID, {"config": {"enable compact mode": True}})
            legacy_before = legacy_p.read_bytes()
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = FakeAddonManager(root)
            st = load_startup_config(mgr, PACKAGE_ID)
            self.assertEqual(st.reason, "v2")
            self.assertEqual(mgr.write_calls, [])
            self.assertEqual(legacy_p.read_bytes(), legacy_before)

    def test_all_hidden_emits_recovery_button(self) -> None:
        cfg = default_config()["profiles"]["desktop"]
        cfg["item_states"] = {aid: "hidden" for aid in ACTION_IDS}
        presence = {aid: True for aid in ACTION_IDS}
        slots = resolve_toolbar_slots(cfg, presence, fallback_action_id="toggle_fastbar")
        self.assertEqual(slots, [ButtonSlot("toggle_fastbar")])


class TestStaleWriteGateB1(unittest.TestCase):
    def test_writable_v2_stale_save_blocked_even_if_normalizes_identically(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_a = default_config()
            p = _write_meta(root, PACKAGE_ID, {"config": cfg_a, "mod": 1})
            mgr = FakeAddonManager(root)
            opened = inspect_current_state(mgr, PACKAGE_ID)

            # Edit metadata only ("mod": 1 -> "mod": 2) so normalized settings are identical.
            _write_meta(root, PACKAGE_ID, {"config": cfg_a, "mod": 2})
            bytes_b = p.read_bytes()

            draft = default_config()
            draft["profiles"]["desktop"]["confirm_delete"] = True
            res = parse_and_save_json_config(mgr, PACKAGE_ID, json.dumps(draft), expected=opened.revision)
            self.assertFalse(res.saved)
            self.assertTrue(res.blocked)
            self.assertTrue(res.conflict)
            self.assertEqual(mgr.write_calls, [])
            self.assertEqual(p.read_bytes(), bytes_b)

    def test_in_place_legacy_4d_and_5a_stale_blocked(self) -> None:
        for legacy_a, legacy_b in (
            ({"schema_version": 1, "enable compact mode": False}, {"schema_version": 1, "enable compact mode": True}),
            ({"enable compact mode": False}, {"enable compact mode": True}),
        ):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                p = _write_meta(root, PACKAGE_ID, {"config": legacy_a})
                mgr = FakeAddonManager(root)
                cls = inspect_current_state(mgr, PACKAGE_ID)
                self.assertTrue(cls.migration_pending)
                # Mutate disk to eligible legacy B before save_config gate.
                _write_meta(root, PACKAGE_ID, {"config": legacy_b})
                bytes_b = p.read_bytes()
                res = save_config(mgr, PACKAGE_ID, cls.config, expected=cls.revision, mode="migration", source=cls.source_revision)
                self.assertFalse(res.saved)
                self.assertTrue(res.conflict)
                self.assertEqual(mgr.write_calls, [])
                self.assertEqual(p.read_bytes(), bytes_b)

    def test_external_legacy_source_and_rule2_destination_conflicts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            legacy_p = _write_meta(root, LEGACY_PACKAGE_ID, {"config": {"enable compact mode": False}})
            mgr = FakeAddonManager(root)
            cls = inspect_current_state(mgr, PACKAGE_ID)
            # Change external legacy source while destination stays absent.
            _write_meta(root, LEGACY_PACKAGE_ID, {"config": {"enable compact mode": True}})
            bytes_b = legacy_p.read_bytes()
            res = save_config(mgr, PACKAGE_ID, cls.config, expected=cls.revision, mode="migration", source=cls.source_revision)
            self.assertFalse(res.saved)
            self.assertTrue(res.conflict)
            self.assertEqual(mgr.write_calls, [])
            self.assertEqual(legacy_p.read_bytes(), bytes_b)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, LEGACY_PACKAGE_ID, {"config": {"enable compact mode": False}})
            mgr = FakeAddonManager(root)
            cls = inspect_current_state(mgr, PACKAGE_ID)
            # Rule 2 destination created before gate.
            dest_p = _write_meta(root, PACKAGE_ID, {"config": default_config()})
            bytes_b = dest_p.read_bytes()
            res = save_config(mgr, PACKAGE_ID, cls.config, expected=cls.revision, mode="migration", source=cls.source_revision)
            self.assertFalse(res.saved)
            self.assertTrue(res.conflict)
            self.assertEqual(mgr.write_calls, [])
            self.assertEqual(dest_p.read_bytes(), bytes_b)

    def test_protected_replace_same_reason_conflict_and_single_use_confirmation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = _write_meta(root, PACKAGE_ID, {"config": {"schema_version": 99}})
            mgr = FakeAddonManager(root)
            cls = inspect_current_state(mgr, PACKAGE_ID)
            conf = ReplaceConfirmation(addon_id=PACKAGE_ID, expected=cls.revision, approved=True)
            # Bare bool rejected.
            self.assertFalse(save_config(mgr, PACKAGE_ID, default_config(), expected=cls.revision, mode="replace", confirmation=True).saved)  # type: ignore[arg-type]
            # Protected A -> Protected B (same reason "future_schema").
            _write_meta(root, PACKAGE_ID, {"config": {"schema_version": 100}})
            bytes_b = p.read_bytes()
            res = save_config(mgr, PACKAGE_ID, default_config(), expected=cls.revision, mode="replace", confirmation=conf)
            self.assertFalse(res.saved)
            self.assertTrue(res.conflict)
            self.assertTrue(conf.consumed)
            self.assertEqual(mgr.write_calls, [])
            self.assertEqual(p.read_bytes(), bytes_b)
            # Reusing consumed confirmation fails even on unchanged B.
            cls_b = inspect_current_state(mgr, PACKAGE_ID)
            self.assertFalse(save_config(mgr, PACKAGE_ID, default_config(), expected=cls_b.revision, mode="replace", confirmation=conf).saved)

    def test_legacy_package_writes_and_oserror_handling(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, LEGACY_PACKAGE_ID, {"config": default_config()})
            mgr = FakeAddonManager(root)
            cls = inspect_current_state(mgr, LEGACY_PACKAGE_ID)
            res = save_config(mgr, LEGACY_PACKAGE_ID, default_config(), expected=cls.revision, mode="normal")
            self.assertFalse(res.saved)
            self.assertEqual(res.reason, "legacy_package_id")
            self.assertEqual(mgr.write_calls, [])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": {"enable compact mode": True}})
            mgr = FakeAddonManager(root, raise_oserror=True)
            st = load_startup_config(mgr, PACKAGE_ID)
            self.assertIsNotNone(st.migration_result)
            self.assertFalse(st.migration_result.saved)
            self.assertEqual(st.migration_result.reason, "write_oserror")
            self.assertEqual(st.config["profiles"]["desktop"]["density"], "compact")

    def test_unreadable_and_future_transitions_after_open(self) -> None:
        for new_content in (b"{corrupt", {"config": {"schema_version": 50}}):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                _write_meta(root, PACKAGE_ID, {"config": default_config()})
                mgr = FakeAddonManager(root)
                cls = inspect_current_state(mgr, PACKAGE_ID)
                _write_meta(root, PACKAGE_ID, new_content)
                res = save_config(mgr, PACKAGE_ID, default_config(), expected=cls.revision)
                self.assertFalse(res.saved)
                self.assertTrue(res.conflict)
                self.assertEqual(mgr.write_calls, [])


if __name__ == "__main__":
    unittest.main()
