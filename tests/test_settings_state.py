# -*- coding: utf-8 -*-
"""PR 3 regression tests: pure-Python settings state helpers and SettingsDialogController
(B1 stale-write Save/Apply, second dialog conflict, consecutive Apply, protected replacement).
"""

from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from src.config import (
    ACTION_IDS,
    LEGACY_PACKAGE_ID,
    PACKAGE_ID,
    ButtonSlot,
    allowed_item_states,
    copy_desktop_to_mobile,
    default_config,
    inspect_current_state,
    mobile_width_warning,
    move_order_item,
    reset_profile_to_defaults,
    resolve_toolbar_slots,
    save_config,
    set_group_mode,
    set_item_state,
    set_profile_mode,
    set_profile_option,
)
from src.platform import EnvironmentInfo
from src.settings_dialog import (
    HINT_LABEL_QSS,
    ORDER_MOVE_BTN_WIDTH_PT,
    ORDER_MOVE_DOWN_ACCESSIBLE_NAME,
    ORDER_MOVE_DOWN_TEXT,
    ORDER_MOVE_UP_ACCESSIBLE_NAME,
    ORDER_MOVE_UP_TEXT,
    PHONE_MIN_WIDTH_PT,
    PREVIEW_MAX_HEIGHT_PT,
    PREVIEW_MAX_WIDTH_PT,
    SETTINGS_TAB_TITLES,
    SHOW_PR4_CONTROLS,
    UPDATE_CHANNEL_STABLE_HINT,
    SettingsDialogController,
    clear_layout_recursive,
    compute_bounded_dialog_size,
    estimate_order_row_min_width_pt,
    open_settings_dialog,
    uses_native_settings_picker,
)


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


def _saved_config(root: Path, addon_id: str = PACKAGE_ID) -> dict[str, Any]:
    meta = json.loads((root / addon_id / "meta.json").read_text(encoding="utf-8"))
    return meta["config"]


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

    def test_pr4_enables_bottom_and_keyboard_controls(self) -> None:
        self.assertTrue(SHOW_PR4_CONTROLS)


