# -*- coding: utf-8 -*-
"""PR 3 regression tests: pure-Python settings state helpers and SettingsDialogController
(B1 stale-write Save/Apply, second dialog conflict, consecutive Apply, protected replacement).
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from src.config import (
    ACTION_IDS,
    LEGACY_PACKAGE_ID,
    PACKAGE_ID,
    ButtonSlot,
    allowed_item_states,
    copy_desktop_to_mobile,
    default_config,
    mobile_width_warning,
    move_order_item,
    reset_profile_to_defaults,
    resolve_toolbar_slots,
    set_group_mode,
    set_item_state,
    set_profile_mode,
    set_profile_option,
)
from src.settings_dialog import SHOW_PR4_CONTROLS, SettingsDialogController, clear_layout_recursive


class _FakeAddonManager:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.write_calls: list[tuple[str, Any]] = []

    def addonsFolder(self, addon_id: str) -> str:
        return str(self.root / addon_id)

    def writeConfig(self, addon_id: str, config: dict[str, Any]) -> None:
        self.write_calls.append((addon_id, config))
        folder = self.root / addon_id
        folder.mkdir(parents=True, exist_ok=True)
        meta_path = folder / "meta.json"
        existing = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        existing["config"] = config
        meta_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")


def _write_meta(root: Path, addon_id: str, obj: Any) -> Path:
    folder = root / addon_id
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / "meta.json"
    p.write_text(obj if isinstance(obj, str) else json.dumps(obj, indent=2), encoding="utf-8")
    return p


class TestPureSettingsHelpers(unittest.TestCase):
    def test_profile_mode_and_options(self) -> None:
        cfg = default_config()
        c1 = set_profile_mode(cfg, "mobile")
        self.assertEqual(c1["profile_mode"], "mobile")
        self.assertEqual(cfg["profile_mode"], "auto")  # immutable copy
        with self.assertRaises(ValueError):
            set_profile_mode(cfg, "tablet")

        c2 = set_profile_option(cfg, "desktop", "density", "compact")
        c2 = set_profile_option(c2, "desktop", "confirm_delete", True)
        c2 = set_profile_option(c2, "desktop", "placement", "bottom")
        c2 = set_profile_option(c2, "desktop", "size_preset", "large")
        c2 = set_profile_option(c2, "desktop", "visible_by_default", False)
        c2 = set_profile_option(c2, "desktop", "keyboard_auto_hide", True)
        c2 = set_profile_option(c2, "desktop", "selection_dimming", False)
        self.assertEqual(c2["profiles"]["desktop"]["density"], "compact")
        self.assertEqual(c2["profiles"]["desktop"]["placement"], "bottom")
        self.assertEqual(c2["profiles"]["desktop"]["size_preset"], "large")
        self.assertFalse(c2["profiles"]["desktop"]["visible_by_default"])
        self.assertTrue(c2["profiles"]["desktop"]["keyboard_auto_hide"])
        self.assertFalse(c2["profiles"]["desktop"]["selection_dimming"])
        self.assertTrue(c2["profiles"]["desktop"]["confirm_delete"])
        with self.assertRaises(ValueError):
            set_profile_option(cfg, "desktop", "confirm_delete", "yes")
        with self.assertRaises(ValueError):
            set_profile_option(cfg, "desktop", "placement", "left")

    def test_4_state_vs_3_state_including_toggle_mark(self) -> None:
        cfg = default_config()
        self.assertEqual(len(allowed_item_states("toggle_mark")), 4)
        self.assertEqual(len(allowed_item_states("undo")), 3)
        for st in ("pinned", "grouped", "more", "hidden"):
            c1 = set_item_state(cfg, "desktop", "toggle_mark", st)
            self.assertEqual(c1["profiles"]["desktop"]["item_states"]["toggle_mark"], st)
        # group_more action normalizes "grouped" -> "more"
        c2 = set_item_state(cfg, "desktop", "undo", "grouped")
        self.assertEqual(c2["profiles"]["desktop"]["item_states"]["undo"], "more")
        with self.assertRaises(ValueError):
            set_item_state(cfg, "desktop", "toggle_mark", "bogus")

    def test_move_order_item_for_anchors_and_actions_at_bounds(self) -> None:
        cfg = default_config()
        order = cfg["profiles"]["desktop"]["order"]
        first = order[0]
        last = order[-1]
        # Bounds are safe no-ops
        self.assertEqual(move_order_item(cfg, "desktop", first, "up")["profiles"]["desktop"]["order"], order)
        self.assertEqual(move_order_item(cfg, "desktop", last, "down")["profiles"]["desktop"]["order"], order)
        # Moving group anchor works
        moved = move_order_item(cfg, "desktop", "group_flags", "up")["profiles"]["desktop"]["order"]
        self.assertEqual(moved.index("group_flags"), order.index("group_flags") - 1)
        # Moving action token works
        moved2 = move_order_item(cfg, "desktop", "undo", "down")["profiles"]["desktop"]["order"]
        self.assertEqual(moved2.index("undo"), 1)

    def test_group_mode_copy_reset_all_hidden_and_width_hint(self) -> None:
        cfg = default_config()
        cfg = set_group_mode(cfg, "desktop", "group_flags", "individual")
        cfg = set_profile_option(cfg, "desktop", "density", "full_labels")
        copied = copy_desktop_to_mobile(cfg)
        self.assertEqual(copied["profiles"]["mobile"]["group_modes"]["group_flags"], "individual")
        self.assertIsNotNone(mobile_width_warning(copied))

        reset = reset_profile_to_defaults(copied, "mobile")
        self.assertEqual(reset["profiles"]["mobile"], default_config()["profiles"]["mobile"])
        self.assertEqual(reset["profiles"]["desktop"]["group_modes"]["group_flags"], "individual")

        # All-hidden safety emits fallback recovery button
        all_hidden = default_config()
        for aid in ACTION_IDS:
            all_hidden = set_item_state(all_hidden, "desktop", aid, "hidden")
        slots = resolve_toolbar_slots(all_hidden["profiles"]["desktop"], {aid: True for aid in ACTION_IDS}, fallback_action_id="fastbar_settings")
        self.assertEqual(slots, [ButtonSlot("fastbar_settings")])

    def test_pr3_hides_pr4_controls_boundary(self) -> None:
        self.assertFalse(SHOW_PR4_CONTROLS)


class TestSettingsControllerPersistenceB1(unittest.TestCase):
    def test_consecutive_apply_succeeds_with_refreshed_revisions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = _FakeAddonManager(root)
            ctrl = SettingsDialogController(mgr, PACKAGE_ID)
            self.assertFalse(ctrl.is_read_only)

            ctrl.update_option("confirm_delete", True)
            r1 = ctrl.apply()
            self.assertTrue(r1.saved)

            # Second consecutive Apply uses refreshed revision -> MUST succeed!
            ctrl.update_option("selection_dimming", False)
            r2 = ctrl.apply()
            self.assertTrue(r2.saved)
            self.assertEqual(len(mgr.write_calls), 2)

    def test_second_dialog_edit_causes_stale_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = _FakeAddonManager(root)
            d1 = SettingsDialogController(mgr, PACKAGE_ID)
            d2 = SettingsDialogController(mgr, PACKAGE_ID)

            d1.update_option("confirm_delete", True)
            self.assertTrue(d1.save().saved)

            d2.update_option("selection_dimming", False)
            r2 = d2.save()
            self.assertFalse(r2.saved)
            self.assertTrue(r2.conflict)
            self.assertTrue(d2.last_conflict)
            self.assertEqual(len(mgr.write_calls), 1)

    def test_writable_a_to_b_external_edit_blocks_save_and_apply(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = _write_meta(root, PACKAGE_ID, {"config": default_config(), "mod": 1})
            mgr = _FakeAddonManager(root)
            ctrl = SettingsDialogController(mgr, PACKAGE_ID)
            # External edit B
            _write_meta(root, PACKAGE_ID, {"config": default_config(), "mod": 2})
            bytes_b = p.read_bytes()
            ctrl.update_option("confirm_delete", True)
            res = ctrl.apply()
            self.assertFalse(res.saved)
            self.assertTrue(res.conflict)
            self.assertEqual(mgr.write_calls, [])
            self.assertEqual(p.read_bytes(), bytes_b)

    def test_protected_replace_conflict_default_cancel_and_fresh_consent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = _write_meta(root, PACKAGE_ID, {"config": {"schema_version": 50}})
            mgr = _FakeAddonManager(root)
            ctrl = SettingsDialogController(mgr, PACKAGE_ID)
            self.assertTrue(ctrl.is_read_only)
            self.assertTrue(ctrl.can_replace_protected)

            # Default Cancel confirmation fails cleanly with zero writes
            cancel_conf = ctrl.make_replace_confirmation(approved=False)
            self.assertFalse(ctrl.replace_protected_config(cancel_conf).saved)
            self.assertEqual(mgr.write_calls, [])

            # Protected A -> B during confirmation blocks replacement with zero writes
            conf_a = ctrl.make_replace_confirmation(approved=True)
            _write_meta(root, PACKAGE_ID, {"config": {"schema_version": 51}})
            bytes_b = p.read_bytes()
            res_stale = ctrl.replace_protected_config(conf_a)
            self.assertFalse(res_stale.saved)
            self.assertTrue(res_stale.conflict)
            self.assertTrue(conf_a.consumed)
            self.assertEqual(mgr.write_calls, [])
            self.assertEqual(p.read_bytes(), bytes_b)

            # Reload & confirm B -> cannot reuse old conf_a, fresh consent succeeds and unlocks editing
            ctrl.reload_from_disk()
            self.assertFalse(ctrl.replace_protected_config(conf_a).saved)
            conf_b = ctrl.make_replace_confirmation(approved=True)
            res_ok = ctrl.replace_protected_config(conf_b)
            self.assertTrue(res_ok.saved)
            self.assertFalse(ctrl.is_read_only)

    def test_hard_protected_never_allows_replace(self) -> None:
        # 1. legacy_package_id
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, LEGACY_PACKAGE_ID, {"config": default_config()})
            mgr = _FakeAddonManager(root)
            ctrl = SettingsDialogController(mgr, LEGACY_PACKAGE_ID)
            self.assertTrue(ctrl.is_read_only)
            self.assertFalse(ctrl.can_replace_protected)
            self.assertFalse(ctrl.replace_protected_config(ctrl.make_replace_confirmation(approved=True)).saved)
            self.assertEqual(mgr.write_calls, [])

        # 2. unreadable_meta
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, "{corrupt json")
            mgr = _FakeAddonManager(root)
            ctrl = SettingsDialogController(mgr, PACKAGE_ID)
            self.assertEqual(ctrl.tier, "hard_protected")
            self.assertEqual(ctrl.reason, "unreadable_meta")
            self.assertTrue(ctrl.is_read_only)
            self.assertFalse(ctrl.can_replace_protected)
            self.assertFalse(ctrl.replace_protected_config(ctrl.make_replace_confirmation(approved=True)).saved)
            self.assertEqual(mgr.write_calls, [])

    def test_round_trip_persistence_and_live_toctou_save_and_clear_layout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = _FakeAddonManager(root)
            ctrl = SettingsDialogController(mgr, PACKAGE_ID)
            ctrl.update_option("confirm_delete", True)
            ctrl.update_item_state("toggle_mark", "pinned")
            self.assertTrue(ctrl.save().saved)

            reopened = SettingsDialogController(mgr, PACKAGE_ID)
            self.assertTrue(reopened.draft["profiles"]["desktop"]["confirm_delete"])
            self.assertEqual(reopened.draft["profiles"]["desktop"]["item_states"]["toggle_mark"], "pinned")

            # Live TOCTOU external edit B blocks save() as well as apply()
            _write_meta(root, PACKAGE_ID, {"config": default_config(), "mod": 99})
            reopened.update_option("selection_dimming", False)
            r_save = reopened.save()
            self.assertFalse(r_save.saved)
            self.assertTrue(r_save.conflict)

            # Live TOCTOU corruption (writable -> unreadable) blocks apply() with zero writes
            reopened.reload_from_disk()
            _write_meta(root, PACKAGE_ID, "{broken")
            calls_before = len(mgr.write_calls)
            r_corrupt = reopened.apply()
            self.assertFalse(r_corrupt.saved)
            self.assertTrue(r_corrupt.conflict)
            self.assertEqual(len(mgr.write_calls), calls_before)

        # Recursive layout clearing handles nested sub-layouts
        deleted: list[str] = []

        class _W:
            def __init__(self, name: str) -> None:
                self.name = name
                self.parent_set: Any = "container"
            def setParent(self, p: Any) -> None:
                self.parent_set = p
            def deleteLater(self) -> None:
                deleted.append(self.name)

        class _Item:
            def __init__(self, widget: Any = None, layout: Any = None) -> None:
                self._w = widget
                self._l = layout
            def widget(self) -> Any:
                return self._w
            def layout(self) -> Any:
                return self._l

        class _Lay:
            def __init__(self, name: str, items: list[_Item]) -> None:
                self.name = name
                self.items = items
            def count(self) -> int:
                return len(self.items)
            def takeAt(self, idx: int) -> _Item:
                return self.items.pop(idx)
            def deleteLater(self) -> None:
                deleted.append(self.name)

        sub = _Lay("row", [_Item(widget=_W("lbl")), _Item(widget=_W("btn"))])
        root_lay = _Lay("root", [_Item(layout=sub), _Item(widget=_W("top"))])
        clear_layout_recursive(root_lay)
        self.assertEqual(set(deleted), {"lbl", "btn", "row", "top"})


if __name__ == "__main__":
    unittest.main()
