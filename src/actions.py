# -*- coding: utf-8 -*-
"""Authoritative action proxy engine, live table-backed predicates,
dropdown enablement, Toggle Bury fallback, and hardened Delete Note coordinator.

All core logic runs cleanly in headless Python using injected Qt adapters / fakes.
Never mutates shared native Browser QAction or sibling add-on QAction objects.
"""

from __future__ import annotations

import logging
import weakref
from dataclasses import dataclass
from typing import Any, Callable, Optional

from .config import (
    ACTION_SPECS,
    PR1_BUILTIN_ACTION_IDS,
    SIBLING_ACTION_IDS,
    is_exact_int,
)

FLAG_SWATCH_COLORS: dict[int, str] = {
    1: "#ff3b30",  # Red
    2: "#ff9500",  # Orange
    3: "#34c759",  # Green
    4: "#007aff",  # Blue
    5: "#ff2d55",  # Pink
    6: "#00b8d4",  # Turquoise
    7: "#af52de",  # Purple
}

logger = logging.getLogger(__name__)


def is_qt_deleted(obj: Any) -> bool:
    """Safely check whether a PyQt/sip wrapper has been destroyed."""
    if obj is None:
        return True
    try:
        import sip  # type: ignore[import-not-found]

        return bool(sip.isdeleted(obj))
    except Exception:
        pass
    try:
        from PyQt6 import sip as qt_sip  # type: ignore[import-not-found]

        return bool(qt_sip.isdeleted(obj))
    except Exception:
        pass
    return bool(getattr(obj, "_sip_deleted", False))


def _safe_table(browser: Any) -> Any:
    return getattr(browser, "table", None)


def table_len(browser: Any) -> int:
    table = _safe_table(browser)
    if table is None:
        return 0
    fn = getattr(table, "len", None)
    if not callable(fn):
        return 0
    try:
        return int(fn())
    except Exception:
        return 0


def table_len_selection(browser: Any) -> int:
    table = _safe_table(browser)
    if table is None:
        return 0
    fn = getattr(table, "len_selection", None)
    if not callable(fn):
        return 0
    try:
        return int(fn())
    except Exception:
        return 0


def table_has_current(browser: Any) -> bool:
    table = _safe_table(browser)
    if table is None:
        return False
    fn = getattr(table, "has_current", None)
    if not callable(fn):
        return False
    try:
        return bool(fn())
    except Exception:
        return False


def is_single_card_flag(browser: Any) -> bool:
    """Return bool(browser.singleCard), treating absent attribute as False."""
    return bool(getattr(browser, "singleCard", False))


def live_current_card(browser: Any) -> Any:
    """Query live current card via table.get_current_card() when available.

    Rejects stale cached ``browser.current_card`` after silent external deletion.
    """
    table = _safe_table(browser)
    get_cur = getattr(table, "get_current_card", None) if table is not None else None
    if callable(get_cur):
        try:
            return get_cur()
        except Exception:
            return None
    return getattr(browser, "current_card", None)


def live_single_selected_card(browser: Any) -> Any:
    """Query live single selected card via table.get_single_selected_card()."""
    table = _safe_table(browser)
    get_single = getattr(table, "get_single_selected_card", None) if table is not None else None
    if callable(get_single):
        try:
            return get_single()
        except Exception:
            return None
    return None


def resolve_native_action(browser: Any, action_id: str) -> Any:
    """Resolve the native or sibling QAction without mutating it."""
    spec = ACTION_SPECS.get(action_id)
    if spec is None:
        return None
    if spec.binding_kind == "sibling" and spec.sibling_attr:
        return getattr(browser, spec.sibling_attr, None)
    if spec.native_attr:
        form = getattr(browser, "form", None)
        if form is not None:
            return getattr(form, spec.native_attr, None)
    return None


def compute_presence_map(browser: Any, *, include_pr2: bool = True) -> dict[str, bool]:
    """Compute presence map separating availability from runtime enablement.

    PR 1 (``include_pr2=False``): 19 built-ins + 0..2 siblings (19-21 present, max 21).
    PR 2 (``include_pr2=True``): 31 built-ins + 0..2 siblings (31-33 present, max 33).
    """
    presence: dict[str, bool] = {}
    for aid, spec in ACTION_SPECS.items():
        if spec.binding_kind == "sibling":
            presence[aid] = resolve_native_action(browser, aid) is not None
        elif spec.pr2_deferred:
            presence[aid] = bool(include_pr2)
        else:
            presence[aid] = aid in PR1_BUILTIN_ACTION_IDS
    return presence


def is_editor_ready(browser: Any) -> bool:
    """Return True when browser editor is ready (NewEditor or Editor with non-None note)."""
    editor = getattr(browser, "editor", None)
    if editor is None:
        return False
    cls_name = type(editor).__name__
    if cls_name == "NewEditor" or hasattr(editor, "_saved_callbacks"):
        return True
    return getattr(editor, "note", None) is not None


def _menu_flag_enabled(browser: Any) -> bool:
    form = getattr(browser, "form", None)
    menu_flag = getattr(form, "menuFlag", None) if form is not None else None
    if menu_flag is None or is_qt_deleted(menu_flag):
        return False
    try:
        return bool(menu_flag.isEnabled())
    except (AttributeError, RuntimeError, TypeError) as exc:
        logger.debug("Kioku Fastbar: menuFlag.isEnabled() failed: %s", exc)
        return False


def get_flag_labels(mw_obj: Any = None, *, include_defaults: bool = True) -> dict[int, str]:
    """Omit fallback labels when a live native action can supply its own text."""
    labels = {
        idx: ACTION_SPECS[f"flag_{idx}"].full_label
        for idx in range(1, 8)
    } if include_defaults else {}
    flags_mgr = getattr(mw_obj, "flags", None) if mw_obj is not None else None
    all_fn = getattr(flags_mgr, "all", None) if flags_mgr is not None else None
    if not callable(all_fn):
        return labels
    try:
        for flag in all_fn():
            num = getattr(flag, "index", None)
            if num is None:
                num = getattr(flag, "number", None)
            label = getattr(flag, "label", None)
            if is_exact_int(num) and 1 <= num <= 7 and isinstance(label, str) and label.strip():
                labels[num] = label.strip()
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        logger.warning("Kioku Fastbar: failed to read dynamic flag labels from mw.flags.all(): %s", exc)
    return labels


