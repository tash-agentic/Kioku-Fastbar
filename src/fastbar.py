# -*- coding: utf-8 -*-
#
# Kioku Fastbar: an Anki Browser toolbar add-on for Desktop Anki 26.x and Kioku iOS.
#
# Modification Notice (2026-12-29):
#   This is a modified fork ("kioku_fastbar", v3.0.1-beta.11) of upstream
#   "Fastbar with nightmode support" (46611790, v2.13). Changes include:
#   - Independent Qt 6 proxy QAction engine (no mutation of native/sibling QActions)
#   - schema_version: 2 Desktop/Mobile profiles with direct meta.json inspection,
#     protection tiers, and single revision-checked save_config() write gate
#   - Non-destructive read-only migration from legacy package 46611790
#   - Touch-friendly FastbarSettingsDialog consumed via setConfigAction (always returns True)
#   - Bottom docking, Kioku safe-area handling, foreground-tracked keyboard auto-hide,
#     and conditional horizontal overflow scrolling
#   - Native theme_manager.night_mode & gui_hooks.theme_did_change reactivity
#   - Hardened Delete Note lifecycle, ownership, and actual table-focus guards
#   - Bundled complete GNU AGPL v3 and SIL OFL 1.1 license notices
#
# License: GNU AGPL, version 3 or later; see bundled LICENSE__AGPL.txt
#          (also http://www.gnu.org/copyleft/agpl.html).
#
# Upstream Fastbar GitHub: https://github.com/AnKingMed/Fastbar-with-nightmode-support
#
# Copyright: 2017 Luminous Spice <luminous.spice@gmail.com>
#                  (https://github.com/luminousspice/anki-addons/)
#            2020+ ijgnd
#            2020+ The AnKing (https://www.ankingmed.com/)
#            2020+ Glutanimate (compact mode concept)
#            2026 tash-agentic (Kioku Fastbar v3.0.0 modifications)
#
# Third-party software bundled with Kioku Fastbar:
#     QtAwesome 1.1.1 (slightly modified for this add-on)
#         Copyright (c) 2015-2021 Spyder Project Contributors
#         Released under the MIT License (qtawesome/LICENSE__qtawesome.txt).
#     Font Awesome 4.7.0 (fontawesome4.7-webfont.ttf)
#         Copyright (c) 2016 Dave Gandy (http://fontawesome.io)
#         Licensed under the SIL Open Font License 1.1 (qtawesome/fonts/LICENSE__OFL.txt).
#     Elusive Icons (elusiveicons-webfont.ttf)
#         Elusive Icons by Team Redux (http://elusiveicons.com)
#         Licensed under the SIL Open Font License 1.1 (qtawesome/fonts/LICENSE__OFL.txt).

from __future__ import annotations

import logging
import sys
import weakref
from typing import Any, Optional

from aqt import gui_hooks, mw  # type: ignore[import-not-found]
from aqt.qt import (  # type: ignore[import-not-found]
    QAction,
    QApplication,
    QEvent,
    QMenu,
    QObject,
    QSize,
    QTimer,
    QToolBar,
    QToolButton,
    Qt,
)
from aqt.theme import theme_manager  # type: ignore[import-not-found]
from aqt.utils import tooltip  # type: ignore[import-not-found]

from . import qtawesome as qta
from .actions import (
    DeleteCoordinator,
    FLAG_SWATCH_COLORS,
    ViewCycleController,
    _default_reveal_table_and_focus,
    compute_action_state,
    compute_dropdown_enabled,
    compute_presence_map,
    get_flag_labels,
    is_qt_deleted,
    make_qt_app_env,
    resolve_native_action,
    trigger_clear_flag,
    trigger_clear_selection,
    trigger_flag_action,
    trigger_preview,
    trigger_toggle_bury,
    trigger_toggle_sidebar,
)
from .config import (
    ACTION_SPECS,
    LEGACY_PACKAGE_ID,
    default_config,
    load_startup_config,
    resolve_toolbar_slots,
)
from .platform import detect_environment, resolve_profile
from .settings_dialog import open_settings_dialog
from .toolbar import (
    ForegroundWindowTracker,
    KeyboardAutoHideController,
    OwnedToolbarItems,
    build_scroll_wrapper_qss,
    build_toolbar_qss,
    compute_render_signature,
    dispose_toolbar_items,
    effective_icon_size_pt,
    effective_toolbar_height_pt,
    is_browser_search_edit_widget,
    is_editable_widget,
    is_pointer_event,
    measure_toolbar_content_width,
    populate_toolbar_slots,
    query_safe_area_margins,
    should_enable_scroll,
    theme_colors,
    usable_viewport_width,
)

logger = logging.getLogger(__name__)

TOOLBAR_OBJECT_NAME = "KiokuFastbar"
CONTROLLER_ATTR = "_kioku_fastbar_controller"
VIEW_TOGGLE_OBJ = "kiokuFastbarToggle"
VIEW_CONFIG_OBJ = "kiokuFastbarSettings"

_CONTROLLERS: weakref.WeakKeyDictionary[Any, "BrowserToolbarController"] = weakref.WeakKeyDictionary()
_ATTACHED_CONTROLLERS: dict[int, weakref.ReferenceType["BrowserToolbarController"]] = {}
_CURRENT_CONFIG: dict[str, Any] = default_config()
_ACTIVE_ADDON_ID: str = ""
_INITIALIZED: bool = False
_RESIZE_DEBOUNCE_MS = 50
_FG_TRACKER: Optional[ForegroundWindowTracker] = None
_KB_CONTROLLER: Optional[KeyboardAutoHideController] = None
_APP_FILTER: Optional["_AppWindowEventFilter"] = None
_GLOBAL_CONNECTIONS: list[tuple[Any, Any]] = []
_GLOBAL_APP_STATE_CONNECTED: bool = False


def _get_application_state() -> Any:
    app = QApplication.instance()
    if app is not None and callable(getattr(app, "applicationState", None)):
        try:
            return app.applicationState()
        except (AttributeError, RuntimeError):
            pass
    if callable(getattr(QApplication, "applicationState", None)):
        try:
            return QApplication.applicationState()
        except (AttributeError, RuntimeError):
            pass
    try:
        from aqt.qt import QGuiApplication  # type: ignore[import-not-found]

        if callable(getattr(QGuiApplication, "applicationState", None)):
            return QGuiApplication.applicationState()
    except ImportError:
        pass
    return Qt.ApplicationState.ApplicationActive


def _get_input_method() -> Any:
    app = QApplication.instance()
    if app is not None and callable(getattr(app, "inputMethod", None)):
        try:
            return app.inputMethod()
        except (AttributeError, RuntimeError):
            pass
    if callable(getattr(QApplication, "inputMethod", None)):
        try:
            return QApplication.inputMethod()
        except (AttributeError, RuntimeError):
            pass
    try:
        from aqt.qt import QGuiApplication  # type: ignore[import-not-found]

        if callable(getattr(QGuiApplication, "inputMethod", None)):
            return QGuiApplication.inputMethod()
    except ImportError:
        pass
    return None


def _prune_attached_controllers() -> None:
    dead = [cid for cid, ref in _ATTACHED_CONTROLLERS.items() if ref() is None or ref()._cleaned_up]
    for cid in dead:
        _ATTACHED_CONTROLLERS.pop(cid, None)


def _find_controller_by_browser_id(browser_id: int) -> Optional["BrowserToolbarController"]:
    for ref in list(_ATTACHED_CONTROLLERS.values()):
        ctrl = ref()
        if ctrl is not None and not ctrl._cleaned_up and ctrl._browser_id == browser_id:
            return ctrl
    return None


def _is_kioku() -> bool:
    return sys.platform == "ios" or "kioku" in sys.modules


class _AppWindowEventFilter(QObject):
    """Lightweight app-level event filter feeding ForegroundWindowTracker (B3)."""

    def __init__(self, tracker: ForegroundWindowTracker, parent: Any = None) -> None:
        super().__init__(parent)
        self._tracker = tracker
        self._kioku = _is_kioku()

    def eventFilter(self, obj: Any, event: Any) -> bool:
        etype = event.type()
        if etype == getattr(QEvent.Type, "TouchCancel", None):
            # A toolbar button handles synthesized mouse input. The cancellation
            # itself can target the Browser, the active menu or either QWindow.
            window = _widget_window(obj)
            for ref in list(_ATTACHED_CONTROLLERS.values()):
                ctrl = ref()
                if ctrl is None or ctrl._feedback is None:
                    continue
                feedback = ctrl._feedback
                for owner in (ctrl._live_browser(), feedback.buttons.get(feedback.popup)):
                    if not is_qt_deleted(owner) and (window is owner or obj is owner.windowHandle()):
                        feedback.interrupt()
                        break
            return False
        if _KB_CONTROLLER is not None and (self._kioku or not _KB_CONTROLLER.has_input_method()):
            focus_in = etype == getattr(QEvent.Type, "FocusIn", None)
            if focus_in and event.reason() not in (
                Qt.FocusReason.MouseFocusReason, Qt.FocusReason.TabFocusReason,
                Qt.FocusReason.BacktabFocusReason, Qt.FocusReason.ShortcutFocusReason,
            ):
                return False
            if focus_in or etype in (getattr(QEvent.Type, "MouseButtonPress", None),
                                     getattr(QEvent.Type, "TouchBegin", None)):
                browser = _widget_window(obj)
                ctrl = _find_controller_by_browser_id(id(browser))
                if ctrl is not None and is_browser_search_edit_widget(browser, obj):
                    ctrl.on_search_input()
                return False
        et_show = getattr(QEvent.Type, "Show", None)
        et_activate = getattr(QEvent.Type, "WindowActivate", None)
        et_close = getattr(QEvent.Type, "Close", None)
        et_hide = getattr(QEvent.Type, "Hide", None)
        if etype not in (et_show, et_activate, et_close, et_hide):
            return False
        if not (callable(getattr(obj, "isWidgetType", None)) and obj.isWidgetType()):
            return False
        if callable(getattr(obj, "isWindow", None)) and not obj.isWindow():
            return False
        if etype in (et_show, et_activate):
            self._tracker.promote(obj)
        elif etype == et_close:
            self._tracker.on_close_request(obj)
        elif etype == et_hide:
            self._tracker.on_hide(obj)
        return False