class TestSettingsControllerPersistenceB1(unittest.TestCase):
    def test_absolute_moves_preserve_other_rows_and_profile_until_apply(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            config = default_config()
            _write_meta(root, PACKAGE_ID, {"config": config})
            mgr = _FakeAddonManager(root)
            ctrl = SettingsDialogController(mgr, PACKAGE_ID)
            ctrl.select_edited_profile("mobile")
            expected = config["profiles"]["mobile"]["order"].copy()
            for token, destination in ((expected[26], 3), ("group_flags", len(expected)), ("group_flags", 1)):
                self.assertTrue(ctrl.reposition_item(token, destination))
                expected.remove(token)
                expected.insert(destination - 1, token)
                self.assertEqual(ctrl.draft["profiles"]["mobile"]["order"], expected)
            for invalid in (0, -1, len(expected) + 1, 1, True, 2.5):
                self.assertFalse(ctrl.reposition_item(expected[0], invalid))
            self.assertEqual(mgr.write_calls, [])
            self.assertTrue(ctrl.apply().saved)
            config["profiles"]["mobile"]["order"] = expected
            self.assertEqual(_saved_config(root), config)

    def test_edited_profile_selection_does_not_write_in_protected_dialogs(self) -> None:
        for addon_id, meta_content in (
            (LEGACY_PACKAGE_ID, {"config": default_config()}),
            (PACKAGE_ID, "[broken JSON"),
            (PACKAGE_ID, {"config": {"schema_version": 50}}),
        ):
            with self.subTest(addon_id=addon_id, meta=meta_content), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                meta = _write_meta(root, addon_id, meta_content)
                original = meta.read_bytes()
                mgr = _FakeAddonManager(root)
                ctrl = SettingsDialogController(mgr, addon_id)
                self.assertTrue(ctrl.is_read_only)
                self.assertTrue(ctrl.select_edited_profile("mobile"))
                self.assertEqual(ctrl.active_profile, "mobile")
                self.assertFalse((meta.parent / "user_files").exists())
                self.assertEqual(meta.read_bytes(), original)
                self.assertEqual(mgr.write_calls, [])

    def test_edited_profile_does_not_write_when_live_target_changes(self) -> None:
        for change in ("package", "folder", "protection"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                _write_meta(root, PACKAGE_ID, {"config": default_config()})
                mgr = _FakeAddonManager(root)
                live_id = PACKAGE_ID
                ctrl = SettingsDialogController(mgr, PACKAGE_ID, resolve_addon_id=lambda: live_id)
                if change == "package":
                    live_id = LEGACY_PACKAGE_ID
                elif change == "folder":
                    mgr.root = root / "different-root"
                else:
                    _write_meta(root, PACKAGE_ID, {"config": {"schema_version": 50}})

                self.assertTrue(ctrl.select_edited_profile("mobile"))
                self.assertEqual(ctrl.active_profile, "mobile")
                self.assertEqual(list(root.rglob("user_files")), [])
                self.assertEqual(mgr.write_calls, [])

    def test_edited_profile_fallbacks_and_force_desktop_independence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            config = set_profile_mode(default_config(), "desktop")
            meta = _write_meta(root, PACKAGE_ID, {"config": config})
            preference = meta.parent / "user_files" / "edited_profile.txt"
            preference.parent.mkdir()
            preference.write_bytes(b"\xffbroken")
            mgr = _FakeAddonManager(root)

            self.assertEqual(SettingsDialogController(mgr, PACKAGE_ID).active_profile, "desktop")
            with patch.object(Path, "read_bytes", side_effect=PermissionError("unreadable preference")):
                with self.assertLogs("src.settings_dialog", level="WARNING"):
                    ctrl = SettingsDialogController(mgr, PACKAGE_ID)
            self.assertEqual(ctrl.active_profile, "desktop")
            with patch.object(Path, "replace", side_effect=PermissionError("unwritable preference")):
                with self.assertLogs("src.settings_dialog", level="WARNING"):
                    self.assertTrue(ctrl.select_edited_profile("mobile"))
            self.assertEqual(ctrl.active_profile, "mobile")
            self.assertEqual(preference.read_bytes(), b"\xffbroken")
            self.assertEqual(list(preference.parent.iterdir()), [preference])

            new_dialog = SettingsDialogController(mgr, PACKAGE_ID)
            self.assertTrue(new_dialog.select_edited_profile("mobile"))
            reopened = SettingsDialogController(mgr, PACKAGE_ID)
            self.assertEqual(reopened.active_profile, "mobile")
            self.assertEqual(reopened.draft, config)
            self.assertEqual(mgr.write_calls, [])

    def test_edited_profile_defaults_to_detected_profile_with_mobile_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = _FakeAddonManager(root)

            with patch(
                "src.settings_dialog.detect_environment",
                return_value=EnvironmentInfo("win32", False, 1440.0),
            ):
                self.assertEqual(SettingsDialogController(mgr, PACKAGE_ID).active_profile, "desktop")

            with patch(
                "src.settings_dialog.detect_environment",
                return_value=EnvironmentInfo("ios", True, 390.0),
            ) as detect:
                ctrl = SettingsDialogController(mgr, PACKAGE_ID, available_width=390.0)
            detect.assert_called_once_with(available_width=390.0)
            self.assertEqual(ctrl.active_profile, "mobile")

            with patch(
                "src.settings_dialog.detect_environment",
                return_value=EnvironmentInfo("win32", False, 430.0),
            ):
                self.assertEqual(SettingsDialogController(mgr, PACKAGE_ID).active_profile, "mobile")

            with patch("src.settings_dialog.detect_environment", side_effect=RuntimeError("no environment")):
                with self.assertLogs("src.settings_dialog", level="WARNING"):
                    ctrl = SettingsDialogController(mgr, PACKAGE_ID)
            self.assertEqual(ctrl.active_profile, "mobile")
            self.assertFalse((root / PACKAGE_ID / "user_files").exists())
            self.assertEqual(mgr.write_calls, [])

    def test_invalid_or_unreadable_edited_profile_uses_detected_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            meta = _write_meta(root, PACKAGE_ID, {"config": default_config()})
            preference = meta.parent / "user_files" / "edited_profile.txt"
            preference.parent.mkdir()
            preference.write_bytes(b"\xffbroken")
            mgr = _FakeAddonManager(root)
            with patch(
                "src.settings_dialog.detect_environment",
                return_value=EnvironmentInfo("ios", True, 390.0),
            ):
                self.assertEqual(SettingsDialogController(mgr, PACKAGE_ID).active_profile, "mobile")
                with patch.object(Path, "read_bytes", side_effect=PermissionError("unreadable")):
                    with self.assertLogs("src.settings_dialog", level="WARNING"):
                        ctrl = SettingsDialogController(mgr, PACKAGE_ID)
                self.assertEqual(ctrl.active_profile, "mobile")
            preference.write_bytes(b"desktop")
            with patch(
                "src.settings_dialog.detect_environment",
                side_effect=AssertionError("valid preference must not auto-detect"),
            ):
                self.assertEqual(SettingsDialogController(mgr, PACKAGE_ID).active_profile, "desktop")
            self.assertEqual(mgr.write_calls, [])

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
            self.assertTrue(d2.select_edited_profile("mobile"))
            self.assertEqual(d2.active_profile, "mobile")
            self.assertFalse((root / PACKAGE_ID / "user_files").exists())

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


def _build_fake_qt_module(avail_w: int = 375, avail_h: int = 667) -> tuple[types.ModuleType, dict[str, Any]]:
    """Build lightweight headless Qt 6 stubs tracking widget geometry, wrapping, and enabled state."""
    state: dict[str, Any] = {
        "dialogs": [],
        "labels": [],
        "buttons": [],
        "combos": [],
        "checkboxes": [],
        "scrolls": [],
        "tabs": [],
        "plain_texts": [],
        "dialog_exec_hook": None,
        "preview_exec_hook": None,
    }

    class _Signal:
        def __init__(self) -> None:
            self._slots: list[Any] = []

        def connect(self, slot: Any) -> None:
            self._slots.append(slot)

        def emit(self, *args: Any) -> None:
            for slot in list(self._slots):
                slot(*args)

    class QRect:
        def __init__(self, x: Any = 0, y: int = 0, w: int = 0, h: int = 0) -> None:
            if isinstance(x, QRect):
                self._x, self._y, self._w, self._h = x._x, x._y, x._w, x._h
            else:
                self._x, self._y, self._w, self._h = int(x), int(y), int(w), int(h)

        def x(self) -> int:
            return self._x

        def y(self) -> int:
            return self._y

        def width(self) -> int:
            return self._w

        def height(self) -> int:
            return self._h

        def bottom(self) -> int:
            return self._y + self._h - 1

        def adjusted(self, dx1: int, dy1: int, dx2: int, dy2: int) -> QRect:
            return QRect(self._x + dx1, self._y + dy1, self._w - dx1 + dx2, self._h - dy1 + dy2)

    class _LayoutItem:
        def __init__(self, widget: Any = None, layout: Any = None) -> None:
            self._widget = widget
            self._layout = layout

        def widget(self) -> Any:
            return self._widget

        def layout(self) -> Any:
            return self._layout

    class _BaseLayout:
        def __init__(self, parent: Any = None) -> None:
            self.parent = parent
            self.items: list[_LayoutItem] = []
            self.margins: tuple[int, int, int, int] = (0, 0, 0, 0)
            self.spacing: int = 0
            self._geometry = QRect()
            if parent is not None and hasattr(parent, "_set_layout"):
                parent._set_layout(self)

        def parentWidget(self) -> Any:
            return self.parent

        def geometry(self) -> QRect:
            return QRect(self._geometry)

        def setGeometry(self, rect: Any) -> None:
            self._geometry = QRect(rect)

        def setContentsMargins(self, l: int, t: int, r: int, b: int) -> None:
            self.margins = (l, t, r, b)

        def setSpacing(self, s: int) -> None:
            self.spacing = s

        def addWidget(self, w: Any, *_args: Any) -> None:
            self.items.append(_LayoutItem(widget=w))

        def addLayout(self, lay: Any, *_args: Any) -> None:
            self.items.append(_LayoutItem(layout=lay))

        def addStretch(self, stretch: int = 0) -> None:
            self.stretch_count = getattr(self, "stretch_count", 0) + 1

        def count(self) -> int:
            return len(self.items)

        def takeAt(self, idx: int) -> _LayoutItem:
            return self.items.pop(idx)

        def deleteLater(self) -> None:
            pass

    class QVBoxLayout(_BaseLayout):
        pass

    class QHBoxLayout(_BaseLayout):
        pass

    class QGridLayout(_BaseLayout):
        def addWidget(self, w: Any, row: int = 0, col: int = 0, *_args: Any) -> None:  # type: ignore[override]
            self.items.append(_LayoutItem(widget=w))

    class QWidget:
        def __init__(self, parent: Any = None) -> None:
            self.parent = parent
            self.children: list[QWidget] = []
            if isinstance(parent, QWidget):
                parent.children.append(self)
            self.layout_obj: Any = None
            self.min_width: int | None = None
            self.min_height: int | None = None
            self.fixed_width: int | None = None
            self.width: int | None = None
            self.height: int | None = None
            self.enabled: bool = True
            self.visible: bool = True
            self.style: str = ""
            self.size_policy: Any = None
            self.focused: bool = False
            self.deleted: bool = False
            self.contents_margins: tuple[int, int, int, int] = (0, 0, 0, 0)

        def _set_layout(self, lay: Any) -> None:
            self.layout_obj = lay

        def layout(self) -> Any:
            return self.layout_obj

        def setParent(self, p: Any) -> None:
            self.parent = p

        def contentsRect(self) -> QRect:
            left, top, right, bottom = self.contents_margins
            return QRect(
                left,
                top,
                max(0, int(self.width or 0) - left - right),
                max(0, int(self.height or 0) - top - bottom),
            )

        def setContentsMargins(self, l: int, t: int, r: int, b: int) -> None:
            self.contents_margins = (l, t, r, b)
            self._relayout()

        def _relayout(self) -> None:
            if self.layout_obj is not None and self.width and self.height:
                self.layout_obj.setGeometry(self.contentsRect())

        def deleteLater(self) -> None:
            if self.deleted:
                return
            self.deleted = True
            for child in list(self.children):
                if not child.deleted:
                    child.deleteLater()

        def setMinimumWidth(self, w: int) -> None:
            self.min_width = w

        def setMinimumHeight(self, h: int) -> None:
            self.min_height = h

        def setFixedWidth(self, w: int) -> None:
            self.fixed_width = w
            self.min_width = w

        def resize(self, w: int, h: int) -> None:
            self.width = w
            self.height = h
            self._relayout()

        def setEnabled(self, val: bool) -> None:
            self.enabled = bool(val)

        def isEnabled(self) -> bool:
            return self.enabled

        def setVisible(self, val: bool) -> None:
            self.visible = bool(val)

        def isVisible(self) -> bool:
            return self.visible

        def hide(self) -> None:
            self.visible = False

        def show(self) -> None:
            self.visible = True

        def setStyleSheet(self, s: str) -> None:
            self.style = s

        def setSizePolicy(self, h: Any, v: Any) -> None:
            self.size_policy = (h, v)

        def setFocus(self) -> None:
            self.focused = True

        def setAccessibleName(self, name: str) -> None:
            self.accessible_name = name

        def setToolTip(self, tip: str) -> None:
            self.tool_tip = tip

        def setAttribute(self, attr: Any, on: bool = True) -> None:
            self.attributes = getattr(self, "attributes", {})
            self.attributes[attr] = bool(on)

        def setWindowTitle(self, _t: str) -> None:
            pass

    class QDialog(QWidget):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.title: str = ""
            self.accepted: bool = False
            self.rejected: bool = False
            state["dialogs"].append(self)

        def setWindowTitle(self, t: str) -> None:
            self.title = t

        def accept(self) -> None:
            self.accepted = True

        def reject(self) -> None:
            self.rejected = True

        def resizeEvent(self, _event: Any) -> None:
            pass

        def exec(self) -> bool:
            self._relayout()
            if self.title == "Replace Protected Config?" and state["preview_exec_hook"] is not None:
                state["preview_exec_hook"](self)
            elif self.title == "Kioku Fastbar Settings" and state["dialog_exec_hook"] is not None:
                state["dialog_exec_hook"](self)
            return self.accepted

    class QLabel(QWidget):
        def __init__(self, text_or_parent: Any = "", parent: Any = None) -> None:
            if isinstance(text_or_parent, str):
                super().__init__(parent)
                self.text = text_or_parent
            else:
                super().__init__(text_or_parent)
                self.text = ""
            self.word_wrap = False
            state["labels"].append(self)

        def setText(self, t: str) -> None:
            self.text = t

        def setWordWrap(self, v: bool) -> None:
            self.word_wrap = bool(v)

        def setAlignment(self, align: Any) -> None:
            self.alignment = align

    class QPushButton(QWidget):
        def __init__(self, text: str = "", parent: Any = None) -> None:
            super().__init__(parent)
            self.text = text
            self.clicked = _Signal()
            self.is_default: bool | None = None
            self.auto_default: bool | None = None
            state["buttons"].append(self)

        def setDefault(self, v: bool) -> None:
            self.is_default = bool(v)

        def setAutoDefault(self, v: bool) -> None:
            self.auto_default = bool(v)

    class QCheckBox(QWidget):
        def __init__(self, text: str = "", parent: Any = None) -> None:
            super().__init__(parent)
            self.text = text
            self.checked = False
            self.toggled = _Signal()
            state["checkboxes"].append(self)

        def setChecked(self, v: bool) -> None:
            self.checked = bool(v)

    class QComboBox(QWidget):
        class SizeAdjustPolicy:
            AdjustToMinimumContentsLengthWithIcon = "AdjustToMinimumContentsLengthWithIcon"

        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.items: list[tuple[str, Any]] = []
            self.idx = 0
            self.currentIndexChanged = _Signal()
            self.activated = _Signal()
            self.size_adjust_policy: Any = None
            self.min_contents_length: int | None = None
            self.popup_open = False
            state["combos"].append(self)

        def addItem(self, text: str, data: Any = None) -> None:
            self.items.append((text, data))

        def findData(self, data: Any) -> int:
            for i, (_t, d) in enumerate(self.items):
                if d == data:
                    return i
            return -1

        def setCurrentIndex(self, idx: int) -> None:
            self.idx = idx

        def currentData(self) -> Any:
            return self.items[self.idx][1] if self.items else None

        def setSizeAdjustPolicy(self, p: Any) -> None:
            self.size_adjust_policy = p

        def setMinimumContentsLength(self, n: int) -> None:
            self.min_contents_length = n

        def showPopup(self) -> None:
            self.popup_open = True

        def hidePopup(self) -> None:
            self.popup_open = False

    class QFrame:
        class Shape:
            NoFrame = "NoFrame"

    class QScrollArea(QWidget):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.widget_resizable = False
            self.horizontal_policy: Any = None
            self.frame_shape: Any = None
            self.content_widget: Any = None
            self._vbar_value = 0
            state["scrolls"].append(self)

        def setFrameShape(self, shape: Any) -> None:
            self.frame_shape = shape

        def setWidgetResizable(self, v: bool) -> None:
            self.widget_resizable = bool(v)

        def setHorizontalScrollBarPolicy(self, p: Any) -> None:
            self.horizontal_policy = p

        def setWidget(self, w: Any) -> None:
            self.content_widget = w

        def viewport(self) -> Any:
            return self

        def verticalScrollBar(self) -> Any:
            owner = self

            class _Bar:
                def value(self) -> int:
                    return owner._vbar_value

                def setValue(self, value: int) -> None:
                    owner._vbar_value = int(value)

            return _Bar()

        def ensureWidgetVisible(self, _widget: Any) -> None:
            pass

    class QTabWidget(QWidget):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self._pages: list[tuple[Any, str]] = []
            self._index = 0
            self.uses_scroll_buttons = False
            state["tabs"].append(self)

        def addTab(self, widget: Any, label: str) -> int:
            widget.setParent(self)
            self._pages.append((widget, label))
            return len(self._pages) - 1

        def currentIndex(self) -> int:
            return self._index

        def setCurrentIndex(self, idx: int) -> None:
            self._index = int(idx)

        def count(self) -> int:
            return len(self._pages)

        def tabText(self, idx: int) -> str:
            return self._pages[idx][1]

        def widget(self, idx: int) -> Any:
            return self._pages[idx][0]

        def setUsesScrollButtons(self, enabled: bool) -> None:
            self.uses_scroll_buttons = bool(enabled)

        def setCurrentWidget(self, widget: Any) -> None:
            for i, (page, _label) in enumerate(self._pages):
                if page is widget:
                    self._index = i
                    return

    class QScroller:
        ScrollerGestureType = types.SimpleNamespace(LeftMouseButtonGesture=1)
        grabGesture = staticmethod(lambda _viewport, _gesture: None)
        scroller = staticmethod(lambda _viewport: QScroller())

        def scrollerProperties(self) -> Any:
            return QScrollerProperties()

        def setScrollerProperties(self, _props: Any) -> None:
            pass

    class QScrollerProperties:
        ScrollMetric = types.SimpleNamespace(HorizontalOvershootPolicy=1)
        OvershootPolicy = types.SimpleNamespace(OvershootAlwaysOff=1)

        def setScrollMetric(self, _metric: Any, _value: Any) -> None:
            pass

    class QPlainTextEdit(QWidget):
        class LineWrapMode:
            WidgetWidth = "WidgetWidth"

        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.read_only = False
            self.line_wrap_mode: Any = None
            self.plain_text = ""
            state["plain_texts"].append(self)

        def setReadOnly(self, v: bool) -> None:
            self.read_only = bool(v)

        def setLineWrapMode(self, m: Any) -> None:
            self.line_wrap_mode = m

        def setPlainText(self, t: str) -> None:
            self.plain_text = t

    class QSizePolicy:
        class Policy:
            Expanding = "Expanding"
            Fixed = "Fixed"
            Ignored = "Ignored"
            Minimum = "Minimum"

    class Qt:
        class ScrollBarPolicy:
            ScrollBarAlwaysOff = "ScrollBarAlwaysOff"

        class AlignmentFlag:
            AlignCenter = "AlignCenter"

        class WidgetAttribute:
            WA_TransparentForMouseEvents = "WA_TransparentForMouseEvents"

    class _FakeGeom:
        def width(self) -> int:
            return avail_w

        def height(self) -> int:
            return avail_h

    class _FakeScreen:
        def availableGeometry(self) -> _FakeGeom:
            return _FakeGeom()

    class QApplication:
        @staticmethod
        def primaryScreen() -> _FakeScreen:
            return _FakeScreen()

    mod = types.ModuleType("aqt.qt")
    for name, obj in {
        "QApplication": QApplication,
        "QCheckBox": QCheckBox,
        "QComboBox": QComboBox,
        "QDialog": QDialog,
        "QFrame": QFrame,
        "QGridLayout": QGridLayout,
        "QHBoxLayout": QHBoxLayout,
        "QLabel": QLabel,
        "QPlainTextEdit": QPlainTextEdit,
        "QPushButton": QPushButton,
        "QScrollArea": QScrollArea,
        "QScroller": QScroller,
        "QScrollerProperties": QScrollerProperties,
        "QSizePolicy": QSizePolicy,
        "QTabWidget": QTabWidget,
        "QVBoxLayout": QVBoxLayout,
        "QWidget": QWidget,
        "Qt": Qt,
    }.items():
        setattr(mod, name, obj)
    return mod, state


def _kioku_modules(qt: types.ModuleType, overlap: dict[str, int]) -> dict[str, Any]:
    windows = types.ModuleType("kioku.windows")
    windows.keyboard_overlap = lambda _w: overlap["pt"]  # type: ignore[attr-defined]
    return {
        "aqt": types.ModuleType("aqt"),
        "aqt.qt": qt,
        "kioku": types.ModuleType("kioku"),
        "kioku.windows": windows,
    }


def _apply_kioku_host(dlg: Any, overlap: dict[str, int], pt: int, margins: tuple[int, int, int, int]) -> None:
    overlap["pt"] = pt
    dlg.setContentsMargins(*margins)


def _outer_insets(dlg: Any) -> tuple[int, int, int, int]:
    geom = dlg.layout().geometry()
    return (
        geom.x(),
        geom.y(),
        int(dlg.width) - geom.x() - geom.width(),
        int(dlg.height) - 1 - geom.bottom(),
    )


class TestPostWriteConflictAndEditLocks(unittest.TestCase):
    def test_post_write_conflict_on_save_and_apply_never_rebases_or_reports_success(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = _write_meta(root, PACKAGE_ID, {"config": default_config(), "tag": "initial"})
            mgr = _FakeAddonManager(root)
            saved_events: list[dict[str, Any]] = []
            ctrl = SettingsDialogController(
                mgr,
                PACKAGE_ID,
                on_saved_config=lambda cfg: saved_events.append(cfg),
            )
            pre_write_rev = ctrl.opened_revision
            ctrl.update_option("confirm_delete", True)

            real_inspect = inspect_current_state
            inject_once = [True]

            def _racing_inspect(addon_manager: Any, addon_id: str) -> Any:
                if inject_once[0] and len(mgr.write_calls) == 1:
                    inject_once[0] = False
                    # Simulate concurrent disk change between save_config verification and controller re-inspection.
                    _write_meta(root, PACKAGE_ID, {"config": default_config(), "tag": "concurrent"})
                return real_inspect(addon_manager, addon_id)

            with patch("src.settings_dialog.inspect_current_state", side_effect=_racing_inspect):
                res = ctrl.save()

            self.assertFalse(res.saved)
            self.assertTrue(res.blocked)
            self.assertTrue(res.conflict)
            self.assertEqual(res.reason, "post_write_conflict")
            self.assertEqual(saved_events, [])
            # opened_revision must NOT have been rebased to the concurrent disk revision.
            self.assertEqual(ctrl.opened_revision, pre_write_rev)
            self.assertTrue(ctrl.last_conflict)
            self.assertFalse(ctrl.is_editable)

            # Even a direct save_config() call using ctrl.opened_revision performs zero writes.
            direct = save_config(
                mgr,
                PACKAGE_ID,
                default_config(),
                expected=ctrl.opened_revision,
                mode="normal",
            )
            self.assertFalse(direct.saved)
            self.assertTrue(direct.conflict)
            self.assertEqual(len(mgr.write_calls), 1)

            # Retrying apply() or save() performs zero additional writes until reload.
            concurrent_bytes = p.read_bytes()
            r_apply = ctrl.apply()
            r_save = ctrl.save()
            self.assertFalse(r_apply.saved)
            self.assertTrue(r_apply.conflict)
            self.assertFalse(r_save.saved)
            self.assertTrue(r_save.conflict)
            self.assertEqual(len(mgr.write_calls), 1)
            self.assertEqual(p.read_bytes(), concurrent_bytes)

            # Explicit reload restores editability and allows a fresh save.
            ctrl.reload_from_disk()
            self.assertTrue(ctrl.is_editable)
            self.assertFalse(ctrl.last_conflict)
            ctrl.update_option("selection_dimming", False)
            ok = ctrl.save()
            self.assertTrue(ok.saved)
            self.assertEqual(len(saved_events), 1)
            self.assertEqual(len(mgr.write_calls), 2)

    def test_post_write_conflict_on_replace_protected_config(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = _write_meta(root, PACKAGE_ID, {"config": {"schema_version": 50}})
            mgr = _FakeAddonManager(root)
            saved_events: list[dict[str, Any]] = []
            ctrl = SettingsDialogController(
                mgr,
                PACKAGE_ID,
                on_saved_config=lambda cfg: saved_events.append(cfg),
            )
            pre_replace_rev = ctrl.opened_revision
            conf = ctrl.make_replace_confirmation(approved=True)

            real_inspect = inspect_current_state
            inject_once = [True]

            def _racing_inspect(addon_manager: Any, addon_id: str) -> Any:
                if inject_once[0] and len(mgr.write_calls) == 1:
                    inject_once[0] = False
                    _write_meta(root, PACKAGE_ID, {"config": {"schema_version": 52}})
                return real_inspect(addon_manager, addon_id)

            with patch("src.settings_dialog.inspect_current_state", side_effect=_racing_inspect):
                res = ctrl.replace_protected_config(conf)

            self.assertFalse(res.saved)
            self.assertTrue(res.blocked)
            self.assertTrue(res.conflict)
            self.assertEqual(res.reason, "post_write_conflict")
            self.assertEqual(saved_events, [])
            self.assertEqual(ctrl.opened_revision, pre_replace_rev)
            self.assertTrue(ctrl.last_conflict)
            self.assertFalse(ctrl.is_editable)

            bytes_after = p.read_bytes()
            retry_conf = ctrl.make_replace_confirmation(approved=True)
            retry_res = ctrl.replace_protected_config(retry_conf)
            self.assertFalse(retry_res.saved)
            self.assertTrue(retry_res.conflict)
            self.assertTrue(retry_conf.consumed)
            self.assertEqual(len(mgr.write_calls), 1)
            self.assertEqual(p.read_bytes(), bytes_after)

    def test_is_editable_locks_all_draft_mutations_during_conflict_and_readonly(self) -> None:
        # Read-only protected config
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": {"schema_version": 50}})
            mgr = _FakeAddonManager(root)
            ro_ctrl = SettingsDialogController(mgr, PACKAGE_ID)
            self.assertTrue(ro_ctrl.is_read_only)
            self.assertFalse(ro_ctrl.is_editable)

        # Writable config entering conflict state
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config(), "v": 1})
            mgr = _FakeAddonManager(root)
            ctrl = SettingsDialogController(mgr, PACKAGE_ID)
            self.assertTrue(ctrl.is_editable)

            _write_meta(root, PACKAGE_ID, {"config": default_config(), "v": 2})
            res = ctrl.apply()
            self.assertFalse(res.saved)
            self.assertTrue(res.conflict)
            self.assertTrue(ctrl.last_conflict)
            self.assertFalse(ctrl.is_editable)

            snapshot = json.dumps(ctrl.draft, sort_keys=True)
            ctrl.update_profile_mode("mobile")
            ctrl.update_option("confirm_delete", True)
            ctrl.update_item_state("toggle_mark", "pinned")
            ctrl.move_item("undo", "down")
            self.assertFalse(ctrl.reposition_item("undo", 5))
            ctrl.update_group_mode("group_flags", "individual")
            ctrl.copy_desktop_to_mobile()
            ctrl.reset_active_profile()
            self.assertEqual(json.dumps(ctrl.draft, sort_keys=True), snapshot)

            ctrl.reload_from_disk()
            self.assertTrue(ctrl.is_editable)
            ctrl.update_option("confirm_delete", True)
            self.assertTrue(ctrl.draft["profiles"]["desktop"]["confirm_delete"])


class TestPhoneWidthLayoutAndDialogUI(unittest.TestCase):
    def test_edited_profile_is_restored_after_save_and_cancel(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            meta = _write_meta(root, PACKAGE_ID, {"config": set_profile_mode(default_config(), "mobile")})
            mgr = _FakeAddonManager(root)

            def open_dialog(expected: str, select: str, buttons: list[str]) -> bool:
                qt, state = _build_fake_qt_module(390, 844)

                def edited_profile() -> Any:
                    return next(
                        c for c in state["combos"]
                        if not c.deleted and [v for _, v in c.items] == ["desktop", "mobile"]
                    )

                def exercise(_dlg: Any) -> None:
                    bar = types.SimpleNamespace(value=lambda: 0, setValue=lambda _value: None)
                    state["scrolls"][0].verticalScrollBar = lambda: bar
                    combo = edited_profile()
                    self.assertEqual(combo.currentData(), expected)
                    density = next(
                        c for c in state["combos"] if [v for _, v in c.items] == ["short_labels", "compact", "full_labels"]
                    )
                    self.assertEqual(density.currentData(), "short_labels" if expected == "mobile" else "full_labels")
                    if select != expected:
                        index = combo.findData(select)
                        combo.setCurrentIndex(index)
                        combo.currentIndexChanged.emit(index)
                    for label in buttons:
                        self.assertEqual(edited_profile().currentData(), select)
                        next(b for b in state["buttons"] if not b.deleted and b.text == label).clicked.emit()

                state["dialog_exec_hook"] = exercise
                with patch.dict(sys.modules, _kioku_modules(qt, {"pt": 0})):
                    return open_settings_dialog(None, mgr, PACKAGE_ID)

            self.assertTrue(open_dialog("mobile", "desktop", ["Apply", "Save"]))
            self.assertEqual(len(mgr.write_calls), 2)
            saved_meta = meta.read_bytes()
            self.assertFalse(open_dialog("desktop", "mobile", ["Reload", "Cancel"]))
            self.assertFalse(open_dialog("mobile", "mobile", ["Cancel"]))
            self.assertEqual(len(mgr.write_calls), 2)
            self.assertEqual(meta.read_bytes(), saved_meta)
            self.assertEqual(_saved_config(root)["profile_mode"], "mobile")

    def test_version_is_visible_in_settings(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            qt, state = _build_fake_qt_module()
            def exercise(_dlg: Any) -> None:
                self.assertIn("Kioku Fastbar v3.1.0-beta.4", [label.text for label in state["labels"]])
            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

    def test_bounded_dialog_size_and_order_row_budget(self) -> None:
        self.assertGreater(ORDER_MOVE_BTN_WIDTH_PT, 0)
        self.assertLessEqual(ORDER_MOVE_BTN_WIDTH_PT, 36)
        self.assertLessEqual(estimate_order_row_min_width_pt(), PHONE_MIN_WIDTH_PT)

        for screen_w, screen_h in ((375, 667), (390, 844), (430, 932), (1920, 1080)):
            w, h = compute_bounded_dialog_size(screen_w, screen_h)
            pw, ph = compute_bounded_dialog_size(
                screen_w,
                screen_h,
                max_width=PREVIEW_MAX_WIDTH_PT,
                max_height=PREVIEW_MAX_HEIGHT_PT,
            )
            self.assertLessEqual(w, screen_w)
            self.assertLessEqual(pw, screen_w)
            self.assertLessEqual(h, screen_h)
            self.assertLessEqual(ph, screen_h)
            if screen_w == 375:
                self.assertEqual(w, 375)
                self.assertEqual(pw, 375)

        fallback_w, _ = compute_bounded_dialog_size(None, None)
        fallback_pw, _ = compute_bounded_dialog_size(None, None, max_width=PREVIEW_MAX_WIDTH_PT)
        self.assertLessEqual(fallback_w, PHONE_MIN_WIDTH_PT)
        self.assertLessEqual(fallback_pw, PHONE_MIN_WIDTH_PT)

    def test_profile_and_reorder_rebuilds_preserve_scroll_and_focus(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            qt, state = _build_fake_qt_module()

            def exercise(_dlg: Any) -> None:
                scroll = state["scrolls"][0]
                bar = types.SimpleNamespace(position=0)
                bar.value = lambda: bar.position
                bar.setValue = lambda value: setattr(bar, "position", value)
                scroll.verticalScrollBar = lambda: bar
                # Qt can scroll to the final row as focus moves off detached widgets.
                scroll.setFocus = lambda: bar.setValue(3231)

                def selector() -> Any:
                    return next(c for c in state["combos"] if not c.deleted
                                and [v for _, v in c.items] == ["desktop", "mobile"])

                def buttons(label: str) -> list[Any]:
                    return [b for b in state["buttons"] if not b.deleted and b.text == label]

                selector().setCurrentIndex(1)
                selector().currentIndexChanged.emit(1)
                self.assertEqual(selector().currentData(), "mobile")
                self.assertTrue(selector().focused)
                self.assertEqual(bar.value(), 0)
                for name, before, after in ((ORDER_MOVE_DOWN_TEXT, 1, 2), (ORDER_MOVE_UP_TEXT, 2, 1)):
                    bar.setValue(700)
                    buttons(name)[before].clicked.emit()
                    self.assertTrue(buttons(name)[after].focused)
                    self.assertEqual(bar.value(), 700)

            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}):
                open_settings_dialog(
                    types.SimpleNamespace(width=lambda: 1440),
                    _FakeAddonManager(root),
                    PACKAGE_ID,
                )

    def test_open_settings_dialog_edited_profile_honors_parent_width_with_screen_fallback(self) -> None:
        def env_for_width(*, available_width: Any = None, **_kwargs: Any) -> EnvironmentInfo:
            return EnvironmentInfo("win32", False, available_width)

        def screen_of(w: int, h: int = 844) -> Any:
            geom = types.SimpleNamespace(width=lambda: w, height=lambda: h)
            return types.SimpleNamespace(availableGeometry=lambda: geom)

        class _Parent:
            def __init__(self, width_fn: Any = None, screen_obj: Any = None) -> None:
                self._width_fn = width_fn
                self._screen_obj = screen_obj

            def width(self) -> int:
                if self._width_fn is None:
                    return 0
                return self._width_fn()

            def screen(self) -> Any:
                return self._screen_obj

        cases = [
            ("narrow parent width", _Parent(lambda: 400, screen_of(1440)), 1440, "mobile"),
            ("wide parent width", _Parent(lambda: 900, screen_of(375)), 375, "desktop"),
            ("zero parent width falls back to app screen", _Parent(lambda: 0), 375, "mobile"),
            (
                "raising parent width falls back to parent screen",
                _Parent(lambda: (_ for _ in ()).throw(RuntimeError("gone")), screen_of(390)),
                1440,
                "mobile",
            ),
            ("no parent falls back to narrow app screen", None, 390, "mobile"),
            ("no parent falls back to wide app screen", None, 1440, "desktop"),
        ]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = _FakeAddonManager(root)
            for name, parent, screen_w, expected in cases:
                with self.subTest(name=name), patch(
                    "src.settings_dialog.detect_environment",
                    side_effect=env_for_width,
                ):
                    qt, state = _build_fake_qt_module(screen_w, 844)
                    seen: list[str] = []

                    def exercise(_dlg: Any) -> None:
                        combo = next(
                            c
                            for c in state["combos"]
                            if not c.deleted and [v for _, v in c.items] == ["desktop", "mobile"]
                        )
                        seen.append(combo.currentData())

                    state["dialog_exec_hook"] = exercise
                    with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}):
                        sys.modules.pop("kioku", None)
                        sys.modules.pop("kioku.windows", None)
                        open_settings_dialog(parent, mgr, PACKAGE_ID)
                    self.assertEqual(seen, [expected], name)

    def test_checkbox_hit_area_reaches_all_row_edges(self) -> None:
        width, height = 300, 24

        class _Rect:
            def contains(self, point: tuple[int, int]) -> bool:
                x, y = point
                return 0 <= x < width and 0 <= y < height

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config(), "rev": 1})
            mgr = _FakeAddonManager(root)
            fake_qt, state = _build_fake_qt_module()
            fake_aqt = types.ModuleType("aqt")
            fake_aqt.qt = fake_qt  # type: ignore[attr-defined]

            def _dialog_hook(_dlg: Any) -> None:
                checkboxes = [cb for cb in state["checkboxes"] if not cb.deleted]
                self.assertEqual(len(checkboxes), 5 if SHOW_PR4_CONTROLS else 4)
                for cb in checkboxes:
                    with self.subTest(checkbox=cb.text), patch.object(cb, "rect", return_value=_Rect(), create=True):
                        self.assertTrue(cb.hitButton((0, 0)))
                        self.assertTrue(cb.hitButton((width - 1, height - 1)))
                        self.assertFalse(cb.hitButton((-1, 0)))
                        self.assertFalse(cb.hitButton((0, -1)))
                        self.assertFalse(cb.hitButton((width, height - 1)))
                        self.assertFalse(cb.hitButton((width - 1, height)))

            state["dialog_exec_hook"] = _dialog_hook
            with patch.dict(sys.modules, {"aqt": fake_aqt, "aqt.qt": fake_qt}):
                open_settings_dialog(None, mgr, PACKAGE_ID)

    def test_dialog_375pt_layout_conflict_locks_all_controls_and_never_closes_on_save_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config(), "rev": 1})
            mgr = _FakeAddonManager(root)
            fake_qt, state = _build_fake_qt_module(375, 667)
            fake_aqt = types.ModuleType("aqt")
            fake_aqt.qt = fake_qt  # type: ignore[attr-defined]
            saved_events: list[dict[str, Any]] = []

            def _active_buttons(dlg: Any) -> list[Any]:
                return [b for b in state["buttons"] if not b.deleted]

            def _active_combos(dlg: Any) -> list[Any]:
                return [c for c in state["combos"] if not c.deleted]

            def _active_checks(dlg: Any) -> list[Any]:
                return [cb for cb in state["checkboxes"] if not cb.deleted]

            def _dialog_hook(dlg: Any) -> None:
                # 1. Phone-width bounds & horizontal overflow disabled.
                self.assertLessEqual(dlg.width, 375)
                self.assertEqual(dlg.min_width, 0)
                self.assertEqual(len(state["tabs"]), 1)
                tabs = state["tabs"][0]
                self.assertEqual(tabs.count(), 4)
                self.assertEqual(tabs.currentIndex(), 0)
                self.assertEqual(len(state["scrolls"]), 4)
                for scroll in state["scrolls"]:
                    self.assertTrue(scroll.widget_resizable)
                    self.assertEqual(scroll.horizontal_policy, "ScrollBarAlwaysOff")
                    self.assertEqual(scroll.frame_shape, "NoFrame")
                    self.assertEqual(scroll.min_width, 0)
                    self.assertGreaterEqual(getattr(scroll.content_widget.layout(), "stretch_count", 0), 1)
                self.assertEqual(tabs.style, "")
                self.assertTrue(all(lbl.word_wrap for lbl in state["labels"] if not lbl.deleted))
                # Compact native controls: no forced 44pt minimum heights.
                self.assertTrue(all(b.min_height is None for b in _active_buttons(dlg)))
                self.assertTrue(all(c.min_height is None for c in _active_combos(dlg)))
                self.assertTrue(all(cb.min_height is None for cb in _active_checks(dlg)))
                save_btn_initial = next(b for b in _active_buttons(dlg) if b.text == "Save")
                self.assertTrue(save_btn_initial.is_default)
                for other in ("Apply", "Reload", "Cancel"):
                    self.assertFalse(next(b for b in _active_buttons(dlg) if b.text == other).auto_default)

                # Every Toolbar Order row card uses QVBoxLayout(word-wrapped QLabel, QHBoxLayout controls).
                order_scroll = tabs.widget(SETTINGS_TAB_TITLES.index("Order"))
                container_items = order_scroll.content_widget.layout().items
                row_cards = [
                    it.widget()
                    for it in container_items
                    if it.widget() is not None
                    and it.widget().layout() is not None
                    and type(it.widget().layout()).__name__ == "QVBoxLayout"
                ]
                self.assertGreater(len(row_cards), 0)
                for card in row_cards:
                    card_items = card.layout().items
                    self.assertEqual(len(card_items), 2)
                    self.assertTrue(card_items[0].widget().word_wrap)
                    self.assertEqual(type(card_items[1].layout()).__name__, "QHBoxLayout")

                # 2. Trigger external edit conflict via Save button -> dialog MUST stay open & lock controls.
                _write_meta(root, PACKAGE_ID, {"config": default_config(), "rev": 2})
                save_btn = next(b for b in _active_buttons(dlg) if b.text == "Save")
                save_btn.clicked.emit()
                self.assertFalse(dlg.accepted)
                self.assertEqual(saved_events, [])

                # Every mutable control disabled; only Reload, Cancel, and Edited Profile view switcher active.
                for b in _active_buttons(dlg):
                    if b.text in ("Reload", "Cancel"):
                        self.assertTrue(b.enabled, f"{b.text} must stay enabled")
                    else:
                        self.assertFalse(b.enabled, f"{b.text} must be disabled on conflict")
                for cb in _active_checks(dlg):
                    self.assertFalse(cb.enabled)
                for c in _active_combos(dlg):
                    is_profile_switcher = [d for _t, d in c.items] == ["desktop", "mobile"]
                    if is_profile_switcher:
                        self.assertTrue(c.enabled)
                    else:
                        self.assertFalse(c.enabled)

                # 3. Clicking Reload unlocks controls again.
                reload_btn = next(b for b in _active_buttons(dlg) if b.text == "Reload")
                reload_btn.clicked.emit()
                self.assertTrue(next(b for b in _active_buttons(dlg) if b.text == "Save").enabled)
                self.assertTrue(next(b for b in _active_buttons(dlg) if b.text == "Apply").enabled)
                self.assertTrue(all(cb.enabled for cb in _active_checks(dlg)))

            state["dialog_exec_hook"] = _dialog_hook
            with patch.dict(sys.modules, {"aqt": fake_aqt, "aqt.qt": fake_qt}):
                open_settings_dialog(
                    None,
                    mgr,
                    PACKAGE_ID,
                    on_saved_config=lambda cfg: saved_events.append(cfg),
                )

    def test_save_button_post_write_conflict_does_not_close_dialog(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config(), "rev": 1})
            mgr = _FakeAddonManager(root)
            fake_qt, state = _build_fake_qt_module(375, 667)
            fake_aqt = types.ModuleType("aqt")
            fake_aqt.qt = fake_qt  # type: ignore[attr-defined]
            saved_events: list[dict[str, Any]] = []
            real_inspect = inspect_current_state
            inject_once = [True]

            def _racing_inspect(addon_manager: Any, addon_id: str) -> Any:
                if inject_once[0] and len(mgr.write_calls) == 1:
                    inject_once[0] = False
                    _write_meta(root, PACKAGE_ID, {"config": default_config(), "rev": 99})
                return real_inspect(addon_manager, addon_id)

            def _dialog_hook(dlg: Any) -> None:
                save_btn = next(b for b in state["buttons"] if not b.deleted and b.text == "Save")
                save_btn.clicked.emit()
                self.assertFalse(dlg.accepted)
                self.assertEqual(saved_events, [])
                self.assertFalse(next(b for b in state["buttons"] if not b.deleted and b.text == "Save").enabled)
                self.assertFalse(next(b for b in state["buttons"] if not b.deleted and b.text == "Apply").enabled)

            state["dialog_exec_hook"] = _dialog_hook
            with patch.dict(sys.modules, {"aqt": fake_aqt, "aqt.qt": fake_qt}), patch(
                "src.settings_dialog.inspect_current_state",
                side_effect=_racing_inspect,
            ):
                result = open_settings_dialog(
                    None,
                    mgr,
                    PACKAGE_ID,
                    on_saved_config=lambda cfg: saved_events.append(cfg),
                )
            self.assertFalse(result)

    def test_protected_preview_dialog_is_bounded_and_word_wrapped_at_375pt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": {"schema_version": 50}})
            mgr = _FakeAddonManager(root)
            fake_qt, state = _build_fake_qt_module(375, 667)
            fake_aqt = types.ModuleType("aqt")
            fake_aqt.qt = fake_qt  # type: ignore[attr-defined]
            preview_checked = [False]

            def _preview_hook(preview: Any) -> None:
                preview_checked[0] = True
                self.assertLessEqual(preview.width, 375)
                self.assertEqual(preview.min_width, 0)
                pv_items = preview.layout().items
                header = pv_items[0].widget()
                self.assertTrue(header.word_wrap)
                self.assertEqual(header.min_width, 0)
                ro_text = pv_items[1].widget()
                self.assertTrue(ro_text.read_only)
                self.assertEqual(ro_text.line_wrap_mode, "WidgetWidth")
                pv_btns = [it.widget() for it in pv_items[2].layout().items]
                cancel_btn = next(b for b in pv_btns if b.text == "Cancel")
                replace_btn = next(b for b in pv_btns if b.text == "Replace with Defaults")
                self.assertTrue(cancel_btn.is_default)
                self.assertFalse(replace_btn.is_default)
                self.assertIsNone(cancel_btn.min_height)
                self.assertIsNone(replace_btn.min_height)
                preview.reject()

            def _dialog_hook(dlg: Any) -> None:
                replace_btn = next(
                    b
                    for b in state["buttons"]
                    if not b.deleted
                    and "Replace Protected Config" in (getattr(b, "accessible_name", "") or b.text)
                )
                self.assertEqual(replace_btn.min_width, 0)
                self.assertEqual(replace_btn.size_policy[0], "Ignored")
                self.assertIsNone(replace_btn.min_height)
                inner_lbl = replace_btn.layout().items[0].widget()
                self.assertTrue(inner_lbl.word_wrap)
                self.assertEqual(inner_lbl.min_width, 0)
                self.assertEqual(inner_lbl.attributes.get("WA_TransparentForMouseEvents"), True)
                replace_btn.clicked.emit()

            state["preview_exec_hook"] = _preview_hook
            state["dialog_exec_hook"] = _dialog_hook
            with patch.dict(sys.modules, {"aqt": fake_aqt, "aqt.qt": fake_qt}):
                open_settings_dialog(None, mgr, PACKAGE_ID)
            self.assertTrue(preview_checked[0])
            self.assertEqual(mgr.write_calls, [])

    def test_order_move_buttons_use_accessible_arrows(self) -> None:
        self.assertEqual((ORDER_MOVE_UP_TEXT, ORDER_MOVE_DOWN_TEXT), ("↑", "↓"))
        self.assertEqual((ORDER_MOVE_UP_ACCESSIBLE_NAME, ORDER_MOVE_DOWN_ACCESSIBLE_NAME), ("Up", "Down"))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            qt, state = _build_fake_qt_module()

            def exercise(_dlg: Any) -> None:
                up_btns = [b for b in state["buttons"] if not b.deleted and b.text == ORDER_MOVE_UP_TEXT]
                down_btns = [b for b in state["buttons"] if not b.deleted and b.text == ORDER_MOVE_DOWN_TEXT]
                self.assertGreater(len(up_btns), 1)
                self.assertEqual(len(up_btns), len(down_btns))
                self.assertFalse(any(b.text in ("Up", "Down") for b in state["buttons"] if not b.deleted))
                for btn in up_btns:
                    self.assertEqual(btn.accessible_name, ORDER_MOVE_UP_ACCESSIBLE_NAME)
                    self.assertEqual(btn.tool_tip, ORDER_MOVE_UP_ACCESSIBLE_NAME)
                    self.assertIsNone(btn.min_height)
                    self.assertEqual(btn.fixed_width, ORDER_MOVE_BTN_WIDTH_PT)
                for btn in down_btns:
                    self.assertEqual(btn.accessible_name, ORDER_MOVE_DOWN_ACCESSIBLE_NAME)
                    self.assertEqual(btn.tool_tip, ORDER_MOVE_DOWN_ACCESSIBLE_NAME)
                    self.assertIsNone(btn.min_height)
                    self.assertEqual(btn.fixed_width, ORDER_MOVE_BTN_WIDTH_PT)
                self.assertFalse(up_btns[0].enabled)
                self.assertTrue(up_btns[1].enabled)
                self.assertTrue(down_btns[0].enabled)
                self.assertFalse(down_btns[-1].enabled)

            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

    def test_order_button_padding_is_desktop_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            for native in (False, True):
                qt, state = _build_fake_qt_module()
                with self.subTest(native=native), patch.dict(
                    sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}
                ), patch("src.settings_dialog.uses_native_settings_picker", return_value=native):
                    open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)
                    for symbol in ("↑", "↓", "…"):
                        buttons = [b for b in state["buttons"] if b.text == symbol]
                        self.assertTrue(buttons)
                        for button in buttons:
                            if native:
                                self.assertEqual(button.style, "")
                            else:
                                self.assertIn("padding-left: 0px", button.style)
                                self.assertIn("padding-right: 0px", button.style)

    def test_native_picker_detection_uses_kioku_or_ios(self) -> None:
        with patch.dict(sys.modules, {}, clear=False):
            sys.modules.pop("kioku", None)
            with patch("src.platform.sys.platform", "win32"):
                self.assertFalse(uses_native_settings_picker())
            with patch("src.platform.sys.platform", "ios"):
                self.assertTrue(uses_native_settings_picker())
        with patch.dict(sys.modules, {"kioku": types.ModuleType("kioku")}):
            with patch("src.platform.sys.platform", "win32"):
                self.assertTrue(uses_native_settings_picker())

    def test_desktop_resize_reflows_outer_layout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            qt, state = _build_fake_qt_module()

            def exercise(dlg: Any) -> None:
                footer = next(b.parent for b in state["buttons"] if not b.deleted and b.text == "Apply")
                combo = next(c for c in state["combos"] if not c.deleted)
                self.assertEqual(type(combo).__name__, "QComboBox")
                self.assertTrue(footer.isVisible())
                before = dlg.layout().geometry()
                dlg.resize(int(dlg.width), int(dlg.height) - 80)
                after = dlg.layout().geometry()
                self.assertEqual((after.x(), after.y(), after.width()), (before.x(), before.y(), before.width()))
                self.assertEqual(after.height(), before.height() - 80)
                self.assertTrue(footer.isVisible())

            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}):
                sys.modules.pop("kioku", None)
                sys.modules.pop("kioku.windows", None)
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

    def test_kioku_host_overlap_pins_bottom_and_honors_insets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            qt, state = _build_fake_qt_module(390, 844)
            overlap = {"pt": 0}
            rest = (8, 92, 10, 34)

            def exercise(dlg: Any) -> None:
                dlg.resize(390, 844)
                _apply_kioku_host(dlg, overlap, 0, rest)
                self.assertEqual(_outer_insets(dlg), rest)
                rest_bottom = dlg.layout().geometry().bottom()

                _apply_kioku_host(dlg, overlap, 0, (8, 92, 10, 50))
                self.assertEqual(_outer_insets(dlg)[3], 50)
                _apply_kioku_host(dlg, overlap, 0, rest)
                self.assertEqual(dlg.layout().geometry().bottom(), rest_bottom)

                for pt, bottom in ((264, 264), (310, 310), (264, 264)):
                    _apply_kioku_host(dlg, overlap, pt, (12, 92, 10, bottom))
                    self.assertEqual((dlg.width, dlg.height), (390, 844))
                    self.assertEqual(_outer_insets(dlg), (12, 92, 10, 34))
                    self.assertEqual(dlg.layout().geometry().bottom(), rest_bottom)

                _apply_kioku_host(dlg, overlap, 0, rest)
                self.assertEqual(_outer_insets(dlg), rest)
                dlg.resize(844, 390)
                landscape = (8, 40, 8, 21)
                _apply_kioku_host(dlg, overlap, 0, landscape)
                self.assertEqual(_outer_insets(dlg), landscape)

            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, _kioku_modules(qt, overlap)):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

    def test_kioku_without_overlap_api_learns_safe_bottom_and_tracks_rotation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            qt, state = _build_fake_qt_module(390, 844)

            def exercise(dlg: Any) -> None:
                dlg.resize(390, 844)
                for bottom in (34, 264, 34):
                    dlg.setContentsMargins(0, 92, 0, bottom)
                    self.assertEqual(_outer_insets(dlg), (0, 92, 0, 34))
                dlg.windowHandle = lambda: types.SimpleNamespace(
                    safeAreaMargins=lambda: types.SimpleNamespace(bottom=lambda: 21)
                )
                dlg.resize(844, 390)
                dlg.setContentsMargins(47, 44, 47, 110)
                self.assertEqual(_outer_insets(dlg), (47, 44, 47, 21))

            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt, "kioku": types.ModuleType("kioku")}):
                sys.modules.pop("kioku.windows", None)
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

    def test_kioku_silent_picker_keeps_actions_rebuild_and_apply(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = _FakeAddonManager(root)
            qt, state = _build_fake_qt_module(390, 844)
            overlap = {"pt": 0}
            rest = (8, 92, 10, 34)

            def _footer() -> Any:
                return next(b.parent for b in state["buttons"] if not b.deleted and b.text == "Apply")

            def _button(label: str) -> Any:
                return next(b for b in state["buttons"] if not b.deleted and b.text == label)

            def _combo(values: list[str]) -> Any:
                return next(c for c in state["combos"] if not c.deleted and [v for _, v in c.items] == values)

            def _assert_actions() -> None:
                footer = _footer()
                self.assertTrue(footer.isVisible())
                for label in ("Apply", "Save", "Reload", "Cancel"):
                    btn = _button(label)
                    self.assertTrue(btn.enabled)
                    self.assertIs(btn.parent, footer)

            def exercise(dlg: Any) -> None:
                dlg.resize(390, 844)
                _apply_kioku_host(dlg, overlap, 0, rest)
                rest_bottom = dlg.layout().geometry().bottom()
                mode = _combo(["auto", "desktop", "mobile"])
                density = _combo(["short_labels", "compact", "full_labels"])
                start_density = density.currentData()
                _assert_actions()

                channel = _combo(["stable", "nightly"])
                channel.setCurrentIndex(channel.findData("nightly"))
                channel.currentIndexChanged.emit(channel.idx)
                next(cb for cb in state["checkboxes"] if not cb.deleted and
                     cb.text == "Automatically update Fastbar").toggled.emit(False)
                mode.setCurrentIndex(mode.findData("desktop"))
                mode.currentIndexChanged.emit(mode.idx)
                _apply_kioku_host(dlg, overlap, 264, (8, 92, 10, 264))
                self.assertEqual(dlg.layout().geometry().bottom(), rest_bottom)
                _assert_actions()
                self.assertEqual(_combo(["auto", "desktop", "mobile"]).currentData(), "desktop")

                density = _combo(["short_labels", "compact", "full_labels"])
                density.setCurrentIndex(density.idx)
                _apply_kioku_host(dlg, overlap, 310, (8, 92, 10, 310))
                self.assertEqual(_combo(["short_labels", "compact", "full_labels"]).currentData(), start_density)
                self.assertEqual(dlg.layout().geometry().bottom(), rest_bottom)

                next_density = "compact" if start_density != "compact" else "short_labels"
                density = _combo(["short_labels", "compact", "full_labels"])
                density.setCurrentIndex(density.findData(next_density))
                density.currentIndexChanged.emit(density.idx)
                _apply_kioku_host(dlg, overlap, 0, rest)
                _assert_actions()
                self.assertEqual(_combo(["short_labels", "compact", "full_labels"]).currentData(), next_density)
                self.assertEqual(mgr.write_calls, [])

                _apply_kioku_host(dlg, overlap, 264, (8, 92, 10, 264))
                scroll = state["scrolls"][0]
                bar = types.SimpleNamespace(position=0)
                bar.value = lambda: bar.position
                bar.setValue = lambda value: setattr(bar, "position", value)
                scroll.verticalScrollBar = lambda: bar
                profile = _combo(["desktop", "mobile"])
                profile.setCurrentIndex(0)
                profile.currentIndexChanged.emit(0)
                self.assertTrue(profile.deleted)
                self.assertEqual(_combo(["desktop", "mobile"]).currentData(), "desktop")
                self.assertEqual(dlg.layout().geometry().bottom(), rest_bottom)
                _assert_actions()
                self.assertEqual(mgr.write_calls, [])

                _apply_kioku_host(dlg, overlap, 0, rest)
                _button("Apply").clicked.emit()
                self.assertEqual(len(mgr.write_calls), 1)
                saved = mgr.write_calls[0][1]
                self.assertEqual(saved["profile_mode"], "desktop")
                self.assertEqual(saved["update_channel"], "nightly")
                self.assertFalse(saved["auto_update"])
                self.assertEqual(saved["profiles"]["mobile"]["density"], next_density)
                self.assertEqual(saved["profiles"]["desktop"]["density"], "full_labels")
                _assert_actions()

            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, _kioku_modules(qt, overlap)):
                open_settings_dialog(None, mgr, PACKAGE_ID)
            self.assertEqual(len(mgr.write_calls), 1)
            self.assertEqual(_saved_config(root)["profile_mode"], "desktop")


