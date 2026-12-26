# -*- coding: utf-8 -*-
#
# Kioku Fastbar: an Anki Browser toolbar add-on for Desktop Anki 26.x and Kioku iOS.
#
# Modification Notice (2026-12-26):
#   This is a modified fork ("kioku_fastbar", v3.0.0) of upstream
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
    build_toolbar_qss,
    compute_render_signature,
    dispose_toolbar_items,
    effective_icon_size_pt,
    effective_max_height,
    effective_toolbar_height_pt,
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
_CURRENT_CONFIG: dict[str, Any] = default_config()
_ACTIVE_ADDON_ID: str = ""
_INITIALIZED: bool = False
_RESIZE_DEBOUNCE_MS = 50
_FG_TRACKER: Optional[ForegroundWindowTracker] = None
_KB_CONTROLLER: Optional[KeyboardAutoHideController] = None
_APP_FILTER: Optional["_AppWindowEventFilter"] = None
_GLOBAL_CONNECTIONS: list[tuple[Any, Any]] = []


class _AppWindowEventFilter(QObject):
    """Lightweight app-level event filter feeding ForegroundWindowTracker (B3)."""

    def __init__(self, tracker: ForegroundWindowTracker, parent: Any = None) -> None:
        super().__init__(parent)
        self._tracker = tracker

    def eventFilter(self, obj: Any, event: Any) -> bool:
        etype = event.type()
        if etype not in (QEvent.Type.Show, QEvent.Type.WindowActivate, QEvent.Type.Close, QEvent.Type.Hide):
            return False
        if not (callable(getattr(obj, "isWidgetType", None)) and obj.isWidgetType()):
            return False
        if callable(getattr(obj, "isWindow", None)) and not obj.isWindow():
            return False
        if etype in (QEvent.Type.Show, QEvent.Type.WindowActivate):
            self._tracker.promote(obj)
        elif etype == QEvent.Type.Close:
            self._tracker.on_close_request(obj)
        elif etype == QEvent.Type.Hide:
            self._tracker.on_hide(obj)
        return False


def _ensure_global_tracking() -> tuple[ForegroundWindowTracker, KeyboardAutoHideController]:
    global _FG_TRACKER, _KB_CONTROLLER, _APP_FILTER
    if _FG_TRACKER is not None and _KB_CONTROLLER is not None:
        return _FG_TRACKER, _KB_CONTROLLER

    tracker = ForegroundWindowTracker(schedule_fn=lambda cb: QTimer.singleShot(0, cb))
    kb = KeyboardAutoHideController(tracker)

    def _get_qt_state() -> tuple[Any, Any, Any]:
        app = QApplication.instance()
        if app is None:
            return (None, None, None)
        return (app.focusWidget(), app.activeModalWidget(), app.activeWindow())

    kb.set_state_getter(_get_qt_state)

    app = QApplication.instance()
    if app is not None:
        tracker.seed(app.topLevelWidgets(), app.activeWindow())
        filt = _AppWindowEventFilter(tracker, app)
        app.installEventFilter(filt)
        _APP_FILTER = filt

        try:
            kb.set_app_foreground(QGuiApplication.applicationState() == Qt.ApplicationState.ApplicationActive)
            sig = QGuiApplication.applicationStateChanged
            slot = lambda state: kb.set_app_foreground(state == Qt.ApplicationState.ApplicationActive)
            sig.connect(slot)
            _GLOBAL_CONNECTIONS.append((sig, slot))
        except Exception as exc:
            logger.warning("Kioku Fastbar: failed to connect global applicationStateChanged: %s", exc)

        im = QGuiApplication.inputMethod()
        if im is not None:
            kb.set_im_visible(bool(im.isVisible()))

            def _on_im_changed(_im: Any = im) -> None:
                if _im is None or is_qt_deleted(_im):
                    return
                try:
                    kb.set_im_visible(bool(_im.isVisible()))
                except (AttributeError, RuntimeError):
                    return

            for sig_name in ("visibleChanged", "keyboardRectangleChanged"):
                sig = getattr(im, sig_name, None)
                if sig is not None:
                    try:
                        sig.connect(_on_im_changed)
                        _GLOBAL_CONNECTIONS.append((sig, _on_im_changed))
                    except Exception as exc:
                        logger.warning("Kioku Fastbar: failed to connect inputMethod.%s: %s", sig_name, exc)
        else:
            kb.set_im_visible(None)

        if hasattr(app, "focusChanged"):
            slot = lambda _old, _new: kb.recompute_all()
            try:
                app.focusChanged.connect(slot)
                _GLOBAL_CONNECTIONS.append((app.focusChanged, slot))
            except Exception as exc:
                logger.warning("Kioku Fastbar: failed to connect global focusChanged: %s", exc)

        if hasattr(app, "focusWindowChanged"):
            slot = lambda win: (tracker.on_focus_window_changed(win, app.activeWindow()), kb.recompute_all())
            try:
                app.focusWindowChanged.connect(slot)
                _GLOBAL_CONNECTIONS.append((app.focusWindowChanged, slot))
            except Exception as exc:
                logger.warning("Kioku Fastbar: failed to connect global focusWindowChanged: %s", exc)

        try:
            app.aboutToQuit.connect(_teardown_global_tracking)
            _GLOBAL_CONNECTIONS.append((app.aboutToQuit, _teardown_global_tracking))
        except Exception as exc:
            logger.warning("Kioku Fastbar: failed to connect global aboutToQuit: %s", exc)

    _FG_TRACKER = tracker
    _KB_CONTROLLER = kb
    return tracker, kb