def _on_global_app_state_changed(state: Any) -> None:
    """Live-instance ``app.applicationStateChanged`` fan-out for keyboard recovery + Delete cancel."""
    is_active = state == Qt.ApplicationState.ApplicationActive
    if _KB_CONTROLLER is not None:
        _KB_CONTROLLER.set_app_foreground(is_active)
    for ref in list(_ATTACHED_CONTROLLERS.values()):
        ctrl = ref()
        if ctrl is not None and not ctrl._cleaned_up:
            ctrl._on_app_state_changed(state)


def _widget_window(widget: Any) -> Any:
    if widget is None or is_qt_deleted(widget) or not callable(getattr(widget, "window", None)):
        return None
    try:
        return widget.window()
    except (AttributeError, RuntimeError):
        return None


def _on_global_focus_changed(old: Any, new: Any) -> None:
    kb = _KB_CONTROLLER
    if kb is None:
        return
    if not kb.has_input_method() or _is_kioku():
        old_win, new_win = _widget_window(old), _widget_window(new)
        previous = None
        if old_win is not None and old_win is not new_win:
            previous = _find_controller_by_browser_id(id(old_win))
            if previous is not None:
                previous._setup_search_focus = False
        ctrl = _find_controller_by_browser_id(id(new_win))
        for bid in kb.registered_browser_ids():
            if ctrl is not None and bid == id(new_win):
                # A transfer from another Browser into an already shown one
                # is navigation. Initial activation from the main window is not.
                from_browser = previous is not None and ctrl._first_show_done
                ctrl.update_search_focus(new, old if old_win is new_win or from_browser else None)
            else:
                kb.set_editable_focus(bid, False)
    kb.recompute_all()


def _on_global_app_about_to_quit() -> None:
    for ref in list(_ATTACHED_CONTROLLERS.values()):
        ctrl = ref()
        if ctrl is not None and not ctrl._cleaned_up:
            ctrl.delete_coordinator.begin_closing()
    _teardown_global_tracking()


def _ensure_global_tracking() -> tuple[ForegroundWindowTracker, KeyboardAutoHideController]:
    global _FG_TRACKER, _KB_CONTROLLER, _APP_FILTER, _GLOBAL_APP_STATE_CONNECTED
    if _FG_TRACKER is not None and _KB_CONTROLLER is not None:
        return _FG_TRACKER, _KB_CONTROLLER

    tracker = ForegroundWindowTracker(schedule_fn=lambda cb: QTimer.singleShot(0, cb))
    kb = KeyboardAutoHideController(tracker)

    def _get_qt_state() -> tuple[Any, Any, Any]:
        app = QApplication.instance()
        if app is None:
            return (None, None, None)
        focus_w = app.focusWidget() if callable(getattr(app, "focusWidget", None)) else None
        modal_w = app.activeModalWidget() if callable(getattr(app, "activeModalWidget", None)) else None
        active_w = app.activeWindow() if callable(getattr(app, "activeWindow", None)) else None
        return (focus_w, modal_w, active_w)

    kb.set_state_getter(_get_qt_state)

    app = QApplication.instance()
    _GLOBAL_APP_STATE_CONNECTED = False
    if app is None:
        logger.error(
            "Kioku Fastbar: QApplication.instance() is None; cannot connect applicationStateChanged for Delete cancellation and keyboard recovery."
        )
    else:
        if callable(getattr(app, "topLevelWidgets", None)) and callable(getattr(app, "activeWindow", None)):
            try:
                tracker.seed(app.topLevelWidgets(), app.activeWindow())
            except (AttributeError, RuntimeError) as exc:
                logger.debug("Kioku Fastbar: tracker.seed skipped: %s", exc)
        if callable(getattr(app, "installEventFilter", None)):
            try:
                filt = _AppWindowEventFilter(tracker, app)
                app.installEventFilter(filt)
                _APP_FILTER = filt
            except (AttributeError, RuntimeError, TypeError) as exc:
                logger.warning("Kioku Fastbar: failed to install app event filter: %s", exc)

        # Always connect applicationStateChanged on the LIVE QApplication instance (never unbound QGuiApplication class descriptor).
        kb.set_app_foreground(_get_application_state() == Qt.ApplicationState.ApplicationActive)
        app_state_sig = getattr(app, "applicationStateChanged", None)
        if app_state_sig is None or not hasattr(app_state_sig, "connect"):
            logger.error(
                "Kioku Fastbar: live QApplication instance has no bound applicationStateChanged signal; Delete cancellation and keyboard recovery observer not connected."
            )
        else:
            try:
                app_state_sig.connect(_on_global_app_state_changed)
                _GLOBAL_CONNECTIONS.append((app_state_sig, _on_global_app_state_changed))
                _GLOBAL_APP_STATE_CONNECTED = True
            except Exception as exc:
                logger.error(
                    "Kioku Fastbar: failed to connect app.applicationStateChanged: %s",
                    exc,
                    exc_info=True,
                )

        im = _get_input_method()
        if im is not None:
            try:
                kb.set_im_visible(bool(im.isVisible()))
            except (AttributeError, RuntimeError):
                kb.set_im_visible(None)
            else:
                def _on_im_changed(_im: Any = im) -> None:
                    if _im is None or is_qt_deleted(_im):
                        return
                    try:
                        kb.set_im_visible(bool(_im.isVisible()))
                    except (AttributeError, RuntimeError):
                        return

                for sig_name in ("visibleChanged", "keyboardRectangleChanged"):
                    sig = getattr(im, sig_name, None)
                    if sig is not None and hasattr(sig, "connect"):
                        try:
                            sig.connect(_on_im_changed)
                            _GLOBAL_CONNECTIONS.append((sig, _on_im_changed))
                        except Exception as exc:
                            logger.warning("Kioku Fastbar: failed to connect inputMethod.%s: %s", sig_name, exc)
        else:
            kb.set_im_visible(None)

        focus_sig = getattr(app, "focusChanged", None)
        if focus_sig is not None and hasattr(focus_sig, "connect"):
            try:
                focus_sig.connect(_on_global_focus_changed)
                _GLOBAL_CONNECTIONS.append((focus_sig, _on_global_focus_changed))
            except Exception as exc:
                logger.warning("Kioku Fastbar: failed to connect global focusChanged: %s", exc)

        fw_sig = getattr(app, "focusWindowChanged", None)
        if fw_sig is not None and hasattr(fw_sig, "connect"):
            def _on_global_focus_window_changed(win: Any, _app: Any = app) -> None:
                active = _app.activeWindow() if callable(getattr(_app, "activeWindow", None)) else None
                tracker.on_focus_window_changed(win, active)
                kb.recompute_all()

            try:
                fw_sig.connect(_on_global_focus_window_changed)
                _GLOBAL_CONNECTIONS.append((fw_sig, _on_global_focus_window_changed))
            except Exception as exc:
                logger.warning("Kioku Fastbar: failed to connect global focusWindowChanged: %s", exc)

        quit_sig = getattr(app, "aboutToQuit", None)
        if quit_sig is not None and hasattr(quit_sig, "connect"):
            try:
                quit_sig.connect(_on_global_app_about_to_quit)
                _GLOBAL_CONNECTIONS.append((quit_sig, _on_global_app_about_to_quit))
            except Exception as exc:
                logger.warning("Kioku Fastbar: failed to connect global aboutToQuit: %s", exc)

    _FG_TRACKER = tracker
    _KB_CONTROLLER = kb
    return tracker, kb


def _teardown_global_tracking() -> None:
    global _FG_TRACKER, _KB_CONTROLLER, _APP_FILTER, _GLOBAL_APP_STATE_CONNECTED
    for sig, slot in list(_GLOBAL_CONNECTIONS):
        try:
            sig.disconnect(slot)
        except Exception as exc:
            logger.debug("Kioku Fastbar: global signal disconnect skipped: %s", exc)
    _GLOBAL_CONNECTIONS.clear()
    _GLOBAL_APP_STATE_CONNECTED = False
    app = QApplication.instance()
    if app is not None and _APP_FILTER is not None and callable(getattr(app, "removeEventFilter", None)):
        try:
            app.removeEventFilter(_APP_FILTER)
        except (TypeError, RuntimeError) as exc:
            logger.debug("Kioku Fastbar: app.removeEventFilter skipped: %s", exc)
    _APP_FILTER = None
    if _KB_CONTROLLER is not None:
        _KB_CONTROLLER.cleanup()
        _KB_CONTROLLER = None
    if _FG_TRACKER is not None:
        _FG_TRACKER.clear()
        _FG_TRACKER = None


def _resolve_active_addon_id() -> str:
    return str(mw.addonManager.addonFromModule(__name__))


