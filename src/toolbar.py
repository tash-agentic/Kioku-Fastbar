# -*- coding: utf-8 -*-
"""Toolbar stylesheet builder, icon color palette, render signature, and Qt 6
toolbar builder for Kioku Fastbar.

Zero ``!important`` QSS declarations. All slots attach via ``QToolBar.addAction``
(never ``addWidget`` / ``QWidgetAction``) for native Qt 6 overflow compatibility.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
from typing import Any, Callable, Optional

from .config import (
    ACTION_SPECS,
    GROUP_SPECS,
    SHORT_LABELS_ICON_PT,
    SHORT_LABELS_MAX_HEIGHT_PT,
    SHORT_LABELS_MAX_PAD_X_PT,
    SHORT_LABELS_SPACING_PT,
    ButtonSlot,
    GroupDropdownSlot,
    ToolbarSlot,
)

logger = logging.getLogger(__name__)

SIZE_PRESET_ICON_PT: dict[str, int] = {
    "small": 14,
    "medium": 16,
    "large": 20,
}

SIZE_PRESET_HEIGHT_PT: dict[str, int] = {
    "small": 36,
    "medium": 42,
    "large": 48,
}

COMPACT_MIN_HEIGHT_PT = 40
COMPACT_MAX_HEIGHT_PT = 44

COMPACT_ICON_PT: dict[str, int] = {
    "small": 18,
    "medium": 20,
    "large": 22,
}

COMPACT_BUTTON_CONTENT_HEIGHT_PT: dict[str, int] = {
    "small": 27,   # 27 + 2*6 pad = 39px button (+1px border = 40px; +2px style margin = 42px)
    "medium": 28,  # 28 + 2*6 pad = 40px button (+1px border = 41px; +2px style margin = 43px)
    "large": 29,   # 29 + 2*6 pad = 41px button (+1px border = 42px; +2px style margin = 44px)
}


def effective_icon_size_pt(density: str, size_preset: str) -> int:
    if density == "short_labels" and size_preset == "medium":
        return SHORT_LABELS_ICON_PT
    if density == "compact":
        return COMPACT_ICON_PT.get(size_preset, COMPACT_ICON_PT["medium"])
    return SIZE_PRESET_ICON_PT.get(size_preset, 16)


def effective_toolbar_height_pt(density: str, size_preset: str) -> int:
    """Single-row target/budget height helper (must NOT be passed to ``QToolBar.setMaximumHeight``)."""
    if density == "short_labels":
        return SHORT_LABELS_MAX_HEIGHT_PT
    if density == "compact":
        return 40 if size_preset == "small" else (42 if size_preset == "medium" else 44)
    return SIZE_PRESET_HEIGHT_PT.get(size_preset, 42)


def theme_colors(night_mode: bool) -> dict[str, str]:
    """Explicit light/dark palette colors for QtAwesome icons and toolbar QSS."""
    if night_mode:
        return {
            "bg": "#272828",
            "fg": "#e6e6e6",
            "fg_disabled": "#6e7072",
            "hover_bg": "#383a3c",
            "checked_bg": "#4a4d50",
            "border": "#3c3e40",
        }
    return {
        "bg": "#f5f5f5",
        "fg": "#1e1e1e",
        "fg_disabled": "#9e9e9e",
        "hover_bg": "#e4e4e4",
        "checked_bg": "#d5e4f5",
        "border": "#d0d0d0",
    }


def is_pointer_event(event: Any) -> bool:
    """PyQt6 preserves the input device on mouse events synthesized from touch."""
    device = getattr(event, "deviceType", None)
    if not device or getattr(device(), "name", None) not in ("Mouse", "TouchPad"):
        return False
    source = getattr(event, "source", None)
    return source is None or getattr(source(), "name", None) == "MouseEventNotSynthesized"


def build_toolbar_qss(
    *,
    night_mode: bool,
    density: str = "full_labels",
    size_preset: str = "medium",
    selection_dimming: bool = True,
) -> str:
    """Build valid Qt 6 QSS with zero ``!important`` declarations."""
    c = theme_colors(night_mode)
    press = "#4a4d50" if night_mode else "#ffffff"
    cue = "#82bdff" if night_mode else "#155dac"
    pad_x = SHORT_LABELS_MAX_PAD_X_PT if density == "short_labels" else 6
    pad_y = 2 if density == "short_labels" else (6 if density == "compact" else 3)
    spacing = SHORT_LABELS_SPACING_PT if density == "short_labels" else 0
    margin_h = 2 if density == "short_labels" else 4
    btn_min_h_rule = (
        f" min-height: {COMPACT_BUTTON_CONTENT_HEIGHT_PT.get(size_preset, COMPACT_BUTTON_CONTENT_HEIGHT_PT['medium'])}px;"
        if density == "compact"
        else ""
    )
    dim_rule = (
        f"QToolButton:disabled {{ color: {c['fg_disabled']}; }}"
        if selection_dimming
        else f"QToolButton:disabled {{ color: {c['fg']}; }}"
    )
    return (
        f"QToolBar#KiokuFastbar {{"
        f" background-color: {c['bg']};"
        f" border: 0px;"
        f" border-bottom: 1px solid {c['border']};"
        f" spacing: {spacing}px;"
        f" padding: 0px {margin_h}px;"
        f"}}"
        f" QToolBar#KiokuFastbar QToolButton {{"
        f" background-color: transparent;"
        f" color: {c['fg']};"
        f" border: 0px;"
        f" border-radius: 4px;"
        f" padding: {pad_y}px {pad_x}px;"
        f" margin: 0px;"
        f"{btn_min_h_rule}"
        f"}}"
        f" QToolBar#KiokuFastbar QToolButton::menu-indicator {{"
        f" image: none;"
        f" width: 0px;"
        f"}}"
        f" QToolBar#KiokuFastbar QToolButton:checked {{"
        f" background-color: {c['checked_bg']};"
        f"}}"
        # Take the underline out of existing padding so checking Susp never resizes it.
        f" QToolBar#KiokuFastbar QToolButton[fastbarSuspend=true]:checked {{"
        f" background-color: transparent; border-bottom: 2px solid {cue};"
        f" padding-bottom: {pad_y - 2}px;"
        f"}}"
        f" QToolBar#KiokuFastbar QToolButton[fastbarPointer=true]:enabled:hover:!checked:!pressed,"
        f" QToolBar#KiokuFastbar QToolButton[fastbarPointer=true][fastbarSuspend=true]:enabled:hover:!pressed {{"
        f" background-color: {c['hover_bg']};"
        f"}}"
        f" QToolBar#KiokuFastbar QToolButton:enabled:pressed {{"
        f" background-color: {press};"
        f"}}"
        f" {dim_rule}"
    )


def compute_render_signature(
    *,
    active_profile: str,
    profile_config: dict[str, Any],
    night_mode: bool,
    presence_map: dict[str, bool],
    flag_labels: tuple[tuple[int, str], ...] = (),
) -> tuple[Any, ...]:
    """Anti-thrash signature; ordinary resizes not crossing breakpoint avoid rebuilds."""
    return (
        active_profile,
        json.dumps(profile_config, sort_keys=True, separators=(",", ":")),
        bool(night_mode),
        tuple(sorted((k, bool(v)) for k, v in presence_map.items())),
        tuple(flag_labels),
    )


def format_compact_label(label: str) -> str:
    if " " in label:
        return label.replace(" ", "\n", 1)
    return label


def action_display_label(action_id: str, density: str, *, override_label: Optional[str] = None) -> str:
    spec = ACTION_SPECS[action_id]
    base = override_label if override_label else spec.full_label
    if density == "short_labels":
        return spec.short_label
    if density == "compact":
        return ""
    return base


def group_display_label(group_id: str, density: str) -> str:
    spec = GROUP_SPECS[group_id]
    if density == "short_labels":
        return spec.short_label
    if density == "compact":
        return ""
    return spec.full_label


@dataclass
class OwnedToolbarItems:
    """Tracks toolbar-created Qt actions, menus, and signal connections for explicit disposal."""

    proxy_actions: list[Any] = field(default_factory=list)
    group_actions: list[Any] = field(default_factory=list)
    menus: list[Any] = field(default_factory=list)
    buttons: list[tuple[Any, Any]] = field(default_factory=list)
    connections: list[tuple[Any, Any]] = field(default_factory=list)


def dispose_toolbar_items(
    toolbar: Any,
    owned_items: OwnedToolbarItems,
    *,
    is_deleted: Callable[[Any], bool] = lambda _obj: False,
) -> None:
    """Explicitly disconnect, detach, and schedule ``deleteLater()`` on replaced toolbar items."""
    for sig, slot in list(owned_items.connections):
        try:
            sig.disconnect(slot)
        except Exception:
            pass
    owned_items.connections.clear()
    owned_items.buttons.clear()

    toolbar_alive = toolbar is not None and not is_deleted(toolbar)

    for group_act in list(owned_items.group_actions):
        if group_act is None or is_deleted(group_act):
            continue
        if toolbar_alive and hasattr(toolbar, "removeAction"):
            try:
                toolbar.removeAction(group_act)
            except Exception:
                pass
        if hasattr(group_act, "setMenu"):
            try:
                group_act.setMenu(None)
            except Exception:
                pass

    for menu in list(owned_items.menus):
        if menu is None or is_deleted(menu):
            continue
        if hasattr(menu, "close"):
            try:
                menu.close()
            except Exception:
                pass
        if hasattr(menu, "clear"):
            try:
                menu.clear()
            except Exception:
                pass
        if hasattr(menu, "deleteLater"):
            try:
                menu.deleteLater()
            except Exception:
                pass

    for act in list(owned_items.proxy_actions):
        if act is None or is_deleted(act):
            continue
        if toolbar_alive and hasattr(toolbar, "removeAction"):
            try:
                toolbar.removeAction(act)
            except Exception:
                pass
        if hasattr(act, "setParent"):
            try:
                act.setParent(None)
            except Exception:
                pass
        if hasattr(act, "deleteLater"):
            try:
                act.deleteLater()
            except Exception:
                pass

    for group_act in list(owned_items.group_actions):
        if group_act is None or is_deleted(group_act):
            continue
        if hasattr(group_act, "setParent"):
            try:
                group_act.setParent(None)
            except Exception:
                pass
        if hasattr(group_act, "deleteLater"):
            try:
                group_act.deleteLater()
            except Exception:
                pass

    owned_items.proxy_actions.clear()
    owned_items.group_actions.clear()
    owned_items.menus.clear()


def populate_toolbar_slots(
    toolbar: Any,
    slots: list[ToolbarSlot],
    *,
    browser: Any,
    density: str,
    size_preset: str,
    night_mode: bool,
    icon_factory: Callable[[str, str, str], Any],
    action_factory: Callable[[Any, str], Any],
    menu_factory: Callable[[Any], Any],
    on_trigger_action: Callable[[str], None],
    on_before_menu_show: Optional[Callable[[str], None]] = None,
    instant_popup_setter: Optional[Callable[[Any], None]] = None,
    no_focus_setter: Optional[Callable[[Any], None]] = None,
    override_labels: Optional[dict[str, str]] = None,
    override_colors: Optional[dict[str, tuple[str, str]]] = None,
    owned_items: Optional[OwnedToolbarItems] = None,
) -> tuple[dict[str, Any], dict[str, tuple[Any, tuple[str, ...]]]]:
    """Populate a QToolBar strictly via ``addAction`` (native Qt 6 overflow compatible)."""
    colors = theme_colors(night_mode)
    fg = colors["fg"]
    fg_dis = colors["fg_disabled"]

    proxies: dict[str, Any] = {}
    dropdowns: dict[str, tuple[Any, tuple[str, ...]]] = {}

    def _make_proxy(action_id: str, *, in_menu: bool = False) -> Any:
        spec = ACTION_SPECS[action_id]
        override_lbl = override_labels.get(action_id) if override_labels else None
        if in_menu and density in ("compact", "short_labels"):
            label = override_lbl or spec.full_label
        else:
            label = action_display_label(action_id, density, override_label=override_lbl)
        act = action_factory(toolbar, label)
        act.setObjectName(f"kiokuFastbarAction_{action_id}")
        act.setToolTip(override_lbl or spec.full_label)
        if spec.icon:
            ic_fg, ic_dis = (override_colors.get(action_id) if override_colors else None) or (fg, fg_dis)
            act.setIcon(icon_factory(spec.icon, ic_fg, ic_dis))
        trigger_slot = lambda _checked=False, aid=action_id: on_trigger_action(aid)
        act.triggered.connect(trigger_slot)
        if owned_items is not None:
            owned_items.proxy_actions.append(act)
            owned_items.connections.append((act.triggered, trigger_slot))
        proxies[action_id] = act
        return act

    for slot in slots:
        if isinstance(slot, ButtonSlot):
            act = _make_proxy(slot.action_id, in_menu=False)
            toolbar.addAction(act)
            btn = toolbar.widgetForAction(act) if hasattr(toolbar, "widgetForAction") else None
            if btn is not None and owned_items is not None:
                owned_items.buttons.append((btn, None))
                if slot.action_id == "toggle_suspend" and hasattr(btn, "setProperty"):
                    btn.setProperty("fastbarSuspend", True)
            if btn is not None and no_focus_setter is not None:
                no_focus_setter(btn)
        elif isinstance(slot, GroupDropdownSlot):
            gspec = GROUP_SPECS[slot.group_id]
            group_act = action_factory(toolbar, group_display_label(slot.group_id, density))
            group_act.setObjectName(f"kiokuFastbarGroup_{slot.group_id}")
            group_act.setToolTip(gspec.full_label)
            if gspec.icon:
                group_act.setIcon(icon_factory(gspec.icon, fg, fg_dis))
            menu = menu_factory(toolbar)
            if owned_items is not None:
                owned_items.group_actions.append(group_act)
                owned_items.menus.append(menu)
            if hasattr(menu, "setObjectName"):
                menu.setObjectName(f"kiokuFastbarMenu_{slot.group_id}")
            if on_before_menu_show is not None and hasattr(menu, "aboutToShow"):
                show_slot = lambda gid=slot.group_id: on_before_menu_show(gid)
                menu.aboutToShow.connect(show_slot)
                if owned_items is not None:
                    owned_items.connections.append((menu.aboutToShow, show_slot))
            for mid in slot.member_ids:
                child_act = _make_proxy(mid, in_menu=True)
                menu.addAction(child_act)
            group_act.setMenu(menu)
            toolbar.addAction(group_act)
            btn = toolbar.widgetForAction(group_act) if hasattr(toolbar, "widgetForAction") else None
            if btn is not None:
                if owned_items is not None:
                    owned_items.buttons.append((btn, menu))
                if instant_popup_setter is not None:
                    instant_popup_setter(btn)
                if no_focus_setter is not None:
                    no_focus_setter(btn)
            dropdowns[slot.group_id] = (group_act, slot.member_ids)

    return proxies, dropdowns


# PR 4: Bottom docking, Kioku safe-area handling, conditional horizontal scroll,
# foreground window tracking (B3), and keyboard auto-hide state machine.


def should_enable_scroll(content_width: float, viewport_width: float) -> bool:
    """Activate horizontal scrolling strictly when content overflows viewport."""
    return float(content_width) > float(viewport_width)


def effective_max_height(base_max_height: int, pad_bottom: int) -> int:
    """Height-budget helper including bottom safe-area inset.

    Must NOT be passed to ``QToolBar.setMaximumHeight`` on the outer toolbar,
    so native Qt ``»`` overflow expansion is never hard-clipped.
    """
    return int(base_max_height) + max(0, int(pad_bottom))


def build_scroll_wrapper_qss(*, night_mode: bool) -> str:
    """Valid Qt 6 QSS (zero ``!important``) for the outer QToolBar wrapping QScrollArea."""
    c = theme_colors(night_mode)
    return (
        f"QToolBar#KiokuFastbar {{"
        f" background-color: {c['bg']};"
        f" border: 0px;"
        f" border-bottom: 1px solid {c['border']};"
        f" padding: 0px;"
        f" margin: 0px;"
        f"}}"
    )


def measure_toolbar_content_width(toolbar: Any) -> int:
    """Measure margin-free toolbar content width without resizing any parent window."""
    if toolbar is None or _is_obj_deleted(toolbar):
        return 0
    if callable(getattr(toolbar, "ensurePolished", None)):
        try:
            toolbar.ensurePolished()
        except (AttributeError, RuntimeError):
            pass

    btn_sum = 0
    actions_fn = getattr(toolbar, "actions", None)
    widget_for_fn = getattr(toolbar, "widgetForAction", None)
    if callable(actions_fn) and callable(widget_for_fn):
        try:
            acts = list(actions_fn())
        except (AttributeError, RuntimeError, TypeError):
            acts = []
        for act in acts:
            try:
                w = widget_for_fn(act)
                if w is not None and not _is_obj_deleted(w) and callable(getattr(w, "sizeHint", None)):
                    sh = w.sizeHint()
                    ww = int(sh.width()) if sh is not None and callable(getattr(sh, "width", None)) else 0
                    if ww > 0:
                        btn_sum += ww
            except (AttributeError, RuntimeError, TypeError, ValueError):
                continue

    hint_w = 0
    size_hint_fn = getattr(toolbar, "sizeHint", None)
    if callable(size_hint_fn):
        try:
            sh = size_hint_fn()
            raw_w = int(sh.width()) if sh is not None and callable(getattr(sh, "width", None)) else 0
            margins_w = 0
            margins_fn = getattr(toolbar, "contentsMargins", None)
            if callable(margins_fn):
                m = margins_fn()
                if m is not None:
                    left = int(m.left()) if callable(getattr(m, "left", None)) else 0
                    right = int(m.right()) if callable(getattr(m, "right", None)) else 0
                    margins_w = max(0, left) + max(0, right)
            hint_w = max(0, raw_w - margins_w)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            hint_w = 0

    return max(hint_w, btn_sum)


_EDITABLE_CLASS_NAMES: frozenset[str] = frozenset({
    "QLineEdit",
    "QTextEdit",
    "QPlainTextEdit",
    "QAbstractSpinBox",
    "QSpinBox",
    "QDoubleSpinBox",
    "QDateTimeEdit",
})


def is_editable_widget(widget: Any, *, wa_input_method_enabled: Any = None) -> bool:
    """Detect whether ``widget`` accepts text input for the ``im is None`` fallback."""
    if widget is None or _is_obj_deleted(widget):
        return False
    is_ro = getattr(widget, "isReadOnly", None)
    if callable(is_ro):
        try:
            if bool(is_ro()):
                return False
        except (AttributeError, RuntimeError):
            return False
    is_ed = getattr(widget, "isEditable", None)
    if callable(is_ed):
        try:
            return bool(is_ed())
        except (AttributeError, RuntimeError):
            return False
    for cls in type(widget).__mro__:
        if cls.__name__ in _EDITABLE_CLASS_NAMES:
            return True
    test_attr = getattr(widget, "testAttribute", None)
    if callable(test_attr):
        wa_flag = wa_input_method_enabled
        if wa_flag is None:
            try:
                from aqt.qt import Qt as _Qt  # type: ignore[import-not-found]

                wa_flag = getattr(getattr(_Qt, "WidgetAttribute", None), "WA_InputMethodEnabled", None)
            except ImportError:
                wa_flag = None
        if wa_flag is not None:
            try:
                if bool(test_attr(wa_flag)):
                    return True
            except (AttributeError, RuntimeError, TypeError):
                return False
    return False


def is_browser_search_edit_widget(browser: Any, widget: Any) -> bool:
    """Return True if ``widget`` is ``browser.form.searchEdit`` or its lineEdit/child."""
    if browser is None or widget is None or _is_obj_deleted(browser) or _is_obj_deleted(widget):
        return False
    form = getattr(browser, "form", None)
    search_edit = getattr(form, "searchEdit", None) if form is not None else None
    if search_edit is None or _is_obj_deleted(search_edit):
        return False
    if widget is search_edit:
        return True
    le_fn = getattr(search_edit, "lineEdit", None)
    if callable(le_fn):
        try:
            if widget is le_fn():
                return True
        except (AttributeError, RuntimeError):
            pass
    cur = widget
    for _ in range(4):
        parent_fn = getattr(cur, "parent", None)
        if not callable(parent_fn):
            break
        try:
            cur = parent_fn()
        except (AttributeError, RuntimeError):
            break
        if cur is None or _is_obj_deleted(cur):
            break
        if cur is search_edit:
            return True
    return False


def usable_viewport_width(browser_width: float, left_margin: int, right_margin: int) -> int:
    """Subtract horizontal safe-area insets from browser width for margin-free overflow checks."""
    return max(0, int(browser_width) - max(0, int(left_margin)) - max(0, int(right_margin)))


def _margins_to_tuple(margins: Any) -> tuple[int, int, int, int]:
    if isinstance(margins, tuple) and len(margins) == 4:
        return (int(margins[0]), int(margins[1]), int(margins[2]), int(margins[3]))
    left = int(margins.left()) if callable(getattr(margins, "left", None)) else 0
    top = int(margins.top()) if callable(getattr(margins, "top", None)) else 0
    right = int(margins.right()) if callable(getattr(margins, "right", None)) else 0
    bottom = int(margins.bottom()) if callable(getattr(margins, "bottom", None)) else 0
    return (left, top, right, bottom)


def query_safe_area_margins(
    browser: Any,
    *,
    kioku_safe_area: Optional[Callable[[Any], Any]] = None,
) -> tuple[int, int, int, int]:
    """Query Kioku safe area first; fall back to Qt windowHandle only if unavailable/raises.

    Treats ``QMargins(0, 0, 0, 0)`` returned by ``kioku.windows.safe_area(browser)``
    as an authoritative valid result so Fastbar never double-pads.
    """
    provider = kioku_safe_area
    if provider is None:
        try:
            import kioku.windows as kw  # type: ignore[import-not-found]

            provider = getattr(kw, "safe_area", None)
        except ImportError:
            provider = None

    if callable(provider):
        try:
            m = provider(browser)
            if m is not None:
                return _margins_to_tuple(m)
        except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
            logger.debug("Kioku Fastbar: kioku.windows.safe_area failed, falling back to Qt: %s", exc)

    handle = browser.windowHandle() if callable(getattr(browser, "windowHandle", None)) else None
    safe_fn = getattr(handle, "safeAreaMargins", None) if handle is not None else None
    if callable(safe_fn):
        try:
            return _margins_to_tuple(safe_fn())
        except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
            logger.debug("Kioku Fastbar: windowHandle().safeAreaMargins() failed: %s", exc)
    return (0, 0, 0, 0)


def _is_obj_deleted(obj: Any) -> bool:
    if obj is None:
        return True
    try:
        import sip  # type: ignore[import-not-found]

        return bool(sip.isdeleted(obj))
    except (ImportError, TypeError):
        pass
    try:
        from PyQt6 import sip as qt_sip  # type: ignore[import-not-found]

        return bool(qt_sip.isdeleted(obj))
    except (ImportError, TypeError):
        pass
    return bool(getattr(obj, "_sip_deleted", False))


def _make_weak_ref(
    win: Any,
    callback: Optional[Callable[[Any], None]] = None,
) -> Callable[[], Any]:
    import weakref

    try:
        return weakref.ref(win, callback) if callback is not None else weakref.ref(win)
    except TypeError:
        return lambda: win


class ForegroundWindowTracker:
    """Weak-ref-only foreground top-level window order tracker (B3).

    - Tracks top-level ``Window`` / ``Dialog`` widgets (excludes ``Popup`` / ``ToolTip``).
    - ``Close`` is treated as a request only: never removes/demotes on ``Close``.
      Schedules a guarded post-event visibility check superseded by later ``Show``/activation.
    - Compares stable window identities; ANY order/membership change (including non-Browser
      Show/Hide/destruction and lazy pruning inside ``front()``) notifies listeners to
      recalculate ownership for ALL live Browsers, guarded against recursion.
    """

    def __init__(
        self,
        *,
        allowed_types: tuple[str, ...] = ("Window", "Dialog"),
        schedule_fn: Optional[Callable[[Callable[[], None]], None]] = None,
    ) -> None:
        self._allowed_types = allowed_types
        self._schedule_fn = schedule_fn
        # Entries: list of (stable_id, weak_ref_callable) ordered bottom -> front.
        self._order: list[tuple[int, Callable[[], Any]]] = []
        self._destroyed_slots: dict[int, tuple[Callable[[], Any], Callable[..., None]]] = {}
        self._window_gen: dict[int, int] = {}
        self._next_gen: int = 0
        self._listeners: list[Callable[[], None]] = []
        self._last_snapshot: tuple[int, ...] = ()
        self._notifying: bool = False
        self._dirty_during_notify: bool = False

    def add_listener(self, fn: Callable[[], None]) -> None:
        if fn not in self._listeners:
            self._listeners.append(fn)

    def remove_listener(self, fn: Callable[[], None]) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    def _is_trackable(self, win: Any) -> bool:
        if win is None or _is_obj_deleted(win):
            return False
        is_win_fn = getattr(win, "isWindow", None)
        if callable(is_win_fn):
            try:
                if not bool(is_win_fn()):
                    return False
            except (AttributeError, RuntimeError):
                return False
        wtype_fn = getattr(win, "windowType", None)
        if callable(wtype_fn):
            wtype = wtype_fn()
            name = getattr(wtype, "name", None) or str(wtype)
            if name in ("Popup", "ToolTip") or name not in self._allowed_types:
                return False
        return True

    def _is_live_visible(self, win: Any) -> bool:
        if win is None or _is_obj_deleted(win):
            return False
        vis_fn = getattr(win, "isVisible", None)
        if not callable(vis_fn):
            return False
        try:
            return bool(vis_fn())
        except (AttributeError, RuntimeError) as exc:
            logger.debug("Kioku Fastbar: isVisible() failed on tracked window: %s", exc)
            return False

    def _bump_gen(self, wid: int) -> int:
        self._next_gen += 1
        self._window_gen[wid] = self._next_gen
        return self._next_gen

    def _current_ids(self) -> tuple[int, ...]:
        return tuple(wid for wid, _ref in self._order)

    def _disconnect_destroyed(self, wid: int) -> None:
        entry = self._destroyed_slots.pop(wid, None)
        if entry is None:
            return
        ref, slot = entry
        w = ref()
        if w is None or _is_obj_deleted(w):
            return
        try:
            sig = getattr(w, "destroyed", None)
            disconnect_fn = getattr(sig, "disconnect", None)
            if callable(disconnect_fn):
                disconnect_fn(slot)
        except (RuntimeError, TypeError) as exc:
            logger.debug("Kioku Fastbar: destroyed.disconnect skipped for %s: %s", wid, exc)

    def _disconnect_all_destroyed(self) -> None:
        for wid in list(self._destroyed_slots):
            self._disconnect_destroyed(wid)

    def _track_window(self, win: Any) -> tuple[int, Callable[[], Any]]:
        import weakref

        wid = id(win)
        existing_ref: Optional[Callable[[], Any]] = None
        for existing_wid, ref in self._order:
            if existing_wid == wid:
                if ref() is win:
                    existing_ref = ref
                break
        if existing_ref is None:
            self._disconnect_destroyed(wid)
            tracker_ref = weakref.ref(self)

            def _on_ref_dead(_dead_ref: Any) -> None:
                tracker = tracker_ref()
                if tracker is not None:
                    tracker.on_destroyed(wid)

            existing_ref = _make_weak_ref(win, _on_ref_dead)

        slot_entry = self._destroyed_slots.get(wid)
        if slot_entry is not None and slot_entry[0]() is not win:
            self._disconnect_destroyed(wid)
            slot_entry = None
        if slot_entry is None:
            try:
                sig = getattr(win, "destroyed", None)
                connect_fn = getattr(sig, "connect", None)
                if callable(connect_fn):
                    tracker_ref = weakref.ref(self)

                    def _on_destroyed_signal(*_args: Any) -> None:
                        tracker = tracker_ref()
                        if tracker is not None:
                            tracker.on_destroyed(wid)

                    connect_fn(_on_destroyed_signal)
                    self._destroyed_slots[wid] = (existing_ref, _on_destroyed_signal)
            except (RuntimeError, TypeError) as exc:
                logger.debug("Kioku Fastbar: destroyed.connect skipped for %s: %s", wid, exc)
        return wid, existing_ref

    def _prune_unlocked(self) -> bool:
        new_order: list[tuple[int, Callable[[], Any]]] = []
        changed = False
        for wid, ref in self._order:
            w = ref()
            if self._is_live_visible(w):
                new_order.append((wid, ref))
            else:
                changed = True
                self._window_gen.pop(wid, None)
                self._disconnect_destroyed(wid)
        self._order = new_order
        return changed

    def _notify_if_changed(self) -> None:
        snap = self._current_ids()
        if snap == self._last_snapshot:
            return
        self._last_snapshot = snap
        if self._notifying:
            self._dirty_during_notify = True
            return
        self._notifying = True
        try:
            while True:
                self._dirty_during_notify = False
                for fn in list(self._listeners):
                    fn()
                if not self._dirty_during_notify:
                    break
        finally:
            self._notifying = False

    def seed(self, top_level_widgets: Any, active_window: Any = None) -> None:
        self._disconnect_all_destroyed()
        self._order.clear()
        self._window_gen.clear()
        seen: set[int] = set()
        for w in top_level_widgets:
            if self._is_trackable(w) and self._is_live_visible(w) and w is not active_window:
                wid, ref = self._track_window(w)
                if wid not in seen:
                    seen.add(wid)
                    self._order.append((wid, ref))
                    self._bump_gen(wid)
        if active_window is not None and self._is_trackable(active_window) and self._is_live_visible(active_window):
            wid, ref = self._track_window(active_window)
            if wid not in seen:
                seen.add(wid)
                self._order.append((wid, ref))
                self._bump_gen(wid)
        self._notify_if_changed()

    def promote(self, win: Any) -> None:
        """Promote window to front on Show, WindowActivate, or valid focusWindowChanged."""
        if not self._is_trackable(win) or not self._is_live_visible(win):
            return
        self._prune_unlocked()
        wid, ref = self._track_window(win)
        # Supersede any stale post-close check for this window.
        self._bump_gen(wid)
        self._order = [(i, r) for i, r in self._order if i != wid]
        self._order.append((wid, ref))
        self._notify_if_changed()

    def on_focus_window_changed(self, win: Any, active_window: Any) -> None:
        if win is not None and active_window is not None:
            self.promote(active_window)

    def on_hide(self, win: Any) -> None:
        if win is None:
            return
        wid = id(win)
        # Remove only if window is genuinely hidden/dead.
        if self._is_live_visible(win):
            self._prune_unlocked()
            self._notify_if_changed()
            return
        self._order = [(i, r) for i, r in self._order if i != wid]
        self._window_gen.pop(wid, None)
        self._disconnect_destroyed(wid)
        self._prune_unlocked()
        self._notify_if_changed()

    def on_close_request(self, win: Any) -> None:
        """Close is a request only — keep current rank and schedule guarded post-event check."""
        if not self._is_trackable(win):
            return
        wid = id(win)
        gen = self._bump_gen(wid)
        ref = _make_weak_ref(win)

        def _post_close_check() -> None:
            # Ignore stale check if a later Show/activation superseded it.
            if self._window_gen.get(wid) != gen:
                return
            w = ref()
            if not self._is_live_visible(w):
                self._order = [(i, r) for i, r in self._order if i != wid]
                self._window_gen.pop(wid, None)
                self._disconnect_destroyed(wid)
            self._prune_unlocked()
            self._notify_if_changed()

        if self._schedule_fn is not None:
            self._schedule_fn(_post_close_check)

    def on_destroyed(self, win_id: int) -> None:
        self._order = [(i, r) for i, r in self._order if i != win_id]
        self._window_gen.pop(win_id, None)
        self._disconnect_destroyed(win_id)
        self._prune_unlocked()
        self._notify_if_changed()

    def front(self) -> Any:
        """Return current frontmost live visible window, lazily pruning and notifying on change."""
        pruned = self._prune_unlocked()
        if pruned or self._current_ids() != self._last_snapshot:
            self._notify_if_changed()
        if not self._order:
            return None
        return self._order[-1][1]()

    def ordered_windows(self) -> list[Any]:
        pruned = self._prune_unlocked()
        if pruned or self._current_ids() != self._last_snapshot:
            self._notify_if_changed()
        out = []
        for _wid, ref in self._order:
            w = ref()
            if w is not None:
                out.append(w)
        return out

    def clear(self) -> None:
        self._disconnect_all_destroyed()
        self._order.clear()
        self._window_gen.clear()
        self._listeners.clear()
        self._last_snapshot = ()


def resolve_keyboard_owner_window(
    focus_widget: Any,
    active_modal: Any,
    active_window: Any,
    foreground_window: Any,
    app_is_foreground: bool,
) -> Any:
    """Exact 6-step deterministic keyboard owner resolver."""
    if not app_is_foreground:
        return None
    if active_modal is not None and not _is_obj_deleted(active_modal) and bool(active_modal.isVisible()):
        return active_modal
    if focus_widget is not None and not _is_obj_deleted(focus_widget):
        win_fn = getattr(focus_widget, "window", None)
        focus_win = win_fn() if callable(win_fn) else None
        if focus_win is not None and not _is_obj_deleted(focus_win) and bool(focus_win.isVisible()):
            return focus_win
    if active_window is not None and not _is_obj_deleted(active_window) and bool(active_window.isVisible()):
        return active_window
    if foreground_window is not None and not _is_obj_deleted(foreground_window) and bool(foreground_window.isVisible()):
        return foreground_window
    return None


class KeyboardAutoHideController:
    """Tracks ``effective_visible = user_visible and not keyboard_hidden`` per Browser.

    Never mutates ``user_visible``. Active only on ``mobile`` profile with
    ``keyboard_auto_hide == True``.
    """

    def __init__(self, tracker: ForegroundWindowTracker) -> None:
        self._tracker = tracker
        self._entries: dict[
            int, tuple[Callable[[], Any], Callable[[bool], None], Optional[Callable[[Any, Any], bool]]]
        ] = {}
        self._keyboard_hidden: dict[int, bool] = {}
        self._profile_active: dict[int, tuple[str, bool]] = {}
        self._app_is_foreground: bool = True
        self._im_visible: Optional[bool] = False  # None means inputMethod() unavailable -> editable fallback
        self._editable_focused: dict[int, bool] = {}
        self._state_getter: Optional[Callable[[], tuple[Any, Any, Any]]] = None
        self._tracker.add_listener(self.recompute_all)

    def set_state_getter(self, getter: Callable[[], tuple[Any, Any, Any]]) -> None:
        """Supply ``() -> (focus_widget, active_modal, active_window)``."""
        self._state_getter = getter

    def register_browser(
        self,
        browser: Any,
        *,
        on_effective_change: Callable[[bool], None],
        active_profile: str,
        keyboard_auto_hide: bool,
        automatic_search: Optional[Callable[[Any, Any], bool]] = None,
    ) -> None:
        bid = id(browser)
        self._entries[bid] = (_make_weak_ref(browser), on_effective_change, automatic_search)
        self._profile_active[bid] = (active_profile, bool(keyboard_auto_hide))
        self._keyboard_hidden.setdefault(bid, False)

    def unregister_browser(self, browser_id: int) -> None:
        self._entries.pop(browser_id, None)
        self._keyboard_hidden.pop(browser_id, None)
        self._profile_active.pop(browser_id, None)
        self._editable_focused.pop(browser_id, None)

    def update_browser_policy(self, browser_id: int, active_profile: str, keyboard_auto_hide: bool) -> None:
        self._profile_active[browser_id] = (active_profile, bool(keyboard_auto_hide))
        if active_profile != "mobile" or not keyboard_auto_hide:
            self._set_hidden(browser_id, False)
        else:
            self.recompute_for(browser_id)

    def is_keyboard_hidden(self, browser_id: int) -> bool:
        return bool(self._keyboard_hidden.get(browser_id, False))

    @staticmethod
    def effective_visible(user_visible: bool, keyboard_hidden: bool) -> bool:
        return bool(user_visible) and not bool(keyboard_hidden)

    def set_app_foreground(self, is_fg: bool) -> None:
        self._app_is_foreground = bool(is_fg)
        self.recompute_all()

    def set_im_visible(self, visible: Optional[bool]) -> None:
        self._im_visible = visible
        self.recompute_all()

    def registered_browser_ids(self) -> tuple[int, ...]:
        return tuple(self._entries.keys())

    def has_input_method(self) -> bool:
        return self._im_visible is not None

    def set_editable_focus(self, browser_id: int, focused: bool, *, is_initial_setup_search: bool = False) -> None:
        # Activation and focusChanged can describe the same uninterrupted setup focus.
        self._editable_focused[browser_id] = bool(focused and not is_initial_setup_search)
        if self._im_visible is None:
            self.recompute_for(browser_id)

    def _set_hidden(self, browser_id: int, hidden: bool) -> None:
        prev = self._keyboard_hidden.get(browser_id, False)
        self._keyboard_hidden[browser_id] = bool(hidden)
        entry = self._entries.get(browser_id)
        if entry is not None and prev != bool(hidden):
            entry[1](bool(hidden))

    def recompute_for(self, browser_id: int) -> None:
        entry = self._entries.get(browser_id)
        if entry is None:
            return
        browser = entry[0]()
        if browser is None or _is_obj_deleted(browser):
            self.unregister_browser(browser_id)
            return
        profile, enabled = self._profile_active.get(browser_id, ("desktop", False))
        try:
            b_visible = bool(browser.isVisible())
        except (AttributeError, RuntimeError):
            self.unregister_browser(browser_id)
            return
        if profile != "mobile" or not enabled or not self._app_is_foreground or not b_visible:
            self._set_hidden(browser_id, False)
            return

        focus_w, modal, active_w = self._state_getter() if self._state_getter is not None else (None, None, None)
        fg_win = self._tracker.front()
        owner = resolve_keyboard_owner_window(focus_w, modal, active_w, fg_win, self._app_is_foreground)

        if self._im_visible is not None:
            automatic_search = entry[2]
            should_hide = (
                bool(self._im_visible) and owner is browser
                and not (automatic_search and automatic_search(focus_w, active_w))
            )
        else:
            # Editable-focus fallback ONLY when inputMethod() is unavailable (None).
            should_hide = bool(self._editable_focused.get(browser_id, False)) and (owner is browser)
        self._set_hidden(browser_id, should_hide)

    def recompute_all(self) -> None:
        for bid in list(self._entries):
            self.recompute_for(bid)

    def cleanup(self) -> None:
        self._tracker.remove_listener(self.recompute_all)
        self._entries.clear()
        self._keyboard_hidden.clear()
        self._profile_active.clear()
        self._editable_focused.clear()