class TestTabbedSettingsDialog(unittest.TestCase):
    def test_dialog_creates_four_tabs_starting_on_general(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})

            def exercise(_dlg: Any) -> None:
                self.assertEqual(len(state_holder["state"]["tabs"]), 1)
                tabs = state_holder["state"]["tabs"][0]
                self.assertEqual(tabs.count(), 4)
                self.assertEqual(tabs.currentIndex(), 0)
                self.assertEqual(tabs.tabText(0), "General")
                self.assertEqual(tuple(tabs.tabText(i) for i in range(tabs.count())), SETTINGS_TAB_TITLES)
                self.assertEqual(tabs.min_width, 0)
                self.assertTrue(tabs.uses_scroll_buttons)
                self.assertEqual(tabs.style, "")
                self.assertEqual(len(state_holder["state"]["scrolls"]), 4)
                for idx, title in enumerate(SETTINGS_TAB_TITLES):
                    self.assertIs(tabs.widget(idx), state_holder["state"]["scrolls"][idx], title)
                # Normal editable state hides empty banner and status labels above the tabs.
                top_labels = [
                    it.widget()
                    for it in _dlg.layout().items[:2]
                    if it.widget() is not None
                ]
                self.assertEqual(len(top_labels), 2)
                self.assertFalse(top_labels[0].isVisible())
                self.assertFalse(top_labels[1].isVisible())

            state_holder: dict[str, Any] = {}
            qt, state = _build_fake_qt_module()
            state_holder["state"] = state
            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

    def test_update_channel_offers_stable_and_nightly_with_recommendation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})

            def exercise(_dlg: Any) -> None:
                channel = next(
                    c
                    for c in state["combos"]
                    if not c.deleted and [v for _, v in c.items] == ["stable", "nightly"]
                )
                self.assertEqual([text for text, _data in channel.items], ["Stable", "Nightly"])
                self.assertEqual(channel.currentData(), "stable")
                hint = next(lbl for lbl in state["labels"] if not lbl.deleted and lbl.text == UPDATE_CHANNEL_STABLE_HINT)
                self.assertTrue(hint.word_wrap)
                self.assertEqual(hint.style, HINT_LABEL_QSS)
                self.assertNotIn("!important", hint.style)
                check_btn = next(b for b in state["buttons"] if not b.deleted and b.text == "Check for Updates")
                self.assertTrue(check_btn.enabled)
                self.assertIsNone(check_btn.min_height)
                # Switch to Nightly in the dialog and tap Check for Updates directly.
                channel.setCurrentIndex(channel.findData("nightly"))
                channel.currentIndexChanged.emit(channel.idx)
                check_btn.clicked.emit()
                self.assertEqual(checked_channels, ["nightly"])
                status_texts = [lbl.text for lbl in state["labels"] if not lbl.deleted]
                self.assertIn("No newer Fastbar release available.", status_texts)

            checked_channels: list[str] = []

            def _fake_check(ch: str, report: Any) -> None:
                checked_channels.append(ch)
                report("No newer Fastbar release available.")

            qt, state = _build_fake_qt_module()
            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID, on_check_updates=_fake_check)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            legacy = default_config()
            legacy["update_channel"] = "dev"
            _write_meta(root, PACKAGE_ID, {"config": legacy})

            def exercise_legacy(_dlg: Any) -> None:
                channel = next(
                    c
                    for c in state["combos"]
                    if not c.deleted and [v for _, v in c.items] == ["stable", "nightly"]
                )
                self.assertEqual(channel.currentData(), "nightly")

            qt, state = _build_fake_qt_module()
            state["dialog_exec_hook"] = exercise_legacy
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

    def test_check_updates_stable_default_and_production_updater_launch_wiring(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            fake_mw = object()
            aqt_mod = types.ModuleType("aqt")
            aqt_mod.mw = fake_mw  # type: ignore[attr-defined]
            launch_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

            def _fake_launch(*args: Any, **kwargs: Any) -> None:
                launch_calls.append((args, kwargs))

            def exercise(_dlg: Any) -> None:
                channel = next(
                    c
                    for c in state["combos"]
                    if not c.deleted and [v for _, v in c.items] == ["stable", "nightly"]
                )
                self.assertEqual(channel.currentData(), "stable")
                check_btn = next(b for b in state["buttons"] if not b.deleted and b.text == "Check for Updates")
                check_btn.clicked.emit()
                self.assertEqual(len(launch_calls), 1)
                args, kwargs = launch_calls[0]
                self.assertEqual(args, (fake_mw,))
                self.assertTrue(kwargs["manual"])
                self.assertEqual(kwargs["channel"], "stable")
                on_result = kwargs["on_result"]
                self.assertTrue(callable(on_result))

                status_label = next(
                    lbl for lbl in state["labels"] if not lbl.deleted and lbl.text == "Checking for stable updates..."
                )
                self.assertEqual(status_label.style, "")

                on_result("No newer Fastbar release available.")
                self.assertEqual(status_label.text, "No newer Fastbar release available.")
                self.assertEqual(status_label.style, "")

                on_result("Fastbar 3.1.0 installed. Restart to finish.")
                self.assertEqual(status_label.text, "Fastbar 3.1.0 installed. Restart to finish.")
                self.assertIn("#2e7d32", status_label.style)

                on_result("Could not update Fastbar. Try again after restarting.")
                self.assertEqual(status_label.text, "Could not update Fastbar. Try again after restarting.")
                self.assertIn("#c62828", status_label.style)

            qt, state = _build_fake_qt_module()
            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, {"aqt": aqt_mod, "aqt.qt": qt}), patch(
                "src.updater.launch", side_effect=_fake_launch
            ):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

        # Production path without aqt.mw reports a friendly status without calling updater.launch.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})

            def exercise_no_mw(_dlg: Any) -> None:
                check_btn = next(b for b in state["buttons"] if not b.deleted and b.text == "Check for Updates")
                check_btn.clicked.emit()
                status_texts = [lbl.text for lbl in state["labels"] if not lbl.deleted]
                self.assertIn("Update checks require a running Anki session.", status_texts)

            qt, state = _build_fake_qt_module()
            state["dialog_exec_hook"] = exercise_no_mw
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}), patch(
                "src.updater.launch"
            ) as launch_mock:
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)
                launch_mock.assert_not_called()

    def test_check_updates_dialog_close_runtime_error_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            aqt_mod = types.ModuleType("aqt")
            aqt_mod.mw = object()  # type: ignore[attr-defined]
            captured: list[Any] = []

            def _capture_launch(*_args: Any, **kwargs: Any) -> None:
                captured.append(kwargs["on_result"])

            def exercise(dlg: Any) -> None:
                check_btn = next(b for b in state["buttons"] if not b.deleted and b.text == "Check for Updates")
                check_btn.clicked.emit()
                status_label = next(
                    lbl for lbl in state["labels"] if not lbl.deleted and lbl.text == "Checking for stable updates..."
                )

                def _deleted_set_text(_text: str) -> None:
                    raise RuntimeError("wrapped C/C++ object of type QLabel has been deleted")

                status_label.setText = _deleted_set_text  # type: ignore[method-assign]
                dlg.reject()

            qt, state = _build_fake_qt_module()
            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, {"aqt": aqt_mod, "aqt.qt": qt}), patch(
                "src.updater.launch", side_effect=_capture_launch
            ):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

            self.assertEqual(len(captured), 1)
            # Callback arriving after dialog close must swallow RuntimeError cleanly.
            captured[0]("Fastbar 3.1.0 installed. Restart to finish.")
            captured[0]("Could not update Fastbar. Try again after restarting.")

    def test_check_updates_unsaved_nightly_then_cancel_leaves_saved_config_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = _FakeAddonManager(root)
            aqt_mod = types.ModuleType("aqt")
            aqt_mod.mw = object()  # type: ignore[attr-defined]
            launch_channels: list[str] = []

            def _fake_launch(*_args: Any, **kwargs: Any) -> None:
                launch_channels.append(kwargs["channel"])
                kwargs["on_result"]("No newer Fastbar release available.")

            def exercise(_dlg: Any) -> None:
                channel = next(
                    c
                    for c in state["combos"]
                    if not c.deleted and [v for _, v in c.items] == ["stable", "nightly"]
                )
                self.assertEqual(channel.currentData(), "stable")
                channel.setCurrentIndex(channel.findData("nightly"))
                channel.currentIndexChanged.emit(channel.idx)

                check_btn = next(b for b in state["buttons"] if not b.deleted and b.text == "Check for Updates")
                check_btn.clicked.emit()
                self.assertEqual(launch_channels, ["nightly"])
                self.assertEqual(mgr.write_calls, [])

                cancel_btn = next(b for b in state["buttons"] if not b.deleted and b.text == "Cancel")
                cancel_btn.clicked.emit()

            qt, state = _build_fake_qt_module()
            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, {"aqt": aqt_mod, "aqt.qt": qt}), patch(
                "src.updater.launch", side_effect=_fake_launch
            ):
                accepted = open_settings_dialog(None, mgr, PACKAGE_ID)

            self.assertFalse(accepted)
            self.assertEqual(launch_channels, ["nightly"])
            self.assertEqual(mgr.write_calls, [])
            self.assertEqual(_saved_config(root)["update_channel"], "stable")

    def test_active_tab_is_preserved_across_refresh_ui(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            qt, state = _build_fake_qt_module()

            def exercise(_dlg: Any) -> None:
                tabs = state["tabs"][0]

                def profile_combo() -> Any:
                    return next(
                        c
                        for c in state["combos"]
                        if not c.deleted and [v for _, v in c.items] == ["desktop", "mobile"]
                    )

                tabs.setCurrentIndex(1)
                profile = profile_combo()
                profile.setCurrentIndex(1)
                profile.currentIndexChanged.emit(1)
                self.assertEqual(tabs.currentIndex(), 1)
                self.assertEqual(profile_combo().currentData(), "mobile")

                tabs.setCurrentIndex(2)
                next(b for b in state["buttons"] if not b.deleted and b.text == "Apply").clicked.emit()
                self.assertEqual(tabs.currentIndex(), 2)

                tabs.setCurrentIndex(1)
                next(b for b in state["buttons"] if not b.deleted and b.text == "Reload").clicked.emit()
                self.assertEqual(tabs.currentIndex(), 1)

                tabs.setCurrentIndex(SETTINGS_TAB_TITLES.index("Order"))
                down = next(b for b in state["buttons"] if not b.deleted and b.text == ORDER_MOVE_DOWN_TEXT and b.enabled)
                down.clicked.emit()
                self.assertEqual(tabs.currentIndex(), SETTINGS_TAB_TITLES.index("Order"))

            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

    def test_readonly_and_conflict_lock_disable_edits_across_tabs(self) -> None:
        def assert_locked(state: dict[str, Any]) -> None:
            tabs = state["tabs"][0]
            self.assertEqual(tabs.count(), 4)
            for combo in (c for c in state["combos"] if not c.deleted):
                is_profile_switcher = [d for _t, d in combo.items] == ["desktop", "mobile"]
                if is_profile_switcher:
                    self.assertTrue(combo.enabled)
                else:
                    self.assertFalse(combo.enabled)
            for checkbox in (cb for cb in state["checkboxes"] if not cb.deleted):
                self.assertFalse(checkbox.enabled)
            for button in (b for b in state["buttons"] if not b.deleted):
                if button.text in ("Reload", "Cancel"):
                    self.assertTrue(button.enabled, button.text)
                elif "Replace Protected Config" in (getattr(button, "accessible_name", "") or button.text):
                    continue
                else:
                    self.assertFalse(button.enabled, button.text)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": {"schema_version": 50}})
            qt, state = _build_fake_qt_module()

            def exercise_readonly(_dlg: Any) -> None:
                assert_locked(state)
                profile = next(
                    c
                    for c in state["combos"]
                    if not c.deleted and [v for _, v in c.items] == ["desktop", "mobile"]
                )
                self.assertTrue(profile.enabled)
                profile.setCurrentIndex(1)
                profile.currentIndexChanged.emit(1)
                self.assertEqual(
                    next(
                        c
                        for c in state["combos"]
                        if not c.deleted and [v for _, v in c.items] == ["desktop", "mobile"]
                    ).currentData(),
                    "mobile",
                )
                assert_locked(state)

            state["dialog_exec_hook"] = exercise_readonly
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config(), "rev": 1})
            qt, state = _build_fake_qt_module()

            def exercise_conflict(_dlg: Any) -> None:
                _write_meta(root, PACKAGE_ID, {"config": default_config(), "rev": 2})
                next(b for b in state["buttons"] if not b.deleted and b.text == "Save").clicked.emit()
                self.assertFalse(_dlg.accepted)
                assert_locked(state)
                profile = next(
                    c
                    for c in state["combos"]
                    if not c.deleted and [v for _, v in c.items] == ["desktop", "mobile"]
                )
                self.assertTrue(profile.enabled)

            state["dialog_exec_hook"] = exercise_conflict
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)