def _is_night_mode() -> bool:
    return bool(getattr(theme_manager, "night_mode", False))


def _make_qta_icon(icon_name: str, fg: str, fg_dis: str) -> Any:
    return qta.icon(icon_name, color=fg, color_disabled=fg_dis)


def _norm_menu_text(text: str) -> str:
    return text.replace("&", "").strip().lower()


def get_view_menu(browser: Any) -> Any:
    """Resolve Browser's View menu, fixing upstream's ``a.parent()`` bug."""
    form = getattr(browser, "form", None)
    if form is not None:
        direct = getattr(form, "menuqt_accel_view", None)
        if direct is not None:
            return direct
    menubar = getattr(form, "menubar", None) if form is not None else None
    if menubar is None:
        return None
    for act in menubar.actions():
        if _norm_menu_text(act.text()) == "view":
            menu = act.menu()
            if menu is not None:
                return menu
    return menubar.addMenu("&View")


def _open_settings_dialog(parent: Optional[Any] = None) -> None:
    """Open live touch-friendly ``FastbarSettingsDialog`` on all entry points."""
    addon_id = _resolve_active_addon_id()
    open_settings_dialog(
        parent or mw,
        mw.addonManager,
        addon_id,
        resolve_addon_id=_resolve_active_addon_id,
        on_saved_config=_apply_new_config_to_all_browsers,
    )


def on_addon_config_action() -> bool:
    """Registered via ``setConfigAction``; ALWAYS returns True to block ConfigEditor fallback."""
    try:
        _open_settings_dialog(mw)
    except Exception as exc:
        logger.warning("Kioku Fastbar: error opening settings dialog: %s", exc)
    return True


def _create_horizontal_scroll_area(parent_tb: Any, preferred_height: int) -> Any:
    """Create a horizontal ``QScrollArea`` whose size hints never inflate the parent Browser."""
    from aqt.qt import (  # type: ignore[import-not-found]
        QFrame,
        QScrollArea,
        QSizePolicy,
    )

    pref_h = max(1, int(preferred_height))

    class _HorizontalToolbarScrollArea(QScrollArea):
        def sizeHint(self) -> Any:
            return QSize(0, pref_h)

        def minimumSizeHint(self) -> Any:
            return QSize(0, pref_h)

    sa = _HorizontalToolbarScrollArea(parent_tb)
    if hasattr(sa, "setFrameShape"):
        sa.setFrameShape(QFrame.Shape.NoFrame)
    if hasattr(sa, "setHorizontalScrollBarPolicy"):
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    if hasattr(sa, "setVerticalScrollBarPolicy"):
        sa.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    if hasattr(sa, "setWidgetResizable"):
        sa.setWidgetResizable(False)
    if hasattr(sa, "setMinimumWidth"):
        sa.setMinimumWidth(0)
    if hasattr(sa, "setSizePolicy"):
        sa.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    if hasattr(sa, "setFixedHeight"):
        sa.setFixedHeight(pref_h)
    return sa


class _ButtonFeedback(QObject):
    """One active contact and popup per installed toolbar, never the sizing copy."""

    def __init__(self, items: OwnedToolbarItems, scroller: Any) -> None:
        super().__init__()
        self.buttons = dict(items.buttons)
        self.scroller = scroller
        self.viewport = scroller.target() if scroller is not None else None
        # Drag takeover clears the visual press. The original button can still
        # lose capture or disappear before the viewport receives a release.
        self.scroll_origin = None
        self.pointer = self.pressed = self.popup = None
        self.deferred = False
        self.drag_cancels = False
        self.origin = None
        for button, menu in items.buttons:
            button.setMouseTracking(True)
            button.installEventFilter(self)
            # A quick press and release can otherwise coalesce into a single idle paint.
            if menu is None:
                button.pressed.connect(button.repaint)
                items.connections.append((button.pressed, button.repaint))
            else:
                show = lambda b=button: self._show(b)
                hide = lambda b=button: self._hide(b)
                for signal, slot in ((menu.aboutToShow, show), (menu.aboutToHide, hide)):
                    signal.connect(slot)
                    items.connections.append((signal, slot))
        if scroller is not None:
            self.viewport.installEventFilter(self)
            scroller.stateChanged.connect(self._scroll)
            items.connections.append((scroller.stateChanged, self._scroll))

    def _scroll(self, state: Any) -> None:
        if state.name in ("Inactive", "Scrolling"):
            self.scroll_origin = None
        if state.name in ("Dragging", "Scrolling"):
            self.cancel()

    def _pointer(self, button: Any = None) -> None:
        if self.pointer is button:
            return
        previous, self.pointer = self.pointer, button
        for target in (previous, button):
            if target is not None and not is_qt_deleted(target):
                target.setProperty("fastbarPointer", target is button)
                # Qt caches property selectors. Only repolish on a change of input owner.
                target.style().unpolish(target)
                target.style().polish(target)
                target.update()

    def _show(self, button: Any) -> None:
        if button in self.buttons:
            self.popup = button
            self.pressed = None
            button.repaint()

    def _hide(self, button: Any) -> None:
        if self.popup is button:
            self.popup = None
            if not is_qt_deleted(button):
                button.setDown(False)

    def cancel(self) -> None:
        button, self.pressed = self.pressed, None
        if button is not None and not is_qt_deleted(button):
            button.setDown(False)
        self._pointer()
        if self.popup is not None:
            menu = self.buttons[self.popup]
            self._hide(self.popup)
            if not is_qt_deleted(menu):
                menu.close()

    def interrupt(self) -> None:
        # Unlike drag takeover, interruption can lose the release that ends
        # QScroller's gesture. Don't let it consume the next independent tap.
        self.scroll_origin = None
        self.cancel()
        if self.scroller is not None and not is_qt_deleted(self.scroller):
            self.scroller.stop()

    def dispose(self) -> None:
        self.interrupt()
        if self.viewport is not None and not is_qt_deleted(self.viewport):
            self.viewport.removeEventFilter(self)
        for button in self.buttons:
            if not is_qt_deleted(button):
                button.removeEventFilter(self)
        self.buttons.clear()

    def eventFilter(self, button: Any, event: Any) -> bool:
        kind = event.type()
        t = QEvent.Type
        if button is self.viewport:
            # A press that stops a flick may be consumed before the child sees
            # it. The viewport gesture still identifies the new contact.
            if kind == t.Gesture and self.scroll_origin is None and self.scroller.state().name == "Dragging":
                gesture = event.gesture(self.scroller.grabbedGesture(self.viewport))
                if gesture and gesture.state() == Qt.GestureState.GestureStarted and gesture.hasHotSpot():
                    target = self.viewport.childAt(self.viewport.mapFromGlobal(gesture.hotSpot().toPoint()))
                    if target in self.buttons:
                        self.scroll_origin = target
            if kind in (t.Hide, t.Close) or (
                kind == t.UngrabMouse and self.popup is None and self.scroller.state().name in ("Pressed", "Dragging")
            ):
                self.interrupt()
            return False
        if kind == t.Leave:
            if self.pointer is button:
                self._pointer()
        elif kind in (t.Hide, t.Close, t.TouchCancel, t.UngrabMouse, t.EnabledChange):
            if kind == t.EnabledChange and button.isEnabled():
                return False
            if button is self.scroll_origin and self.popup is None:
                self.interrupt()
            elif button is self.pressed or (button is self.popup and kind != t.UngrabMouse):
                self.cancel()
            elif self.pointer is button:
                self._pointer()
        elif kind == t.TouchBegin:
            self._pointer()
        elif kind in (t.MouseButtonPress, t.MouseButtonDblClick):
            if event.button() != Qt.MouseButton.LeftButton:
                return False
            # Disabled buttons can still be the starting surface for scrolling.
            if self.scroller is not None and self.scroller.state().name == "Pressed":
                self.scroll_origin = button
            if not button.isEnabled():
                return False
            if self.pressed is not None or self.popup is not None:
                self.cancel()
            pointer = is_pointer_event(event)
            self._pointer(button if pointer else None)
            self.pressed = button
            self.origin = event.position()
            # InstantPopup runs a nested event loop on press, before a drag can
            # be recognized. Leave keyboard and fitting mouse popups native.
            self.drag_cancels = not pointer or self.scroller is not None
            self.deferred = self.buttons[button] is not None and self.drag_cancels
            if self.deferred:
                button.setDown(True)
                button.repaint()
                return True
        elif kind == t.MouseMove:
            if not event.buttons():
                if self.pressed is not None:
                    self.cancel()
                self._pointer(button if is_pointer_event(event) else None)
            elif event.buttons() & Qt.MouseButton.LeftButton:
                # QAbstractButton can re-arm on re-entry even after setDown(False).
                # A cancelled contact cannot become a second press.
                if self.pressed is not button:
                    return True
                if self._dragged(event):
                    self.cancel()
                    return True
                return self.deferred
        elif kind == t.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            if self.pressed is button:
                self.pressed = None
                if self._dragged(event):
                    button.setDown(False)
                    return self.deferred
                if self.deferred:
                    button.setDown(False)
                    if button.isEnabled() and button.rect().contains(event.position().toPoint()):
                        button.showMenu()
                    return True
        return False

    def _dragged(self, event: Any) -> bool:
        return self.drag_cancels and (event.position() - self.origin).manhattanLength() >= max(
            1, QApplication.startDragDistance()
        )


