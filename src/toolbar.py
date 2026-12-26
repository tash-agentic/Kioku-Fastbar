# -*- coding: utf-8 -*-
"""Toolbar stylesheet builder, icon color palette, render signature, and Qt 6
toolbar builder for Kioku Fastbar.

Zero ``!important`` QSS declarations. All slots attach via ``QToolBar.addAction``
(never ``addWidget`` / ``QWidgetAction``) for native Qt 6 overflow compatibility.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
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


def build_toolbar_qss(
    *,
    night_mode: bool,
    density: str = "full_labels",
    size_preset: str = "medium",
    selection_dimming: bool = True,
) -> str:
    """Build valid Qt 6 QSS with zero ``!important`` declarations."""
    c = theme_colors(night_mode)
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
        f" QToolBar#KiokuFastbar QToolButton:hover {{"
        f" background-color: {c['hover_bg']};"
        f"}}"
        f" QToolBar#KiokuFastbar QToolButton:checked {{"
        f" background-color: {c['checked_bg']};"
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
                if instant_popup_setter is not None:
                    instant_popup_setter(btn)
                if no_focus_setter is not None:
                    no_focus_setter(btn)
            dropdowns[slot.group_id] = (group_act, slot.member_ids)

    return proxies, dropdowns