class TestQtReposition(unittest.TestCase):
    def test_numbered_rows_and_keyboard_submission(self) -> None:
        import importlib.util
        import os

        if not importlib.util.find_spec("aqt") or not importlib.util.find_spec("PyQt6"):
            self.skipTest("requires Desktop Anki with PyQt6")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from aqt.qt import QApplication, QDialog, QLabel, QLineEdit, QPushButton, QScrollArea, QTabWidget, Qt
        from PyQt6.QtTest import QTest

        app = QApplication.instance() or QApplication([])
        count = len(default_config()["profiles"]["desktop"]["order"])
        observed = []
        destination = 0

        def exercise(dialog: Any) -> int:
            nonlocal destination
            if dialog.windowTitle() != "Reposition":
                dialog.resize(375, 700)
            dialog.show()
            app.processEvents()
            field = dialog.findChild(QLineEdit)
            if field is not None:
                move = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Move")
                observed.append((field.selectedText(), field.inputMethodHints()))
                for bad in ("", "0", "-1", "3.5", "xx", str(count + 1), "9" * 5000):
                    field.setText(bad)
                    QTest.keyClick(field, Qt.Key.Key_Return)
                    observed.append((move.isEnabled(), dialog.isVisible()))
                field.setText(str(destination))
                QTest.keyClick(field, Qt.Key.Key_Return)
                return dialog.result()

            tabs = dialog.findChild(QTabWidget)
            self.assertIsNotNone(tabs)
            tabs.setCurrentIndex(SETTINGS_TAB_TITLES.index("Order"))
            app.processEvents()
            area = tabs.widget(tabs.currentIndex())
            self.assertIsInstance(area, QScrollArea)

            def buttons() -> list[Any]:
                return [b for b in area.findChildren(QPushButton) if b.text() == "…"]

            self.assertEqual(len(buttons()), count)
            for start, destination in ((27, 3), (3, count), (count, 1)):
                observed.clear()
                source = buttons()[start - 1]
                title = source.parent().findChild(QLabel).text()
                self.assertTrue(title.startswith(f"{start}. "))
                area.ensureWidgetVisible(source)
                source.click()
                # Allow delayed child shows, layout requests and scrollbar updates.
                for _ in range(5):
                    app.processEvents()
                self.assertEqual(observed[0], (str(start), Qt.InputMethodHint.ImhDigitsOnly))
                self.assertEqual(observed[1:], [(False, True)] * 7)
                target = buttons()[destination - 1]
                self.assertEqual(target.parent().findChild(QLabel).text(), f"{destination}. " + title.split(". ", 1)[1])
                self.assertTrue(area.viewport().rect().contains(target.mapTo(area.viewport(), target.rect().center())))
                if destination > 1:
                    self.assertGreater(area.verticalScrollBar().value(), 0)
            dialog.reject()
            return 0

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            manager = _FakeAddonManager(root)
            with patch.object(QDialog, "exec", exercise):
                open_settings_dialog(None, manager, PACKAGE_ID)
            self.assertEqual(manager.write_calls, [])