class _BrowserEventFilter(QObject):
    def __init__(self, controller: "BrowserToolbarController", browser: Any) -> None:
        super().__init__(browser)
        self._controller_ref = weakref.ref(controller)
        self._browser_ref = weakref.ref(browser)

    def eventFilter(self, obj: Any, event: Any) -> bool:
        ctrl = self._controller_ref()
        browser = self._browser_ref()
        if ctrl is None or browser is None or is_qt_deleted(browser) or obj is not browser:
            return False
        etype = event.type()
        et_close = getattr(QEvent.Type, "Close", None)
        et_hide = getattr(QEvent.Type, "Hide", None)
        et_deact = getattr(QEvent.Type, "WindowDeactivate", None)
        et_act = getattr(QEvent.Type, "WindowActivate", None)
        et_show = getattr(QEvent.Type, "Show", None)
        et_resize = getattr(QEvent.Type, "Resize", None)
        et_font = getattr(QEvent.Type, "FontChange", None)
        et_app_font = getattr(QEvent.Type, "ApplicationFontChange", None)
        feedback = ctrl._feedback
        if feedback is not None and (etype in (et_close, et_hide)
                                     or (etype == et_deact and feedback.popup is None)):
            feedback.interrupt()
        if et_close is not None and etype == et_close:
            # Synchronously cancel pending Delete requests before Anki ignores Close.
            ctrl.delete_coordinator.begin_closing()
            return False
        if et_hide is not None and etype == et_hide:
            ctrl._setup_search_focus = False
            ctrl.delete_coordinator.on_browser_hidden()
            return False
        if et_deact is not None and etype == et_deact:
            ctrl._setup_search_focus = False
            ctrl.delete_coordinator.on_window_deactivate(browser)
            if _KB_CONTROLLER is not None and not ctrl._cleaned_up:
                if not _KB_CONTROLLER.has_input_method():
                    _KB_CONTROLLER.set_editable_focus(ctrl._browser_id, False)
                _KB_CONTROLLER.recompute_for(ctrl._browser_id)
            return False
        if et_act is not None and etype == et_act:
            if _KB_CONTROLLER is not None and not ctrl._cleaned_up:
                if not _KB_CONTROLLER.has_input_method() or _is_kioku():
                    app = QApplication.instance()
                    fw = app.focusWidget() if app is not None and callable(getattr(app, "focusWidget", None)) else None
                    if _widget_window(fw) is browser:
                        ctrl.update_search_focus(fw)
                _KB_CONTROLLER.recompute_for(ctrl._browser_id)
            return False
        if et_show is not None and etype == et_show:
            ctrl.on_browser_show()
            return False
        if et_resize is not None and etype == et_resize:
            ctrl.schedule_resize_reconcile()
            return False
        if (et_font is not None and etype == et_font) or (et_app_font is not None and etype == et_app_font):
            ctrl.on_font_changed()
            return False
        return False