def has_valid_editor_content(browser: Any) -> bool:
    """Editor-content eligibility separated from current editor pane visibility.

    Does NOT check ``editor_pane.isVisible()`` so ``Table Only -> Editor Only``
    can proceed whenever a valid single card is selected and the editor is ready.
    """
    form = getattr(browser, "form", None)
    splitter = getattr(form, "splitter", None) if form is not None else None
    if splitter is None or not hasattr(splitter, "count") or splitter.count() < 2:
        return False
    if splitter.widget(0) is None or splitter.widget(1) is None:
        return False
    if not is_single_card_flag(browser):
        return False
    if live_single_selected_card(browser) is None:
        return False
    return is_editor_ready(browser)


def _is_card_buried(card: Any) -> bool:
    if card is None:
        return False
    return getattr(card, "queue", None) in (-2, -3)


def _is_selection_currently_buried(browser: Any) -> bool:
    cur = live_current_card(browser)
    if cur is not None:
        return _is_card_buried(cur)
    table = _safe_table(browser)
    sel_fn = getattr(table, "get_selected_card_ids", None) if table is not None else None
    col = getattr(getattr(browser, "mw", None), "col", None)
    if callable(sel_fn) and col is not None:
        try:
            cids = list(sel_fn())
            if not cids:
                return False
            return all(_is_card_buried(col.get_card(cid)) for cid in cids)
        except Exception:
            return False
    return False


@dataclass(frozen=True)
class ActionRuntimeState:
    enabled: bool
    checked: bool = False
    checkable: bool = False
    tooltip: str = ""
    text: Optional[str] = None


def compute_action_state(
    action_id: str,
    browser: Any,
    *,
    native_action: Any = None,
    flag_labels: Optional[dict[int, str]] = None,
) -> ActionRuntimeState:
    """Single authoritative state evaluator per action.

    Computed predicates always take precedence over looser native QAction state.
    """
    spec = ACTION_SPECS.get(action_id)
    if spec is None:
        return ActionRuntimeState(enabled=False)

    if native_action is None and (spec.native_attr or spec.sibling_attr):
        native_action = resolve_native_action(browser, action_id)

    # Always-enabled computed built-ins
    if action_id in ("toggle_sidebar", "toggle_fastbar", "fastbar_settings"):
        checked = False
        checkable = False
        if action_id == "toggle_sidebar" and native_action is not None:
            try:
                checkable = bool(native_action.isCheckable())
                checked = bool(native_action.isChecked())
            except Exception:
                pass
        return ActionRuntimeState(enabled=True, checked=checked, checkable=checkable)

    # Toggle Bury: primary native mirror, conditional bool fallback when absent
    if action_id == "toggle_bury":
        if native_action is not None:
            return _mirror_native_state(native_action, fallback_tooltip=spec.full_label)
        has_sel = table_len_selection(browser) > 0
        buried = _is_selection_currently_buried(browser) if has_sel else False
        return ActionRuntimeState(enabled=has_sel, checked=buried, checkable=True, tooltip=spec.full_label)

    # Flag 1..7: computed predicate ALWAYS authoritative over native actionRed_Flag.isEnabled()
    # Dynamic labels from mw.flags.all() take precedence over native_action.text().
    if spec.flag_index is not None:
        has_card = getattr(browser, "current_card", None) is not None and live_current_card(browser) is not None
        enabled = _menu_flag_enabled(browser) and has_card
        checkable = False
        checked = False
        text: Optional[str] = None
        if flag_labels and isinstance(flag_labels.get(spec.flag_index), str) and flag_labels[spec.flag_index].strip():
            text = flag_labels[spec.flag_index].strip()
        if native_action is not None and not is_qt_deleted(native_action):
            try:
                checkable = bool(native_action.isCheckable())
                checked = bool(native_action.isChecked()) if checkable else False
            except (AttributeError, RuntimeError, TypeError) as exc:
                logger.debug("Kioku Fastbar: failed reading flag %d check state: %s", spec.flag_index, exc)
            if text is None:
                text_fn = getattr(native_action, "text", None)
                if callable(text_fn):
                    try:
                        raw_text = text_fn()
                        if isinstance(raw_text, str) and raw_text.strip():
                            text = raw_text.replace("&", "").strip()
                    except (AttributeError, RuntimeError, TypeError) as exc:
                        logger.debug("Kioku Fastbar: failed reading flag %d text: %s", spec.flag_index, exc)
        text = text or spec.full_label
        return ActionRuntimeState(enabled=enabled, checked=checked, checkable=checkable, tooltip=text, text=text)

    # Clear Flag: computed predicate requires selection AND cached+live current card
    if action_id == "flag_clear":
        has_card = getattr(browser, "current_card", None) is not None and live_current_card(browser) is not None
        enabled = table_len_selection(browser) > 0 and has_card
        return ActionRuntimeState(enabled=enabled, tooltip=spec.full_label)

    # Preview: always allow closing an open previewer, else single live card + editor ready
    if action_id == "preview":
        preview_open = getattr(browser, "_previewer", None) is not None
        enabled = preview_open or (
            is_single_card_flag(browser)
            and live_single_selected_card(browser) is not None
            and is_editor_ready(browser)
        )
        return ActionRuntimeState(enabled=enabled, checked=preview_open, checkable=True, tooltip=spec.full_label)

    # View Cycle: requires splitter with >= 2 panes
    if action_id == "view_cycle":
        splitter = getattr(getattr(browser, "form", None), "splitter", None)
        enabled = splitter is not None and hasattr(splitter, "count") and splitter.count() >= 2
        return ActionRuntimeState(enabled=enabled, tooltip=spec.full_label)

    # Clear Selection: requires non-empty selection
    if action_id == "clear_selection":
        return ActionRuntimeState(enabled=table_len_selection(browser) > 0, tooltip=spec.full_label)

    # Ordinary native bindings & optional sibling bindings
    if spec.binding_kind in ("ordinary", "sibling"):
        if native_action is None:
            return ActionRuntimeState(enabled=False, tooltip=spec.full_label)
        return _mirror_native_state(native_action, fallback_tooltip=spec.full_label)

    return ActionRuntimeState(enabled=False, tooltip=spec.full_label)