class TestQtSettingsSwipe(unittest.TestCase):
    def test_kioku_swipe_scrolls_without_activating_settings_controls(self) -> None:
        import importlib.util
        import os

        if not importlib.util.find_spec("aqt") or not importlib.util.find_spec("PyQt6"):
            self.skipTest("requires Desktop Anki with PyQt6")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from aqt.qt import QApplication, QCheckBox, QComboBox, QDialog, QPoint, QScrollArea, QScroller, QTabWidget, Qt
        from PyQt6.QtTest import QTest

        app = QApplication.instance() or QApplication([])
        left = Qt.MouseButton.LeftButton
        opened = []

        def exercise(dialog: Any) -> int:
            dialog.resize(390, 320)
            dialog.show()
            try:
                app.processEvents()
                window = dialog.windowHandle()
                tabs = dialog.findChild(QTabWidget)
                self.assertIsNotNone(tabs)
                self.assertEqual(tabs.currentIndex(), 0)
                area = tabs.widget(tabs.currentIndex())
                self.assertIsInstance(area, QScrollArea)
                scroller = QScroller.scroller(area.viewport())
                bar = area.verticalScrollBar()
                combo = area.findChild(QComboBox)
                checkbox = area.findChild(QCheckBox)

                def swipe(widget: Any, steps: tuple[int, ...], *, hold: bool = False) -> None:
                    start = widget.mapTo(dialog, widget.rect().center())
                    self.assertTrue(area.viewport().rect().contains(area.viewport().mapFrom(dialog, start)))
                    QTest.mousePress(window, left, pos=start)
                    if hold:
                        QTest.qWait(350)
                        self.assertEqual(opened, [])
                    for dy in steps:
                        QTest.mouseMove(window, start + QPoint(0, dy))
                        QTest.qWait(25)
                    QTest.mouseRelease(window, left, pos=start + QPoint(0, steps[-1]))
                    scroller.stop()

                # Include a hold long enough for Qt's delayed mouse press to reach the combo.
                swipe(combo, (-30, -60, -90), hold=True)
                position_after_swipe = bar.value()
                self.assertGreater(position_after_swipe, 0)
                self.assertEqual(opened, [])

                checked = checkbox.isChecked()
                swipe(checkbox, (30, 60, 90))
                self.assertLess(bar.value(), position_after_swipe)
                self.assertEqual(checkbox.isChecked(), checked)

                bar.setValue(0)
                QTest.mouseClick(window, left, pos=combo.mapTo(dialog, combo.rect().center()))
                self.assertEqual(opened, [combo])
                area.ensureWidgetVisible(checkbox)
                app.processEvents()
                QTest.mouseClick(window, left, pos=checkbox.mapTo(dialog, checkbox.rect().center()))
                self.assertEqual(checkbox.isChecked(), not checked)
            finally:
                dialog.reject()
            return 0

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            config = set_profile_mode(default_config(), "desktop")
            _write_meta(root, PACKAGE_ID, {"config": config})
            manager = _FakeAddonManager(root)
            with patch.dict(sys.modules, {"kioku": types.ModuleType("kioku")}), \
                    patch.object(QComboBox, "showPopup", lambda combo: opened.append(combo)), \
                    patch.object(QDialog, "exec", exercise):
                open_settings_dialog(None, manager, PACKAGE_ID)
            self.assertEqual(manager.write_calls, [])