class BrowserToolbarController:
    """Per-Browser lifecycle, proxy action sync, dropdown refresh, docking, scroll, and Delete coordinator."""

    def __init__(self, browser: Any) -> None:
        self._browser_ref = weakref.ref(browser)
        self.toolbar: Optional[QToolBar] = None
        self._app_env = make_qt_app_env()
        self.delete_coordinator = DeleteCoordinator(browser, app_env=self._app_env)
        self._operation_pending = False
        self.view_cycle = ViewCycleController()
        self._event_filter: Optional[_BrowserEventFilter] = None
        self._user_visible: Optional[bool] = None
        self._user_toggled_after_show: bool = False
        self._first_show_done: bool = False
        # None until setup assigns focus. False ends the exemption for this Browser.
        self._setup_search_focus: Optional[bool] = None
        self._restore_wrapper: Any = None
        self._previous_restore: Any = None
        self._rebuilding: bool = False
        self._syncing_proxy: bool = False
        self._cleaned_up: bool = False
        self._last_signature: Optional[tuple[Any, ...]] = None
        self._active_profile: str = "desktop"
        self._proxies: dict[str, Any] = {}
        self._menu_proxy_ids: set[str] = set()
        self._flag_labels: dict[int, str] = {}
        self._watched_preview: Any = None
        self._dropdowns: dict[str, tuple[Any, tuple[str, ...]]] = {}
        self._proxy_enabled: dict[str, bool] = {}
        self._owned_items: OwnedToolbarItems = OwnedToolbarItems()
        self._feedback: Optional[_ButtonFeedback] = None
        self._items_owner_toolbar: Optional[Any] = None
        self._native_connections: list[tuple[Any, Any]] = []
        self._app_connections: list[tuple[Any, Any]] = []
        self._safe_area_connections: list[tuple[Any, Any]] = []
        self._connected_safe_handles: set[int] = set()
        self._connected_screens: set[int] = set()
        self._selection_connected: bool = False
        self._resize_timer: Optional[QTimer] = None
        self._keyboard_hidden: bool = False
        self._scroll_mode: bool = False
        self._scroll_area: Optional[Any] = None
        self._inner_toolbar: Optional[Any] = None
        self._content_width_hint: int = 0
        self._browser_id: int = id(browser)

    def _browser(self) -> Any:
        b = self._browser_ref()
        if b is None or is_qt_deleted(b):
            return None
        return b

    def _live_browser(self) -> Any:
        if self._cleaned_up or self.delete_coordinator.closing:
            return None
        browser = self._browser()
        if browser is None or getattr(browser, "_closeEventHasCleanedUp", False):
            return None
        return browser

    def attach(self) -> None:
        browser = self._browser()
        if browser is None:
            return

        if LEGACY_PACKAGE_ID in sys.modules:
            logger.warning("Kioku Fastbar: legacy package 46611790 is also loaded; using isolated object names.")

        setattr(browser, CONTROLLER_ATTR, self)
        self.delete_coordinator.install_close_with_callback_wrapper(browser)

        self._event_filter = _BrowserEventFilter(self, browser)
        browser.installEventFilter(self._event_filter)

        _prune_attached_controllers()
        _ATTACHED_CONTROLLERS[id(self)] = weakref.ref(self)

        # Connect per-Browser focus / focusWindow observers (applicationStateChanged is shared via global tracking).
        app = QApplication.instance()
        if app is not None:
            if hasattr(app, "focusChanged"):
                try:
                    app.focusChanged.connect(self._on_focus_changed)
                    self._app_connections.append((app.focusChanged, self._on_focus_changed))
                except Exception as exc:
                    logger.warning("Kioku Fastbar: failed to connect focusChanged: %s", exc)
            if hasattr(app, "focusWindowChanged"):
                try:
                    app.focusWindowChanged.connect(self._on_focus_window_changed)
                    self._app_connections.append((app.focusWindowChanged, self._on_focus_window_changed))
                except Exception as exc:
                    logger.warning("Kioku Fastbar: failed to connect focusWindowChanged: %s", exc)

        # Connect browser.destroyed cleanup
        if hasattr(browser, "destroyed"):
            try:
                browser.destroyed.connect(self._on_browser_destroyed)
            except Exception as exc:
                logger.warning("Kioku Fastbar: failed to connect browser.destroyed: %s", exc)

        # Connect selection model signals if available
        self._connect_selection_signals(browser)

        # Build locked toolbar (Top or Bottom placement per profile config)
        tb = QToolBar("Kioku Fastbar", browser)
        tb.setObjectName(TOOLBAR_OBJECT_NAME)
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        browser.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)
        self.toolbar = tb

        # Register with global Kioku-aware foreground tracker, live app.applicationStateChanged, & keyboard controller.
        _tracker, kb = _ensure_global_tracking()
        self._app_env.app_state_observed = _GLOBAL_APP_STATE_CONNECTED
        active_prof = self._resolve_active_profile(browser)
        profile_cfg_init = _CURRENT_CONFIG["profiles"][active_prof]
        kb.register_browser(
            browser,
            on_effective_change=self._on_keyboard_hidden_changed,
            automatic_search=self._is_automatic_top_search if _is_kioku() else None,
            active_profile=active_prof,
            keyboard_auto_hide=bool(profile_cfg_init.get("keyboard_auto_hide", False)),
        )
        self._connect_safe_area_signals(browser)

        # Resize debounce timer
        timer = QTimer(browser)
        timer.setSingleShot(True)
        timer.setInterval(_RESIZE_DEBOUNCE_MS)
        timer.timeout.connect(self._on_resize_debounced)
        self._resize_timer = timer

        self.rebuild(force=True)
        profile_cfg = _CURRENT_CONFIG["profiles"][self._active_profile]
        self._user_visible = bool(profile_cfg.get("visible_by_default", True))
        self._apply_effective_visibility()

        if not kb.has_input_method() or _is_kioku():
            search = getattr(getattr(browser, "form", None), "searchEdit", None)
            line = search.lineEdit() if callable(getattr(search, "lineEdit", None)) else None
            edited = getattr(line or search, "textEdited", None)
            if edited is not None:
                edited.connect(self.on_search_input)
                self._app_connections.append((edited, self.on_search_input))
        if callable(getattr(tb, "toggleViewAction", None)):
            triggered = tb.toggleViewAction().triggered
            triggered.connect(self._on_toolbar_toggle)
            self._app_connections.append((triggered, self._on_toolbar_toggle))
        self._observe_restore(browser)

        # Guarded zero-delay post-restore reconciliation
        self_ref = weakref.ref(self)
        QTimer.singleShot(0, lambda: _safe_reconcile(self_ref))

    def _connect_selection_signals(self, browser: Any) -> None:
        if self._selection_connected:
            return
        table = getattr(browser, "table", None)
        tv = getattr(table, "_view", None) if table is not None else None
        if tv is None:
            return
        sm = tv.selectionModel() if hasattr(tv, "selectionModel") else None
        if sm is None:
            return
        connected_any = False
        for sig_name in ("selectionChanged", "currentChanged"):
            sig = getattr(sm, sig_name, None)
            if sig is not None:
                try:
                    slot = self._on_selection_changed
                    sig.connect(slot)
                    self._app_connections.append((sig, slot))
                    connected_any = True
                except Exception as exc:
                    logger.warning("Kioku Fastbar: failed to connect %s: %s", sig_name, exc)
        if connected_any:
            self._selection_connected = True

    def _on_app_state_changed(self, state: Any) -> None:
        if self._feedback is not None and state != Qt.ApplicationState.ApplicationActive:
            self._feedback.interrupt()
        self.delete_coordinator.on_app_state_changed(state)

    def _on_focus_changed(self, old: Any, new: Any) -> None:
        browser = self._browser()
        if browser is not None:
            self.delete_coordinator.on_focus_changed(old, new, browser)

    def _on_focus_window_changed(self, _window: Any) -> None:
        browser = self._live_browser()
        if browser is not None:
            app = QApplication.instance()
            active = app.activeWindow() if app is not None and callable(getattr(app, "activeWindow", None)) else None
            self.delete_coordinator.on_active_window_changed(active, browser)
            self.sync_action_proxy("preview")

    def _on_selection_changed(self, *_args: Any) -> None:
        self.delete_coordinator.on_selection_or_row_changed()
        browser = self._live_browser()
        if browser is not None:
            self.view_cycle.reconcile(browser)
        self.refresh_all_states()

    def _on_keyboard_hidden_changed(self, hidden: bool) -> None:
        self._keyboard_hidden = bool(hidden)
        self._apply_effective_visibility()

    def _apply_effective_visibility(self) -> None:
        if self.toolbar is None or is_qt_deleted(self.toolbar) or self._cleaned_up:
            return
        user_vis = True if self._user_visible is None else bool(self._user_visible)
        self.toolbar.setVisible(KeyboardAutoHideController.effective_visible(user_vis, self._keyboard_hidden))

    def _connect_safe_area_signals(self, browser: Any) -> None:
        if browser is None or is_qt_deleted(browser):
            return
        ctrl_ref = weakref.ref(self)

        def _recompute(*_args: Any) -> None:
            c = ctrl_ref()
            if c is None or c._cleaned_up:
                return
            c._apply_safe_area_padding()
            b = c._browser()
            if b is not None:
                c._apply_conditional_scroll(b)

        handle = browser.windowHandle() if callable(getattr(browser, "windowHandle", None)) else None
        if handle is not None and not is_qt_deleted(handle) and hasattr(handle, "safeAreaMarginsChanged"):
            hid = id(handle)
            if hid not in self._connected_safe_handles:
                try:
                    handle.safeAreaMarginsChanged.connect(_recompute)
                    self._safe_area_connections.append((handle.safeAreaMarginsChanged, _recompute))
                    self._connected_safe_handles.add(hid)
                except Exception as exc:
                    logger.warning("Kioku Fastbar: failed to connect safeAreaMarginsChanged: %s", exc)
        scr = browser.screen() if callable(getattr(browser, "screen", None)) else None
        if scr is not None and not is_qt_deleted(scr):
            sid = id(scr)
            if sid not in self._connected_screens:
                connected_any = False
                for sig_name in ("orientationChanged", "geometryChanged"):
                    sig = getattr(scr, sig_name, None)
                    if sig is not None:
                        try:
                            sig.connect(_recompute)
                            self._safe_area_connections.append((sig, _recompute))
                            connected_any = True
                        except Exception as exc:
                            logger.warning("Kioku Fastbar: failed to connect screen.%s: %s", sig_name, exc)
                if connected_any:
                    self._connected_screens.add(sid)

    def _apply_safe_area_padding(self) -> None:
        browser = self._browser()
        if browser is None or self.toolbar is None or is_qt_deleted(self.toolbar) or self._cleaned_up:
            return
        profile_cfg = _CURRENT_CONFIG["profiles"][self._active_profile]
        placement = str(profile_cfg.get("placement", "top"))
        left, _top, right, bottom = query_safe_area_margins(browser)
        pad_bottom = bottom if placement == "bottom" else 0
        if hasattr(self.toolbar, "setContentsMargins"):
            self.toolbar.setContentsMargins(left, 0, right, pad_bottom)

    def _apply_dock_area(self, browser: Any, placement: str) -> bool:
        tb = self.toolbar
        if tb is None or is_qt_deleted(tb) or browser is None or is_qt_deleted(browser):
            return False
        if hasattr(tb, "setMovable"):
            tb.setMovable(False)
        if hasattr(tb, "setFloatable"):
            tb.setFloatable(False)
        area = Qt.ToolBarArea.BottomToolBarArea if placement == "bottom" else Qt.ToolBarArea.TopToolBarArea
        needs_redock = True
        if hasattr(browser, "toolBarArea"):
            current_area = browser.toolBarArea(tb)
            is_floating = bool(tb.isFloating()) if hasattr(tb, "isFloating") else False
            needs_redock = (current_area != area) or is_floating
        if needs_redock and hasattr(browser, "addToolBar"):
            browser.addToolBar(area, tb)
            return True
        return False

    def _current_browser_width(self, browser: Any) -> int:
        if browser is None or is_qt_deleted(browser):
            return 0
        if callable(getattr(browser, "width", None)):
            w = int(browser.width())
            if w > 0:
                return w
        scr = browser.screen() if callable(getattr(browser, "screen", None)) else None
        if scr is not None and callable(getattr(scr, "availableGeometry", None)):
            return int(scr.availableGeometry().width())
        return 0

    def _dispose_toolbar_items(self) -> None:
        if self._feedback is not None:
            self._feedback.dispose()
            self._feedback = None
        owner_tb = self._items_owner_toolbar if self._items_owner_toolbar is not None else self.toolbar
        dispose_toolbar_items(owner_tb, self._owned_items, is_deleted=is_qt_deleted)
        self._items_owner_toolbar = None
        self._proxies.clear()
        self._menu_proxy_ids.clear()
        self._dropdowns.clear()
        self._proxy_enabled.clear()

    def _teardown_scroll_area(self) -> None:
        sa = self._scroll_area
        inner = self._inner_toolbar
        self._scroll_area = None
        self._inner_toolbar = None
        self._scroll_mode = False
        if sa is not None and not is_qt_deleted(sa):
            try:
                from aqt.qt import QScroller  # type: ignore[import-not-found]

                QScroller.ungrabGesture(sa.viewport())
            except Exception as exc:
                logger.debug("Kioku Fastbar: QScroller.ungrabGesture skipped: %s", exc)
            try:
                sa.deleteLater()
            except (TypeError, RuntimeError) as exc:
                logger.debug("Kioku Fastbar: scroll area deleteLater skipped: %s", exc)
        if inner is not None and not is_qt_deleted(inner):
            try:
                inner.deleteLater()
            except (TypeError, RuntimeError) as exc:
                logger.debug("Kioku Fastbar: inner toolbar deleteLater skipped: %s", exc)

    def _populate_toolbar_widgets(
        self,
        target_tb: Any,
        browser: Any,
        profile_cfg: dict[str, Any],
        night_mode: bool,
        presence_map: dict[str, bool],
        flag_labels_map: dict[int, str],
        owned_items: OwnedToolbarItems,
    ) -> tuple[dict[str, Any], dict[str, tuple[Any, tuple[str, ...]]]]:
        density = str(profile_cfg.get("density", "full_labels"))
        size_preset = str(profile_cfg.get("size_preset", "medium"))
        selection_dimming = bool(profile_cfg.get("selection_dimming", True))
        icon_pt = effective_icon_size_pt(density, size_preset)
        target_tb.setIconSize(QSize(icon_pt, icon_pt))
        if density == "compact":
            target_tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        else:
            target_tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        target_tb.setStyleSheet(
            build_toolbar_qss(
                night_mode=night_mode,
                density=density,
                size_preset=size_preset,
                selection_dimming=selection_dimming,
            )
        )

        slots = resolve_toolbar_slots(profile_cfg, presence_map, fallback_action_id="fastbar_settings")
        override_labels = {f"flag_{i}": lbl for i, lbl in flag_labels_map.items()}
        dis_color = theme_colors(night_mode)["fg_disabled"]
        override_colors = {f"flag_{i}": (FLAG_SWATCH_COLORS[i], dis_color) for i in range(1, 8)}

        def _instant_popup(btn: Any) -> None:
            if hasattr(btn, "setPopupMode"):
                btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        def _no_focus(btn: Any) -> None:
            if hasattr(btn, "setFocusPolicy"):
                btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        return populate_toolbar_slots(
            target_tb,
            slots,
            browser=browser,
            density=density,
            size_preset=size_preset,
            night_mode=night_mode,
            icon_factory=_make_qta_icon,
            action_factory=lambda parent, text: QAction(text, parent),
            menu_factory=lambda parent: QMenu(parent),
            on_trigger_action=self.trigger_action,
            on_before_menu_show=lambda _gid: self.refresh_all_states(),
            instant_popup_setter=_instant_popup,
            no_focus_setter=_no_focus,
            override_labels=override_labels,
            override_colors=override_colors,
            owned_items=owned_items,
        )

    def _connect_native_signals(self, browser: Any) -> None:
        for aid in self._proxies:
            native = resolve_native_action(browser, aid)
            if native is not None and hasattr(native, "changed"):
                slot = lambda action_id=aid: self.sync_action_proxy(action_id)
                try:
                    native.changed.connect(slot)
                    self._native_connections.append((native.changed, slot))
                except Exception as exc:
                    logger.warning("Kioku Fastbar: failed to connect native.changed for %s: %s", aid, exc)

        menu_flag = getattr(getattr(browser, "form", None), "menuFlag", None)
        menu_flag_act = menu_flag.menuAction() if menu_flag is not None and hasattr(menu_flag, "menuAction") else None
        if menu_flag_act is not None and hasattr(menu_flag_act, "changed"):
            try:
                menu_flag_act.changed.connect(self._on_flag_menu_changed)
                self._native_connections.append((menu_flag_act.changed, self._on_flag_menu_changed))
            except Exception as exc:
                logger.warning("Kioku Fastbar: failed to connect menuFlag.changed: %s", exc)

    def _apply_conditional_scroll(self, browser: Any) -> None:
        if (
            self.toolbar is None
            or browser is None
            or is_qt_deleted(browser)
            or self._rebuilding
            or self._cleaned_up
            or not callable(getattr(self.toolbar, "sizeHint", None))
        ):
            return
        raw_w = self._current_browser_width(browser)
        if raw_w <= 0:
            return
        left, _top, right, _bottom = query_safe_area_margins(browser)
        usable_w = usable_viewport_width(raw_w, left, right)
        if usable_w <= 0:
            return
        need_scroll = should_enable_scroll(self._content_width_hint, usable_w)
        if self._content_width_hint <= 0 or need_scroll != self._scroll_mode:
            self.rebuild(force=True)

    def _on_browser_destroyed(self, *_args: Any) -> None:
        if _FG_TRACKER is not None:
            _FG_TRACKER.on_destroyed(self._browser_id)
        self.cleanup()

    def _is_automatic_top_search(self, focused: Any, active: Any) -> bool:
        # Kioku can activate the search field and report the input method
        # before the first paint. A top bar does not obstruct that field.
        return (
            self._setup_search_focus is not False
            and _CURRENT_CONFIG["profiles"][self._active_profile]["placement"] == "top"
            # A visible, active Browser can still be waiting for first focus.
            # Native iOS editor ownership has no active Qt window.
            and (is_browser_search_edit_widget(self._browser(), focused)
                 or (focused is None and active is self._browser()))
        )

    def update_search_focus(self, widget: Any, previous: Any = None) -> None:
        browser = self._browser()
        kb = _KB_CONTROLLER
        if browser is None or kb is None or self._cleaned_up:
            return
        if (not is_browser_search_edit_widget(browser, widget)
                or (previous is not None and not is_browser_search_edit_widget(browser, previous))):
            self._setup_search_focus = False
        elif self._setup_search_focus is None:
            self._setup_search_focus = not self._first_show_done or (
                _is_kioku() and self._is_automatic_top_search(widget, browser)
            )
        if kb.has_input_method():
            kb.recompute_for(self._browser_id)
            return
        wa_ime = getattr(getattr(Qt, "WidgetAttribute", None), "WA_InputMethodEnabled", None)
        kb.set_editable_focus(
            self._browser_id, is_editable_widget(widget, wa_input_method_enabled=wa_ime),
            is_initial_setup_search=self._setup_search_focus,
        )

    def on_search_input(self, *_args: Any) -> None:
        # A tap or text edit need not produce another focusChanged.
        self._setup_search_focus = False
        app = QApplication.instance()
        focused = app.focusWidget() if app is not None else None
        if is_browser_search_edit_widget(self._browser(), focused):
            self.update_search_focus(focused)

    def on_browser_show(self) -> None:
        if self._first_show_done or self._cleaned_up:
            return
        # Qt remembers pre-show focus on the window but can emit focusChanged
        # only after Show, once the application activates that window.
        browser = self._live_browser()
        if browser is None:
            return
        if _KB_CONTROLLER is not None and (not _KB_CONTROLLER.has_input_method() or _is_kioku()):
            focused = browser.focusWidget() if callable(getattr(browser, "focusWidget", None)) else None
            # Kioku may assign its first search focus after both Show and
            # activation. Keep it undecided until focus or user input arrives.
            if self._setup_search_focus is None and (focused is not None or not _is_kioku()):
                self._setup_search_focus = is_browser_search_edit_widget(browser, focused)
        self._first_show_done = True
        if _KB_CONTROLLER is not None:
            _KB_CONTROLLER.recompute_for(self._browser_id)
        self.post_restore_reconcile()

    def on_font_changed(self) -> None:
        if self._cleaned_up or self._rebuilding:
            return
        self._content_width_hint = 0
        self.rebuild(force=True)

    def schedule_resize_reconcile(self) -> None:
        if self._cleaned_up or self._resize_timer is None:
            return
        self._apply_safe_area_padding()
        self._apply_conditional_scroll(self._browser())
        if _CURRENT_CONFIG.get("profile_mode") == "auto":
            self._resize_timer.start(_RESIZE_DEBOUNCE_MS)

    def _on_resize_debounced(self) -> None:
        if self._cleaned_up or self._rebuilding:
            return
        self.rebuild(force=False)

    def _resolve_active_profile(self, browser: Any) -> str:
        width: Optional[float] = None
        w = self._current_browser_width(browser)
        if w > 0:
            width = float(w)
        env = detect_environment(available_width=width)
        return resolve_profile(_CURRENT_CONFIG.get("profile_mode", "auto"), env)

    def _observe_restore(self, browser: Any) -> None:
        # A late restoreState can override the dock and visibility after both
        # startup callbacks. Observe completion, never infer restoration from Hide.
        restore = getattr(browser, "restoreState", None)
        if not callable(restore):
            return
        self._previous_restore = vars(browser).get("restoreState")
        ref = weakref.ref(self)

        def restore_state(*args: Any, **kwargs: Any) -> Any:
            result = restore(*args, **kwargs)
            ctrl = ref()
            if result and ctrl is not None and ctrl._first_show_done:
                live = ctrl._live_browser()
                if live is not None:
                    ctrl._restore_dock_and_visibility(live)
            return result

        browser.restoreState = restore_state
        self._restore_wrapper = restore_state

    def _restore_dock_and_visibility(self, browser: Any) -> None:
        profile_cfg = _CURRENT_CONFIG["profiles"][self._active_profile]
        self._apply_dock_area(browser, str(profile_cfg.get("placement", "top")))
        if not self._user_toggled_after_show:
            self._user_visible = bool(profile_cfg.get("visible_by_default", True))
        self._apply_effective_visibility()

    def post_restore_reconcile(self) -> None:
        browser = self._browser()
        if browser is None or self.toolbar is None or is_qt_deleted(self.toolbar) or self._cleaned_up:
            return
        self._connect_selection_signals(browser)
        # Re-attempt safe-area hookup now that browser.windowHandle() exists after show().
        self._connect_safe_area_signals(browser)
        self.rebuild(force=False)
        self._restore_dock_and_visibility(browser)
        self._apply_safe_area_padding()
        self._apply_conditional_scroll(browser)
        self.view_cycle.reconcile(browser)
        self.refresh_all_states()

    def toggle_visibility(self) -> None:
        if self.toolbar is None or self._cleaned_up:
            return
        self._on_toolbar_toggle(self._user_visible is False)

    def _on_toolbar_toggle(self, visible: bool) -> None:
        self._user_toggled_after_show = True
        self._user_visible = visible
        self._apply_effective_visibility()

    def _disconnect_native_signals(self) -> None:
        self._watch_preview(None)
        for sig, slot in self._native_connections:
            try:
                sig.disconnect(slot)
            except Exception:
                pass
        self._native_connections.clear()

    def rebuild(self, *, force: bool = False) -> None:
        browser = self._browser()
        if browser is None or self.toolbar is None or is_qt_deleted(self.toolbar) or self._rebuilding or self._cleaned_up:
            return
        if bool(getattr(browser, "_closeEventHasCleanedUp", False)):
            return

        active_profile = self._resolve_active_profile(browser)
        profile_cfg = _CURRENT_CONFIG["profiles"][active_profile]
        night_mode = _is_night_mode()
        presence_map = compute_presence_map(browser, include_pr2=True)
        flag_labels_map = get_flag_labels(mw, include_defaults=False)
        self._flag_labels = flag_labels_map
        flag_labels_sig = tuple(sorted(flag_labels_map.items()))
        sig = compute_render_signature(
            active_profile=active_profile,
            profile_config=profile_cfg,
            night_mode=night_mode,
            presence_map=presence_map,
            flag_labels=flag_labels_sig,
        )
        if not force and sig == self._last_signature:
            return

        self._rebuilding = True
        try:
            self._disconnect_native_signals()
            self._dispose_toolbar_items()
            self._teardown_scroll_area()
            self._active_profile = active_profile
            self._last_signature = sig

            tb = self.toolbar
            tb.clear()
            density = str(profile_cfg.get("density", "full_labels"))
            size_preset = str(profile_cfg.get("size_preset", "medium"))
            placement = str(profile_cfg.get("placement", "top"))
            left, _top, right, _bottom = query_safe_area_margins(browser)
            raw_w = self._current_browser_width(browser)
            usable_w = usable_viewport_width(raw_w, left, right)
            scroller = None

            if usable_w > 0 and hasattr(tb, "sizeHint"):
                # Measure on an unattached toolbar so QMainWindow is never inflated to full content width.
                candidate = QToolBar("Kioku Fastbar", None)
                candidate.setObjectName(TOOLBAR_OBJECT_NAME)
                candidate.setMovable(False)
                candidate.setFloatable(False)
                if hasattr(candidate, "setContentsMargins"):
                    candidate.setContentsMargins(0, 0, 0, 0)
                candidate_owned = OwnedToolbarItems()
                cand_proxies, cand_dropdowns = self._populate_toolbar_widgets(
                    candidate,
                    browser,
                    profile_cfg,
                    night_mode,
                    presence_map,
                    flag_labels_map,
                    candidate_owned,
                )
                content_w = measure_toolbar_content_width(candidate)
                self._content_width_hint = content_w

                if should_enable_scroll(content_w, usable_w):
                    from aqt.qt import QScroller, QScrollerProperties  # type: ignore[import-not-found]

                    inner = candidate
                    inner_h = 0
                    if callable(getattr(inner, "sizeHint", None)):
                        sh = inner.sizeHint()
                        inner_h = int(sh.height()) if sh is not None and callable(getattr(sh, "height", None)) else 0
                    if inner_h <= 0:
                        inner_h = effective_toolbar_height_pt(density, size_preset)

                    sa = _create_horizontal_scroll_area(tb, inner_h)
                    sa.setWidget(inner)
                    # Top-level adjustSize() caps width at two thirds of the screen.
                    # Size only the child, leaving the viewport free to shrink.
                    inner.resize(inner.sizeHint().width() or content_w, inner_h)
                    if hasattr(sa, "viewport"):
                        try:
                            vp = sa.viewport()
                            QScroller.grabGesture(vp, QScroller.ScrollerGestureType.LeftMouseButtonGesture)
                            scroller = QScroller.scroller(vp)
                            props = scroller.scrollerProperties()
                            props.setScrollMetric(
                                QScrollerProperties.ScrollMetric.VerticalOvershootPolicy,
                                QScrollerProperties.OvershootPolicy.OvershootAlwaysOff,
                            )
                            props.setScrollMetric(QScrollerProperties.ScrollMetric.DragStartDistance, 0.004)
                            # Deliver presses immediately. The state observer cancels
                            # the button if the viewport takes over, even after a hold.
                            props.setScrollMetric(QScrollerProperties.ScrollMetric.MousePressEventDelay, 0.0)
                            props.setScrollMetric(QScrollerProperties.ScrollMetric.MaximumClickThroughVelocity, 0.0)
                            scroller.setScrollerProperties(props)
                        except Exception as exc:
                            logger.debug("Kioku Fastbar: QScroller setup skipped: %s", exc)

                    tb.setStyleSheet(build_scroll_wrapper_qss(night_mode=night_mode))
                    tb.addWidget(sa)
                    self._owned_items = candidate_owned
                    self._items_owner_toolbar = inner
                    self._proxies = cand_proxies
                    self._dropdowns = cand_dropdowns
                    self._menu_proxy_ids = {
                        mid for _group_act, member_ids in self._dropdowns.values() for mid in member_ids
                    }
                    self._scroll_area = sa
                    self._inner_toolbar = inner
                    self._scroll_mode = True
                else:
                    dispose_toolbar_items(candidate, candidate_owned, is_deleted=is_qt_deleted)
                    if hasattr(candidate, "deleteLater"):
                        candidate.deleteLater()
                    new_owned = OwnedToolbarItems()
                    self._owned_items = new_owned
                    self._items_owner_toolbar = tb
                    self._proxies, self._dropdowns = self._populate_toolbar_widgets(
                        tb,
                        browser,
                        profile_cfg,
                        night_mode,
                        presence_map,
                        flag_labels_map,
                        new_owned,
                    )
                    self._menu_proxy_ids = {
                        mid for _group_act, member_ids in self._dropdowns.values() for mid in member_ids
                    }
                    self._scroll_mode = False
            else:
                self._content_width_hint = 0
                new_owned = OwnedToolbarItems()
                self._owned_items = new_owned
                self._items_owner_toolbar = tb
                self._proxies, self._dropdowns = self._populate_toolbar_widgets(
                    tb,
                    browser,
                    profile_cfg,
                    night_mode,
                    presence_map,
                    flag_labels_map,
                    new_owned,
                )
                self._menu_proxy_ids = {
                    mid for _group_act, member_ids in self._dropdowns.values() for mid in member_ids
                }
                self._scroll_mode = False

            items = self._owned_items
            if items.buttons and hasattr(items.buttons[0][0], "pressed"):
                self._feedback = _ButtonFeedback(items, scroller)
            self._connect_native_signals(browser)

            kb_auto = bool(profile_cfg.get("keyboard_auto_hide", False))
            self._apply_dock_area(browser, placement)
            if _KB_CONTROLLER is not None:
                _KB_CONTROLLER.update_browser_policy(self._browser_id, active_profile, kb_auto)
            self._apply_safe_area_padding()
            self.refresh_all_states()
        finally:
            self._rebuilding = False

    def _on_flag_menu_changed(self) -> None:
        for i in range(1, 8):
            self.sync_action_proxy(f"flag_{i}")
        self.sync_action_proxy("flag_clear")

    def _watch_preview(self, preview: Any) -> None:
        if preview is self._watched_preview:
            return
        old, self._watched_preview = self._watched_preview, None
        if old is not None and not is_qt_deleted(old):
            try:
                old.finished.disconnect(self._on_preview_finished)
            except (RuntimeError, TypeError) as exc:
                logger.debug("Kioku Fastbar: Preview already disconnected: %s", exc)
        if preview is not None and not is_qt_deleted(preview) and hasattr(preview, "finished"):
            preview.finished.connect(self._on_preview_finished)
            self._watched_preview = preview

    def _on_preview_finished(self, *_args: Any) -> None:
        # Let Anki clear Browser._previewer before evaluating the action.
        ref = weakref.ref(self)
        def refresh() -> None:
            ctrl = ref()
            if ctrl is not None:
                ctrl.sync_action_proxy("preview")
        QTimer.singleShot(0, refresh)

    def _apply_proxy_state(self, action_id: str, proxy: Any, state: Any) -> None:
        if action_id == "preview":
            self._watch_preview(getattr(self._browser(), "_previewer", None))
        proxy.setEnabled(bool(state.enabled))
        proxy.setCheckable(bool(state.checkable))
        if state.checkable:
            proxy.setChecked(bool(state.checked))
        if state.tooltip:
            proxy.setToolTip(state.tooltip)
        if state.text:
            density = str(_CURRENT_CONFIG["profiles"][self._active_profile].get("density", "full_labels"))
            if action_id in self._menu_proxy_ids or density == "full_labels":
                proxy.setText(state.text)
        self._proxy_enabled[action_id] = bool(state.enabled)

    def sync_action_proxy(self, action_id: str) -> None:
        if self._syncing_proxy or self._cleaned_up:
            return
        browser = self._live_browser()
        proxy = self._proxies.get(action_id)
        if browser is None or proxy is None or is_qt_deleted(proxy):
            return
        self._syncing_proxy = True
        try:
            native = resolve_native_action(browser, action_id)
            state = compute_action_state(action_id, browser, native_action=native, flag_labels=self._flag_labels)
            self._apply_proxy_state(action_id, proxy, state)
            self.refresh_all_dropdowns()
        finally:
            self._syncing_proxy = False

    def refresh_all_dropdowns(self) -> None:
        for _gid, (group_act, member_ids) in self._dropdowns.items():
            if not is_qt_deleted(group_act):
                group_act.setEnabled(compute_dropdown_enabled(member_ids, self._proxy_enabled))

    def refresh_all_states(self) -> None:
        if self._syncing_proxy or self._cleaned_up:
            return
        browser = self._live_browser()
        if browser is None:
            return
        self._syncing_proxy = True
        try:
            self._proxy_enabled.clear()
            for aid, proxy in self._proxies.items():
                if is_qt_deleted(proxy):
                    continue
                native = resolve_native_action(browser, aid)
                state = compute_action_state(aid, browser, native_action=native, flag_labels=self._flag_labels)
                self._apply_proxy_state(aid, proxy, state)
            self.refresh_all_dropdowns()
        finally:
            self._syncing_proxy = False

    def _reveal_table_for_delete(self, browser: Any) -> None:
        table_pane, _ = self.view_cycle._get_panes(browser)
        if table_pane is not None and not table_pane.isVisible():
            self.view_cycle.requested_mode = "split"
        _default_reveal_table_and_focus(browser)

    def trigger_action(self, action_id: str) -> None:
        browser = self._browser()
        if browser is None or self._cleaned_up:
            return
        if action_id == "fastbar_settings":
            _open_settings_dialog(browser)
            return
        if action_id == "toggle_fastbar":
            self.toggle_visibility()
            return
        if action_id == "toggle_sidebar":
            trigger_toggle_sidebar(browser)
            return
        if action_id == "toggle_bury":
            trigger_toggle_bury(browser)
            self.refresh_all_states()
            return
        if action_id == "flag_clear":
            trigger_clear_flag(browser)
            self.refresh_all_states()
            return
        spec = ACTION_SPECS.get(action_id)
        if spec is not None and spec.flag_index is not None:
            trigger_flag_action(browser, spec.flag_index)
            self.refresh_all_states()
            return
        if action_id == "preview":
            trigger_preview(browser)
            self.refresh_all_states()
            return
        if action_id == "view_cycle":
            self.view_cycle.cycle(browser, show_tooltip=lambda msg: tooltip(msg, parent=browser))
            self.refresh_all_states()
            return
        if action_id == "clear_selection":
            trigger_clear_selection(browser)
            self.refresh_all_states()
            return
        if action_id == "delete_note":
            profile_cfg = _CURRENT_CONFIG["profiles"][self._active_profile]
            confirm = bool(profile_cfg.get("confirm_delete", False))
            self.delete_coordinator.trigger_delete(
                browser,
                confirm_delete=confirm,
                show_tooltip=lambda msg: tooltip(msg, parent=browser),
                layout_snapshotter=lambda b: (self.view_cycle.requested_mode, _snapshot_browser_layout(b)),
                layout_revealer=self._reveal_table_for_delete,
                layout_restorer=lambda b, snap: (
                    setattr(self.view_cycle, "requested_mode", snap[0]),
                    _restore_browser_layout(b, snap[1]) if snap[1] is not None else None,
                ),
                reconciler=lambda b: (self.view_cycle.reconcile(b), self.refresh_all_states()),
            )
            return
        native = resolve_native_action(browser, action_id)
        if native is not None and bool(native.isEnabled()):
            native.trigger()

    def cleanup(self) -> None:
        if self._cleaned_up:
            return
        self._cleaned_up = True
        self._app_env.app_state_observed = False
        self.delete_coordinator.begin_closing()
        browser = self._browser()
        self.delete_coordinator.restore_close_with_callback_wrapper(browser)
        if (browser is not None and self._restore_wrapper is not None
                and vars(browser).get("restoreState") is self._restore_wrapper):
            if self._previous_restore is None:
                del browser.restoreState
            else:
                browser.restoreState = self._previous_restore
        self._restore_wrapper = self._previous_restore = None
        _ATTACHED_CONTROLLERS.pop(id(self), None)
        _prune_attached_controllers()
        if _KB_CONTROLLER is not None:
            _KB_CONTROLLER.unregister_browser(self._browser_id)
        for sig, slot in self._safe_area_connections:
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError) as exc:
                logger.debug("Kioku Fastbar: safe-area signal disconnect skipped: %s", exc)
        self._safe_area_connections.clear()
        self._connected_safe_handles.clear()
        self._connected_screens.clear()
        self._disconnect_native_signals()
        self._dispose_toolbar_items()
        self._teardown_scroll_area()
        if self.toolbar is not None and not is_qt_deleted(self.toolbar):
            try:
                self.toolbar.clear()
            except Exception:
                pass
        for sig, slot in self._app_connections:
            try:
                sig.disconnect(slot)
            except Exception:
                pass
        self._app_connections.clear()
        if browser is not None and self._event_filter is not None:
            try:
                browser.removeEventFilter(self._event_filter)
            except Exception:
                pass
        self._event_filter = None
        if self._resize_timer is not None:
            try:
                self._resize_timer.stop()
            except Exception:
                pass
            self._resize_timer = None
        if browser is not None:
            _CONTROLLERS.pop(browser, None)
        if not _ATTACHED_CONTROLLERS:
            _teardown_global_tracking()