def _mirror_native_state(native_action: Any, *, fallback_tooltip: str = "") -> ActionRuntimeState:
    try:
        enabled = bool(native_action.isEnabled())
    except Exception:
        enabled = False
    try:
        checkable = bool(native_action.isCheckable())
    except Exception:
        checkable = False
    try:
        checked = bool(native_action.isChecked()) if checkable else False
    except Exception:
        checked = False
    tooltip = fallback_tooltip
    tip_fn = getattr(native_action, "toolTip", None)
    if callable(tip_fn):
        try:
            raw_tip = tip_fn()
            if isinstance(raw_tip, str) and raw_tip:
                tooltip = raw_tip
        except Exception:
            pass
    return ActionRuntimeState(enabled=enabled, checked=checked, checkable=checkable, tooltip=tooltip)


def compute_dropdown_enabled(member_ids: tuple[str, ...] | list[str], proxy_enabled_map: dict[str, bool]) -> bool:
    """Nonempty dropdown is enabled iff at least one emitted member proxy is enabled."""
    return any(bool(proxy_enabled_map.get(mid, False)) for mid in member_ids)


def trigger_toggle_bury(browser: Any) -> bool:
    """Trigger native action_toggle_bury or explicit bool fallback."""
    native = resolve_native_action(browser, "toggle_bury")
    if native is not None:
        if not bool(native.isEnabled()):
            return False
        native.trigger()
        return True
    if table_len_selection(browser) <= 0:
        return False
    bury_fn = getattr(browser, "bury_selected_cards", None)
    if not callable(bury_fn):
        return False
    currently_buried = _is_selection_currently_buried(browser)
    bury_fn(bool(not currently_buried))
    return True


def trigger_toggle_sidebar(browser: Any) -> bool:
    """Reuse native actionToggleSidebar when available; else toggle sidebarDockWidget."""
    native = resolve_native_action(browser, "toggle_sidebar")
    if native is not None and callable(getattr(native, "trigger", None)):
        native.trigger()
        return True
    dock = getattr(browser, "sidebarDockWidget", None)
    if dock is not None and callable(getattr(dock, "isVisible", None)) and callable(getattr(dock, "setVisible", None)):
        dock.setVisible(not bool(dock.isVisible()))
        return True
    return False


def trigger_flag_action(browser: Any, flag_index: int) -> bool:
    """Trigger native flag action 1..7 preserving Anki's toggle semantics."""
    aid = f"flag_{flag_index}"
    state = compute_action_state(aid, browser)
    if not state.enabled:
        return False
    native = resolve_native_action(browser, aid)
    if native is None:
        return False
    native.trigger()
    return True


def trigger_clear_flag(browser: Any) -> bool:
    """Clear flag on selected cards when computed predicate holds."""
    state = compute_action_state("flag_clear", browser)
    if not state.enabled:
        return False
    fn = getattr(browser, "set_flag_of_selected_cards", None)
    if not callable(fn):
        return False
    fn(0)
    return True


def trigger_preview(browser: Any) -> bool:
    """Toggle card previewer when computed predicate holds."""
    state = compute_action_state("preview", browser)
    if not state.enabled:
        return False
    fn = getattr(browser, "onTogglePreview", None)
    if not callable(fn):
        return False
    fn()
    return True


def trigger_clear_selection(browser: Any) -> bool:
    """Clear Browser table selection when non-empty."""
    if table_len_selection(browser) <= 0:
        return False
    table = _safe_table(browser)
    fn = getattr(table, "clear_selection", None) if table is not None else None
    if not callable(fn):
        return False
    fn()
    return True


def _pane_is_shown(pane: Any, browser: Any) -> bool:
    if pane is None:
        return False
    if bool(browser.isVisible()):
        return bool(pane.isVisible())
    is_hidden = getattr(pane, "isHidden", None)
    if callable(is_hidden):
        return not bool(is_hidden())
    return bool(pane.isVisible())


def _browser_splitter(browser: Any) -> Any:
    splitter = getattr(getattr(browser, "form", None), "splitter", None)
    if splitter is None or not hasattr(splitter, "count") or splitter.count() < 2:
        return None
    return splitter


def _splitter_sizes(splitter: Any) -> list[int]:
    if splitter is None or not hasattr(splitter, "sizes"):
        return []
    return [int(value) for value in splitter.sizes()]


def _focus_non_input(widget: Any) -> None:
    if widget is not None and hasattr(widget, "setFocus"):
        widget.setFocus()