class TestQtSettingsTabs(unittest.TestCase):
    def test_compact_native_tabs_at_phone_width(self) -> None:
        import importlib.util
        import os

        if not importlib.util.find_spec("aqt") or not importlib.util.find_spec("PyQt6"):
            self.skipTest("requires Desktop Anki with PyQt6")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from aqt.qt import QApplication, QDialog, QTabWidget

        app = QApplication.instance() or QApplication([])

        def exercise(dialog: Any) -> int:
            dialog.resize(375, 700)
            dialog.show()
            app.processEvents()
            tabs = dialog.findChild(QTabWidget)
            self.assertIsNotNone(tabs)
            self.assertEqual(tabs.styleSheet(), "")
            tab_bar = tabs.tabBar()
            self.assertEqual(tab_bar.count(), len(SETTINGS_TAB_TITLES))
            for index in range(tab_bar.count()):
                rect = tab_bar.tabRect(index)
                self.assertGreater(rect.height(), 0, tab_bar.tabText(index))
                self.assertLess(rect.height(), 44, tab_bar.tabText(index))
            dialog.reject()
            return 0

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            with patch.object(QDialog, "exec", exercise):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

    def test_apply_and_reload_preserve_order_tab_scroll(self) -> None:
        import importlib.util
        import os

        if not importlib.util.find_spec("aqt") or not importlib.util.find_spec("PyQt6"):
            self.skipTest("requires Desktop Anki with PyQt6")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from aqt.qt import QApplication, QDialog, QPushButton, QScrollArea, QTabWidget

        app = QApplication.instance() or QApplication([])
        order_index = SETTINGS_TAB_TITLES.index("Order")

        def exercise(dialog: Any) -> int:
            dialog.resize(375, 700)
            dialog.show()
            app.processEvents()
            tabs = dialog.findChild(QTabWidget)
            self.assertIsNotNone(tabs)
            tabs.setCurrentIndex(order_index)
            app.processEvents()
            area = tabs.widget(tabs.currentIndex())
            self.assertIsInstance(area, QScrollArea)
            bar = area.verticalScrollBar()
            saved = min(900, bar.maximum())
            self.assertGreater(saved, 0)
            bar.setValue(saved)
            app.processEvents()
            self.assertEqual(bar.value(), saved)

            next(b for b in dialog.findChildren(QPushButton) if b.text() == "Apply").click()
            for _ in range(5):
                app.processEvents()
            self.assertEqual(tabs.currentIndex(), order_index)
            restored = area.verticalScrollBar().value()
            self.assertGreater(restored, 0)
            self.assertEqual(restored, saved)

            bar = area.verticalScrollBar()
            bar.setValue(saved)
            app.processEvents()
            next(b for b in dialog.findChildren(QPushButton) if b.text() == "Reload").click()
            for _ in range(5):
                app.processEvents()
            self.assertEqual(tabs.currentIndex(), order_index)
            self.assertEqual(tabs.tabText(tabs.currentIndex()), "Order")
            restored = area.verticalScrollBar().value()
            self.assertGreater(restored, 0)
            self.assertEqual(restored, saved)
            dialog.reject()
            return 0

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            manager = _FakeAddonManager(root)
            with patch.object(QDialog, "exec", exercise):
                open_settings_dialog(None, manager, PACKAGE_ID)
            self.assertEqual(len(manager.write_calls), 1)


if __name__ == "__main__":
    unittest.main()
