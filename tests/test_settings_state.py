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
from src.settings_dialog import (
    ORDER_MOVE_BTN_WIDTH_PT,
    ORDER_MOVE_DOWN_ACCESSIBLE_NAME,
    ORDER_MOVE_DOWN_TEXT,
    ORDER_MOVE_UP_ACCESSIBLE_NAME,
    ORDER_MOVE_UP_TEXT,
    PHONE_MIN_WIDTH_PT,
    PREVIEW_MAX_HEIGHT_PT,
    PREVIEW_MAX_WIDTH_PT,
    SHOW_PR4_CONTROLS,
    TOUCH_MIN_HEIGHT_PT,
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


def _build_fake_qt_module(avail_w: int = 375, avail_h: int = 667) -> tuple[types.ModuleType, dict[str, Any]]:
    """Build lightweight headless Qt 6 stubs tracking widget geometry, wrapping, and enabled state."""
    state: dict[str, Any] = {
        "dialogs": [],
        "labels": [],
        "buttons": [],
        "combos": [],
        "checkboxes": [],
        "scrolls": [],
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
            if parent is not None and hasattr(parent, "_set_layout"):
                parent._set_layout(self)

        def setContentsMargins(self, l: int, t: int, r: int, b: int) -> None:
            self.margins = (l, t, r, b)

        def setSpacing(self, s: int) -> None:
            self.spacing = s

        def addWidget(self, w: Any, *_args: Any) -> None:
            self.items.append(_LayoutItem(widget=w))

        def addLayout(self, lay: Any, *_args: Any) -> None:
            self.items.append(_LayoutItem(layout=lay))

        def addStretch(self, *_args: Any) -> None:
            pass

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

        def _set_layout(self, lay: Any) -> None:
            self.layout_obj = lay

        def layout(self) -> Any:
            return self.layout_obj

        def setParent(self, p: Any) -> None:
            self.parent = p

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

        def setEnabled(self, val: bool) -> None:
            self.enabled = bool(val)

        def isEnabled(self) -> bool:
            return self.enabled

        def setVisible(self, val: bool) -> None:
            self.visible = bool(val)

        def isVisible(self) -> bool:
            return self.visible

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

    class QScrollArea(QWidget):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.widget_resizable = False
            self.horizontal_policy: Any = None
            self.content_widget: Any = None
            state["scrolls"].append(self)

        def setWidgetResizable(self, v: bool) -> None:
            self.widget_resizable = bool(v)

        def setHorizontalScrollBarPolicy(self, p: Any) -> None:
            self.horizontal_policy = p

        def setWidget(self, w: Any) -> None:
            self.content_widget = w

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
        "QGridLayout": QGridLayout,
        "QHBoxLayout": QHBoxLayout,
        "QLabel": QLabel,
        "QPlainTextEdit": QPlainTextEdit,
        "QPushButton": QPushButton,
        "QScrollArea": QScrollArea,
        "QSizePolicy": QSizePolicy,
        "QVBoxLayout": QVBoxLayout,
        "QWidget": QWidget,
        "Qt": Qt,
    }.items():
        setattr(mod, name, obj)
    return mod, state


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
            ctrl.update_group_mode("group_flags", "individual")
            ctrl.copy_desktop_to_mobile()
            ctrl.reset_active_profile()
            self.assertEqual(json.dumps(ctrl.draft, sort_keys=True), snapshot)

            ctrl.reload_from_disk()
            self.assertTrue(ctrl.is_editable)
            ctrl.update_option("confirm_delete", True)
            self.assertTrue(ctrl.draft["profiles"]["desktop"]["confirm_delete"])


class TestPhoneWidthLayoutAndDialogUI(unittest.TestCase):
    def test_version_is_visible_in_settings(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            qt, state = _build_fake_qt_module()
            def exercise(_dlg: Any) -> None:
                self.assertIn("Kioku Fastbar v3.0.1-beta.6", [label.text for label in state["labels"]])
            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

    def test_bounded_dialog_size_and_order_row_budget(self) -> None:
        self.assertGreaterEqual(TOUCH_MIN_HEIGHT_PT, 44)
        self.assertGreaterEqual(ORDER_MOVE_BTN_WIDTH_PT, 44)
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
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

    def test_checkbox_hit_area_reaches_all_row_edges(self) -> None:
        width, height = 300, TOUCH_MIN_HEIGHT_PT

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
                self.assertEqual(len(checkboxes), 4 if SHOW_PR4_CONTROLS else 3)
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
                self.assertEqual(len(state["scrolls"]), 1)
                scroll = state["scrolls"][0]
                self.assertTrue(scroll.widget_resizable)
                self.assertEqual(scroll.horizontal_policy, "ScrollBarAlwaysOff")
                self.assertTrue(all(lbl.word_wrap for lbl in state["labels"] if not lbl.deleted))
                self.assertTrue(all(b.min_height >= 44 for b in _active_buttons(dlg)))
                self.assertTrue(all(c.min_height >= 44 for c in _active_combos(dlg)))
                self.assertTrue(all(cb.min_height >= 44 for cb in _active_checks(dlg)))

                # Every Toolbar Order row card uses QVBoxLayout(word-wrapped QLabel, QHBoxLayout controls).
                container_items = scroll.content_widget.layout().items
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
                self.assertGreaterEqual(cancel_btn.min_height, 44)
                self.assertGreaterEqual(replace_btn.min_height, 44)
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
                self.assertGreaterEqual(replace_btn.min_height, 44)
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
                    self.assertGreaterEqual(btn.min_height, TOUCH_MIN_HEIGHT_PT)
                    self.assertEqual(btn.fixed_width, ORDER_MOVE_BTN_WIDTH_PT)
                for btn in down_btns:
                    self.assertEqual(btn.accessible_name, ORDER_MOVE_DOWN_ACCESSIBLE_NAME)
                    self.assertEqual(btn.tool_tip, ORDER_MOVE_DOWN_ACCESSIBLE_NAME)
                    self.assertGreaterEqual(btn.min_height, TOUCH_MIN_HEIGHT_PT)
                    self.assertEqual(btn.fixed_width, ORDER_MOVE_BTN_WIDTH_PT)
                self.assertFalse(up_btns[0].enabled)
                self.assertTrue(up_btns[1].enabled)
                self.assertTrue(down_btns[0].enabled)
                self.assertFalse(down_btns[-1].enabled)

            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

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

    def test_desktop_dropdown_keeps_footer_visible(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            qt, state = _build_fake_qt_module()

            def exercise(dlg: Any) -> None:
                footer = next(b.parent for b in state["buttons"] if not b.deleted and b.text == "Apply")
                combo = next(c for c in state["combos"] if not c.deleted)
                self.assertTrue(footer.isVisible())
                combo.showPopup()
                self.assertTrue(footer.isVisible())
                dlg.resize(dlg.width, dlg.height - 220)
                dlg.resizeEvent(None)
                self.assertTrue(footer.isVisible())
                combo.hidePopup()
                self.assertTrue(footer.isVisible())

            state["dialog_exec_hook"] = exercise
            with patch.dict(sys.modules, {"aqt": types.ModuleType("aqt"), "aqt.qt": qt}):
                sys.modules.pop("kioku", None)
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

    def test_kioku_picker_hides_footer_and_restores_after_cancel_select_and_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            qt, state = _build_fake_qt_module(375, 667)

            def _footer() -> Any:
                return next(b.parent for b in state["buttons"] if not b.deleted and b.text == "Apply")

            def _combo() -> Any:
                return next(c for c in state["combos"] if not c.deleted)

            def _close_picker_by_resize(dlg: Any) -> None:
                base_h = dlg.height
                dlg.resize(dlg.width, base_h - 220)
                dlg.resizeEvent(None)
                self.assertFalse(_footer().isVisible())
                dlg.resize(dlg.width, base_h)
                dlg.resizeEvent(None)
                self.assertTrue(_footer().isVisible())

            def exercise(dlg: Any) -> None:
                footer = _footer()
                combo = _combo()
                start_index = combo.idx
                start_h = dlg.height
                self.assertTrue(footer.isVisible())

                # Same-width shrink without an open picker must leave the footer alone.
                dlg.resize(dlg.width, start_h - 220)
                dlg.resizeEvent(None)
                self.assertTrue(footer.isVisible())
                dlg.resize(dlg.width, start_h)
                dlg.resizeEvent(None)
                self.assertTrue(footer.isVisible())

                combo.showPopup()
                self.assertTrue(footer.isVisible())  # Unchanged-size overlay covers a still-visible footer.
                combo.hidePopup()
                self.assertTrue(footer.isVisible())

                combo.showPopup()
                self.assertTrue(footer.isVisible())
                _close_picker_by_resize(dlg)  # Cancel: no value or focus change.
                self.assertEqual(combo.idx, start_index)

                combo.showPopup()
                self.assertTrue(footer.isVisible())
                combo.setCurrentIndex(combo.idx)  # Re-select the same value.
                _close_picker_by_resize(dlg)
                self.assertEqual(combo.idx, start_index)

                combo.showPopup()
                self.assertTrue(footer.isVisible())
                combo.setCurrentIndex(start_index + 1)
                base_h = dlg.height
                dlg.resize(dlg.width, base_h - 220)
                dlg.resizeEvent(None)
                self.assertFalse(footer.isVisible())
                combo.hidePopup()  # Dismissal restores even if the sheet has not rebound yet.
                self.assertTrue(footer.isVisible())
                dlg.resize(dlg.width, base_h)
                dlg.resizeEvent(None)
                self.assertTrue(footer.isVisible())
                self.assertEqual(combo.idx, start_index + 1)

            state["dialog_exec_hook"] = exercise
            fake_aqt = types.ModuleType("aqt")
            with patch.dict(sys.modules, {"aqt": fake_aqt, "aqt.qt": qt, "kioku": types.ModuleType("kioku")}):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

    def test_kioku_picker_restores_footer_after_rotation_partial_rebound_and_profile_rebuild(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = _FakeAddonManager(root)
            qt, state = _build_fake_qt_module(375, 667)

            def _footer() -> Any:
                return next(b.parent for b in state["buttons"] if not b.deleted and b.text == "Apply")

            def _combo() -> Any:
                return next(c for c in state["combos"] if not c.deleted)

            def _profile() -> Any:
                return next(
                    c for c in state["combos"] if not c.deleted and [v for _, v in c.items] == ["desktop", "mobile"]
                )

            def _resize(dlg: Any, width: int, height: int) -> None:
                dlg.resize(width, height)
                dlg.resizeEvent(None)

            def _stub_scroll() -> None:
                scroll = state["scrolls"][0]
                bar = types.SimpleNamespace(position=0)
                bar.value = lambda: bar.position
                bar.setValue = lambda value: setattr(bar, "position", value)
                scroll.verticalScrollBar = lambda: bar

            def exercise(dlg: Any) -> None:
                _stub_scroll()
                footer = _footer()

                for sizes in (((667, 180), (667, 340)), ((667, 340),)):
                    _resize(dlg, 375, 600)
                    combo = _combo()
                    combo.showPopup()
                    self.assertTrue(footer.isVisible())
                    _resize(dlg, 375, 380)
                    self.assertFalse(footer.isVisible())
                    _resize(dlg, 375, 360)  # Ordinary same-width shrink keeps the footer hidden.
                    self.assertFalse(footer.isVisible())
                    for width, height in sizes:
                        _resize(dlg, width, height)
                    self.assertTrue(footer.isVisible())

                    landscape = _combo()
                    landscape.showPopup()
                    self.assertTrue(footer.isVisible())
                    _resize(dlg, 667, 180)
                    self.assertFalse(footer.isVisible())
                    _resize(dlg, 667, 340)
                    self.assertTrue(footer.isVisible())
                    landscape.showPopup()
                    self.assertTrue(footer.isVisible())
                    landscape.hidePopup()
                    self.assertTrue(footer.isVisible())

                _resize(dlg, 375, 600)
                combo = _combo()
                other = next(c for c in state["combos"] if not c.deleted and c is not combo)
                combo.showPopup()
                self.assertTrue(footer.isVisible())
                _resize(dlg, 375, 380)
                self.assertFalse(footer.isVisible())
                _resize(dlg, 375, 580)  # Partial height rebound without returning to 600.
                self.assertTrue(footer.isVisible())

                _resize(dlg, 375, 600)
                combo = _combo()
                other = next(c for c in state["combos"] if not c.deleted and c is not combo)
                combo.showPopup()
                self.assertTrue(footer.isVisible())
                _resize(dlg, 375, 380)
                self.assertFalse(footer.isVisible())
                other.hidePopup()  # Stale dismissal from a different control.
                self.assertFalse(footer.isVisible())
                other.showPopup()  # Switch directly before the old picker sends its dismissal.
                self.assertFalse(footer.isVisible())  # Still shrunk, so the footer stays hidden.
                combo.hidePopup()
                self.assertFalse(footer.isVisible())
                other.hidePopup()
                self.assertTrue(footer.isVisible())

                _resize(dlg, 375, 600)
                profile = _profile()
                start_index = profile.idx
                profile.showPopup()
                self.assertTrue(footer.isVisible())
                _resize(dlg, 375, 380)
                self.assertFalse(footer.isVisible())
                profile.setCurrentIndex(1 - start_index)
                profile.currentIndexChanged.emit(profile.idx)
                self.assertTrue(footer.isVisible())
                self.assertTrue(profile.deleted)
                self.assertEqual(_profile().currentData(), "mobile" if start_index == 0 else "desktop")
                profile.hidePopup()  # Destroyed combo must not hide a later picker.
                _resize(dlg, 375, 600)  # Rebuild restored the footer; give the next picker a fresh size.
                rebuilt = _combo()
                rebuilt.showPopup()
                self.assertTrue(footer.isVisible())
                _resize(dlg, 375, 380)
                self.assertFalse(footer.isVisible())
                profile.hidePopup()
                self.assertFalse(footer.isVisible())
                rebuilt.hidePopup()
                self.assertTrue(footer.isVisible())
                self.assertEqual(mgr.write_calls, [])

            state["dialog_exec_hook"] = exercise
            fake_aqt = types.ModuleType("aqt")
            with patch.dict(sys.modules, {"aqt": fake_aqt, "aqt.qt": qt, "kioku": types.ModuleType("kioku")}):
                open_settings_dialog(None, mgr, PACKAGE_ID)
            self.assertEqual(mgr.write_calls, [])

    def test_kioku_unchanged_picker_keeps_footer_without_hide_or_resize(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = _FakeAddonManager(root)
            qt, state = _build_fake_qt_module(375, 667)

            def _footer() -> Any:
                return next(b.parent for b in state["buttons"] if not b.deleted and b.text == "Apply")

            def _button(label: str) -> Any:
                return next(b for b in state["buttons"] if not b.deleted and b.text == label)

            def _mode_combo() -> Any:
                return next(
                    c for c in state["combos"] if not c.deleted and [v for _, v in c.items] == ["auto", "desktop", "mobile"]
                )

            def exercise(_dlg: Any) -> None:
                footer = _footer()
                mode = _mode_combo()
                self.assertTrue(footer.isVisible())
                mode.showPopup()
                self.assertTrue(footer.isVisible())
                for label in ("Apply", "Save", "Reload", "Cancel"):
                    self.assertTrue(_button(label).enabled)
                    self.assertIs(_button(label).parent, footer)
                # Native overlay stayed the same size and never sent hidePopup.
                self.assertTrue(footer.isVisible())
                self.assertEqual(mgr.write_calls, [])

            state["dialog_exec_hook"] = exercise
            fake_aqt = types.ModuleType("aqt")
            with patch.dict(sys.modules, {"aqt": fake_aqt, "aqt.qt": qt, "kioku": types.ModuleType("kioku")}):
                open_settings_dialog(None, mgr, PACKAGE_ID)
            self.assertEqual(mgr.write_calls, [])
            self.assertEqual(_saved_config(root)["profile_mode"], "auto")

    def test_kioku_picker_restores_footer_after_shrink_then_activation_or_index_change(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            qt, state = _build_fake_qt_module(375, 667)

            def _footer() -> Any:
                return next(b.parent for b in state["buttons"] if not b.deleted and b.text == "Apply")

            def _combo() -> Any:
                return next(c for c in state["combos"] if not c.deleted)

            def _shrink(dlg: Any) -> int:
                base_h = dlg.height
                dlg.resize(dlg.width, base_h - 220)
                dlg.resizeEvent(None)
                self.assertFalse(_footer().isVisible())
                return base_h

            def exercise(dlg: Any) -> None:
                footer = _footer()
                combo = _combo()
                start_index = combo.idx
                self.assertTrue(footer.isVisible())

                combo.showPopup()
                self.assertTrue(footer.isVisible())
                base_h = _shrink(dlg)
                combo.setCurrentIndex(start_index)  # Same selection: activated, no index change.
                combo.activated.emit(start_index)
                self.assertTrue(footer.isVisible())
                self.assertEqual(combo.idx, start_index)
                dlg.resize(dlg.width, base_h)
                dlg.resizeEvent(None)
                self.assertTrue(footer.isVisible())

                combo.showPopup()
                self.assertTrue(footer.isVisible())
                base_h = _shrink(dlg)
                combo.setCurrentIndex(start_index + 1)
                combo.currentIndexChanged.emit(start_index + 1)
                self.assertTrue(footer.isVisible())
                self.assertEqual(combo.idx, start_index + 1)
                dlg.resize(dlg.width, base_h)
                dlg.resizeEvent(None)
                self.assertTrue(footer.isVisible())

            state["dialog_exec_hook"] = exercise
            fake_aqt = types.ModuleType("aqt")
            with patch.dict(sys.modules, {"aqt": fake_aqt, "aqt.qt": qt, "kioku": types.ModuleType("kioku")}):
                open_settings_dialog(None, _FakeAddonManager(root), PACKAGE_ID)

    def test_kioku_global_profile_mode_switches_keep_actions_and_apply_persists_on_click(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = _FakeAddonManager(root)
            qt, state = _build_fake_qt_module(375, 667)

            def _footer() -> Any:
                return next(b.parent for b in state["buttons"] if not b.deleted and b.text == "Apply")

            def _button(label: str) -> Any:
                return next(b for b in state["buttons"] if not b.deleted and b.text == label)

            def _mode_combo() -> Any:
                return next(
                    c for c in state["combos"] if not c.deleted and [v for _, v in c.items] == ["auto", "desktop", "mobile"]
                )

            def _density_combo() -> Any:
                return next(
                    c
                    for c in state["combos"]
                    if not c.deleted and [v for _, v in c.items] == ["short_labels", "compact", "full_labels"]
                )

            def _assert_actions_available() -> None:
                footer = _footer()
                self.assertTrue(footer.isVisible())
                for label in ("Apply", "Save", "Reload", "Cancel"):
                    btn = _button(label)
                    self.assertTrue(btn.enabled, f"{label} must stay enabled")
                    self.assertIs(btn.parent, footer)

            def _shrink(dlg: Any) -> int:
                base_h = dlg.height
                dlg.resize(dlg.width, base_h - 220)
                dlg.resizeEvent(None)
                self.assertFalse(_footer().isVisible())
                return base_h

            def _restore_height(dlg: Any, base_h: int) -> None:
                dlg.resize(dlg.width, base_h)
                dlg.resizeEvent(None)
                _assert_actions_available()

            def _select(combo: Any, value: str) -> None:
                idx = combo.findData(value)
                self.assertGreaterEqual(idx, 0)
                combo.setCurrentIndex(idx)
                combo.currentIndexChanged.emit(idx)

            def exercise(dlg: Any) -> None:
                start_density = _density_combo().currentData()
                _assert_actions_available()
                self.assertEqual(_mode_combo().currentData(), "auto")
                self.assertEqual(mgr.write_calls, [])
                self.assertEqual(_saved_config(root)["profile_mode"], "auto")

                # Repeated Global Profile Mode: no hidePopup and no resize.
                for value in ("desktop", "mobile", "auto"):
                    mode = _mode_combo()
                    mode.showPopup()
                    self.assertTrue(_footer().isVisible())
                    _select(mode, value)
                    _assert_actions_available()
                    self.assertEqual(_mode_combo().currentData(), value)
                    self.assertEqual(mgr.write_calls, [])
                    self.assertEqual(_saved_config(root)["profile_mode"], "auto")

                # Repeated Global Profile Mode after a same-width shrink, still no hidePopup.
                for value in ("desktop", "mobile", "auto", "desktop"):
                    mode = _mode_combo()
                    mode.showPopup()
                    self.assertTrue(_footer().isVisible())
                    base_h = _shrink(dlg)
                    _select(mode, value)
                    _assert_actions_available()
                    self.assertEqual(_mode_combo().currentData(), value)
                    _restore_height(dlg, base_h)
                    self.assertEqual(mgr.write_calls, [])
                    self.assertEqual(_saved_config(root)["profile_mode"], "auto")

                # Another dropdown: cancel, same selection, then a changed selection.
                density = _density_combo()
                density.showPopup()
                self.assertTrue(_footer().isVisible())
                density.hidePopup()
                _assert_actions_available()
                self.assertEqual(_density_combo().currentData(), start_density)

                density = _density_combo()
                density.showPopup()
                self.assertTrue(_footer().isVisible())
                base_h = _shrink(dlg)
                density.setCurrentIndex(density.idx)
                density.activated.emit(density.idx)
                _assert_actions_available()
                _restore_height(dlg, base_h)
                self.assertEqual(_density_combo().currentData(), start_density)

                next_density = "compact" if start_density != "compact" else "short_labels"
                density = _density_combo()
                density.showPopup()
                self.assertTrue(_footer().isVisible())
                base_h = _shrink(dlg)
                _select(density, next_density)
                _assert_actions_available()
                density.hidePopup()
                _restore_height(dlg, base_h)
                self.assertEqual(_density_combo().currentData(), next_density)
                self.assertEqual(mgr.write_calls, [])
                self.assertEqual(_saved_config(root)["profiles"]["desktop"]["density"], start_density)

                _button("Apply").clicked.emit()
                self.assertEqual(len(mgr.write_calls), 1)
                saved = mgr.write_calls[0][1]
                self.assertEqual(saved["profile_mode"], "desktop")
                self.assertEqual(saved["profiles"]["desktop"]["density"], next_density)
                self.assertEqual(_saved_config(root)["profile_mode"], "desktop")
                self.assertEqual(_saved_config(root)["profiles"]["desktop"]["density"], next_density)
                _assert_actions_available()

            state["dialog_exec_hook"] = exercise
            fake_aqt = types.ModuleType("aqt")
            with patch.dict(sys.modules, {"aqt": fake_aqt, "aqt.qt": qt, "kioku": types.ModuleType("kioku")}):
                open_settings_dialog(None, mgr, PACKAGE_ID)
            self.assertEqual(len(mgr.write_calls), 1)
            self.assertEqual(_saved_config(root)["profile_mode"], "desktop")


if __name__ == "__main__":
    unittest.main()