def _snapshot_browser_layout(browser: Any) -> Optional[tuple[bool, bool, list[int]]]:
    splitter = getattr(getattr(browser, "form", None), "splitter", None)
    if splitter is None or not hasattr(splitter, "count") or splitter.count() < 2:
        return None
    table_pane = splitter.widget(0)
    editor_pane = splitter.widget(1)
    if table_pane is None or editor_pane is None:
        return None
    sizes = list(splitter.sizes()) if hasattr(splitter, "sizes") else []
    return (bool(table_pane.isVisible()), bool(editor_pane.isVisible()), sizes)


def _restore_browser_layout(browser: Any, snapshot: tuple[bool, bool, list[int]]) -> None:
    if browser is None or is_qt_deleted(browser):
        return
    splitter = getattr(getattr(browser, "form", None), "splitter", None)
    if splitter is None or not hasattr(splitter, "count") or splitter.count() < 2:
        return
    table_vis, editor_vis, sizes = snapshot
    table_pane = splitter.widget(0)
    editor_pane = splitter.widget(1)
    if table_pane is not None:
        table_pane.setVisible(table_vis)
    if editor_pane is not None:
        editor_pane.setVisible(editor_vis)
    if sizes and hasattr(splitter, "setSizes"):
        splitter.setSizes(sizes)