class ViewCycleController:
    """Independent requested-mode tracker and B4 non-blank reconciler.

    Transitions: ``split -> table_only -> editor_only -> split``.
    ``table_only`` collapses editor pane 1 to size 0 and leaves it visible so
    the native splitter handle stays draggable. Anki 26.11 disables child
    collapsing, so pane 1 is made collapsible only while that mode is active.
    """

    def __init__(self) -> None:
        self._requested_mode: str = "split"
        self._saved_sizes: Optional[list[int]] = None
        self._saved_collapsible: Optional[bool] = None

    @property
    def requested_mode(self) -> str:
        return self._requested_mode

    @requested_mode.setter
    def requested_mode(self, mode: str) -> None:
        if mode in ("split", "table_only", "editor_only"):
            self._requested_mode = mode

    def _get_panes(self, browser: Any) -> tuple[Any, Any]:
        splitter = _browser_splitter(browser)
        if splitter is None:
            return None, None
        return splitter.widget(0), splitter.widget(1)

    def _ensure_non_blank(self, browser: Any, table_pane: Any, editor_pane: Any) -> None:
        if not _pane_is_shown(table_pane, browser) and not _pane_is_shown(editor_pane, browser):
            table_pane.setVisible(True)
            self._requested_mode = "split"

    def _remember_sizes(self, splitter: Any) -> None:
        sizes = _splitter_sizes(splitter)
        if len(sizes) >= 2 and sizes[0] > 0 and sizes[1] > 0:
            self._saved_sizes = sizes[:2]

    def _apply_sizes(self, splitter: Any, sizes: list[int]) -> None:
        if splitter is not None and hasattr(splitter, "setSizes"):
            splitter.setSizes(sizes)

    def _restore_usable_sizes(self, splitter: Any) -> None:
        sizes = _splitter_sizes(splitter)
        if self._saved_sizes or len(sizes) < 2 or sizes[1] <= 0:
            self._apply_sizes(splitter, self._saved_sizes or [1, 1])

    def _enable_editor_collapse(self, splitter: Any) -> None:
        if splitter is None or not hasattr(splitter, "setCollapsible"):
            return
        if self._saved_collapsible is None:
            # Qt can report isCollapsible(1) as true even when Anki disabled
            # collapse for the whole splitter. Respect both restrictions.
            self._saved_collapsible = (
                (not hasattr(splitter, "childrenCollapsible") or splitter.childrenCollapsible())
                and hasattr(splitter, "isCollapsible") and splitter.isCollapsible(1)
            )
        splitter.setCollapsible(1, True)

    def _restore_editor_collapse(self, splitter: Any) -> None:
        if self._saved_collapsible is not None:
            splitter.setCollapsible(1, self._saved_collapsible)
            self._saved_collapsible = None

    def _editor_reopened(self, browser: Any, editor_pane: Any) -> bool:
        if self._saved_collapsible is None:
            return False
        sizes = _splitter_sizes(_browser_splitter(browser))
        return _pane_is_shown(editor_pane, browser) and len(sizes) >= 2 and sizes[1] > 0

    def _collapse_editor(self, browser: Any, table_pane: Any, editor_pane: Any) -> None:
        splitter = _browser_splitter(browser)
        table_pane.setVisible(True)
        if not has_valid_editor_content(browser):
            editor_pane.setVisible(False)
            return
        self._remember_sizes(splitter)
        self._enable_editor_collapse(splitter)
        editor_pane.setVisible(True)
        sizes = _splitter_sizes(splitter)
        total = sum(sizes) if sizes else 1
        self._apply_sizes(splitter, [max(total, 1), 0])

    def _leave_collapsed(self, browser: Any) -> None:
        splitter = _browser_splitter(browser)
        self._restore_usable_sizes(splitter)
        self._restore_editor_collapse(splitter)

    def _accept_reopened_editor(self, browser: Any) -> None:
        splitter = _browser_splitter(browser)
        self._remember_sizes(splitter)
        self._restore_editor_collapse(splitter)
        self._requested_mode = "split"

    def cycle(self, browser: Any, *, show_tooltip: Optional[Callable[[str], None]] = None) -> str:
        table_pane, editor_pane = self._get_panes(browser)
        if table_pane is None or editor_pane is None:
            return self._requested_mode

        if self._requested_mode == "table_only" and self._editor_reopened(browser, editor_pane):
            self._accept_reopened_editor(browser)
        if self._requested_mode == "split":
            _focus_non_input(getattr(browser.form, "tableView", None))
            self._requested_mode = "table_only"
            self._collapse_editor(browser, table_pane, editor_pane)
        elif self._requested_mode == "table_only":
            if has_valid_editor_content(browser):
                self._leave_collapsed(browser)
                editor_pane.setVisible(True)
                if has_valid_editor_content(browser) and _pane_is_shown(editor_pane, browser):
                    _focus_non_input(editor_pane)
                    table_pane.setVisible(False)
                    self._requested_mode = "editor_only"
                else:
                    table_pane.setVisible(True)
                    editor_pane.setVisible(False)
                    self._requested_mode = "split"
            else:
                self._requested_mode = "split"
                table_pane.setVisible(True)
                self._leave_collapsed(browser)
                editor_pane.setVisible(False)
                if show_tooltip is not None:
                    show_tooltip("Select a single card to open Editor Only")
        else:
            self._requested_mode = "split"
            table_pane.setVisible(True)
            editor_pane.setVisible(has_valid_editor_content(browser))
            self._leave_collapsed(browser)

        self._ensure_non_blank(browser, table_pane, editor_pane)
        return self._requested_mode

    def reconcile(self, browser: Any) -> str:
        """Synchronously enforce requested mode and B4 non-blank invariant."""
        table_pane, editor_pane = self._get_panes(browser)
        if table_pane is None or editor_pane is None:
            return self._requested_mode

        if self._requested_mode == "split":
            if not _pane_is_shown(table_pane, browser):
                table_pane.setVisible(True)
        elif self._requested_mode == "table_only":
            table_pane.setVisible(True)
            if self._editor_reopened(browser, editor_pane):
                self._accept_reopened_editor(browser)
            elif has_valid_editor_content(browser) or _pane_is_shown(editor_pane, browser):
                self._collapse_editor(browser, table_pane, editor_pane)
        elif self._requested_mode == "editor_only":
            if has_valid_editor_content(browser):
                editor_pane.setVisible(True)
                if _pane_is_shown(editor_pane, browser):
                    splitter = _browser_splitter(browser)
                    sizes = _splitter_sizes(splitter)
                    if len(sizes) < 2 or sizes[1] <= 0:
                        self._restore_usable_sizes(splitter)
                    table_pane.setVisible(False)
                else:
                    table_pane.setVisible(True)
                    self._requested_mode = "split"
            else:
                self._requested_mode = "split"
                table_pane.setVisible(True)
                editor_pane.setVisible(False)

        self._ensure_non_blank(browser, table_pane, editor_pane)
        return self._requested_mode


def selected_note_ids(browser: Any) -> frozenset[Any]:
    fn = getattr(browser, "selected_notes", None)
    if not callable(fn):
        return frozenset()
    try:
        return frozenset(fn())
    except Exception:
        return frozenset()


def _default_widget_in_window(widget: Any, window: Any) -> bool:
    if widget is None or window is None:
        return False
    if widget is window:
        return True
    win_fn = getattr(widget, "window", None)
    if callable(win_fn):
        try:
            return win_fn() is window
        except Exception:
            return False
    return False