def _teardown_global_tracking() -> None:
    global _FG_TRACKER, _KB_CONTROLLER, _APP_FILTER
    for sig, slot in _GLOBAL_CONNECTIONS:
        try:
            sig.disconnect(slot)
        except (TypeError, RuntimeError) as exc:
            logger.debug("Kioku Fastbar: global signal disconnect skipped: %s", exc)
    _GLOBAL_CONNECTIONS.clear()
    app = QApplication.instance()
    if app is not None and _APP_FILTER is not None:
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
        if etype == QEvent.Type.Close:
            # Synchronously cancel pending Delete requests before Anki ignores Close.
            ctrl.delete_coordinator.begin_closing()
            return False
        if etype == QEvent.Type.Hide:
            ctrl.delete_coordinator.on_browser_hidden()
            return False
        if etype == QEvent.Type.WindowDeactivate:
            ctrl.delete_coordinator.on_window_deactivate(browser)
            return False
        if etype == QEvent.Type.Show:
            ctrl.on_browser_show()
            return False
        if etype == QEvent.Type.Resize:
            ctrl.schedule_resize_reconcile()
            return False
        return False


class BrowserToolbarController:
    """Per-Browser lifecycle, proxy action sync, dropdown refresh, and Delete coordinator."""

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
        self._base_max_height: int = 48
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

        # Coexistence-safe attribute and toolbar setup
        setattr(browser, CONTROLLER_ATTR, self)
        self.delete_coordinator.install_close_with_callback_wrapper(browser)

        self._event_filter = _BrowserEventFilter(self, browser)
        browser.installEventFilter(self._event_filter)

        # Persistent app-level observers for B2 Delete cancellation (disconnected in cleanup).
        app = QApplication.instance()
        if app is None:
            logger.error(
                "Kioku Fastbar: QApplication.instance() is None; cannot connect applicationStateChanged for Delete cancellation."
            )
        else:
            app_state_sig = getattr(app, "applicationStateChanged", None)
            if app_state_sig is None or not hasattr(app_state_sig, "connect"):
                logger.error(
                    "Kioku Fastbar: live QApplication instance has no bound applicationStateChanged signal; Delete cancellation observer not connected."
                )
            else:
                try:
                    app_state_sig.connect(self._on_app_state_changed)
                    self._app_connections.append((app_state_sig, self._on_app_state_changed))
                    self._app_env.app_state_observed = True
                except Exception as exc:
                    logger.error(
                        "Kioku Fastbar: failed to connect app.applicationStateChanged: %s",
                        exc,
                        exc_info=True,
                    )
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
            try:
                app.aboutToQuit.connect(self.delete_coordinator.begin_closing)
                self._app_connections.append((app.aboutToQuit, self.delete_coordinator.begin_closing))
            except Exception as exc:
                logger.warning("Kioku Fastbar: failed to connect aboutToQuit: %s", exc)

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

        # Register with global Kioku-aware foreground tracker & keyboard auto-hide controller
        _tracker, kb = _ensure_global_tracking()
        active_prof = self._resolve_active_profile(browser)
        profile_cfg_init = _CURRENT_CONFIG["profiles"][active_prof]
        kb.register_browser(
            browser,
            on_effective_change=self._on_keyboard_hidden_changed,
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
        self.delete_coordinator.on_app_state_changed(state)

    def _on_focus_changed(self, old: Any, new: Any) -> None:
        browser = self._browser()
        if browser is not None:
            self.delete_coordinator.on_focus_changed(old, new, browser)

    def _on_focus_window_changed(self, _window: Any) -> None:
        browser = self._live_browser()
        if browser is not None:
            app = QApplication.instance()
            active = app.activeWindow() if app is not None and hasattr(app, "activeWindow") else None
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
        if self.toolbar is None or self._cleaned_up:
            return
        user_vis = True if self._user_visible is None else bool(self._user_visible)
        self.toolbar.setVisible(KeyboardAutoHideController.effective_visible(user_vis, self._keyboard_hidden))

    def _connect_safe_area_signals(self, browser: Any) -> None:
        if browser is None or is_qt_deleted(browser):
            return
        ctrl_ref = weakref.ref(self)

        def _recompute() -> None:
            c = ctrl_ref()
            if c is not None:
                c._apply_safe_area_padding()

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
        if browser is None or self.toolbar is None or self._cleaned_up:
            return
        profile_cfg = _CURRENT_CONFIG["profiles"][self._active_profile]
        placement = str(profile_cfg.get("placement", "top"))
        left, _top, right, bottom = query_safe_area_margins(browser)
        pad_bottom = bottom if placement == "bottom" else 0
        self.toolbar.setContentsMargins(left, 0, right, pad_bottom)
        self.toolbar.setMaximumHeight(effective_max_height(self._base_max_height, pad_bottom))

    def _apply_dock_area(self, browser: Any, placement: str) -> None:
        if self.toolbar is None or browser is None or is_qt_deleted(browser):
            return
        area = Qt.ToolBarArea.BottomToolBarArea if placement == "bottom" else Qt.ToolBarArea.TopToolBarArea
        if hasattr(browser, "toolBarArea") and browser.toolBarArea(self.toolbar) == area:
            return
        browser.addToolBar(area, self.toolbar)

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

    def _populate_target_toolbar(
        self,
        target_tb: Any,
        browser: Any,
        profile_cfg: dict[str, Any],
        night_mode: bool,
        presence_map: dict[str, bool],
        flag_labels_map: dict[int, str],
    ) -> None:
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

        self._proxies, self._dropdowns = populate_toolbar_slots(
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
        )
        self._menu_proxy_ids = {
            mid for _group_act, member_ids in self._dropdowns.values() for mid in member_ids
        }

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
        if self.toolbar is None or browser is None or is_qt_deleted(browser) or self._rebuilding:
            return
        raw_w = browser.width() if hasattr(browser, "width") else 0
        if raw_w <= 0:
            return
        left, _top, right, _bottom = query_safe_area_margins(browser)
        usable_w = usable_viewport_width(raw_w, left, right)
        if usable_w <= 0:
            return
        need_scroll = should_enable_scroll(self._content_width_hint, usable_w)
        if need_scroll != self._scroll_mode:
            self.rebuild(force=True)
            return
        if self._scroll_mode and self._scroll_area is not None and not is_qt_deleted(self._scroll_area):
            self._scroll_area.setFixedWidth(usable_w)

    def _on_browser_destroyed(self, *_args: Any) -> None:
        if _FG_TRACKER is not None:
            _FG_TRACKER.on_destroyed(self._browser_id)
        self.cleanup()

    def on_browser_show(self) -> None:
        if self._first_show_done or self._cleaned_up:
            return
        self._first_show_done = True
        self.post_restore_reconcile()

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
        if browser is not None and not is_qt_deleted(browser):
            w = browser.width()
            if w > 0:
                width = float(w)
            else:
                scr = browser.screen() if hasattr(browser, "screen") else None
                if scr is not None:
                    width = float(scr.availableGeometry().width())
        env = detect_environment(available_width=width)
        return resolve_profile(_CURRENT_CONFIG.get("profile_mode", "auto"), env)

    def _reconcile_top_dock_placement(self, browser: Any) -> bool:
        """Reconcile PR 1 locked Top dock placement even if restoreState() moved or floated the toolbar."""
        tb = self.toolbar
        if tb is None or is_qt_deleted(tb) or browser is None or is_qt_deleted(browser):
            return False
        if hasattr(tb, "setMovable"):
            tb.setMovable(False)
        if hasattr(tb, "setFloatable"):
            tb.setFloatable(False)
        top_area = Qt.ToolBarArea.TopToolBarArea
        needs_redock = True
        if hasattr(browser, "toolBarArea"):
            current_area = browser.toolBarArea(tb)
            is_floating = bool(tb.isFloating()) if hasattr(tb, "isFloating") else False
            needs_redock = (current_area != top_area) or is_floating
        if needs_redock and hasattr(browser, "addToolBar"):
            browser.addToolBar(top_area, tb)
            return True
        return False

    def post_restore_reconcile(self) -> None:
        browser = self._browser()
        if browser is None or self.toolbar is None or is_qt_deleted(self.toolbar) or self._cleaned_up:
            return
        self._connect_selection_signals(browser)
        # Re-attempt safe-area hookup now that browser.windowHandle() exists after show().
        self._connect_safe_area_signals(browser)
        self.rebuild(force=False)
        profile_cfg = _CURRENT_CONFIG["profiles"][self._active_profile]
        self._apply_dock_area(browser, str(profile_cfg.get("placement", "top")))
        if not self._user_toggled_after_show:
            self._user_visible = bool(profile_cfg.get("visible_by_default", True))
            self._apply_effective_visibility()
        elif redocked and self._user_visible is not None:
            self._apply_effective_visibility()
        self._apply_safe_area_padding()
        self._apply_conditional_scroll(browser)
        self.view_cycle.reconcile(browser)
        self.refresh_all_states()

    def toggle_visibility(self) -> None:
        if self.toolbar is None or self._cleaned_up:
            return
        self._user_toggled_after_show = True
        current_user_vis = True if self._user_visible is None else bool(self._user_visible)
        self._user_visible = not current_user_vis
        self._apply_effective_visibility()

    def _disconnect_native_signals(self) -> None:
        self._watch_preview(None)
        for sig, slot in self._native_connections:
            try:
                sig.disconnect(slot)
            except Exception:
                pass
        self._native_connections.clear()

    def _dispose_toolbar_items(self) -> None:
        dispose_toolbar_items(self.toolbar, self._owned_items, is_deleted=is_qt_deleted)
        self._proxies.clear()
        self._menu_proxy_ids.clear()
        self._dropdowns.clear()
        self._proxy_enabled.clear()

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
            left, _top, right, bottom = query_safe_area_margins(browser)
            pad_bottom = bottom if placement == "bottom" else 0
            max_h = effective_toolbar_height_pt(density, size_preset)
            self._base_max_height = max_h
            tb.setContentsMargins(0, 0, 0, 0)
            tb.setMaximumHeight(effective_max_height(max_h, pad_bottom))

            # Populate non-scrolling toolbar first (zero margins) to measure margin-free content width.
            self._populate_target_toolbar(tb, browser, profile_cfg, night_mode, presence_map, flag_labels_map)
            self._content_width_hint = int(tb.sizeHint().width()) if hasattr(tb, "sizeHint") else 0
            raw_w = int(browser.width()) if hasattr(browser, "width") else 0
            usable_w = usable_viewport_width(raw_w, left, right)

            # Activate real horizontal QScrollArea + QScroller strictly when content overflows usable width.
            if usable_w > 0 and should_enable_scroll(self._content_width_hint, usable_w):
                self._disconnect_native_signals()
                self._dispose_toolbar_items()
                tb.clear()
                from aqt.qt import QFrame, QScrollArea, QScroller, QScrollerProperties  # type: ignore[import-not-found]
                sa = QScrollArea(tb)
                sa.setFrameShape(QFrame.Shape.NoFrame)
                sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                sa.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                sa.setWidgetResizable(False)

                inner = QToolBar(sa)
                inner.setObjectName(TOOLBAR_OBJECT_NAME)
                inner.setMovable(False)
                inner.setFloatable(False)
                inner.setContentsMargins(0, 0, 0, 0)
                inner.setMaximumHeight(max_h)
                self._populate_target_toolbar(inner, browser, profile_cfg, night_mode, presence_map, flag_labels_map)
                inner.adjustSize()

                sa.setWidget(inner)
                sa.setFixedWidth(usable_w)
                sa.setFixedHeight(min(inner.sizeHint().height(), max_h) if hasattr(inner, "sizeHint") else max_h)
                QScroller.grabGesture(sa.viewport(), QScroller.ScrollerGestureType.LeftMouseButtonGesture)
                props = QScroller.scroller(sa.viewport()).scrollerProperties()
                props.setScrollMetric(
                    QScrollerProperties.ScrollMetric.VerticalOvershootPolicy,
                    QScrollerProperties.OvershootPolicy.OvershootAlwaysOff,
                )
                props.setScrollMetric(QScrollerProperties.ScrollMetric.DragStartDistance, 0.004)
                QScroller.scroller(sa.viewport()).setScrollerProperties(props)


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
        self._teardown_scroll_area()
        self._disconnect_native_signals()
        self._dispose_toolbar_items()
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