def _safe_reconcile(ctrl_ref: weakref.ReferenceType[BrowserToolbarController]) -> None:
    ctrl = ctrl_ref()
    if ctrl is not None:
        ctrl.post_restore_reconcile()


def _apply_new_config_to_all_browsers(new_config: dict[str, Any]) -> None:
    global _CURRENT_CONFIG
    _CURRENT_CONFIG = new_config
    for ctrl in list(_CONTROLLERS.values()):
        ctrl.rebuild(force=True)


def _on_browser_menus_did_init(browser: Any) -> None:
    menu_view = get_view_menu(browser)
    if menu_view is None:
        return
    menu_view.addSeparator()

    toggle_act = QAction("Toggle Fastbar", browser)
    toggle_act.setObjectName(VIEW_TOGGLE_OBJ)
    toggle_act.triggered.connect(lambda _checked=False, b=browser: _toggle_for_browser(b))
    menu_view.addAction(toggle_act)

    config_act = QAction("Fastbar Settings...", browser)
    config_act.setObjectName(VIEW_CONFIG_OBJ)
    config_act.triggered.connect(lambda _checked=False, b=browser: _open_settings_dialog(b))
    menu_view.addAction(config_act)


def _toggle_for_browser(browser: Any) -> None:
    ctrl = _CONTROLLERS.get(browser)
    if ctrl is not None:
        ctrl.toggle_visibility()