class _AppEnvAdapter:
    """Lightweight injectable interface over QApplication / QGuiApplication."""

    def __init__(
        self,
        *,
        app_state_fn: Optional[Callable[[], Any]] = None,
        active_state_value: Any = "ApplicationActive",
        active_window_fn: Optional[Callable[[], Any]] = None,
        active_modal_fn: Optional[Callable[[], Any]] = None,
        active_popup_fn: Optional[Callable[[], Any]] = None,
        focus_widget_fn: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._app_state_fn = app_state_fn
        self.app_state_observed = False
        self.active_state_value = active_state_value
        self._active_window_fn = active_window_fn
        self._active_modal_fn = active_modal_fn
        self._active_popup_fn = active_popup_fn
        self._focus_widget_fn = focus_widget_fn

    def is_foreground(self) -> bool:
        if self._app_state_fn is None:
            return True
        try:
            return self._app_state_fn() == self.active_state_value
        except Exception:
            return False

    def active_window(self) -> Any:
        if self._active_window_fn is None:
            return None
        try:
            return self._active_window_fn()
        except Exception:
            return None

    def active_modal(self) -> Any:
        if self._active_modal_fn is None:
            return None
        try:
            return self._active_modal_fn()
        except Exception:
            return None

    def active_popup(self) -> Any:
        if self._active_popup_fn is None:
            return None
        try:
            return self._active_popup_fn()
        except Exception:
            return None

    def focus_widget(self) -> Any:
        if self._focus_widget_fn is None:
            return None
        try:
            return self._focus_widget_fn()
        except Exception:
            return None


def make_qt_app_env() -> _AppEnvAdapter:
    """Create a real Qt adapter when aqt.qt is running; safe fallback otherwise."""
    try:
        from aqt.qt import QApplication, QGuiApplication, Qt  # type: ignore[import-not-found]

        return _AppEnvAdapter(
            app_state_fn=lambda: QGuiApplication.applicationState(),
            active_state_value=Qt.ApplicationState.ApplicationActive,
            active_window_fn=lambda: QApplication.activeWindow(),
            active_modal_fn=lambda: QApplication.activeModalWidget(),
            active_popup_fn=lambda: QApplication.activePopupWidget(),
            focus_widget_fn=lambda: QApplication.focusWidget(),
        )
    except Exception:
        return _AppEnvAdapter()


class DeleteCoordinator:
    """Manages synchronous shutdown cancellation, continuous ownership checks,
    exact note-ID identity, actual table focus, and hidden-table rollback for Delete Note.
    """

    def __init__(self, browser: Any, *, app_env: Optional[_AppEnvAdapter] = None) -> None:
        self._browser_ref = weakref.ref(browser) if _supports_weakref(browser) else (lambda: browser)
        self._app_env = app_env if app_env is not None else make_qt_app_env()
        self._closing: bool = False
        self._delete_generation: int = 0
        self._active_delete_dialog: Any = None
        self._active_delete_window: Any = None
        self._active_request_token: Optional[int] = None
        self._initial_nids: Optional[frozenset[Any]] = None
        self._in_own_dialog: bool = False
        self._ownership_uncertain: bool = False
        self._wrapped_close_had_instance_attr: bool = False
        self._wrapped_close_orig_attr: Any = None
        self._wrapped_close_fn: Any = None

    @property
    def closing(self) -> bool:
        return self._closing

    @property
    def generation(self) -> int:
        return self._delete_generation

    @property
    def active_dialog(self) -> Any:
        return self._active_delete_dialog

    @property
    def ownership_uncertain(self) -> bool:
        return self._ownership_uncertain

    def _reject_active_dialog(self) -> None:
        dialog = self._active_delete_dialog
        if dialog is not None and not is_qt_deleted(dialog):
            reject = getattr(dialog, "reject", None)
            if callable(reject):
                try:
                    reject()
                except Exception:
                    pass

    def _invalidate_pending(self) -> None:
        self._delete_generation += 1
        self._active_request_token = None
        self._initial_nids = None
        self._ownership_uncertain = False
        self._reject_active_dialog()

    def begin_closing(self) -> None:
        """Synchronously invalidate all pending Delete requests and reject open dialogs."""
        self._closing = True
        self._invalidate_pending()

    def install_close_with_callback_wrapper(self, browser: Any) -> None:
        """Install a narrowly scoped, reversible per-instance wrapper on browser.closeWithCallback."""
        if self._wrapped_close_fn is not None or is_qt_deleted(browser):
            return
        if not hasattr(browser, "closeWithCallback"):
            return
        inst_dict = getattr(browser, "__dict__", {})
        had_own = "closeWithCallback" in inst_dict
        orig_own = inst_dict.get("closeWithCallback")
        orig_callable = getattr(browser, "closeWithCallback")
        coord_ref = weakref.ref(self)

        def _wrapped_close_with_callback(*args: Any, **kwargs: Any) -> Any:
            coord = coord_ref()
            if coord is not None:
                coord.begin_closing()
            return orig_callable(*args, **kwargs)

        try:
            setattr(browser, "closeWithCallback", _wrapped_close_with_callback)
        except Exception:
            return
        self._wrapped_close_had_instance_attr = had_own
        self._wrapped_close_orig_attr = orig_own
        self._wrapped_close_fn = _wrapped_close_with_callback

    def restore_close_with_callback_wrapper(self, browser: Any) -> None:
        """Restore prior browser.closeWithCallback instance attribute if still ours."""
        if self._wrapped_close_fn is None:
            return
        wrapped = self._wrapped_close_fn
        had_own = self._wrapped_close_had_instance_attr
        orig_own = self._wrapped_close_orig_attr
        self._wrapped_close_fn = None
        self._wrapped_close_had_instance_attr = False
        self._wrapped_close_orig_attr = None
        if browser is None or is_qt_deleted(browser):
            return
        inst_dict = getattr(browser, "__dict__", {})
        if inst_dict.get("closeWithCallback") is not wrapped:
            return
        try:
            if had_own:
                setattr(browser, "closeWithCallback", orig_own)
            else:
                delattr(browser, "closeWithCallback")
        except Exception:
            pass

    def on_app_state_changed(self, state: Any) -> None:
        """Invalidate synchronously on ANY application state other than ApplicationActive."""
        if state != self._app_env.active_state_value:
            self._invalidate_pending()

    def on_window_deactivate(self, browser: Any) -> None:
        if self._active_request_token is None and self._active_delete_dialog is None:
            return
        if self._in_own_dialog:
            return
        if (
            self._app_env.is_foreground()
            and self._app_env.active_window() is None
            and self._app_env.focus_widget() is None
        ):
            # Inconclusive native web-view handoff: keep observing, fail closed at boundaries.
            self._ownership_uncertain = True
            return
        self._invalidate_pending()

    def on_dialog_deactivate(self, dialog_win: Any) -> None:
        if not self._in_own_dialog or self._active_delete_window is None:
            return
        if dialog_win is not self._active_delete_window:
            return
        if not self._app_env.is_foreground():
            self._invalidate_pending()
            return
        browser = self._browser_ref()
        active_win = self._app_env.active_window()
        modal = self._app_env.active_modal()
        popup = self._app_env.active_popup()
        focus_w = self._app_env.focus_widget()
        # Exempt normal modal return to the owning Browser when no unrelated modal/popup/focus exists.
        if (
            browser is not None
            and active_win is browser
            and popup is None
            and modal is None
            and (focus_w is None or _default_widget_in_window(focus_w, browser))
        ):
            return
        if active_win is None and focus_w is None and popup is None and modal is None:
            # Transient null activation during normal dismissal OR inconclusive native handoff.
            # Only normal user-initiated dismissal may clear this on verified return to browser.
            self._ownership_uncertain = True
            return
        self._invalidate_pending()

    def on_dialog_hidden(self, dialog_win: Any) -> None:
        if not self._in_own_dialog or dialog_win is not self._active_delete_window:
            return
        if bool(getattr(self._active_delete_dialog, "user_dismissed", False)):
            # Normal Qt modal acceptance/dismissal emits Hide before exec() returns.
            return
        self._invalidate_pending()

    def on_active_window_changed(self, win: Any, browser: Any) -> None:
        if self._active_request_token is None and self._active_delete_dialog is None:
            return
        if win is browser:
            return
        if self._in_own_dialog and self._active_delete_window is not None and win is self._active_delete_window:
            return
        if win is not None:
            # Another window took ownership -> invalidate immediately even if Browser already lacked activation.
            self._invalidate_pending()
            return
        if self._in_own_dialog:
            # Transient null activation during Browser <-> own dialog handoff is allowed.
            return
        if self._app_env.is_foreground() and self._app_env.focus_widget() is None:
            self._ownership_uncertain = True
        else:
            self._invalidate_pending()

    def on_focus_changed(self, _old: Any, new: Any, browser: Any) -> None:
        if self._active_request_token is None and self._active_delete_dialog is None:
            return
        if new is None:
            if self._in_own_dialog:
                return
            if self._app_env.is_foreground() and self._app_env.active_window() is None:
                self._ownership_uncertain = True
            return
        if _default_widget_in_window(new, browser):
            return
        if self._in_own_dialog and self._active_delete_window is not None:
            if _default_widget_in_window(new, self._active_delete_window):
                return
        # Focus belongs to another window -> invalidate immediately.
        self._invalidate_pending()

    def on_selection_or_row_changed(self) -> None:
        if self._active_request_token is not None or self._active_delete_dialog is not None:
            self._invalidate_pending()

    def on_browser_hidden(self) -> None:
        if self._active_request_token is not None or self._active_delete_dialog is not None:
            self._invalidate_pending()

    def is_request_valid(self, browser: Any, token: int, initial_nids: frozenset[Any]) -> tuple[bool, str]:
        if self._closing:
            return False, "closing"
        if token != self._delete_generation:
            return False, "stale_generation"
        if browser is None or is_qt_deleted(browser):
            return False, "deleted_browser"
        if not bool(browser.isVisible()):
            return False, "hidden_browser"
        if bool(getattr(browser, "_closeEventHasCleanedUp", False)):
            return False, "cleaned_up"
        if not self._app_env.is_foreground():
            return False, "app_inactive"
        delete_action = resolve_native_action(browser, "delete_note")
        if delete_action is None or not bool(delete_action.isEnabled()):
            return False, "action_disabled"
        if not initial_nids:
            return False, "empty_selection"
        if selected_note_ids(browser) != initial_nids:
            return False, "selection_changed"
        return True, "ok"

    def has_interaction_ownership(self, browser: Any, *, allow_own_dialog: bool = False) -> bool:
        if not self._app_env.is_foreground():
            return False
        if self._ownership_uncertain:
            return False
        active_win = self._app_env.active_window()
        if active_win is browser:
            pass
        elif allow_own_dialog and self._active_delete_window is not None and active_win is self._active_delete_window:
            pass
        else:
            return False

        popup = self._app_env.active_popup()
        if popup is not None:
            return False

        modal = self._app_env.active_modal()
        if modal is not None:
            if not (allow_own_dialog and self._active_delete_window is not None and modal is self._active_delete_window):
                return False

        focus_w = self._app_env.focus_widget()
        if focus_w is not None:
            in_browser = _default_widget_in_window(focus_w, browser)
            in_own_dialog = (
                allow_own_dialog
                and self._active_delete_window is not None
                and _default_widget_in_window(focus_w, self._active_delete_window)
            )
            if not (in_browser or in_own_dialog):
                return False
        return True

    def has_actual_table_focus(self, browser: Any) -> bool:
        table = _safe_table(browser)
        tv = getattr(table, "_view", None) if table is not None else None
        if tv is None:
            tv = getattr(getattr(browser, "form", None), "tableView", None)
        if tv is None or is_qt_deleted(tv):
            return False
        if not bool(tv.isVisible()) or not bool(tv.isEnabled()):
            return False
        if self._app_env.focus_widget() is not tv:
            return False
        if not bool(tv.hasFocus()):
            return False
        bw_focus = getattr(browser, "focusWidget", None)
        if not callable(bw_focus) or bw_focus() is not tv:
            return False
        return True

    def _retire_request(self, token: int) -> None:
        if self._active_request_token == token:
            self._active_request_token = None
            self._initial_nids = None
            self._ownership_uncertain = False

    def trigger_delete(
        self,
        browser: Any,
        *,
        confirm_delete: bool,
        show_tooltip: Optional[Callable[[str], None]] = None,
        dialog_factory: Optional[Callable[[Any, int], Any]] = None,
        layout_snapshotter: Optional[Callable[[Any], Any]] = None,
        layout_restorer: Optional[Callable[[Any, Any], None]] = None,
        layout_revealer: Optional[Callable[[Any], None]] = None,
        reconciler: Optional[Callable[[Any], None]] = None,
    ) -> str:
        """Execute Delete Note under the full B2 lifecycle, ownership, and focus contract."""
        # Supersede any prior pending request immediately.
        self._invalidate_pending()
        if confirm_delete and not self._app_env.app_state_observed:
            if show_tooltip is not None:
                show_tooltip("Delete cancelled because Fastbar cannot monitor app activity.")
            return "aborted_unobserved"
        initial_nids = selected_note_ids(browser)
        token = self._delete_generation
        self._active_request_token = token
        self._initial_nids = initial_nids
        self._ownership_uncertain = False

        valid, reason = self.is_request_valid(browser, token, initial_nids)
        if not valid:
            self._retire_request(token)
            return f"aborted_{reason}"

        # Confirmation-disabled path: never steal focus or reveal a hidden table.
        if not confirm_delete:
            if not self.has_interaction_ownership(browser):
                self._retire_request(token)
                return "aborted_ownership"
            if not self.has_actual_table_focus(browser):
                if show_tooltip is not None:
                    show_tooltip("Focus the card table or enable Confirm Before Deleting.")
                self._retire_request(token)
                return "aborted_focus"
            delete_action = resolve_native_action(browser, "delete_note")
            if delete_action is None or not bool(delete_action.isEnabled()):
                self._retire_request(token)
                return "aborted_action_disabled"
            self._retire_request(token)
            delete_action.trigger()
            return "dispatched"

        # Confirmation-enabled path: flush editor asynchronously, then recheck & confirm.
        browser_ref = weakref.ref(browser) if _supports_weakref(browser) else (lambda: browser)
        outcome_holder: list[str] = ["pending"]

        def _post_save() -> None:
            b = browser_ref()
            try:
                outcome_holder[0] = self._continue_confirmed_delete(
                    b,
                    token,
                    initial_nids,
                    show_tooltip=show_tooltip,
                    dialog_factory=dialog_factory,
                    layout_snapshotter=layout_snapshotter,
                    layout_restorer=layout_restorer,
                    layout_revealer=layout_revealer,
                    reconciler=reconciler,
                )
            finally:
                self._retire_request(token)

        editor = getattr(browser, "editor", None)
        call_after = getattr(editor, "call_after_note_saved", None) if editor is not None else None
        if callable(call_after):
            call_after(_post_save)
            return outcome_holder[0]
        _post_save()
        return outcome_holder[0]

    def _continue_confirmed_delete(
        self,
        browser: Any,
        token: int,
        initial_nids: frozenset[Any],
        *,
        show_tooltip: Optional[Callable[[str], None]] = None,
        dialog_factory: Optional[Callable[[Any, int], Any]] = None,
        layout_snapshotter: Optional[Callable[[Any], Any]] = None,
        layout_restorer: Optional[Callable[[Any, Any], None]] = None,
        layout_revealer: Optional[Callable[[Any], None]] = None,
        reconciler: Optional[Callable[[Any], None]] = None,
    ) -> str:
        valid, reason = self.is_request_valid(browser, token, initial_nids)
        if not valid:
            if (
                reason == "selection_changed"
                and show_tooltip is not None
                and not self._closing
                and browser is not None
                and not is_qt_deleted(browser)
                and self.has_interaction_ownership(browser)
            ):
                show_tooltip("Selection changed — deletion canceled.")
            return f"aborted_{reason}"

        if not self.has_interaction_ownership(browser):
            return "aborted_ownership"

        # Build explicit Cancel-default confirmation dialog.
        factory = dialog_factory if dialog_factory is not None else _default_delete_dialog_factory
        dialog = factory(browser, len(initial_nids))
        dialog_win = _dialog_window(dialog)
        accepted = False
        remove_observer: Optional[Callable[[], None]] = None
        self._active_delete_dialog = dialog
        self._active_delete_window = dialog_win
        self._in_own_dialog = True
        dialog_user_dismissed = False
        try:
            remove_observer = _install_dialog_observer(self, dialog_win)
            # Recheck right before exec().
            pre_valid, pre_reason = self.is_request_valid(browser, token, initial_nids)
            if not pre_valid:
                return f"aborted_{pre_reason}"
            if not self.has_interaction_ownership(browser, allow_own_dialog=True):
                return "aborted_ownership"
            accepted = bool(dialog.exec())
            dialog_user_dismissed = bool(getattr(dialog, "user_dismissed", False))
        finally:
            if remove_observer is not None:
                remove_observer()
            self._in_own_dialog = False
            self._active_delete_dialog = None
            self._active_delete_window = None

        if not accepted:
            return "canceled"

        # If a transient null activation occurred strictly during normal user-initiated
        # dialog dismissal AND ownership has cleanly returned to the Browser, clear it.
        if (
            dialog_user_dismissed
            and self._ownership_uncertain
            and self._app_env.is_foreground()
            and self._app_env.active_window() is browser
            and self._app_env.active_modal() is None
            and self._app_env.active_popup() is None
            and (
                self._app_env.focus_widget() is None
                or _default_widget_in_window(self._app_env.focus_widget(), browser)
            )
        ):
            self._ownership_uncertain = False

        # Immediately after confirmation: recheck validity & ownership.
        post_valid, post_reason = self.is_request_valid(browser, token, initial_nids)
        if not post_valid:
            if (
                post_reason == "selection_changed"
                and show_tooltip is not None
                and not self._closing
                and browser is not None
                and not is_qt_deleted(browser)
                and self.has_interaction_ownership(browser)
            ):
                show_tooltip("Selection changed — deletion canceled.")
            return f"aborted_{post_reason}"

        if not self.has_interaction_ownership(browser):
            return "aborted_ownership"

        # Record prior layout before revealing hidden table / requesting focus.
        snapshot = layout_snapshotter(browser) if layout_snapshotter is not None else None
        if layout_revealer is not None:
            layout_revealer(browser)
        else:
            _default_reveal_table_and_focus(browser)

        # Immediately recheck validity, ownership, AND actual table focus together.
        final_valid, final_reason = self.is_request_valid(browser, token, initial_nids)
        final_owner = self.has_interaction_ownership(browser)
        final_focus = self.has_actual_table_focus(browser)
        if not (final_valid and final_owner and final_focus):
            if browser is not None and not is_qt_deleted(browser) and layout_restorer is not None and snapshot is not None:
                layout_restorer(browser, snapshot)
            if browser is not None and not is_qt_deleted(browser) and reconciler is not None:
                reconciler(browser)
            if not final_valid:
                return f"aborted_{final_reason}"
            if not final_owner:
                return "aborted_ownership"
            return "aborted_focus"

        delete_action = resolve_native_action(browser, "delete_note")
        if delete_action is None or not bool(delete_action.isEnabled()):
            if browser is not None and not is_qt_deleted(browser) and layout_restorer is not None and snapshot is not None:
                layout_restorer(browser, snapshot)
            if browser is not None and not is_qt_deleted(browser) and reconciler is not None:
                reconciler(browser)
            return "aborted_action_disabled"

        delete_action.trigger()
        return "dispatched"


def _default_reveal_table_and_focus(browser: Any) -> None:
    splitter = getattr(getattr(browser, "form", None), "splitter", None)
    if splitter is not None and hasattr(splitter, "count") and splitter.count() >= 2:
        table_pane = splitter.widget(0)
        if table_pane is not None and not bool(table_pane.isVisible()):
            table_pane.setVisible(True)
    table = _safe_table(browser)
    tv = getattr(table, "_view", None) if table is not None else None
    if tv is None:
        tv = getattr(getattr(browser, "form", None), "tableView", None)
    if tv is not None and not is_qt_deleted(tv):
        try:
            from aqt.qt import Qt  # type: ignore[import-not-found]

            tv.setFocus(Qt.FocusReason.OtherFocusReason)
        except Exception:
            try:
                tv.setFocus()
            except Exception:
                pass


def _dialog_window(dialog: Any) -> Any:
    """Return the underlying Qt window widget for a confirmation dialog wrapper."""
    return getattr(dialog, "window_widget", dialog)


def _install_dialog_observer(coord: DeleteCoordinator, dialog_win: Any) -> Optional[Callable[[], None]]:
    """Temporarily observe WindowDeactivate/Hide on the confirmation dialog widget."""
    if dialog_win is None or is_qt_deleted(dialog_win) or not hasattr(dialog_win, "installEventFilter"):
        return None
    try:
        from aqt.qt import QEvent, QObject  # type: ignore[import-not-found]
    except Exception:
        return None

    coord_ref = weakref.ref(coord)
    win_ref = weakref.ref(dialog_win) if _supports_weakref(dialog_win) else (lambda: dialog_win)

    class _DialogEventFilter(QObject):
        def eventFilter(self, obj: Any, event: Any) -> bool:
            c = coord_ref()
            w = win_ref()
            if c is None or w is None or is_qt_deleted(w) or obj is not w:
                return False
            etype = event.type()
            if etype == QEvent.Type.WindowDeactivate:
                c.on_dialog_deactivate(w)
            elif etype == QEvent.Type.Hide:
                c.on_dialog_hidden(w)
            return False

    obs = _DialogEventFilter(dialog_win)
    try:
        dialog_win.installEventFilter(obs)
    except Exception:
        return None

    def _remove() -> None:
        w = win_ref()
        if w is not None and not is_qt_deleted(w) and hasattr(w, "removeEventFilter"):
            try:
                w.removeEventFilter(obs)
            except Exception:
                pass
        if hasattr(obs, "deleteLater") and not is_qt_deleted(obs):
            try:
                obs.deleteLater()
            except Exception:
                pass

    return _remove


class _QtDeleteDialogWrapper:
    def __init__(self, browser: Any, note_count: int) -> None:
        from aqt.qt import QMessageBox  # type: ignore[import-not-found]

        label = "note" if note_count == 1 else "notes"
        box = QMessageBox(browser)
        box.setWindowTitle("Delete Notes")
        box.setText(f"Delete {note_count} selected {label}?")
        box.setIcon(QMessageBox.Icon.Warning)
        self._del_btn = box.addButton("Delete", QMessageBox.ButtonRole.DestructiveRole)
        self._cancel_btn = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(self._cancel_btn)
        self._box = box
        self._user_dismissed = False
        self._on_button_clicked = self._mark_user_dismissed
        self._box.buttonClicked.connect(self._on_button_clicked)

    def _mark_user_dismissed(self, _button: Any = None) -> None:
        self._user_dismissed = True

    @property
    def user_dismissed(self) -> bool:
        return self._user_dismissed

    @property
    def window_widget(self) -> Any:
        return self._box

    def exec(self) -> bool:
        try:
            self._box.exec()
            return self._user_dismissed and (self._box.clickedButton() is self._del_btn)
        finally:
            try:
                self._box.buttonClicked.disconnect(self._on_button_clicked)
            except Exception:
                pass

    def reject(self) -> None:
        self._box.reject()


def _default_delete_dialog_factory(browser: Any, note_count: int) -> Any:
    return _QtDeleteDialogWrapper(browser, note_count)


def _supports_weakref(obj: Any) -> bool:
    try:
        weakref.ref(obj)
        return True
    except TypeError:
        return False


__all__ = [
    "ActionRuntimeState",
    "DeleteCoordinator",
    "FLAG_SWATCH_COLORS",
    "SIBLING_ACTION_IDS",
    "ViewCycleController",
    "compute_action_state",
    "compute_dropdown_enabled",
    "compute_presence_map",
    "get_flag_labels",
    "has_valid_editor_content",
    "is_editor_ready",
    "is_qt_deleted",
    "is_single_card_flag",
    "live_current_card",
    "live_single_selected_card",
    "make_qt_app_env",
    "resolve_native_action",
    "selected_note_ids",
    "table_has_current",
    "table_len",
    "table_len_selection",
    "trigger_clear_flag",
    "trigger_clear_selection",
    "trigger_flag_action",
    "trigger_preview",
    "trigger_toggle_bury",
    "trigger_toggle_sidebar",
]
