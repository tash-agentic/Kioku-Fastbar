# -*- coding: utf-8 -*-
"""Regression tests for src/config.py (B1, B5, S2, migration, stale writes, callback rules)."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any, Callable, Iterator, Optional
from unittest import mock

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
    normalize_config,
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
    def __init__(
        self,
        root: Path,
        *,
        before_write: Optional[Callable[[], None]] = None,
        raise_oserror: bool = False,
        addon_id: str = PACKAGE_ID,
    ) -> None:
        self.root = root
        self.addon_id = addon_id
        self.write_calls: list[tuple[str, Any]] = []
        self.get_config_calls: int = 0
        self._before_write = before_write
        self._raise_oserror = raise_oserror
        self._config_action: Optional[Callable[[], bool]] = None

    def addonFromModule(self, _module: str) -> str:
        return self.addon_id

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
        self.get_config_calls += 1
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


@contextmanager
def _production_fastbar_env(
    mgr: FakeAddonManager,
    *,
    on_dialog_exec: Optional[Callable[[dict[str, Any]], None]] = None,
    dialog_init_error: Optional[Exception] = None,
) -> Iterator[tuple[Any, list[dict[str, Any]]]]:
    """Import real production ``src.fastbar`` with lightweight injected ``aqt`` fakes."""
    opened_dialogs: list[dict[str, Any]] = []
    widget_registry: dict[str, list[Any]] = {
        "buttons": [],
        "combos": [],
        "labels": [],
    }

    class _FakeSignal:
        def __init__(self) -> None:
            self._slots: list[Callable[..., Any]] = []

        def connect(self, fn: Callable[..., Any]) -> None:
            self._slots.append(fn)

        def disconnect(self, fn: Callable[..., Any]) -> None:
            self._slots.remove(fn)

        def emit(self, *args: Any) -> None:
            for fn in list(self._slots):
                fn(*args)

    class _FakeWidget:
        def __init__(self, parent: Any = None) -> None:
            self.parent = parent
            self.children: list[_FakeWidget] = []
            if isinstance(parent, _FakeWidget):
                parent.children.append(self)
            self._layout: Optional[Any] = None
            self.enabled = True
            self.visible = True
            self.deleted = False
            self.stylesheet = ""
            self.min_width: Optional[int] = None
            self.min_height: Optional[int] = None
            self.fixed_width: Optional[int] = None
            self.size_policy: Any = None
            self.focused = False

        def setParent(self, parent: Any) -> None:
            self.parent = parent

        def deleteLater(self) -> None:
            if self.deleted:
                return
            self.deleted = True
            for child in list(self.children):
                if not child.deleted:
                    child.deleteLater()

        def setEnabled(self, value: bool) -> None:
            self.enabled = bool(value)

        def isEnabled(self) -> bool:
            return self.enabled

        def setVisible(self, value: bool) -> None:
            self.visible = bool(value)

        def setStyleSheet(self, qss: str) -> None:
            self.stylesheet = qss

        def setMinimumWidth(self, w: int) -> None:
            self.min_width = w

        def setMinimumHeight(self, h: int) -> None:
            self.min_height = h

        def setFixedWidth(self, w: int) -> None:
            self.fixed_width = w
            self.min_width = w

        def setSizePolicy(self, h: Any, v: Any) -> None:
            self.size_policy = (h, v)

        def setFocus(self) -> None:
            self.focused = True

        def hide(self) -> None:
            self.visible = False

        def show(self) -> None:
            self.visible = True

        def setAccessibleName(self, name: str) -> None:
            self.accessible_name = name

        def setToolTip(self, tip: str) -> None:
            self.tool_tip = tip

        def setAttribute(self, attr: Any, on: bool = True) -> None:
            self.attributes = getattr(self, "attributes", {})
            self.attributes[attr] = bool(on)

        def layout(self) -> Any:
            return self._layout

    class _FakeButton(_FakeWidget):
        def __init__(self, key: Any, parent: Any = None) -> None:
            super().__init__(parent)
            self.key = key
            self.text = str(key)
            self.clicked = _FakeSignal()
            self.is_default: Optional[bool] = None
            self.auto_default: Optional[bool] = None
            widget_registry["buttons"].append(self)

        def setDefault(self, value: bool) -> None:
            self.is_default = bool(value)

        def setAutoDefault(self, value: bool) -> None:
            self.auto_default = bool(value)

        def click(self) -> None:
            if self.enabled:
                self.clicked.emit()

    class _FakeCheckBox(_FakeWidget):
        def __init__(self, text: str = "", parent: Any = None) -> None:
            super().__init__(parent)
            self.text = text
            self.checked = False
            self.toggled = _FakeSignal()

        def setChecked(self, value: bool) -> None:
            self.checked = bool(value)

    class _FakeComboBox(_FakeWidget):
        class SizeAdjustPolicy:
            AdjustToMinimumContentsLengthWithIcon = "AdjustToMinimumContentsLengthWithIcon"

        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.items: list[tuple[str, Any]] = []
            self._idx = 0
            self.currentIndexChanged = _FakeSignal()
            self.size_adjust_policy: Any = None
            self.min_contents_length: Optional[int] = None
            widget_registry["combos"].append(self)

        def addItem(self, text: str, data: Any = None) -> None:
            self.items.append((text, data))

        def findData(self, data: Any) -> int:
            for idx, (_text, item_data) in enumerate(self.items):
                if item_data == data:
                    return idx
            return -1

        def setCurrentIndex(self, idx: int) -> None:
            self._idx = idx

        def currentData(self) -> Any:
            return self.items[self._idx][1] if self.items else None

        def setSizeAdjustPolicy(self, policy: Any) -> None:
            self.size_adjust_policy = policy

        def setMinimumContentsLength(self, n: int) -> None:
            self.min_contents_length = n

    class _FakeLabel(_FakeWidget):
        def __init__(self, *args: Any) -> None:
            if args and isinstance(args[0], str):
                super().__init__(args[1] if len(args) > 1 else None)
                self.text = args[0]
            else:
                super().__init__(args[0] if args else None)
                self.text = ""
            self.word_wrap = False
            widget_registry["labels"].append(self)

        def setWordWrap(self, value: bool) -> None:
            self.word_wrap = bool(value)

        def setText(self, text: str) -> None:
            self.text = text

        def setAlignment(self, align: Any) -> None:
            self.alignment = align

    class _FakePlainTextEdit(_FakeWidget):
        class LineWrapMode:
            WidgetWidth = "WidgetWidth"

        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self._text = ""
            self._read_only = False
            self.line_wrap_mode: Any = None

        def setPlainText(self, text: str) -> None:
            self._text = text

        def toPlainText(self) -> str:
            return self._text

        def setReadOnly(self, value: bool) -> None:
            self._read_only = bool(value)

        def isReadOnly(self) -> bool:
            return self._read_only

        def setLineWrapMode(self, mode: Any) -> None:
            self.line_wrap_mode = mode

    class _FakeScrollArea(_FakeWidget):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.widget_resizable = False
            self.horizontal_policy: Any = None
            self.content_widget: Any = None

        def setWidgetResizable(self, value: bool) -> None:
            self.widget_resizable = bool(value)

        def setHorizontalScrollBarPolicy(self, policy: Any) -> None:
            self.horizontal_policy = policy

        def setWidget(self, widget: Any) -> None:
            self.content_widget = widget

        def viewport(self) -> Any:
            return self

        def verticalScrollBar(self) -> Any:
            return types.SimpleNamespace(value=lambda: 0, setValue=lambda _v: None)

        def ensureWidgetVisible(self, _widget: Any) -> None:
            pass

    class _FakeTabWidget(_FakeWidget):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.tabs: list[tuple[Any, str]] = []
            self._idx = 0

        def addTab(self, widget: Any, title: str) -> None:
            self.tabs.append((widget, title))

        def setCurrentIndex(self, idx: int) -> None:
            self._idx = idx

        def currentIndex(self) -> int:
            return self._idx

        def setUsesScrollButtons(self, value: bool) -> None:
            self.uses_scroll_buttons = bool(value)

        def tabBar(self) -> Any:
            return self

    class _FakeButtonBox:
        class ButtonRole:
            ResetRole = "reset"

        class StandardButton:
            Save = "save"
            Cancel = "cancel"

        def __init__(self, _parent: Any = None) -> None:
            self.buttons: dict[Any, _FakeButton] = {}

        def addButton(self, first: Any, _role: Any = None) -> _FakeButton:
            btn = _FakeButton(first)
            self.buttons[first] = btn
            return btn

    class _FakeLayoutItem:
        def __init__(self, widget: Any = None, layout: Any = None) -> None:
            self._widget = widget
            self._layout = layout

        def widget(self) -> Any:
            return self._widget

        def layout(self) -> Any:
            return self._layout

    class _FakeBaseLayout:
        def __init__(self, parent: Any = None) -> None:
            self.parent = parent
            self.widgets: list[Any] = []
            self.items: list[_FakeLayoutItem] = []
            if parent is not None:
                parent._layout = self

        def setContentsMargins(self, *_args: Any) -> None:
            pass

        def setSpacing(self, *_args: Any) -> None:
            pass

        def addWidget(self, widget: Any, *_args: Any) -> None:
            self.widgets.append(widget)
            self.items.append(_FakeLayoutItem(widget=widget))

        def addLayout(self, layout: Any, *_args: Any) -> None:
            self.items.append(_FakeLayoutItem(layout=layout))

        def addStretch(self, *_args: Any) -> None:
            pass

        def count(self) -> int:
            return len(self.items)

        def takeAt(self, idx: int) -> _FakeLayoutItem:
            return self.items.pop(idx)

        def deleteLater(self) -> None:
            pass

    class _FakeVBoxLayout(_FakeBaseLayout):
        pass

    class _FakeHBoxLayout(_FakeBaseLayout):
        pass

    class _FakeGridLayout(_FakeBaseLayout):
        pass

    class _FakeDialog(_FakeWidget):
        def __init__(self, parent: Any = None) -> None:
            if dialog_init_error is not None:
                raise dialog_init_error
            super().__init__(parent)
            self.title = ""
            self.size = (0, 0)
            self.accepted = False
            self.rejected = False

        def setWindowTitle(self, title: str) -> None:
            self.title = title

        def resize(self, w: int, h: int) -> None:
            self.size = (w, h)

        def accept(self) -> None:
            self.accepted = True

        def reject(self) -> None:
            self.rejected = True

        def exec(self) -> int:
            active_btns = [b for b in widget_registry["buttons"] if not b.deleted]
            active_combos = [c for c in widget_registry["combos"] if not c.deleted]
            widgets = self._layout.widgets if self._layout is not None else []
            banner = widgets[0] if len(widgets) > 0 else None

            def _find_btn(label: str) -> Optional[_FakeButton]:
                return next((b for b in active_btns if b.text == label), None)

            profile_mode_combo = next(
                (c for c in active_combos if [d for _t, d in c.items] == ["auto", "desktop", "mobile"]),
                None,
            )
            state = {
                "dialog": self,
                "banner": banner,
                "save_btn": _find_btn("Save"),
                "apply_btn": _find_btn("Apply"),
                "reload_btn": _find_btn("Reload"),
                "cancel_btn": _find_btn("Cancel"),
                "reset_btn": _find_btn("Reset Profile to Defaults"),
                "replace_btn": next(
                    (
                        b
                        for b in active_btns
                        if getattr(b, "accessible_name", "") == "Replace Protected Config with Clean v2 Defaults..."
                        or b.text == "Replace Protected Config with Clean v2 Defaults..."
                    ),
                    None,
                ),
                "profile_mode_combo": profile_mode_combo,
            }
            opened_dialogs.append(state)
            if on_dialog_exec is not None:
                on_dialog_exec(state)
            return 1 if self.accepted else 0

    class _FakeObject:
        def __init__(self, _parent: Any = None) -> None:
            pass

    aqt_mod = types.ModuleType("aqt")
    aqt_mod.mw = types.SimpleNamespace(addonManager=mgr)  # type: ignore[attr-defined]
    aqt_mod.gui_hooks = types.SimpleNamespace(  # type: ignore[attr-defined]
        browser_menus_did_init=[],
        browser_will_show=[],
        browser_did_change_row=[],
        undo_state_did_change=[],
        operation_did_execute=[],
        theme_did_change=[],
        profile_will_close=[],
    )

    aqt_qt_mod = types.ModuleType("aqt.qt")
    aqt_qt_mod.QAction = type("QAction", (_FakeObject,), {})  # type: ignore[attr-defined]
    aqt_qt_mod.QApplication = type(  # type: ignore[attr-defined]
        "QApplication",
        (),
        {
            "instance": staticmethod(lambda: None),
            "primaryScreen": staticmethod(lambda: None),
        },
    )
    aqt_qt_mod.QCheckBox = _FakeCheckBox  # type: ignore[attr-defined]
    aqt_qt_mod.QComboBox = _FakeComboBox  # type: ignore[attr-defined]
    aqt_qt_mod.QDialog = _FakeDialog  # type: ignore[attr-defined]
    aqt_qt_mod.QDialogButtonBox = _FakeButtonBox  # type: ignore[attr-defined]
    aqt_qt_mod.QEvent = types.SimpleNamespace(Type=types.SimpleNamespace(Close=1, Hide=2, WindowDeactivate=3, Show=4, Resize=5))  # type: ignore[attr-defined]
    aqt_qt_mod.QGridLayout = _FakeGridLayout  # type: ignore[attr-defined]
    aqt_qt_mod.QHBoxLayout = _FakeHBoxLayout  # type: ignore[attr-defined]
    aqt_qt_mod.QLabel = _FakeLabel  # type: ignore[attr-defined]
    aqt_qt_mod.QMenu = type("QMenu", (_FakeObject,), {})  # type: ignore[attr-defined]
    aqt_qt_mod.QObject = _FakeObject  # type: ignore[attr-defined]
    aqt_qt_mod.QPlainTextEdit = _FakePlainTextEdit  # type: ignore[attr-defined]
    aqt_qt_mod.QPushButton = _FakeButton  # type: ignore[attr-defined]
    aqt_qt_mod.QScrollArea = _FakeScrollArea  # type: ignore[attr-defined]
    aqt_qt_mod.QTabWidget = _FakeTabWidget  # type: ignore[attr-defined]
    aqt_qt_mod.QSize = lambda w, h: (w, h)  # type: ignore[attr-defined]
    aqt_qt_mod.QSizePolicy = types.SimpleNamespace(  # type: ignore[attr-defined]
        Policy=types.SimpleNamespace(Expanding="Expanding", Fixed="Fixed", Ignored="Ignored", Minimum="Minimum"),
    )
    aqt_qt_mod.QTimer = type("QTimer", (_FakeObject,), {"singleShot": staticmethod(lambda _ms, _cb: None)})  # type: ignore[attr-defined]
    aqt_qt_mod.QToolBar = type("QToolBar", (_FakeObject,), {})  # type: ignore[attr-defined]
    aqt_qt_mod.QToolButton = types.SimpleNamespace(ToolButtonPopupMode=types.SimpleNamespace(InstantPopup=2))  # type: ignore[attr-defined]
    aqt_qt_mod.QVBoxLayout = _FakeVBoxLayout  # type: ignore[attr-defined]
    aqt_qt_mod.QWidget = _FakeWidget  # type: ignore[attr-defined]
    aqt_qt_mod.Qt = types.SimpleNamespace(  # type: ignore[attr-defined]
        ToolBarArea=types.SimpleNamespace(TopToolBarArea=1),
        ToolButtonStyle=types.SimpleNamespace(ToolButtonIconOnly=0, ToolButtonTextUnderIcon=3),
        FocusPolicy=types.SimpleNamespace(NoFocus=0),
        ApplicationState=types.SimpleNamespace(ApplicationActive=4),
        ScrollBarPolicy=types.SimpleNamespace(ScrollBarAlwaysOff="ScrollBarAlwaysOff"),
        AlignmentFlag=types.SimpleNamespace(AlignCenter="AlignCenter"),
        WidgetAttribute=types.SimpleNamespace(WA_TransparentForMouseEvents="WA_TransparentForMouseEvents"),
    )

    aqt_theme_mod = types.ModuleType("aqt.theme")
    aqt_theme_mod.theme_manager = types.SimpleNamespace(night_mode=False)  # type: ignore[attr-defined]

    aqt_utils_mod = types.ModuleType("aqt.utils")
    aqt_utils_mod.tooltip = lambda *_a, **_kw: None  # type: ignore[attr-defined]

    qta_mod = types.ModuleType("src.qtawesome")
    qta_mod.icon = lambda *args, **kwargs: ("icon", args, kwargs)  # type: ignore[attr-defined]
    qta_mod.reset_cache = lambda: None  # type: ignore[attr-defined]

    import src as src_pkg

    had_fastbar_attr = hasattr(src_pkg, "fastbar")
    orig_fastbar_attr = getattr(src_pkg, "fastbar", None)
    had_qta_attr = hasattr(src_pkg, "qtawesome")
    orig_qta_attr = getattr(src_pkg, "qtawesome", None)

    patched = {
        "aqt": aqt_mod,
        "aqt.qt": aqt_qt_mod,
        "aqt.theme": aqt_theme_mod,
        "aqt.utils": aqt_utils_mod,
        "src.qtawesome": qta_mod,
    }
    with mock.patch.dict(sys.modules, patched):
        sys.modules.pop("src.fastbar", None)
        try:
            fastbar_mod = importlib.import_module("src.fastbar")
            yield fastbar_mod, opened_dialogs
        finally:
            sys.modules.pop("src.fastbar", None)
            if had_fastbar_attr:
                setattr(src_pkg, "fastbar", orig_fastbar_attr)
            elif hasattr(src_pkg, "fastbar"):
                delattr(src_pkg, "fastbar")
            if had_qta_attr:
                setattr(src_pkg, "qtawesome", orig_qta_attr)
            elif hasattr(src_pkg, "qtawesome"):
                delattr(src_pkg, "qtawesome")


class TestSchemaAndManifest(unittest.TestCase):
    def test_manifest_identity_and_no_conflicts(self) -> None:
        manifest = json.loads((REPO_ROOT / "src" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["package"], PACKAGE_ID)
        self.assertEqual(manifest["name"], "Kioku Fastbar")
        self.assertEqual(manifest["human_version"], "3.1.0-beta.4")
        self.assertEqual(manifest["version"], "3.1.0-beta.4")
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

    def test_shipped_defaults_and_active_config_preservation(self) -> None:
        cfg = default_config()
        self.assertEqual(cfg["profile_mode"], "auto")
        self.assertTrue(cfg["auto_update"])
        self.assertEqual(cfg["update_channel"], "stable")
        for pname in ("desktop", "mobile"):
            self.assertFalse(cfg["profiles"][pname]["keyboard_auto_hide"])

        # Existing active v2 configs retain their saved values with zero writes.
        active = default_config()
        active["profile_mode"] = "desktop"
        active["profiles"]["mobile"]["keyboard_auto_hide"] = True
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            meta = _write_meta(root, PACKAGE_ID, {"config": active})
            before = meta.read_bytes()
            mgr = FakeAddonManager(root)
            res = load_startup_config(mgr, PACKAGE_ID)
            self.assertEqual(res.reason, "v2")
            self.assertEqual(mgr.write_calls, [])
            self.assertEqual(meta.read_bytes(), before)
            self.assertEqual(res.config["profile_mode"], "desktop")
            self.assertTrue(res.config["profiles"]["mobile"]["keyboard_auto_hide"])
            self.assertFalse(default_config()["profiles"]["mobile"]["keyboard_auto_hide"])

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
        self.assertIn("General", config_md)
        self.assertIn("Appearance", config_md)
        self.assertIn("Groups", config_md)
        self.assertIn("Order", config_md)
        self.assertIn("Nightly", config_md)
        self.assertIn("every app startup", config_md)


class TestUpdateChannelNormalization(unittest.TestCase):
    def test_defaults_legacy_dev_and_invalid_channels(self) -> None:
        self.assertEqual(default_config()["update_channel"], "stable")
        self.assertTrue(default_config()["auto_update"])
        self.assertEqual(normalize_config({"update_channel": "nightly"})["update_channel"], "nightly")
        self.assertEqual(normalize_config({"update_channel": "dev"})["update_channel"], "nightly")
        self.assertEqual(normalize_config({"update_channel": "stable"})["update_channel"], "stable")
        for raw in ("other", "Dev", "NIGHTLY", "", None, 1, True, ["nightly"]):
            self.assertEqual(normalize_config({"update_channel": raw})["update_channel"], "stable", f"raw={raw!r}")

    def test_auto_update_requires_strict_true(self) -> None:
        self.assertTrue(normalize_config({})["auto_update"])
        self.assertTrue(normalize_config({"auto_update": True})["auto_update"])
        for flag in (False, None, 1, "false", [], "true"):
            self.assertFalse(normalize_config({"auto_update": flag})["auto_update"], f"flag={flag!r}")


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
            with _production_fastbar_env(mgr, on_dialog_exec=lambda st: st["cancel_btn"].click()) as (fastbar, dialogs):
                mgr.setConfigAction("kioku_fastbar", fastbar.on_addon_config_action)
                # Raising in Anki getConfig():
                for raising_val in (None, True, 42, "invalid", [1]):
                    _write_meta(root, PACKAGE_ID, {"config": raising_val})
                    outcome = mgr.invoke_tools_config(PACKAGE_ID)
                    self.assertTrue(outcome.startswith("host_error:"), f"val={raising_val!r} got {outcome}")
                    # Fastbar Browser recovery bypasses getConfig() and stays protected:
                    before_calls = mgr.get_config_calls
                    cls = inspect_current_state(mgr, PACKAGE_ID)
                    self.assertEqual(mgr.get_config_calls, before_calls)
                    self.assertEqual((cls.tier, cls.reason), ("protected", "unrecognized_config"))
                # Silently accepted by Anki getConfig(): real callback runs read-only and never calls getConfig().
                for accepted_val in ([], "", [["schema_version", 2]]):
                    _write_meta(root, PACKAGE_ID, {"config": accepted_val})
                    before_calls = mgr.get_config_calls
                    self.assertEqual(mgr.invoke_tools_config(PACKAGE_ID), "callback_consumed")
                    # Exactly 1 getConfig() call from Anki host, 0 from Fastbar callback.
                    self.assertEqual(mgr.get_config_calls, before_calls + 1)
                    self.assertIn("Read-only", dialogs[-1]["banner"].text)
                    self.assertFalse(dialogs[-1]["save_btn"].isEnabled())
                    self.assertFalse(dialogs[-1]["apply_btn"].isEnabled())
                    self.assertFalse(dialogs[-1]["profile_mode_combo"].isEnabled())
                    cls = inspect_current_state(mgr, PACKAGE_ID)
                    self.assertEqual((cls.tier, cls.reason), ("protected", "unrecognized_config"))
                self.assertEqual(mgr.write_calls, [])

    def test_callback_registration_boundaries(self) -> None:
        # 1. Safe mode / disabled / pre-registration: no callback registered.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mgr = FakeAddonManager(root)
            self.assertEqual(mgr.invoke_tools_config(PACKAGE_ID), "host_builtin_editor")

        # 2. Success path: production on_addon_config_action saves via FastbarSettingsDialog, returns True, never calls getConfig().
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = FakeAddonManager(root)

            def _edit_and_save(st: dict[str, Any]) -> None:
                pm_combo = st["profile_mode_combo"]
                self.assertTrue(pm_combo.isEnabled())
                self.assertTrue(st["save_btn"].isEnabled())
                self.assertTrue(st["apply_btn"].isEnabled())
                self.assertTrue(st["reset_btn"].isEnabled())
                pm_combo.setCurrentIndex(pm_combo.findData("mobile"))
                pm_combo.currentIndexChanged.emit(pm_combo._idx)
                st["save_btn"].click()

            with _production_fastbar_env(mgr, on_dialog_exec=_edit_and_save) as (fastbar, dialogs):
                self.assertTrue(fastbar.on_addon_config_action())
                self.assertEqual(mgr.get_config_calls, 0)
                self.assertEqual(len(dialogs), 1)
                self.assertTrue(dialogs[0]["dialog"].accepted)
                self.assertEqual(len(mgr.write_calls), 1)
                self.assertEqual(inspect_current_state(mgr, PACKAGE_ID).config["profile_mode"], "mobile")
                # Also verify registered host invocation consumes the callback.
                mgr.setConfigAction("kioku_fastbar", fastbar.on_addon_config_action)
                self.assertEqual(mgr.invoke_tools_config(PACKAGE_ID), "callback_consumed")
                self.assertEqual(mgr.get_config_calls, 1)  # Only host's pre-callback getConfig() call.

        # 3. Cancel path: returns True, zero writes, zero getConfig() calls.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = FakeAddonManager(root)

            def _edit_and_cancel(st: dict[str, Any]) -> None:
                pm_combo = st["profile_mode_combo"]
                pm_combo.setCurrentIndex(pm_combo.findData("desktop"))
                pm_combo.currentIndexChanged.emit(pm_combo._idx)
                st["cancel_btn"].click()

            with _production_fastbar_env(mgr, on_dialog_exec=_edit_and_cancel) as (fastbar, dialogs):
                self.assertTrue(fastbar.on_addon_config_action())
                self.assertEqual(mgr.get_config_calls, 0)
                self.assertEqual(mgr.write_calls, [])
                self.assertTrue(dialogs[0]["dialog"].rejected)

        # 4. Read-only paths (hard_protected unreadable & protected future schema): returns True, read-only, zero writes/getConfig().
        for meta_payload in (b"{not valid json", {"config": {"schema_version": 99}}):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                _write_meta(root, PACKAGE_ID, meta_payload)
                mgr = FakeAddonManager(root)
                with _production_fastbar_env(mgr, on_dialog_exec=lambda st: st["cancel_btn"].click()) as (fastbar, dialogs):
                    self.assertTrue(fastbar.on_addon_config_action())
                    self.assertEqual(mgr.get_config_calls, 0)
                    self.assertEqual(mgr.write_calls, [])
                    self.assertIn("Read-only", dialogs[0]["banner"].text)
                    self.assertFalse(dialogs[0]["profile_mode_combo"].isEnabled())
                    self.assertFalse(dialogs[0]["save_btn"].isEnabled())
                    self.assertFalse(dialogs[0]["apply_btn"].isEnabled())
                    self.assertFalse(dialogs[0]["reset_btn"].isEnabled())

        # 5. Handled-error path: exception inside dialog creation is caught/logged, still returns True, never calls getConfig().
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = FakeAddonManager(root)
            with _production_fastbar_env(mgr, dialog_init_error=RuntimeError("boom")) as (fastbar, dialogs):
                with self.assertLogs("src.fastbar", level="WARNING") as logs:
                    self.assertTrue(fastbar.on_addon_config_action())
                self.assertTrue(any("boom" in msg for msg in logs.output))
                self.assertEqual(mgr.get_config_calls, 0)
                self.assertEqual(mgr.write_calls, [])
                self.assertEqual(dialogs, [])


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

    def test_unknown_item_states_and_group_modes_round_trip_through_normalize_and_save(self) -> None:
        raw = default_config()
        desktop = raw["profiles"]["desktop"]
        desktop["order"] = ["future_custom_action", "group_future", *desktop["order"]]
        desktop["item_states"]["future_custom_action"] = "pinned"
        desktop["item_states"]["plugin_extra_action"] = "more"
        desktop["item_states"]["bad_non_str_state"] = 123  # type: ignore[assignment]
        desktop["item_states"]["undo"] = "invalid_canonical_state"
        desktop["group_modes"]["group_future"] = "individual"
        desktop["group_modes"]["group_extra"] = "dropdown"
        desktop["group_modes"]["bad_non_str_mode"] = None  # type: ignore[assignment]
        desktop["group_modes"]["group_flags"] = "invalid_canonical_mode"

        mobile = raw["profiles"]["mobile"]
        mobile["item_states"]["future_mobile_action"] = "hidden"
        mobile["group_modes"]["group_mobile_future"] = "individual"

        normalized = normalize_config(raw)
        nd = normalized["profiles"]["desktop"]
        nm = normalized["profiles"]["mobile"]

        # Unknown string keys/values preserved; non-string values safely ignored; canonical keys validated.
        self.assertEqual(nd["order"][:2], ["future_custom_action", "group_future"])
        self.assertEqual(nd["item_states"]["future_custom_action"], "pinned")
        self.assertEqual(nd["item_states"]["plugin_extra_action"], "more")
        self.assertNotIn("bad_non_str_state", nd["item_states"])
        self.assertEqual(nd["item_states"]["undo"], "pinned")
        self.assertEqual(nd["group_modes"]["group_future"], "individual")
        self.assertEqual(nd["group_modes"]["group_extra"], "dropdown")
        self.assertNotIn("bad_non_str_mode", nd["group_modes"])
        self.assertEqual(nd["group_modes"]["group_flags"], "dropdown")
        self.assertEqual(nm["item_states"]["future_mobile_action"], "hidden")
        self.assertEqual(nm["group_modes"]["group_mobile_future"], "individual")

        # Unknown keys/tokens are cleanly skipped during slot resolution.
        presence = {aid: True for aid in PR1_BUILTIN_ACTION_IDS}
        presence["future_custom_action"] = True
        slots = resolve_toolbar_slots(nd, presence)
        slot_ids = [s.action_id if isinstance(s, ButtonSlot) else s.group_id for s in slots]
        self.assertNotIn("future_custom_action", slot_ids)
        self.assertNotIn("group_future", slot_ids)
        self.assertIn("undo", slot_ids)

        # Round-trip through save_config() and re-inspection preserves unknown keys on disk.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = FakeAddonManager(root)
            cls = inspect_current_state(mgr, PACKAGE_ID)
            res = save_config(mgr, PACKAGE_ID, raw, expected=cls.revision, mode="normal")
            self.assertTrue(res.saved, res.message)
            reloaded = inspect_current_state(mgr, PACKAGE_ID).config
            self.assertEqual(reloaded["profiles"]["desktop"]["order"][:2], ["future_custom_action", "group_future"])
            self.assertEqual(reloaded["profiles"]["desktop"]["item_states"]["future_custom_action"], "pinned")
            self.assertEqual(reloaded["profiles"]["desktop"]["item_states"]["plugin_extra_action"], "more")
            self.assertEqual(reloaded["profiles"]["desktop"]["group_modes"]["group_future"], "individual")
            self.assertEqual(reloaded["profiles"]["desktop"]["group_modes"]["group_extra"], "dropdown")
            self.assertEqual(reloaded["profiles"]["mobile"]["item_states"]["future_mobile_action"], "hidden")
            self.assertEqual(reloaded["profiles"]["mobile"]["group_modes"]["group_mobile_future"], "individual")


if __name__ == "__main__":
    unittest.main()