def _on_browser_will_show(browser: Any) -> None:
    if browser in _CONTROLLERS:
        return
    ctrl = BrowserToolbarController(browser)
    _CONTROLLERS[browser] = ctrl
    ctrl.attach()


def _on_browser_did_change_row(browser: Any) -> None:
    ctrl = _CONTROLLERS.get(browser)
    if ctrl is not None and ctrl._live_browser() is not None:
        ctrl.delete_coordinator.on_selection_or_row_changed()
        # Synchronous B4 reconciliation (no timers, no event pumping) before returning to Qt.
        ctrl.view_cycle.reconcile(browser)
        ctrl.refresh_all_states()


def _on_flag_label_did_change(*_args: Any) -> None:
    for ctrl in list(_CONTROLLERS.values()):
        ctrl.rebuild(force=True)


def _on_undo_state_did_change(*_args: Any) -> None:
    for ctrl in list(_CONTROLLERS.values()):
        ctrl.sync_action_proxy("undo")


def _on_operation_did_execute(*_args: Any) -> None:
    for ctrl in list(_CONTROLLERS.values()):
        if ctrl._operation_pending or ctrl._live_browser() is None:
            continue
        ctrl._operation_pending = True
        ctrl_ref = weakref.ref(ctrl)
        QTimer.singleShot(0, lambda r=ctrl_ref: _deferred_op_refresh(r))


def _deferred_op_refresh(ctrl_ref: weakref.ReferenceType[BrowserToolbarController]) -> None:
    ctrl = ctrl_ref()
    if ctrl is None:
        return
    ctrl._operation_pending = False
    browser = ctrl._live_browser()
    if browser is not None:
        ctrl.view_cycle.reconcile(browser)
        ctrl.refresh_all_states()


def _on_theme_did_change() -> None:
    qta.reset_cache()
    for ctrl in list(_CONTROLLERS.values()):
        ctrl.rebuild(force=True)


def _on_profile_will_close() -> None:
    for ctrl in list(_CONTROLLERS.values()):
        ctrl.delete_coordinator.begin_closing()


def init_addon() -> None:
    """Register hooks and config callback once when Anki loads Kioku Fastbar."""
    global _INITIALIZED, _ACTIVE_ADDON_ID, _CURRENT_CONFIG
    if _INITIALIZED:
        return
    _INITIALIZED = True

    _ACTIVE_ADDON_ID = _resolve_active_addon_id()
    startup = load_startup_config(
        mw.addonManager,
        _ACTIVE_ADDON_ID,
        resolve_addon_id=_resolve_active_addon_id,
    )
    _CURRENT_CONFIG = startup.config

    # Always consume Tools > Add-ons > Config callback by returning True.
    mw.addonManager.setConfigAction(__name__, on_addon_config_action)

    gui_hooks.browser_menus_did_init.append(_on_browser_menus_did_init)
    gui_hooks.browser_will_show.append(_on_browser_will_show)
    if hasattr(gui_hooks, "browser_did_change_row"):
        gui_hooks.browser_did_change_row.append(_on_browser_did_change_row)
    if hasattr(gui_hooks, "undo_state_did_change"):
        gui_hooks.undo_state_did_change.append(_on_undo_state_did_change)
    if hasattr(gui_hooks, "operation_did_execute"):
        gui_hooks.operation_did_execute.append(_on_operation_did_execute)
    if hasattr(gui_hooks, "theme_did_change"):
        gui_hooks.theme_did_change.append(_on_theme_did_change)
    if hasattr(gui_hooks, "flag_label_did_change"):
        gui_hooks.flag_label_did_change.append(_on_flag_label_did_change)
    if hasattr(gui_hooks, "profile_will_close"):
        gui_hooks.profile_will_close.append(_on_profile_will_close)
