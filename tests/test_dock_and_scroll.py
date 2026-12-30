# -*- coding: utf-8 -*-
"""PR 4 regression tests: safe-area zero-inset preservation vs Qt fallback,
ForegroundWindowTracker (B3), 5-condition native iOS web-editor keyboard auto-hide,
multi-Browser / modal / non-Browser isolation, ignored Close, dead refs, and conditional scroll.
"""

from __future__ import annotations

import gc
import unittest
import weakref
from typing import Any, Callable

from src.toolbar import (
    ForegroundWindowTracker,
    KeyboardAutoHideController,
    query_safe_area_margins,
    resolve_keyboard_owner_window,
    should_enable_scroll,
)


class _FakeWindow:
    def __init__(self, name: str, *, visible: bool = True, wtype: str = "Window", margins: tuple[int, int, int, int] = (0, 0, 0, 34)) -> None:
        self.name = name
        self._visible = visible
        self._wtype = wtype
        self._margins = margins

    def isVisible(self) -> bool:
        return self._visible

    def setVisible(self, v: bool) -> None:
        self._visible = v

    def windowType(self) -> str:
        return self._wtype

    def windowHandle(self) -> Any:
        m = self._margins
        return type("H", (), {"safeAreaMargins": lambda _self: m})()


class TestSafeAreaAndScroll(unittest.TestCase):
    def test_kioku_zero_inset_is_authoritative_and_qt_fallback_only_when_unavailable_or_raises(self) -> None:
        b = _FakeWindow("browser", margins=(0, 0, 0, 34))
        # Kioku returns (0,0,0,0) -> MUST NOT fall back to Qt 34pt!
        self.assertEqual(query_safe_area_margins(b, kioku_safe_area=lambda _br: (0, 0, 0, 0)), (0, 0, 0, 0))
        # Kioku raises -> fall back to Qt windowHandle safeAreaMargins().
        def _boom(_br: Any) -> Any:
            raise RuntimeError("kioku unavailable")

        self.assertEqual(query_safe_area_margins(b, kioku_safe_area=_boom), (0, 0, 0, 34))
        # Kioku returns non-zero -> honored directly.
        self.assertEqual(query_safe_area_margins(b, kioku_safe_area=lambda _br: (4, 0, 4, 20)), (4, 0, 4, 20))

    def test_conditional_scroll_decision(self) -> None:
        from src.toolbar import effective_max_height, usable_viewport_width

        self.assertFalse(should_enable_scroll(322, 375))
        self.assertFalse(should_enable_scroll(375, 375))
        self.assertTrue(should_enable_scroll(376, 375))
        self.assertTrue(should_enable_scroll(450, 390))  # large Dynamic Type font scale overflow

        # Bottom safe-area inset expands QToolBar maxHeight so buttons are never clipped.
        self.assertEqual(effective_max_height(48, 0), 48)
        self.assertEqual(effective_max_height(48, 34), 82)
        self.assertEqual(effective_max_height(42, -5), 42)

        # Horizontal safe-area insets shrink usable width consistently (no scroll ping-pong).
        self.assertEqual(usable_viewport_width(430, 44, 44), 342)
        self.assertEqual(usable_viewport_width(375, 0, 0), 375)
        self.assertEqual(usable_viewport_width(50, 44, 44), 0)
        self.assertTrue(should_enable_scroll(360, usable_viewport_width(430, 44, 44)))
        self.assertFalse(should_enable_scroll(342, usable_viewport_width(430, 44, 44)))


class TestForegroundTrackerAndKeyboardB3(unittest.TestCase):
    def test_five_condition_native_ios_web_editor_regression(self) -> None:
        # Conditions: (1) im visible, (2) app foreground, (3) focus_widget=None,
        # (4) active_window=None, (5) Browser reports isActiveWindow() == False.
        b = _FakeWindow("Browser")
        b.isActiveWindow = lambda: False  # type: ignore[attr-defined]
        tracker = ForegroundWindowTracker()
        tracker.seed([b], active_window=b)
        kb = KeyboardAutoHideController(tracker)
        kb.set_state_getter(lambda: (None, None, None))
        hidden_events: list[bool] = []
        kb.register_browser(b, on_effective_change=hidden_events.append, active_profile="mobile", keyboard_auto_hide=True)
        kb.set_app_foreground(True)
        kb.set_im_visible(True)
        self.assertTrue(kb.is_keyboard_hidden(id(b)))
        self.assertFalse(KeyboardAutoHideController.effective_visible(True, kb.is_keyboard_hidden(id(b))))

        # Genuine app backgrounding immediately restores toolbar even while keyboard flag lingers.
        kb.set_app_foreground(False)
        self.assertFalse(kb.is_keyboard_hidden(id(b)))

        # Return to foreground -> hides again; keyboard dismiss -> restores (retained focus safe).
        kb.set_app_foreground(True)
        self.assertTrue(kb.is_keyboard_hidden(id(b)))
        kb.set_im_visible(False)
        self.assertFalse(kb.is_keyboard_hidden(id(b)))

    def test_ignored_close_keeps_order_and_only_hide_or_destroy_transfers_ownership(self) -> None:
        queue: list[Callable[[], None]] = []
        tracker = ForegroundWindowTracker(schedule_fn=queue.append)
        a = _FakeWindow("A")
        b = _FakeWindow("B")
        tracker.seed([a, b], active_window=b)

        kb = KeyboardAutoHideController(tracker)
        kb.set_state_getter(lambda: (None, None, None))
        kb.register_browser(a, on_effective_change=lambda _h: None, active_profile="mobile", keyboard_auto_hide=True)
        kb.register_browser(b, on_effective_change=lambda _h: None, active_profile="mobile", keyboard_auto_hide=True)
        kb.set_app_foreground(True)
        kb.set_im_visible(True)
        self.assertTrue(kb.is_keyboard_hidden(id(b)))
        self.assertFalse(kb.is_keyboard_hidden(id(a)))

        # Close on B is ignored (still visible) -> B stays ahead even after queued check!
        tracker.on_close_request(b)
        self.assertIs(tracker.front(), b)
        while queue:
            queue.pop(0)()
        self.assertIs(tracker.front(), b)
        self.assertTrue(kb.is_keyboard_hidden(id(b)))
        self.assertFalse(kb.is_keyboard_hidden(id(a)))

        # Close -> Hide -> Re-Show before queued check supersedes stale check!
        tracker.on_close_request(b)
        b.setVisible(False)
        tracker.on_hide(b)
        self.assertIs(tracker.front(), a)
        self.assertFalse(kb.is_keyboard_hidden(id(b)))
        self.assertTrue(kb.is_keyboard_hidden(id(a)))
        b.setVisible(True)
        tracker.promote(b)
        while queue:
            queue.pop(0)()
        self.assertIs(tracker.front(), b)
        self.assertTrue(kb.is_keyboard_hidden(id(b)))
        self.assertFalse(kb.is_keyboard_hidden(id(a)))

        # Actual Hide transfers ownership to A!
        b.setVisible(False)
        tracker.on_hide(b)
        self.assertIs(tracker.front(), a)
        self.assertFalse(kb.is_keyboard_hidden(id(b)))
        self.assertTrue(kb.is_keyboard_hidden(id(a)))

    def test_close_hide_reshow_monotonic_generation_and_popup_close_ignored(self) -> None:
        queue: list[Callable[[], None]] = []
        tracker = ForegroundWindowTracker(schedule_fn=queue.append)
        a = _FakeWindow("A")
        b = _FakeWindow("B")
        popup = _FakeWindow("Popup", wtype="Popup")
        tooltip = _FakeWindow("ToolTip", wtype="ToolTip")
        tracker.seed([a, b], active_window=b)

        kb = KeyboardAutoHideController(tracker)
        kb.set_state_getter(lambda: (None, None, None))
        kb.register_browser(a, on_effective_change=lambda _h: None, active_profile="mobile", keyboard_auto_hide=True)
        kb.register_browser(b, on_effective_change=lambda _h: None, active_profile="mobile", keyboard_auto_hide=True)
        kb.set_app_foreground(True)
        kb.set_im_visible(True)

        # Popups and tooltips must never insert orphan keys or schedule close checks.
        tracker.on_close_request(popup)
        tracker.on_close_request(tooltip)
        self.assertNotIn(id(popup), tracker._window_gen)
        self.assertNotIn(id(tooltip), tracker._window_gen)
        self.assertEqual(queue, [])

        # Close -> Hide -> Re-Show (Show + WindowActivate): monotonic counter must NEVER
        # reset or collide with the earlier close generation.
        tracker.on_close_request(b)
        close_gen = tracker._window_gen[id(b)]
        b.setVisible(False)
        tracker.on_hide(b)
        self.assertNotIn(id(b), tracker._window_gen)
        b.setVisible(True)
        tracker.promote(b)  # Show
        gen_after_show = tracker._window_gen[id(b)]
        self.assertGreater(gen_after_show, close_gen)
        tracker.promote(b)  # WindowActivate
        gen_after_activate = tracker._window_gen[id(b)]
        self.assertGreater(gen_after_activate, gen_after_show)

        # Drain queued stale post-close check: b must remain frontmost and own keyboard hiding.
        self.assertEqual(len(queue), 1)
        while queue:
            queue.pop(0)()
        self.assertIs(tracker.front(), b)
        self.assertTrue(kb.is_keyboard_hidden(id(b)))
        self.assertFalse(kb.is_keyboard_hidden(id(a)))

    def test_non_browser_show_hide_destroy_without_focus_or_im_signal(self) -> None:
        tracker = ForegroundWindowTracker()
        a = _FakeWindow("BrowserA")
        add_cards = _FakeWindow("AddCards")
        popup = _FakeWindow("Popup", wtype="Popup")
        tracker.seed([a], active_window=a)

        kb = KeyboardAutoHideController(tracker)
        kb.set_state_getter(lambda: (None, None, None))
        kb.register_browser(a, on_effective_change=lambda _h: None, active_profile="mobile", keyboard_auto_hide=True)
        kb.set_app_foreground(True)
        kb.set_im_visible(True)
        self.assertTrue(kb.is_keyboard_hidden(id(a)))

        # Popup is excluded from tracking and does not steal ownership.
        tracker.promote(popup)
        self.assertIs(tracker.front(), a)

        # Non-Browser Show restores A SOLELY via ordering change (no focus/IM signal).
        tracker.promote(add_cards)
        self.assertIs(tracker.front(), add_cards)
        self.assertFalse(kb.is_keyboard_hidden(id(a)))

        # Non-Browser Hide hides A again SOLELY via ordering change.
        add_cards.setVisible(False)
        tracker.on_hide(add_cards)
        self.assertIs(tracker.front(), a)
        self.assertTrue(kb.is_keyboard_hidden(id(a)))

        # Dead weakref death callback triggers recompute BEFORE any tracker.front() call.
        temp = _FakeWindow("TempDialog", wtype="Dialog")
        temp_ref = weakref.ref(temp)
        tracker.promote(temp)
        self.assertFalse(kb.is_keyboard_hidden(id(a)))
        del temp
        gc.collect()
        self.assertIsNone(temp_ref())
        self.assertTrue(kb.is_keyboard_hidden(id(a)))
        self.assertIs(tracker.front(), a)

    def test_non_browser_destroyed_signal_and_gc_notify_before_front_and_disconnect_cleanly(self) -> None:
        class _SignalWindow(_FakeWindow):
            def __init__(self, name: str, *, visible: bool = True, wtype: str = "Dialog") -> None:
                super().__init__(name, visible=visible, wtype=wtype)
                self.destroyed = _Sig()

        tracker = ForegroundWindowTracker()
        a = _SignalWindow("BrowserA", wtype="Window")
        non_browser = _SignalWindow("AddCards", wtype="Window")
        tracker.seed([a], active_window=a)

        kb = KeyboardAutoHideController(tracker)
        kb.set_state_getter(lambda: (None, None, None))
        kb.register_browser(a, on_effective_change=lambda _h: None, active_profile="mobile", keyboard_auto_hide=True)
        kb.set_app_foreground(True)
        kb.set_im_visible(True)
        self.assertTrue(kb.is_keyboard_hidden(id(a)))
        self.assertEqual(len(a.destroyed.slots), 1)

        # (1) Promoting non_browser connects destroyed strictly once; emitting destroyed
        # without any Hide event flips kb.is_keyboard_hidden(id(a)) back to True BEFORE front().
        tracker.promote(non_browser)
        tracker.promote(non_browser)
        self.assertEqual(len(non_browser.destroyed.slots), 1)
        self.assertFalse(kb.is_keyboard_hidden(id(a)))

        non_browser.destroyed.emit()
        self.assertTrue(kb.is_keyboard_hidden(id(a)))
        self.assertEqual(len(non_browser.destroyed.slots), 0)
        self.assertIs(tracker.front(), a)

        # (2) & (4) No strong references retained even when a destroyed signal exists:
        # weakref dies after del + gc.collect() and recomputes BEFORE any tracker.front() call.
        temp = _SignalWindow("TempNonBrowser", wtype="Dialog")
        temp_ref = weakref.ref(temp)
        tracker.promote(temp)
        self.assertEqual(len(temp.destroyed.slots), 1)
        self.assertFalse(kb.is_keyboard_hidden(id(a)))
        del temp
        gc.collect()
        self.assertIsNone(temp_ref())
        self.assertTrue(kb.is_keyboard_hidden(id(a)))
        self.assertIs(tracker.front(), a)

        # on_hide disconnects destroyed cleanly.
        other = _SignalWindow("OtherDialog", wtype="Dialog")
        tracker.promote(other)
        self.assertEqual(len(other.destroyed.slots), 1)
        other.setVisible(False)
        tracker.on_hide(other)
        self.assertEqual(len(other.destroyed.slots), 0)

        # (3) clear() disconnects tracked destroyed signals and tolerates already-deleted wrappers.
        deleted_win = _SignalWindow("DeletedWin", wtype="Dialog")
        tracker.promote(deleted_win)
        self.assertEqual(len(deleted_win.destroyed.slots), 1)

        def _boom_disconnect(_fn: Any) -> None:
            raise RuntimeError("wrapped C/C++ object has been deleted")

        deleted_win.destroyed.disconnect = _boom_disconnect  # type: ignore[method-assign]
        tracker.clear()
        self.assertEqual(len(a.destroyed.slots), 0)

    def test_modal_isolation_profile_switch_editable_fallback_and_cleanup(self) -> None:
        tracker = ForegroundWindowTracker()
        b = _FakeWindow("B")
        modal = _FakeWindow("Modal", wtype="Dialog")
        tracker.seed([b], active_window=b)
        self.assertIs(resolve_keyboard_owner_window(None, modal, b, b, True), modal)
        self.assertIsNone(resolve_keyboard_owner_window(None, None, b, b, False))

        kb = KeyboardAutoHideController(tracker)
        kb.set_state_getter(lambda: (None, None, None))
        kb.register_browser(b, on_effective_change=lambda _h: None, active_profile="mobile", keyboard_auto_hide=True)
        # Editable-focus fallback only when inputMethod() is None; ignores initial setupSearch focus.
        kb.set_im_visible(None)
        kb.set_editable_focus(id(b), True, is_initial_setup_search=True)
        self.assertFalse(kb.is_keyboard_hidden(id(b)))
        kb.set_editable_focus(id(b), True)
        self.assertTrue(kb.is_keyboard_hidden(id(b)))
        # Switching to desktop clears keyboard_hidden immediately.
        kb.update_browser_policy(id(b), "desktop", True)
        self.assertFalse(kb.is_keyboard_hidden(id(b)))
        kb.cleanup()
        tracker.clear()

    def test_delayed_safe_area_and_screen_signals_recalculate(self) -> None:
        class _Sig:
            def __init__(self) -> None:
                self.slots: list[Callable[[], None]] = []
            def connect(self, fn: Callable[[], None]) -> None:
                self.slots.append(fn)
            def emit(self) -> None:
                for fn in list(self.slots):
                    fn()

        margins_holder = [(0, 0, 0, 0)]
        safe_sig = _Sig()
        orient_sig = _Sig()
        geom_sig = _Sig()
        b = _FakeWindow("browser", margins=(0, 0, 0, 0))
        b.windowHandle = lambda: type(  # type: ignore[method-assign]
            "H",
            (),
            {"safeAreaMargins": lambda _s: margins_holder[0], "safeAreaMarginsChanged": safe_sig},
        )()
        recorded: list[tuple[int, int, int, int]] = []

        def _recalc() -> None:
            recorded.append(query_safe_area_margins(b))

        safe_sig.connect(_recalc)
        orient_sig.connect(_recalc)
        geom_sig.connect(_recalc)

        margins_holder[0] = (0, 0, 0, 34)
        safe_sig.emit()
        margins_holder[0] = (20, 0, 20, 21)
        orient_sig.emit()
        margins_holder[0] = (0, 0, 0, 0)
        geom_sig.emit()
        self.assertEqual(recorded, [(0, 0, 0, 34), (20, 0, 20, 21), (0, 0, 0, 0)])

    def test_stale_focus_fallthrough_dialog_close_rejection_hw_keyboard_and_multi_browser(self) -> None:
        # 1. Stale Qt focus in closed/hidden window with active_window=None falls through to foreground_window.
        closed_win = _FakeWindow("Closed", visible=False)
        stale_focus = type("W", (), {"window": lambda _self: closed_win})()
        fg = _FakeWindow("FrontBrowser", visible=True)
        self.assertIs(resolve_keyboard_owner_window(stale_focus, None, None, fg, True), fg)

        # 2. Dialog rejecting Close stays ranked ahead of Browser A even after queued check.
        queue: list[Callable[[], None]] = []
        tracker = ForegroundWindowTracker(schedule_fn=queue.append)
        a = _FakeWindow("BrowserA")
        a.isActiveWindow = lambda: False  # type: ignore[attr-defined]
        b = _FakeWindow("BrowserB")
        b.isActiveWindow = lambda: False  # type: ignore[attr-defined]
        dlg = _FakeWindow("ConfirmDialog", wtype="Dialog")
        tracker.seed([a, b], active_window=b)
        kb = KeyboardAutoHideController(tracker)
        kb.set_state_getter(lambda: (None, None, None))
        kb.register_browser(a, on_effective_change=lambda _h: None, active_profile="mobile", keyboard_auto_hide=True)
        kb.register_browser(b, on_effective_change=lambda _h: None, active_profile="mobile", keyboard_auto_hide=True)
        kb.set_app_foreground(True)
        # Initial open with keyboard hidden -> neither toolbar hidden.
        kb.set_im_visible(False)
        self.assertFalse(kb.is_keyboard_hidden(id(a)))
        self.assertFalse(kb.is_keyboard_hidden(id(b)))
        # Native editor keyboard opens while BOTH Browsers report isActiveWindow() == False -> only front B hides!
        kb.set_im_visible(True)
        self.assertFalse(kb.is_keyboard_hidden(id(a)))
        self.assertTrue(kb.is_keyboard_hidden(id(b)))
        # Dialog shown on top rejects Close -> stays frontmost, both Browsers visible.
        tracker.promote(dlg)
        self.assertFalse(kb.is_keyboard_hidden(id(b)))
        tracker.on_close_request(dlg)
        while queue:
            queue.pop(0)()
        self.assertIs(tracker.front(), dlg)
        self.assertFalse(kb.is_keyboard_hidden(id(a)))
        self.assertFalse(kb.is_keyboard_hidden(id(b)))
        # SubWindow is excluded from tracking.
        sub = _FakeWindow("Sub", wtype="SubWindow")
        tracker.promote(sub)
        self.assertIs(tracker.front(), dlg)
        # Hardware keyboard / IM dismissal restores toolbar even when focus retained.
        dlg.setVisible(False)
        tracker.on_hide(dlg)
        self.assertTrue(kb.is_keyboard_hidden(id(b)))
        kb.set_im_visible(False)
        self.assertFalse(kb.is_keyboard_hidden(id(b)))

    def test_all_repo_python_files_compile_cleanly(self) -> None:
        import py_compile
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        for folder in ("src", "tools", "tests"):
            for py_file in sorted((root / folder).rglob("*.py")):
                py_compile.compile(str(py_file), doraise=True)


class _Sig:
    def __init__(self) -> None:
        self.slots: list[Callable[..., None]] = []
        self.disconnect_calls: int = 0

    def connect(self, fn: Callable[..., None]) -> None:
        self.slots.append(fn)

    def disconnect(self, fn: Callable[..., None]) -> None:
        self.disconnect_calls += 1
        if fn in self.slots:
            self.slots.remove(fn)

    def emit(self, *args: Any) -> None:
        for fn in list(self.slots):
            fn(*args)


class _UnboundPyQtSignalDescriptor:
    """Faithful PyQt6 unbound class signal descriptor (no .connect on class)."""

    def __init__(self, attr: str) -> None:
        self._attr = attr

    def __get__(self, obj: Any, objtype: Any = None) -> Any:
        if obj is None:
            return self
        return obj.__dict__[self._attr]


def _make_pr4_fastbar_env(
    *,
    content_width_box: dict[str, int],
    im_present: bool = True,
    initial_im_visible: bool = False,
):
    import contextlib
    import importlib
    import sys
    import types
    from unittest import mock

    ACTIVE = 4
    INACTIVE = 2
    TOP_AREA = 1
    BOTTOM_AREA = 2
    WA_IME = 14

    state_box: dict[str, Any] = {
        "app_state": ACTIVE,
        "active_window": None,
        "active_modal": None,
        "focus_widget": None,
        "top_levels": [],
    }
    created_scroll_areas: list[Any] = []
    created_toolbars: list[Any] = []
    single_shot_callbacks: list[Callable[[], None]] = []

    class _FakeQObject:
        def __init__(self, parent: Any = None) -> None:
            self._parent = parent
            self.delete_later_calls = 0

        def parent(self) -> Any:
            return self._parent

        def setParent(self, p: Any) -> None:
            self._parent = p

        def deleteLater(self) -> None:
            self.delete_later_calls += 1

        def isWidgetType(self) -> bool:
            return False

        def isWindow(self) -> bool:
            return False

    class _FakeMargins:
        def __init__(self, l: int = 0, t: int = 0, r: int = 0, b: int = 0) -> None:
            self._t = (l, t, r, b)

        def left(self) -> int:
            return self._t[0]

        def top(self) -> int:
            return self._t[1]

        def right(self) -> int:
            return self._t[2]

        def bottom(self) -> int:
            return self._t[3]

    class _FakeSize:
        def __init__(self, w: int, h: int) -> None:
            self._w = int(w)
            self._h = int(h)

        def width(self) -> int:
            return self._w

        def height(self) -> int:
            return self._h

    class _FakeQAction(_FakeQObject):
        def __init__(self, text: str = "", parent: Any = None) -> None:
            super().__init__(parent)
            self._text = text
            self._enabled = True
            self._checkable = False
            self._checked = False
            self._tooltip = ""
            self._menu: Any = None
            self.triggered = _Sig()
            self.changed = _Sig()

        def setObjectName(self, _n: str) -> None:
            pass

        def setToolTip(self, t: str) -> None:
            self._tooltip = t

        def setIcon(self, _i: Any) -> None:
            pass

        def setText(self, t: str) -> None:
            self._text = t

        def text(self) -> str:
            return self._text

        def setEnabled(self, v: bool) -> None:
            self._enabled = bool(v)

        def isEnabled(self) -> bool:
            return self._enabled

        def setCheckable(self, v: bool) -> None:
            self._checkable = bool(v)

        def setChecked(self, v: bool) -> None:
            self._checked = bool(v)

        def setMenu(self, m: Any) -> None:
            self._menu = m

        def menu(self) -> Any:
            return self._menu

        def trigger(self) -> None:
            self.triggered.emit()

    class _FakeQMenu(_FakeQObject):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.aboutToShow = _Sig()
            self.actions_list: list[Any] = []

        def setObjectName(self, _n: str) -> None:
            pass

        def addAction(self, a: Any) -> None:
            self.actions_list.append(a)

        def close(self) -> None:
            pass

        def clear(self) -> None:
            self.actions_list.clear()

    class _FakeToolButton:
        def __init__(self, w: int = 0) -> None:
            self._w = w
            self.popup_mode: Any = None
            self.focus_policy: Any = None

        def setPopupMode(self, m: Any) -> None:
            self.popup_mode = m

        def setFocusPolicy(self, p: Any) -> None:
            self.focus_policy = p

        def sizeHint(self) -> _FakeSize:
            return _FakeSize(self._w, 40)

    class _FakeQToolBar(_FakeQObject):
        def __init__(self, title: str = "", parent: Any = None) -> None:
            super().__init__(parent)
            self.title = title
            self.obj_name = ""
            self.toggle = type("Toggle", (), {"triggered": _Sig()})()
            self.movable = True
            self.floatable = True
            self._floating = False
            self._visible = True
            self.contents_margins = (0, 0, 0, 0)
            self.max_height_calls: list[int] = []
            self.direct_action_adds: list[Any] = []
            self.added_widgets: list[Any] = []
            self._actions: list[Any] = []
            self._buttons: dict[int, _FakeToolButton] = {}
            self.style_sheets: list[str] = []
            created_toolbars.append(self)

        def setObjectName(self, n: str) -> None:
            self.obj_name = n

        def toggleViewAction(self):
            return self.toggle

        def setMovable(self, v: bool) -> None:
            self.movable = bool(v)

        def setFloatable(self, v: bool) -> None:
            self.floatable = bool(v)

        def isFloating(self) -> bool:
            return self._floating

        def setToolButtonStyle(self, _s: Any) -> None:
            pass

        def setIconSize(self, _s: Any) -> None:
            pass

        def setStyleSheet(self, qss: str) -> None:
            self.style_sheets.append(qss)

        def setVisible(self, v: bool) -> None:
            self._visible = bool(v)

        def isVisible(self) -> bool:
            return self._visible

        def setContentsMargins(self, l: int, t: int, r: int, b: int) -> None:
            self.contents_margins = (int(l), int(t), int(r), int(b))

        def contentsMargins(self) -> _FakeMargins:
            return _FakeMargins(*self.contents_margins)

        def setMaximumHeight(self, h: int) -> None:
            self.max_height_calls.append(int(h))

        def ensurePolished(self) -> None:
            pass

        def adjustSize(self) -> None:
            self.resized_width = min(533, self.sizeHint().width())

        def resize(self, width: int, height: int) -> None:
            self.resized_width = width if self.parent() is not None else min(533, width)

        def actions(self) -> list[Any]:
            return list(self._actions)

        def addAction(self, a: Any) -> None:
            self._actions.append(a)
            self.direct_action_adds.append(a)
            self._buttons[id(a)] = _FakeToolButton(0)

        def removeAction(self, a: Any) -> None:
            if a in self._actions:
                self._actions.remove(a)

        def addWidget(self, w: Any) -> None:
            self.added_widgets.append(w)

        def clear(self) -> None:
            self._actions.clear()

        def widgetForAction(self, a: Any) -> Any:
            return self._buttons.get(id(a))

        def sizeHint(self) -> _FakeSize:
            return _FakeSize(int(content_width_box["w"]) + self.contents_margins[0] + self.contents_margins[2], 42)

    class _FakeQScrollArea(_FakeQObject):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.frame_shape: Any = None
            self.h_policy: Any = None
            self.v_policy: Any = None
            self.widget_resizable: Any = None
            self.minimum_width: Optional[int] = None
            self.size_policy: Optional[tuple[Any, Any]] = None
            self.fixed_width_calls: list[int] = []
            self.fixed_height_calls: list[int] = []
            self.widget_attached: Any = None
            self._viewport = _FakeQObject(self)
            created_scroll_areas.append(self)

        def setFrameShape(self, s: Any) -> None:
            self.frame_shape = s

        def setHorizontalScrollBarPolicy(self, p: Any) -> None:
            self.h_policy = p

        def setVerticalScrollBarPolicy(self, p: Any) -> None:
            self.v_policy = p

        def setWidgetResizable(self, v: bool) -> None:
            self.widget_resizable = bool(v)

        def setMinimumWidth(self, w: int) -> None:
            self.minimum_width = int(w)

        def setSizePolicy(self, h: Any, v: Any) -> None:
            self.size_policy = (h, v)

        def setFixedWidth(self, w: int) -> None:
            self.fixed_width_calls.append(int(w))

        def setFixedHeight(self, h: int) -> None:
            self.fixed_height_calls.append(int(h))

        def setWidget(self, w: Any) -> None:
            self.widget_attached = w
            w.setParent(self._viewport)

        def viewport(self) -> Any:
            return self._viewport

    class _FakeQScroller:
        grabbed: list[Any] = []
        ungrabbed: list[Any] = []

        @classmethod
        def grabGesture(cls, vp: Any, _kind: Any) -> None:
            cls.grabbed.append(vp)

        @classmethod
        def ungrabGesture(cls, vp: Any) -> None:
            cls.ungrabbed.append(vp)

        @classmethod
        def scroller(cls, _vp: Any) -> Any:
            props = types.SimpleNamespace(
                metrics={},
                setScrollMetric=lambda k, v: None,
            )
            return types.SimpleNamespace(
                scrollerProperties=lambda: props,
                setScrollerProperties=lambda _p: None,
            )

    class _FakeIM:
        def __init__(self, visible: bool) -> None:
            self._visible = visible
            self.visibleChanged = _Sig()
            self.keyboardRectangleChanged = _Sig()

        def isVisible(self) -> bool:
            return self._visible

        def set_visible(self, v: bool) -> None:
            self._visible = bool(v)
            self.visibleChanged.emit()

    im_obj = _FakeIM(initial_im_visible) if im_present else None

    class _FakeQGuiApplication:
        applicationStateChanged = _UnboundPyQtSignalDescriptor("_app_state_changed")

        @staticmethod
        def applicationState() -> int:
            return state_box["app_state"]

        @staticmethod
        def inputMethod() -> Any:
            return im_obj

    class _FakeQApplication(_FakeQGuiApplication):
        _inst: Any = None

        def __init__(self) -> None:
            self.__dict__["_app_state_changed"] = _Sig()
            self.focusChanged = _Sig()
            self.focusWindowChanged = _Sig()
            self.aboutToQuit = _Sig()
            self.installed_filters: list[Any] = []

        @classmethod
        def instance(cls) -> Any:
            return cls._inst

        def topLevelWidgets(self) -> list[Any]:
            return list(state_box["top_levels"])

        def installEventFilter(self, f: Any) -> None:
            self.installed_filters.append(f)

        def removeEventFilter(self, f: Any) -> None:
            if f in self.installed_filters:
                self.installed_filters.remove(f)

        @staticmethod
        def activeWindow() -> Any:
            return state_box["active_window"]

        @staticmethod
        def activeModalWidget() -> Any:
            return state_box["active_modal"]

        @staticmethod
        def focusWidget() -> Any:
            return state_box["focus_widget"]

    app_inst = _FakeQApplication()
    _FakeQApplication._inst = app_inst

    class _FakeQTimer(_FakeQObject):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.timeout = _Sig()

        def setSingleShot(self, _v: bool) -> None:
            pass

        def setInterval(self, _ms: int) -> None:
            pass

        def start(self, _ms: int = 0) -> None:
            pass

        def stop(self) -> None:
            pass

        @staticmethod
        def singleShot(_ms: int, cb: Callable[[], None]) -> None:
            single_shot_callbacks.append(cb)

    @contextlib.contextmanager
    def _ctx():
        aqt_mod = types.ModuleType("aqt")
        aqt_mod.mw = types.SimpleNamespace(  # type: ignore[attr-defined]
            addonManager=types.SimpleNamespace(addonFromModule=lambda _m: "kioku_fastbar"),
            flags=types.SimpleNamespace(all=lambda: []),
        )
        aqt_mod.gui_hooks = types.SimpleNamespace(  # type: ignore[attr-defined]
            browser_menus_did_init=[],
            browser_will_show=[],
            browser_did_change_row=[],
            undo_state_did_change=[],
            operation_did_execute=[],
            theme_did_change=[],
            flag_label_did_change=[],
            profile_will_close=[],
        )

        aqt_qt_mod = types.ModuleType("aqt.qt")
        aqt_qt_mod.QAction = _FakeQAction  # type: ignore[attr-defined]
        aqt_qt_mod.QApplication = _FakeQApplication  # type: ignore[attr-defined]
        aqt_qt_mod.QGuiApplication = _FakeQGuiApplication  # type: ignore[attr-defined]
        aqt_qt_mod.QDialog = _FakeQObject  # type: ignore[attr-defined]
        aqt_qt_mod.QDialogButtonBox = types.SimpleNamespace(  # type: ignore[attr-defined]
            ButtonRole=types.SimpleNamespace(ResetRole=1),
            StandardButton=types.SimpleNamespace(Save=2, Cancel=3),
        )
        aqt_qt_mod.QEvent = types.SimpleNamespace(  # type: ignore[attr-defined]
            Type=types.SimpleNamespace(
                FocusIn=8,
                MouseButtonPress=9,
                TouchBegin=10,
                Close=1,
                Hide=2,
                WindowDeactivate=3,
                Show=4,
                Resize=5,
                WindowActivate=6,
                FontChange=97,
                ApplicationFontChange=36,
            )
        )
        aqt_qt_mod.QFrame = types.SimpleNamespace(Shape=types.SimpleNamespace(NoFrame=0))  # type: ignore[attr-defined]
        aqt_qt_mod.QLabel = _FakeQObject  # type: ignore[attr-defined]
        aqt_qt_mod.QMenu = _FakeQMenu  # type: ignore[attr-defined]
        aqt_qt_mod.QObject = _FakeQObject  # type: ignore[attr-defined]
        aqt_qt_mod.QPlainTextEdit = _FakeQObject  # type: ignore[attr-defined]
        aqt_qt_mod.QScrollArea = _FakeQScrollArea  # type: ignore[attr-defined]
        aqt_qt_mod.QScroller = _FakeQScroller  # type: ignore[attr-defined]
        aqt_qt_mod.QScrollerProperties = types.SimpleNamespace(  # type: ignore[attr-defined]
            ScrollMetric=types.SimpleNamespace(VerticalOvershootPolicy=1, DragStartDistance=2),
            OvershootPolicy=types.SimpleNamespace(OvershootAlwaysOff=0),
        )
        aqt_qt_mod.QScroller.ScrollerGestureType = types.SimpleNamespace(LeftMouseButtonGesture=1)  # type: ignore[attr-defined]
        aqt_qt_mod.QSize = _FakeSize  # type: ignore[attr-defined]
        aqt_qt_mod.QSizePolicy = types.SimpleNamespace(  # type: ignore[attr-defined]
            Policy=types.SimpleNamespace(Ignored=0, Fixed=1, Expanding=7)
        )
        aqt_qt_mod.QTimer = _FakeQTimer  # type: ignore[attr-defined]
        aqt_qt_mod.QToolBar = _FakeQToolBar  # type: ignore[attr-defined]
        aqt_qt_mod.QToolButton = types.SimpleNamespace(  # type: ignore[attr-defined]
            ToolButtonPopupMode=types.SimpleNamespace(InstantPopup=2)
        )
        aqt_qt_mod.QVBoxLayout = _FakeQObject  # type: ignore[attr-defined]
        aqt_qt_mod.Qt = types.SimpleNamespace(  # type: ignore[attr-defined]
            ToolBarArea=types.SimpleNamespace(TopToolBarArea=TOP_AREA, BottomToolBarArea=BOTTOM_AREA),
            ToolButtonStyle=types.SimpleNamespace(ToolButtonIconOnly=0, ToolButtonTextUnderIcon=3),
            FocusPolicy=types.SimpleNamespace(NoFocus=0),
            FocusReason=types.SimpleNamespace(
                MouseFocusReason=0, TabFocusReason=1, BacktabFocusReason=2,
                ShortcutFocusReason=5, OtherFocusReason=7,
            ),
            ApplicationState=types.SimpleNamespace(ApplicationActive=ACTIVE, ApplicationInactive=INACTIVE),
            ScrollBarPolicy=types.SimpleNamespace(ScrollBarAlwaysOff=1),
            WidgetAttribute=types.SimpleNamespace(WA_InputMethodEnabled=WA_IME),
        )

        aqt_theme_mod = types.ModuleType("aqt.theme")
        aqt_theme_mod.theme_manager = types.SimpleNamespace(night_mode=False)  # type: ignore[attr-defined]

        aqt_utils_mod = types.ModuleType("aqt.utils")
        aqt_utils_mod.tooltip = lambda *_a, **_kw: None  # type: ignore[attr-defined]

        qta_mod = types.ModuleType("src.qtawesome")
        qta_mod.icon = lambda *args, **kwargs: ("icon", args, kwargs)  # type: ignore[attr-defined]
        qta_mod.reset_cache = lambda: None  # type: ignore[attr-defined]

        import src as src_pkg

        had_fb = hasattr(src_pkg, "fastbar")
        orig_fb = getattr(src_pkg, "fastbar", None)
        had_qta = hasattr(src_pkg, "qtawesome")
        orig_qta = getattr(src_pkg, "qtawesome", None)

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
                fb = importlib.import_module("src.fastbar")
                yield {
                    "fastbar": fb,
                    "app": app_inst,
                    "QGuiApplication": _FakeQGuiApplication,
                    "QEvent": aqt_qt_mod.QEvent,
                    "Qt": aqt_qt_mod.Qt,
                    "QSizePolicy": aqt_qt_mod.QSizePolicy,
                    "state_box": state_box,
                    "im": im_obj,
                    "scroll_areas": created_scroll_areas,
                    "toolbars": created_toolbars,
                    "timers": single_shot_callbacks,
                }
            finally:
                try:
                    if "src.fastbar" in sys.modules:
                        sys.modules["src.fastbar"]._teardown_global_tracking()
                finally:
                    sys.modules.pop("src.fastbar", None)
                    if had_fb:
                        setattr(src_pkg, "fastbar", orig_fb)
                    elif hasattr(src_pkg, "fastbar"):
                        delattr(src_pkg, "fastbar")
                    if had_qta:
                        setattr(src_pkg, "qtawesome", orig_qta)
                    elif hasattr(src_pkg, "qtawesome"):
                        delattr(src_pkg, "qtawesome")

    return _ctx()


class TestFastbarFixture(unittest.TestCase):
    def test_teardown_failure_propagates_and_restores_modules(self) -> None:
        import sys
        from unittest import mock

        import src

        missing = object()
        module_names = ("aqt", "aqt.qt", "aqt.theme", "aqt.utils", "src.fastbar", "src.qtawesome")
        original_modules = {name: sys.modules.get(name, missing) for name in module_names}
        original_fastbar = getattr(src, "fastbar", missing)
        original_qtawesome = getattr(src, "qtawesome", missing)
        failure = RuntimeError("fixture teardown failed")

        with self.assertRaises(RuntimeError) as raised:
            with _make_pr4_fastbar_env(content_width_box={"w": 320}) as env:
                env["fastbar"]._teardown_global_tracking = mock.Mock(side_effect=failure)
                src.qtawesome = sys.modules["src.qtawesome"]

        self.assertIs(raised.exception, failure)
        for name, module in original_modules.items():
            self.assertIs(sys.modules.get(name, missing), module, name)
        self.assertIs(getattr(src, "fastbar", missing), original_fastbar)
        self.assertIs(getattr(src, "qtawesome", missing), original_qtawesome)


class _PR4Browser:
    def __init__(self, width: int = 430, *, margins: tuple[int, int, int, int] = (0, 0, 0, 0)) -> None:
        self._width = width
        self._margins = margins
        self._visible = True
        self.destroyed = _Sig()
        self.safe_area_sig = _Sig()
        self.orient_sig = _Sig()
        self.geom_sig = _Sig()
        self.event_filters: list[Any] = []
        self.toolbar_areas: dict[Any, Any] = {}
        self.add_toolbar_calls: list[tuple[Any, Any]] = []
        self.search_edit = type("QLineEdit", (), {"lineEdit": lambda _s: None})()
        self.form = type("Form", (), {"searchEdit": self.search_edit})()

    def width(self) -> int:
        return self._width

    def isVisible(self) -> bool:
        return self._visible

    def isWindow(self) -> bool:
        return True

    def isWidgetType(self) -> bool:
        return True

    def windowType(self) -> str:
        return "Window"

    def windowHandle(self) -> Any:
        b = self
        return type(
            "H",
            (),
            {
                "safeAreaMargins": lambda _s: b._margins,
                "safeAreaMarginsChanged": b.safe_area_sig,
            },
        )()

    def screen(self) -> Any:
        b = self
        return type(
            "Scr",
            (),
            {
                "availableGeometry": lambda _s: type("G", (), {"width": lambda _g: b._width})(),
                "orientationChanged": b.orient_sig,
                "geometryChanged": b.geom_sig,
            },
        )()

    def installEventFilter(self, ef: Any) -> None:
        self.event_filters.append(ef)

    def removeEventFilter(self, ef: Any) -> None:
        if ef in self.event_filters:
            self.event_filters.remove(ef)

    def addToolBar(self, area: Any, tb: Any) -> None:
        self.add_toolbar_calls.append((area, tb))
        self.toolbar_areas[tb] = area

    def toolBarArea(self, tb: Any) -> Any:
        return self.toolbar_areas.get(tb)


class TestStartupVisibility(unittest.TestCase):
    def attach(self, env, *, visible=True, auto_hide=True, delayed=False):
        fb = env["fastbar"]
        b = _PR4Browser()
        search = b.search_edit
        search.window = lambda: b
        search.textEdited = _Sig()
        b.focusWidget = lambda: env["state_box"]["focus_widget"]
        env["state_box"].update(top_levels=[b], active_window=b, focus_widget=None if delayed else search)
        fb._CURRENT_CONFIG["profiles"]["mobile"].update(
            keyboard_auto_hide=auto_hide, visible_by_default=visible,
        )
        fb._on_browser_will_show(b)
        return b, fb._CONTROLLERS[b]

    def event(self, env, obj, name, reason=None):
        ev = type("Event", (), {
            "type": lambda _: getattr(env["QEvent"].Type, name),
            "reason": lambda _: reason,
        })()
        filters = obj.event_filters if isinstance(obj, _PR4Browser) else env["app"].installed_filters
        self.assertFalse(filters[0].eventFilter(obj, ev))

    def test_uninterrupted_setup_focus_in_either_order_before_or_after_show(self):
        for order in ("AF", "FA", "FF", "AA"):
            for show_at in (0, 1, 2):
                with self.subTest(order=order, show_at=show_at), _make_pr4_fastbar_env(
                    content_width_box={"w": 958}, im_present=False,
                ) as env:
                    b, c = self.attach(env)
                    for step in order[:show_at] + "S" + order[show_at:] + "AF":
                        if step == "F":
                            env["app"].focusChanged.emit(None, b.search_edit)
                        elif step == "S":
                            self.event(env, b, "Show")
                            for cb in env["timers"]:
                                cb()
                        else:
                            self.event(env, b, "WindowActivate")
                        self.assertTrue(c.toolbar.isVisible(), step)
                    self.assertIsNotNone(c._inner_toolbar)
                    self.event(env, b, "WindowDeactivate")
                    self.event(env, b, "WindowActivate")
                    self.assertFalse(c.toolbar.isVisible())
                    c.cleanup()

    def test_intent_in_already_focused_search_survives_show_and_activation(self):
        for name in ("MouseButtonPress", "TouchBegin", "textEdited", "TabFocusReason",
                     "BacktabFocusReason", "MouseFocusReason", "ShortcutFocusReason"):
            with self.subTest(name=name), _make_pr4_fastbar_env(
                content_width_box={"w": 320}, im_present=False,
            ) as env:
                b, c = self.attach(env)
                env["app"].focusChanged.emit(None, b.search_edit)
                self.assertTrue(c.toolbar.isVisible())
                if name == "textEdited":
                    b.search_edit.textEdited.emit("q")
                elif name.endswith("Reason"):
                    self.event(env, b.search_edit, "FocusIn", getattr(env["Qt"].FocusReason, name))
                else:
                    self.event(env, b.search_edit, name)
                self.assertFalse(c.toolbar.isVisible())
                self.event(env, b, "Show")
                self.event(env, b, "WindowActivate")
                self.assertFalse(c.toolbar.isVisible())
                c.cleanup()
                self.assertFalse(b.search_edit.textEdited.slots)

    def test_focus_leaves_browser_and_returns_to_search(self):
        with _make_pr4_fastbar_env(content_width_box={"w": 320}, im_present=False) as env:
            b, c = self.attach(env)
            self.event(env, b, "Show")
            other = _PR4Browser()
            other.search_edit.window = lambda: other
            env["app"].focusChanged.emit(None, b.search_edit)
            env["state_box"].update(active_window=other, focus_widget=other.search_edit)
            env["app"].focusChanged.emit(b.search_edit, other.search_edit)
            self.assertTrue(c.toolbar.isVisible())
            env["state_box"].update(active_window=b, focus_widget=b.search_edit)
            env["app"].focusChanged.emit(other.search_edit, b.search_edit)
            self.assertFalse(c.toolbar.isVisible())
            c.cleanup()

    def test_kioku_top_bar_is_ready_during_automatic_search_then_tracks_real_input(self):
        import sys
        from unittest.mock import patch

        for width, intent in ((320, "TouchBegin"), (958, "textEdited"), (320, "TabFocusReason")):
            with self.subTest(width=width, intent=intent), patch.dict(sys.modules, {"kioku": object()}), \
                    _make_pr4_fastbar_env(content_width_box={"w": width}, initial_im_visible=True) as env:
                b, c = self.attach(env)
                self.event(env, b, "Show")
                env["app"].focusChanged.emit(None, b.search_edit)
                self.event(env, b, "WindowActivate")
                for cb in env["timers"]:
                    cb()
                self.assertTrue(c.toolbar.isVisible())
                self.assertEqual(c._scroll_mode, width > b.width())
                self.assertEqual(b.toolBarArea(c.toolbar), env["Qt"].ToolBarArea.TopToolBarArea)
                c.toggle_visibility()
                env["im"].set_visible(True)
                self.assertFalse(c.toolbar.isVisible())
                c.toggle_visibility()
                self.assertTrue(c.toolbar.isVisible())
                if intent == "textEdited":
                    b.search_edit.textEdited.emit("q")
                elif intent == "TabFocusReason":
                    self.event(env, b.search_edit, "FocusIn", env["Qt"].FocusReason.TabFocusReason)
                else:
                    self.event(env, b.search_edit, intent)
                self.assertFalse(c.toolbar.isVisible())
                env["im"].set_visible(False)
                self.assertTrue(c.toolbar.isVisible())
                env["im"].set_visible(True)
                self.assertFalse(c.toolbar.isVisible())
                c.cleanup()
                self.assertFalse(b.search_edit.textEdited.slots)

    def test_kioku_first_search_focus_after_show_without_remembered_widget(self):
        import sys
        from unittest.mock import patch

        for early_activation in (True, False):
            for im in (None, True, False):
                with self.subTest(early_activation=early_activation, im=im), patch.dict(
                    sys.modules, {"kioku": object()},
                ), _make_pr4_fastbar_env(
                    content_width_box={"w": 958}, im_present=im is not None, initial_im_visible=bool(im),
                ) as env:
                    b, c = self.attach(env, delayed=True)
                    self.event(env, b, "Show")
                    if early_activation:
                        self.event(env, b, "WindowActivate")
                    self.assertTrue(c.toolbar.isVisible())
                    env["state_box"]["focus_widget"] = b.search_edit
                    self.event(env, b.search_edit, "FocusIn", env["Qt"].FocusReason.OtherFocusReason)
                    env["app"].focusChanged.emit(None, b.search_edit)
                    if not early_activation:
                        self.event(env, b, "WindowActivate")
                    if im is False:
                        env["im"].set_visible(True)
                    self.assertTrue(c.toolbar.isVisible())
                    b.search_edit.textEdited.emit("q")
                    self.assertFalse(c.toolbar.isVisible())
                    c.cleanup()

    def test_kioku_entry_from_another_browser_after_show_is_not_startup(self):
        import sys
        from unittest.mock import patch

        for present in (True, False):
            with self.subTest(present=present), patch.dict(sys.modules, {"kioku": object()}), \
                    _make_pr4_fastbar_env(content_width_box={"w": 320}, im_present=present,
                                          initial_im_visible=present) as env:
                other, previous = self.attach(env)
                self.event(env, other, "Show")
                other.search_edit.textEdited.emit("q")
                self.assertFalse(previous.toolbar.isVisible())
                b, c = self.attach(env, delayed=True)
                self.event(env, b, "Show")
                env["state_box"].update(top_levels=[other, b], focus_widget=b.search_edit)
                env["app"].focusChanged.emit(other.search_edit, b.search_edit)
                self.assertFalse(c.toolbar.isVisible())
                self.assertTrue(previous.toolbar.isVisible())
                previous.cleanup()
                c.cleanup()

    def test_kioku_explicit_first_focus_after_show_is_not_automatic(self):
        import sys
        from unittest.mock import patch

        for reason in ("TouchBegin", "TabFocusReason", "WindowDeactivate"):
            with self.subTest(reason=reason), patch.dict(sys.modules, {"kioku": object()}), \
                    _make_pr4_fastbar_env(content_width_box={"w": 320}, initial_im_visible=True) as env:
                b, c = self.attach(env, delayed=True)
                self.event(env, b, "Show")
                if reason == "WindowDeactivate":
                    self.event(env, b, reason)
                elif reason == "TouchBegin":
                    self.event(env, b.search_edit, reason)
                else:
                    self.event(env, b.search_edit, "FocusIn", env["Qt"].FocusReason.TabFocusReason)
                env["state_box"]["focus_widget"] = b.search_edit
                env["app"].focusChanged.emit(None, b.search_edit)
                self.assertFalse(c.toolbar.isVisible())
                c.cleanup()

    def test_kioku_respects_bottom_placement_and_autohide_off(self):
        import sys
        from unittest.mock import patch

        for auto_hide in (True, False):
            with self.subTest(auto_hide=auto_hide), patch.dict(sys.modules, {"kioku": object()}), \
                    _make_pr4_fastbar_env(content_width_box={"w": 320}, initial_im_visible=True) as env:
                env["fastbar"]._CURRENT_CONFIG["profiles"]["mobile"]["placement"] = "bottom"
                b, c = self.attach(env, auto_hide=auto_hide)
                self.event(env, b, "Show")
                env["app"].focusChanged.emit(None, b.search_edit)
                self.assertEqual(c.toolbar.isVisible(), not auto_hide)
                c.cleanup()

    def test_kioku_native_editor_without_initial_qt_focus_or_active_window(self):
        import sys
        from unittest.mock import patch

        with patch.dict(sys.modules, {"kioku": object()}), _make_pr4_fastbar_env(
            content_width_box={"w": 320}, initial_im_visible=True,
        ) as env:
            b, c = self.attach(env, delayed=True)
            env["state_box"]["active_window"] = None
            self.event(env, b, "Show")
            self.assertFalse(c.toolbar.isVisible())
            c.cleanup()

    def test_kioku_startup_exception_ends_on_native_editor_handoff(self):
        import sys
        from unittest.mock import patch

        with patch.dict(sys.modules, {"kioku": object()}), _make_pr4_fastbar_env(
            content_width_box={"w": 320},
        ) as env:
            b, c = self.attach(env)
            self.event(env, b, "Show")
            env["im"].set_visible(True)
            self.assertTrue(c.toolbar.isVisible())
            env["state_box"].update(focus_widget=None, active_window=None)
            env["app"].focusChanged.emit(b.search_edit, None)
            self.assertFalse(c.toolbar.isVisible())
            env["state_box"].update(focus_widget=b.search_edit, active_window=b)
            env["app"].focusChanged.emit(None, b.search_edit)
            self.assertFalse(c.toolbar.isVisible())
            env["im"].set_visible(False)
            self.assertTrue(c.toolbar.isVisible())
            c.cleanup()

    def test_true_input_method_and_disabled_auto_hide_take_precedence(self):
        for im, auto in ((True, True), (False, False)):
            with self.subTest(im=im), _make_pr4_fastbar_env(
                content_width_box={"w": 320}, im_present=im,
            ) as env:
                b, c = self.attach(env, auto_hide=auto)
                self.event(env, b, "Show")
                env["app"].focusChanged.emit(None, b.search_edit)
                self.event(env, b.search_edit, "MouseButtonPress")
                self.event(env, b, "WindowActivate")
                self.assertTrue(c.toolbar.isVisible())
                if im:
                    env["im"].set_visible(True)
                    self.assertFalse(c.toolbar.isVisible())
                    env["im"].set_visible(False)
                    self.assertTrue(c.toolbar.isVisible())
                c.cleanup()

    def test_native_toggle_survives_restore_and_cleanup_preserves_later_wrapper(self):
        with _make_pr4_fastbar_env(content_width_box={"w": 320}) as env:
            b = _PR4Browser()
            b.restoreState = lambda ok: ok
            env["state_box"].update(top_levels=[b], active_window=b)
            fb = env["fastbar"]
            fb._on_browser_will_show(b)
            c = fb._CONTROLLERS[b]
            c.on_browser_show()
            triggered = c.toolbar.toggleViewAction().triggered
            triggered.emit(False)
            c.toolbar.setVisible(True)
            self.assertFalse(b.restoreState(False))
            self.assertTrue(c.toolbar.isVisible())
            self.assertTrue(b.restoreState(True))
            self.assertFalse(c.toolbar.isVisible())
            wrapped = b.restoreState
            later = lambda state: wrapped(state)
            b.restoreState = later
            c.cleanup()
            self.assertIs(b.restoreState, later)
            self.assertFalse(triggered.slots)
            c.toolbar.setVisible(True)
            for cb in env["timers"]:
                cb()
            self.assertTrue(b.restoreState(True))
            self.assertTrue(c.toolbar.isVisible())

    def test_late_restore_respects_profile_manual_toggle_and_keyboard(self):
        for visible in (True, False):
            with self.subTest(visible=visible), _make_pr4_fastbar_env(content_width_box={"w": 320}) as env:
                b = _PR4Browser()
                def restore(shown, *, version):
                    self.assertEqual(version, 9)
                    c.toolbar.setVisible(shown)
                    return True
                b.restoreState = restore
                env["state_box"].update(top_levels=[b], active_window=b)
                fb = env["fastbar"]
                fb._CURRENT_CONFIG["profiles"]["mobile"]["visible_by_default"] = visible
                fb._CURRENT_CONFIG["profiles"]["mobile"]["keyboard_auto_hide"] = True
                fb._on_browser_will_show(b)
                c = fb._CONTROLLERS[b]
                c.on_browser_show()
                for cb in env["timers"]:
                    cb()
                for expected in (visible, not visible, visible):
                    self.assertTrue(b.restoreState(not expected, version=9))
                    self.assertEqual(c.toolbar.isVisible(), expected)
                    c.toggle_visibility()
                env["im"].set_visible(True)
                b.restoreState(True, version=9)
                self.assertFalse(c.toolbar.isVisible())
                c.cleanup()
                self.assertIs(b.restoreState, restore)


class TestPR13AuditRegressions(unittest.TestCase):
    def test_prescheduled_search_focus_arriving_after_show_is_ignored_once(self) -> None:
        with _make_pr4_fastbar_env(content_width_box={"w": 320}, im_present=False) as env:
            fb = env["fastbar"]
            browser = _PR4Browser()
            search = type("QLineEdit", (), {"window": lambda _s: browser})()
            browser.form.searchEdit = search
            browser.focusWidget = lambda: search
            box = env["state_box"]
            box.update(top_levels=[browser], active_window=browser, focus_widget=None)
            fb._CURRENT_CONFIG["profiles"]["mobile"]["keyboard_auto_hide"] = True
            ctrl = fb.BrowserToolbarController(browser)
            ctrl.attach()
            ctrl.on_browser_show()
            box["focus_widget"] = search
            env["app"].focusChanged.emit(None, search)
            self.assertFalse(ctrl._keyboard_hidden)
            box["focus_widget"] = None
            env["app"].focusChanged.emit(search, None)
            box["focus_widget"] = search
            env["app"].focusChanged.emit(None, search)
            self.assertTrue(ctrl._keyboard_hidden)
            ctrl.cleanup()

    def test_oversized_toolbar_uses_full_child_width_after_attachment(self) -> None:
        with _make_pr4_fastbar_env(content_width_box={"w": 648}) as env:
            fb = env["fastbar"]
            browser = _PR4Browser(width=600)
            ctrl = fb.BrowserToolbarController(browser)
            ctrl.attach()
            area = ctrl._scroll_area
            self.assertIsNotNone(area)
            inner = area.widget_attached
            # A top-level adjustSize would cap this at 533 on an 800 pt screen.
            self.assertEqual(inner.resized_width, 648)
            self.assertEqual(inner.resized_width - browser.width(), 48)
            self.assertFalse(area.widget_resizable)
            self.assertEqual(area.minimumSizeHint().width(), 0)
            ctrl.cleanup()

    def test_live_app_state_changed_restores_keyboard_hidden_toolbar_even_if_im_lingers(self) -> None:
        content_box = {"w": 320}
        with _make_pr4_fastbar_env(content_width_box=content_box, im_present=True, initial_im_visible=True) as env:
            fb = env["fastbar"]
            app = env["app"]
            Qt = env["Qt"]
            box = env["state_box"]

            # Prove unbound class descriptor has NO .connect (faithful PyQt6).
            self.assertFalse(hasattr(env["QGuiApplication"].applicationStateChanged, "connect"))
            self.assertTrue(hasattr(app.applicationStateChanged, "connect"))

            b = _PR4Browser(width=430)
            box["top_levels"] = [b]
            box["active_window"] = None  # 5-condition native iOS web-editor state
            box["focus_widget"] = None
            fb._CURRENT_CONFIG["profiles"]["mobile"]["keyboard_auto_hide"] = True

            ctrl = fb.BrowserToolbarController(b)
            ctrl.attach()
            self.assertEqual(len(app.applicationStateChanged.slots), 1)
            self.assertTrue(ctrl._keyboard_hidden)
            self.assertFalse(ctrl.toolbar.isVisible())

            # Leave ApplicationActive while im.isVisible() LINGERS True -> toolbar MUST restore!
            box["app_state"] = Qt.ApplicationState.ApplicationInactive
            app.applicationStateChanged.emit(Qt.ApplicationState.ApplicationInactive)
            self.assertTrue(env["im"].isVisible())
            self.assertFalse(ctrl._keyboard_hidden)
            self.assertTrue(ctrl.toolbar.isVisible())

            # Return to foreground while im still visible -> hides again.
            box["app_state"] = Qt.ApplicationState.ApplicationActive
            app.applicationStateChanged.emit(Qt.ApplicationState.ApplicationActive)
            self.assertTrue(ctrl._keyboard_hidden)
            self.assertFalse(ctrl.toolbar.isVisible())

            # Cleanup disconnects live app.applicationStateChanged cleanly.
            ctrl.cleanup()
            self.assertEqual(len(app.applicationStateChanged.slots), 0)
            self.assertEqual(app.applicationStateChanged.disconnect_calls, 1)

    def test_editable_focus_helper_and_focus_changed_fallback_when_im_is_none(self) -> None:
        from src.toolbar import is_editable_widget

        class QLineEdit:
            def __init__(self, ro: bool = False) -> None:
                self._ro = ro
            def isReadOnly(self) -> bool:
                return self._ro

        class QTextEdit:
            pass

        class QPlainTextEdit:
            pass

        class QComboBox:
            def __init__(self, editable: bool) -> None:
                self._ed = editable
            def isEditable(self) -> bool:
                return self._ed

        class _ImeWidget:
            def testAttribute(self, attr: Any) -> bool:
                return attr == 14

        class _Button:
            def testAttribute(self, _attr: Any) -> bool:
                return False

        self.assertTrue(is_editable_widget(QLineEdit()))
        self.assertFalse(is_editable_widget(QLineEdit(ro=True)))
        self.assertTrue(is_editable_widget(QTextEdit()))
        self.assertTrue(is_editable_widget(QPlainTextEdit()))
        self.assertTrue(is_editable_widget(QComboBox(True)))
        self.assertFalse(is_editable_widget(QComboBox(False)))
        self.assertTrue(is_editable_widget(_ImeWidget(), wa_input_method_enabled=14))
        self.assertFalse(is_editable_widget(_Button(), wa_input_method_enabled=14))
        self.assertFalse(is_editable_widget(None))

        # Live src.fastbar focusChanged fallback wiring when im is None.
        content_box = {"w": 320}
        with _make_pr4_fastbar_env(content_width_box=content_box, im_present=False) as env:
            fb = env["fastbar"]
            app = env["app"]
            box = env["state_box"]
            fb._CURRENT_CONFIG["profiles"]["mobile"]["keyboard_auto_hide"] = True

            b1 = _PR4Browser(width=430)
            b2 = _PR4Browser(width=430)
            b1_search = type("QLineEdit", (), {"window": lambda _s: b1, "parent": lambda _s: None})()
            b1.search_edit = b1_search
            b1.form.searchEdit = b1_search
            b1_edit = type("QLineEdit", (), {"window": lambda _s: b1, "parent": lambda _s: None})()
            b2_edit = type("QLineEdit", (), {"window": lambda _s: b2, "parent": lambda _s: None})()
            b1_btn = type("QPushButton", (), {"window": lambda _s: b1, "parent": lambda _s: None})()

            box["top_levels"] = [b1, b2]
            box["active_window"] = b1

            c1 = fb.BrowserToolbarController(b1)
            c2 = fb.BrowserToolbarController(b2)
            c1.attach()
            c2.attach()

            # Initial programmatic setupSearch focus on first open is ignored.
            box["focus_widget"] = b1_search
            app.focusChanged.emit(None, b1_search)
            self.assertFalse(c1._keyboard_hidden)
            self.assertFalse(c2._keyboard_hidden)

            # Subsequent focus on searchEdit hides b1.
            app.focusChanged.emit(b1_btn, b1_search)
            self.assertTrue(c1._keyboard_hidden)
            self.assertFalse(c2._keyboard_hidden)

            # Moving focus to non-editable widget restores b1.
            box["focus_widget"] = b1_btn
            app.focusChanged.emit(b1_search, b1_btn)
            self.assertFalse(c1._keyboard_hidden)

            # Focus moves to editable widget in b1 -> hides b1.
            box["focus_widget"] = b1_edit
            app.focusChanged.emit(b1_btn, b1_edit)
            self.assertTrue(c1._keyboard_hidden)
            self.assertFalse(c2._keyboard_hidden)

            # Focus moves to editable widget in b2 -> clears b1 and hides b2.
            box["active_window"] = b2
            box["focus_widget"] = b2_edit
            app.focusChanged.emit(b1_edit, b2_edit)
            self.assertFalse(c1._keyboard_hidden)
            self.assertTrue(c2._keyboard_hidden)

            # Focus cleared (None) -> restores b2.
            box["focus_widget"] = None
            app.focusChanged.emit(b2_edit, None)
            self.assertFalse(c1._keyboard_hidden)
            self.assertFalse(c2._keyboard_hidden)

            # Post-show first tap into searchEdit from another window (old_win != new_win) or old=None MUST hide!
            c1._first_show_done = True
            box["active_window"] = b1
            box["focus_widget"] = b1_search
            app.focusChanged.emit(None, b1_search)
            self.assertTrue(c1._keyboard_hidden)
            c1.cleanup()
            c2.cleanup()

        # Verify post-show switch from b2 -> b1_search before b1 had ANY prior editable focus hides b1.
        with _make_pr4_fastbar_env(content_width_box={"w": 320}, im_present=False) as env:
            fb = env["fastbar"]
            app = env["app"]
            box = env["state_box"]
            fb._CURRENT_CONFIG["profiles"]["mobile"]["keyboard_auto_hide"] = True

            b1 = _PR4Browser(width=430)
            b2 = _PR4Browser(width=430)
            b1_search = type("QLineEdit", (), {"window": lambda _s: b1, "parent": lambda _s: None})()
            b1.search_edit = b1_search
            b1.form.searchEdit = b1_search
            b2_edit = type("QLineEdit", (), {"window": lambda _s: b2, "parent": lambda _s: None})()

            box["top_levels"] = [b1, b2]
            box["active_window"] = b2
            c1 = fb.BrowserToolbarController(b1)
            c2 = fb.BrowserToolbarController(b2)
            c1.attach()
            c2.attach()
            c1._first_show_done = True
            c2._first_show_done = True

            box["active_window"] = b1
            box["focus_widget"] = b1_search
            app.focusChanged.emit(b2_edit, b1_search)
            self.assertTrue(c1._keyboard_hidden)
            self.assertFalse(c2._keyboard_hidden)

            c1.cleanup()
            c2.cleanup()

    def test_delayed_safe_area_and_screen_signals_recalculate_padding_and_scroll(self) -> None:
        content_box = {"w": 360}
        with _make_pr4_fastbar_env(content_width_box=content_box) as env:
            fb = env["fastbar"]
            fb._CURRENT_CONFIG["profiles"]["mobile"]["placement"] = "bottom"

            b = _PR4Browser(width=430, margins=(0, 0, 0, 0))
            ctrl = fb.BrowserToolbarController(b)
            ctrl.attach()
            self.assertFalse(ctrl._scroll_mode)
            self.assertEqual(ctrl.toolbar.contents_margins, (0, 0, 0, 0))

            # Delayed safe-area insets arrive (usable = 430 - 44 - 44 = 342 < 360) -> scroll MUST enable!
            b._margins = (44, 0, 44, 34)
            b.safe_area_sig.emit(b._margins)
            self.assertEqual(ctrl.toolbar.contents_margins, (44, 0, 44, 34))
            self.assertTrue(ctrl._scroll_mode)

            # Orientation / geometry change clears insets (usable = 430 >= 360) -> scroll MUST disable!
            b._margins = (0, 0, 0, 0)
            b.orient_sig.emit(1)
            self.assertEqual(ctrl.toolbar.contents_margins, (0, 0, 0, 0))
            self.assertFalse(ctrl._scroll_mode)

            b._margins = (44, 0, 44, 21)
            b.geom_sig.emit((0, 0, 430, 800))
            self.assertEqual(ctrl.toolbar.contents_margins, (44, 0, 44, 21))
            self.assertTrue(ctrl._scroll_mode)

            ctrl.cleanup()

    def test_font_change_events_invalidate_and_remeasure_scroll_overflow(self) -> None:
        content_box = {"w": 340}
        with _make_pr4_fastbar_env(content_width_box=content_box) as env:
            fb = env["fastbar"]
            QEvent = env["QEvent"]

            b = _PR4Browser(width=430)
            ctrl = fb.BrowserToolbarController(b)
            ctrl.attach()
            self.assertFalse(ctrl._scroll_mode)
            self.assertEqual(ctrl._content_width_hint, 340)

            ef = b.event_filters[0]
            # Dynamic Type grows content past 430 px -> FontChange MUST re-measure & enable scroll!
            content_box["w"] = 520
            ef.eventFilter(b, type("Ev", (), {"type": lambda _s: QEvent.Type.FontChange})())
            self.assertEqual(ctrl._content_width_hint, 520)
            self.assertTrue(ctrl._scroll_mode)

            # ApplicationFontChange shrinks content back below 430 px -> re-measures & disables scroll!
            content_box["w"] = 340
            ef.eventFilter(b, type("Ev", (), {"type": lambda _s: QEvent.Type.ApplicationFontChange})())
            self.assertEqual(ctrl._content_width_hint, 340)
            self.assertFalse(ctrl._scroll_mode)

            ctrl.cleanup()

    def test_scroll_container_never_inflates_430px_viewport_to_958px_content(self) -> None:
        content_box = {"w": 958}
        with _make_pr4_fastbar_env(content_width_box=content_box) as env:
            fb = env["fastbar"]
            QSizePolicy = env["QSizePolicy"]
            fb._CURRENT_CONFIG["profiles"]["mobile"]["placement"] = "bottom"

            b = _PR4Browser(width=430, margins=(4, 0, 4, 34))
            ctrl = fb.BrowserToolbarController(b)
            ctrl.attach()

            self.assertTrue(ctrl._scroll_mode)
            self.assertEqual(b.width(), 430)
            self.assertEqual(ctrl._content_width_hint, 958)

            sa = ctrl._scroll_area
            self.assertIsNotNone(sa)
            self.assertEqual(sa.fixed_width_calls, [])
            self.assertEqual(sa.minimum_width, 0)
            self.assertEqual(sa.sizeHint().width(), 0)
            self.assertEqual(sa.minimumSizeHint().width(), 0)
            self.assertEqual(sa.size_policy, (QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed))

            # Outer toolbar never received direct button actions or hard setMaximumHeight cap.
            self.assertEqual(ctrl.toolbar.direct_action_adds, [])
            self.assertEqual(ctrl.toolbar.max_height_calls, [])
            self.assertEqual(ctrl.toolbar.contents_margins, (4, 0, 4, 34))

            ctrl.cleanup()

    def test_zero_width_startup_re_measures_and_enables_scroll_once_width_arrives(self) -> None:
        content_box = {"w": 958}
        with _make_pr4_fastbar_env(content_width_box=content_box) as env:
            fb = env["fastbar"]
            b = _PR4Browser(width=0)
            ctrl = fb.BrowserToolbarController(b)
            ctrl.attach()
            # Pre-show width=0 leaves hint at 0 and scroll disabled.
            self.assertEqual(ctrl._content_width_hint, 0)
            self.assertFalse(ctrl._scroll_mode)

            # Once real width (430 px) arrives on Show/post-restore reconcile, MUST re-measure & enable scroll!
            b._width = 430
            ctrl.on_browser_show()
            self.assertEqual(ctrl._content_width_hint, 958)
            self.assertTrue(ctrl._scroll_mode)
            self.assertEqual(ctrl._scroll_area.fixed_width_calls, [])
            self.assertEqual(ctrl._scroll_area.sizeHint().width(), 0)
            self.assertEqual(ctrl.toolbar.max_height_calls, [])

            ctrl.cleanup()

    def test_browser_window_activate_and_deactivate_recompute_keyboard_ownership(self) -> None:
        # (1) Genuine deactivation restores toolbar; (2) activation re-hides even when
        # Browser is already frontmost in ForegroundWindowTracker; (3) native WKWebView
        # 5-condition handoff on WindowDeactivate does NOT restore.
        with _make_pr4_fastbar_env(content_width_box={"w": 320}, im_present=True, initial_im_visible=True) as env:
            fb = env["fastbar"]
            QEvent = env["QEvent"]
            box = env["state_box"]
            fb._CURRENT_CONFIG["profiles"]["mobile"]["keyboard_auto_hide"] = True

            b = _PR4Browser(width=430)
            other = _FakeWindow("OtherWindow", wtype="Window")
            b_edit = type("QLineEdit", (), {"window": lambda _s: b, "parent": lambda _s: None})()
            box["top_levels"] = [b]
            box["active_window"] = b
            box["focus_widget"] = b_edit

            ctrl = fb.BrowserToolbarController(b)
            ctrl.attach()
            ef = b.event_filters[0]
            self.assertTrue(ctrl._keyboard_hidden)
            self.assertFalse(ctrl.toolbar.isVisible())

            # Track that existing delete_coordinator.on_window_deactivate still runs.
            deact_calls: list[Any] = []
            orig_deact = ctrl.delete_coordinator.on_window_deactivate
            ctrl.delete_coordinator.on_window_deactivate = lambda w: (deact_calls.append(w), orig_deact(w))

            # (1) Genuine deactivation (another window becomes active) -> MUST restore toolbar!
            box["active_window"] = other
            box["focus_widget"] = None
            ef.eventFilter(b, type("Ev", (), {"type": lambda _s: QEvent.Type.WindowDeactivate})())
            self.assertEqual(deact_calls, [b])
            self.assertFalse(ctrl._keyboard_hidden)
            self.assertTrue(ctrl.toolbar.isVisible())

            # (2) Activation when b is ALREADY frontmost in tracker -> MUST recompute and re-hide!
            self.assertIs(fb._FG_TRACKER.front(), b)
            box["active_window"] = b
            box["focus_widget"] = b_edit
            ef.eventFilter(b, type("Ev", (), {"type": lambda _s: QEvent.Type.WindowActivate})())
            self.assertTrue(ctrl._keyboard_hidden)
            self.assertFalse(ctrl.toolbar.isVisible())

            # (3) Native WKWebView handoff: im visible + app foreground + focus=None + active=None
            # + Browser isActiveWindow()==False -> WindowDeactivate MUST NOT restore toolbar!
            b.isActiveWindow = lambda: False  # type: ignore[attr-defined]
            box["active_window"] = None
            box["focus_widget"] = None
            box["active_modal"] = None
            ef.eventFilter(b, type("Ev", (), {"type": lambda _s: QEvent.Type.WindowDeactivate})())
            self.assertTrue(ctrl._keyboard_hidden)
            self.assertFalse(ctrl.toolbar.isVisible())

            ctrl.cleanup()

    def test_editable_fallback_restores_on_genuine_deactivation_and_rehides_on_activation(self) -> None:
        with _make_pr4_fastbar_env(content_width_box={"w": 320}, im_present=False) as env:
            fb = env["fastbar"]
            app = env["app"]
            QEvent = env["QEvent"]
            box = env["state_box"]
            fb._CURRENT_CONFIG["profiles"]["mobile"]["keyboard_auto_hide"] = True

            b = _PR4Browser(width=430)
            b_edit = type("QLineEdit", (), {"window": lambda _s: b, "parent": lambda _s: None})()
            box["top_levels"] = [b]
            box["active_window"] = b
            box["focus_widget"] = b_edit

            ctrl = fb.BrowserToolbarController(b)
            ctrl.attach()
            ctrl._first_show_done = True
            ef = b.event_filters[0]

            app.focusChanged.emit(None, b_edit)
            self.assertTrue(ctrl._keyboard_hidden)
            self.assertFalse(ctrl.toolbar.isVisible())

            # Genuine deactivation (even if active_window and focus_widget are None) MUST restore!
            box["active_window"] = None
            box["focus_widget"] = None
            ef.eventFilter(b, type("Ev", (), {"type": lambda _s: QEvent.Type.WindowDeactivate})())
            self.assertFalse(ctrl._keyboard_hidden)
            self.assertTrue(ctrl.toolbar.isVisible())

            # Re-activation with editable widget focused MUST re-hide!
            box["active_window"] = b
            box["focus_widget"] = b_edit
            ef.eventFilter(b, type("Ev", (), {"type": lambda _s: QEvent.Type.WindowActivate})())
            self.assertTrue(ctrl._keyboard_hidden)
            self.assertFalse(ctrl.toolbar.isVisible())

            ctrl.cleanup()


class TestQtFeedback(unittest.TestCase):
    """Use Anki's Qt runtime when available. All windows and data belong to this test."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        import os
        if not importlib.util.find_spec("aqt") or not importlib.util.find_spec("PyQt6"):
            raise unittest.SkipTest("requires Desktop Anki with PyQt6")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import aqt.qt  # QtWebEngine must load before QApplication exists.
        from PyQt6.QtCore import QEvent, QPoint, QPointF, QTimer, Qt
        from PyQt6.QtGui import QIcon, QInputDevice, QMouseEvent, QPointingDevice
        from PyQt6.QtTest import QTest
        from PyQt6.QtWidgets import QApplication, QMainWindow, QScroller
        from src.fastbar import BrowserToolbarController

        cls.app = QApplication.instance() or QApplication([])
        cls.T, cls.Qt, cls.Test, cls.Timer = QEvent.Type, Qt, QTest, QTimer
        cls.Window, cls.Controller, cls.Scroller = QMainWindow, BrowserToolbarController, QScroller
        cls.Point, cls.PointF, cls.Mouse, cls.Icon = QPoint, QPointF, QMouseEvent, QIcon
        cls.mouse = QPointingDevice.primaryPointingDevice()
        cls.finger = QPointingDevice("finger", 12345, QInputDevice.DeviceType.TouchScreen,
                                     QPointingDevice.PointerType.Finger, QInputDevice.Capability.Position, 1, 0)

    def setUp(self):
        from unittest.mock import patch
        from src.config import ACTION_SPECS, default_config

        self.night = True
        self.hits = []
        config = default_config()
        config["profile_mode"] = "mobile"
        changes = patch.multiple(
            "src.fastbar", _CURRENT_CONFIG=config,
            _is_night_mode=lambda: self.night, _make_qta_icon=lambda *args: self.Icon(),
            compute_presence_map=lambda *a, **k: dict.fromkeys(ACTION_SPECS, True),
        )
        changes.start()
        self.addCleanup(changes.stop)
        self.w, self.c = self.make_browser()

    def make_browser(self):
        w = self.Window()
        w.resize(1200, 250)
        c = self.Controller(w)
        c.trigger_action = self.hits.append

        def enable_groups():
            for action, _ in c._dropdowns.values():
                action.setEnabled(True)

        c.refresh_all_dropdowns = enable_groups
        c.refresh_all_states = enable_groups
        c.attach()
        w.show()
        self.app.processEvents()
        c.refresh_all_states()
        self.addCleanup(w.close)
        self.addCleanup(c.cleanup)
        return w, c

    def buttons(self, c=None):
        c = c or self.c
        t = c._inner_toolbar or c.toolbar
        return [t.widgetForAction(a) for a in t.actions()]

    def color(self, b, bottom=False):
        img = b.parentWidget().grab(b.geometry()).toImage()
        return img.pixelColor(img.width() // 2, img.height()-1).name() if bottom else img.pixelColor(5, 6).name()

    def send(self, b, kind, dx=0, mouse=False, held=False):
        left, none = self.Qt.MouseButton.LeftButton, self.Qt.MouseButton.NoButton
        p = b.rect().center() + self.Point(dx, 0)
        move = kind == self.T.MouseMove
        buttons = none if kind == self.T.MouseButtonRelease or (move and not held) else left
        ev = self.Mouse(kind, self.PointF(p), self.PointF(b.mapToGlobal(p)), none if move else left,
                        buttons, self.Qt.KeyboardModifier.NoModifier, self.mouse if mouse else self.finger)
        self.app.sendEvent(b, ev)

    def press(self, b):
        b.setAttribute(self.Qt.WidgetAttribute.WA_UnderMouse, True)
        self.send(b, self.T.MouseButtonPress)

    def test_press_checked_pointer_and_stale_hover(self):
        for self.night, rest, press, hover in [(True, "#272828", "#4a4d50", "#383a3c"),
                                               (False, "#f5f5f5", "#ffffff", "#e4e4e4")]:
            self.c.rebuild(force=True)
            self.app.processEvents()
            b = self.buttons()[1]
            action = b.defaultAction()
            action.setCheckable(True)
            size = b.sizeHint()
            self.hits.clear()
            for checked in (True, False):
                self.press(b)
                self.assertEqual(self.color(b), press)
                self.send(b, self.T.MouseButtonRelease)
                self.assertEqual(self.color(b), rest)
                self.assertEqual(b.isChecked(), checked)
                self.assertEqual(self.color(b, True) != rest, checked)
                self.assertEqual(b.sizeHint(), size)
                self.send(b, self.T.MouseMove, 1)
                self.assertEqual(self.color(b), rest)
                self.send(b, self.T.MouseMove, 2, mouse=True)
                self.assertEqual(self.color(b), hover)
            self.assertEqual(self.hits, ["toggle_suspend"] * 2)
            self.app.sendEvent(b, self.event(self.T.Leave))
            self.assertEqual(self.color(b), rest)

    def event(self, kind):
        from PyQt6.QtCore import QEvent
        return QEvent(kind)

    def test_menu_cancellation_and_dismissal(self):
        buttons = self.buttons()
        self.assertEqual(len(buttons), 8)
        opened = []
        for b in buttons:
            menu = b.defaultAction().menu()
            if menu:
                def shown(b=b, menu=menu):
                    opened.append(b)
                    self.Timer.singleShot(0, menu.close)
                menu.aboutToShow.connect(shown)
                self.press(b)
                self.send(b, self.T.MouseButtonRelease, 100)
                self.assertEqual(opened, [])
                self.press(b)
                self.send(b, self.T.MouseButtonRelease)
                self.assertEqual(opened, [b])
                opened.clear()
                self.assertEqual([self.color(x) for x in buttons], ["#272828"] * 8)
                # Native fitting pointer opens immediately. Dismiss without releasing.
                self.send(b, self.T.MouseButtonPress, mouse=True)
                self.assertEqual(opened, [b])
                opened.clear()
                self.assertFalse(b.isDown())
        self.assertFalse(self.hits)

    def test_held_drag_never_opens_or_dispatches(self):
        self.w.resize(280, 250)
        self.app.processEvents()
        area = self.c._scroll_area
        self.assertIsNotNone(area)
        self.c.refresh_all_states()
        scroll = self.Scroller.scroller(area.viewport())
        shown = []
        for b in self.buttons()[1:3]:
            bar = area.horizontalScrollBar()
            bar.setValue(0)
            menu = b.defaultAction().menu()
            if menu:
                def fail_open():
                    shown.append(True)
                    self.Timer.singleShot(0, menu.close)
                menu.aboutToShow.connect(fail_open)
            self.press(b)
            self.Test.qWait(350)
            for dx in (-30, -55, -80):
                self.send(b, self.T.MouseMove, dx, held=True)
                self.Test.qWait(40)
            self.assertGreater(bar.value(), 0)
            self.assertFalse(b.isDown())
            self.send(b, self.T.MouseMove, 0, held=True)
            self.send(b, self.T.MouseButtonRelease)
            scroll.stop()
            self.assertFalse(shown)
            self.assertFalse(self.hits)
        bar.setValue(0)
        b = self.buttons()[1]
        self.press(b)
        self.send(b, self.T.MouseButtonRelease)
        self.assertEqual(self.hits, ["toggle_suspend"])


    def test_interruptions_and_drag_back_cannot_rearm_a_cancelled_press(self):
        b = self.buttons()[1]
        for reason in ("drag", "outside", "disable", "hidden", "deactivate", "ungrab", "cancel", "app"):
            with self.subTest(reason=reason):
                self.press(b)
                if reason == "outside":
                    self.send(b, self.T.MouseButtonRelease, 120)
                elif reason == "drag":
                    self.send(b, self.T.MouseMove, 65, held=True)
                elif reason == "disable":
                    b.defaultAction().setEnabled(False)
                    self.press(b)
                    self.send(b, self.T.MouseButtonRelease)
                    b.defaultAction().setEnabled(True)
                elif reason == "hidden":
                    self.c.toggle_visibility()
                    self.assertFalse(self.c.toolbar.isVisible())
                    self.c.toggle_visibility()
                elif reason == "app":
                    self.c._on_app_state_changed(self.Qt.ApplicationState.ApplicationInactive)
                    self.c._on_app_state_changed(self.Qt.ApplicationState.ApplicationActive)
                elif reason == "deactivate":
                    self.app.sendEvent(self.w, self.event(self.T.WindowDeactivate))
                else:
                    self.app.sendEvent(b, self.event(self.T.UngrabMouse if reason == "ungrab" else self.T.TouchCancel))
                self.send(b, self.T.MouseMove, 1, held=True)
                self.assertFalse(b.isDown())
                self.send(b, self.T.MouseButtonRelease)
                self.assertEqual(self.hits, [])
                self.press(b)
                self.send(b, self.T.MouseButtonRelease)
                self.assertEqual(self.hits, ["toggle_suspend"])
                self.hits.clear()

    def test_menu_choice_and_keyboard(self):
        b = self.buttons()[2]
        m = b.defaultAction().menu()
        shown = []

        def choose():
            shown.append(True)
            self.Timer.singleShot(0, lambda: self.Test.mouseClick(
                m, self.Qt.MouseButton.LeftButton, pos=m.actionGeometry(m.actions()[0]).center()))
        m.aboutToShow.connect(choose)
        self.press(b)
        self.send(b, self.T.MouseButtonRelease)
        self.assertEqual(shown, [True])
        self.assertEqual(self.hits, ["flag_1"])
        self.assertFalse(b.isDown())
        self.assertFalse(m.isVisible())
        self.Test.keyClick(self.buttons()[6], self.Qt.Key.Key_Space)
        self.assertEqual(self.hits, ["flag_1", "view_cycle"])

    def test_replacement_and_isolation(self):
        other, c2 = self.make_browser()
        self.w.activateWindow()
        self.app.processEvents()
        second = self.buttons(c2)[1]
        self.press(second)
        for width in (280, 1200):
            b = self.buttons()[1]
            self.press(b)
            self.w.resize(width, 250)
            self.assertFalse(b.isDown())
            self.assertTrue(second.isDown())
            self.app.processEvents()
            self.assertEqual(self.c._scroll_mode, width == 280)
        self.send(second, self.T.MouseButtonRelease)
        self.assertEqual(self.hits, ["toggle_suspend"])
        self.c.cleanup()
        self.press(second)
        self.send(second, self.T.MouseButtonRelease)
        self.assertEqual(self.hits, ["toggle_suspend"] * 2)

    def test_replace_with_popup_and_ignore_obsolete_hide(self):
        for width in (280, 1200):
            self.c.refresh_all_states()
            old = self.c._feedback
            b = self.buttons()[2]
            menu = b.defaultAction().menu()
            observed = []
            def resize():
                observed.append(menu.isVisible())
                self.w.resize(width, 250)
                observed.append(menu.isVisible())
            menu.aboutToShow.connect(lambda: self.Timer.singleShot(0, resize))
            self.press(b)
            self.send(b, self.T.MouseButtonRelease)
            self.assertEqual(observed, [True, False])
            self.assertFalse(b.isDown())
            self.app.processEvents()
            self.assertEqual(self.c._scroll_mode, width == 280)
            new = self.buttons()[1]
            self.press(new)
            old._hide(b)
            self.assertTrue(new.isDown())
            self.send(new, self.T.MouseButtonRelease)
        self.assertEqual(self.hits, ["toggle_suspend"] * 2)

    def test_flick_stop_and_next_tap(self):
        self.w.resize(220, 250)
        self.app.processEvents()
        area = self.c._scroll_area
        scroller = self.Scroller.scroller(area.viewport())
        bar = area.horizontalScrollBar()
        b = self.buttons()[1]
        for delay in (16, 45):
            bar.setValue(0)
            self.press(b)
            for dx in (-22, -42, -62):
                self.send(b, self.T.MouseMove, dx, held=True)
                self.Test.qWait(delay)
            self.send(b, self.T.MouseButtonRelease, -62)
            self.assertEqual(scroller.state(), self.Scroller.State.Scrolling)
            self.app.sendEvent(b, self.event(self.T.UngrabMouse))
            b.defaultAction().setEnabled(False)
            b.defaultAction().setEnabled(True)
            self.assertEqual(scroller.state(), self.Scroller.State.Scrolling)
            self.assertGreater(bar.value(), 0)
            self.press(b)
            self.send(b, self.T.MouseButtonRelease)
            self.assertFalse(self.hits)
            self.assertFalse(b.isDown())
            bar.setValue(0)
            self.press(b)
            self.send(b, self.T.MouseButtonRelease)
            self.assertEqual(self.hits, ["toggle_suspend"])
            self.hits.clear()

    def test_hidden_flick_stop_target_does_not_swallow_next_tap(self):
        self.check_flick_stop(disabled=False)

    def test_hidden_disabled_flick_stop_target_does_not_swallow_next_tap(self):
        self.check_flick_stop(disabled=True)

    def check_flick_stop(self, *, disabled):
        self.w.resize(240, 250)
        self.app.processEvents()
        area = self.c._scroll_area
        scroller = self.Scroller.scroller(area.viewport())
        window = self.w.windowHandle()
        left = self.Qt.MouseButton.LeftButton
        susp, flag = self.buttons()[1:3]
        menu = flag.defaultAction().menu()
        menu.aboutToShow.connect(lambda: self.hits.append("open Flag"))
        menu.aboutToShow.connect(lambda: self.Timer.singleShot(0, menu.close))
        if disabled:
            flag.defaultAction().setEnabled(False)
        start = susp.mapTo(self.w, susp.rect().center())
        self.Test.mousePress(window, left, pos=start)
        for dx in (-20, -40, -60):
            self.Test.mouseMove(window, start + self.Point(dx, 0))
            self.Test.qWait(20)
        self.Test.mouseRelease(window, left, pos=start + self.Point(-60, 0))
        self.assertEqual(scroller.state(), self.Scroller.State.Scrolling)
        self.assertGreater(area.horizontalScrollBar().value(), 0)
        self.assertTrue(flag.visibleRegion().contains(flag.rect().center()))
        stop = flag.mapTo(self.w, flag.rect().center())
        self.Test.mousePress(window, left, pos=stop)
        self.assertFalse(flag.isDown())
        self.app.sendEvent(susp, self.event(self.T.UngrabMouse))
        self.assertEqual(scroller.state(), self.Scroller.State.Dragging)
        flag.hide()
        self.app.processEvents()
        self.assertEqual(scroller.state(), self.Scroller.State.Inactive)
        self.Test.mouseRelease(window, left, pos=stop)
        flag.show()
        self.app.processEvents()
        self.assertFalse(self.hits)
        self.assertTrue(susp.visibleRegion().contains(susp.rect().center()))
        self.Test.mouseClick(window, left, pos=susp.mapTo(self.w, susp.rect().center()))
        self.assertEqual(self.hits, ["toggle_suspend"])

    def test_app_deactivation_closes_only_active_menu(self):
        b = self.buttons()[2]
        menu = b.defaultAction().menu()
        observed = []

        def interrupt():
            self.app.sendEvent(self.w, self.event(self.T.WindowDeactivate))
            observed.append(menu.isVisible())
            self.c._on_app_state_changed(self.Qt.ApplicationState.ApplicationInactive)
            observed.append(menu.isVisible())
            menu.close()
        menu.aboutToShow.connect(lambda: self.Timer.singleShot(0, interrupt))
        self.press(b)
        self.send(b, self.T.MouseButtonRelease)
        self.assertEqual(observed, [True, False])
        self.assertFalse(self.hits)
        self.assertFalse(b.isDown())
        self.assertEqual(self.color(b), "#272828")

    def test_window_cancel_and_repeated_press(self):
        from PyQt6.QtGui import QTouchEvent

        b = self.buttons()[6]
        self.press(b)
        self.app.sendEvent(self.w.windowHandle(), QTouchEvent(self.T.TouchCancel, self.finger))
        self.assertFalse(b.isDown())
        self.send(b, self.T.MouseButtonRelease)
        self.assertFalse(self.hits)
        for event in (self.T.MouseButtonPress, self.T.MouseButtonDblClick):
            self.send(b, event)
            self.send(b, self.T.MouseButtonRelease)
        self.assertEqual(self.hits, ["view_cycle", "view_cycle"])

    def test_interrupted_scroll_does_not_consume_the_next_tap(self):
        from PyQt6.QtGui import QTouchEvent

        self.w.resize(240, 250)
        self.app.processEvents()
        area = self.c._scroll_area
        scroller = self.Scroller.scroller(area.viewport())
        bar = area.horizontalScrollBar()
        b = self.buttons()[1]
        for reason in ("cancel", "app", "hidden", "window", "ungrab", "viewport", "disable", "replace"):
            with self.subTest(reason=reason):
                scroller.stop()
                bar.setValue(0)
                self.hits.clear()
                origin_button = self.buttons()[2] if reason == "replace" else b
                origin = origin_button.mapToGlobal(origin_button.rect().center())
                self.press(origin_button)
                for dx in (-20, -30, -40):
                    # The child itself moves under the finger as scrolling starts.
                    point = origin_button.mapFromGlobal(origin + self.Point(dx, 0))
                    delta = point.x() - origin_button.rect().center().x()
                    self.send(origin_button, self.T.MouseMove, delta, held=True)
                    self.Test.qWait(25)
                self.assertEqual(scroller.state(), self.Scroller.State.Dragging)
                self.assertGreater(bar.value(), 0)
                if reason == "replace":
                    self.w.resize(1200, 250)
                    self.assertFalse(self.c._scroll_mode)
                    self.assertEqual(scroller.state(), self.Scroller.State.Inactive)
                    b = self.buttons()[1]
                elif reason in ("ungrab", "viewport"):
                    target = b if reason == "ungrab" else area.viewport()
                    self.app.sendEvent(target, self.event(self.T.UngrabMouse))
                elif reason == "disable":
                    b.defaultAction().setEnabled(False)
                    b.defaultAction().setEnabled(True)
                elif reason == "cancel":
                    self.app.sendEvent(self.w.windowHandle(), QTouchEvent(self.T.TouchCancel, self.finger))
                elif reason == "app":
                    self.c._on_app_state_changed(self.Qt.ApplicationState.ApplicationInactive)
                    self.c._on_app_state_changed(self.Qt.ApplicationState.ApplicationActive)
                elif reason == "hidden":
                    self.c.toggle_visibility()
                    self.c.toggle_visibility()
                else:
                    self.app.sendEvent(self.w, self.event(self.T.WindowDeactivate))
                    self.app.sendEvent(self.w, self.event(self.T.WindowActivate))
                self.app.processEvents()
                self.assertFalse(b.isDown())
                self.assertFalse(self.hits)
                if reason != "replace":
                    self.assertEqual(scroller.state(), self.Scroller.State.Inactive)
                self.assertTrue(b.visibleRegion().contains(b.rect().center()))
                self.press(b)
                self.send(b, self.T.MouseButtonRelease)
                self.assertEqual(self.hits, ["toggle_suspend"])

    def test_hidden_drag_origin_loses_window_release_but_not_next_tap(self):
        self.check_hidden_origin(disabled=False)

    def test_hidden_disabled_origin_also_ends_the_viewport_gesture(self):
        self.check_hidden_origin(disabled=True)

    def check_hidden_origin(self, *, disabled):
        self.w.resize(240, 250)
        self.app.processEvents()
        area = self.c._scroll_area
        scroller = self.Scroller.scroller(area.viewport())
        button = self.buttons()[1]
        if disabled:
            button.defaultAction().setEnabled(False)
            self.assertFalse(button.isEnabled())
        window = self.w.windowHandle()
        left = self.Qt.MouseButton.LeftButton
        origin = button.mapTo(self.w, button.rect().center())
        self.Test.mousePress(window, left, pos=origin)
        if disabled:
            self.assertFalse(button.isDown())
        for dx in (-20, -30, -40):
            self.Test.mouseMove(window, origin + self.Point(dx, 0))
            self.Test.qWait(25)
        self.assertGreater(area.horizontalScrollBar().value(), 0)
        other = self.buttons()[0]
        self.app.sendEvent(other, self.event(self.T.UngrabMouse))
        other.defaultAction().setEnabled(False)
        other.defaultAction().setEnabled(True)
        self.assertEqual(scroller.state(), self.Scroller.State.Dragging)
        self.assertFalse(button.isDown())
        button.hide()
        self.app.processEvents()
        self.Test.mouseRelease(window, left, pos=origin + self.Point(-40, 0))
        button.show()
        if disabled:
            button.defaultAction().setEnabled(True)
        self.app.processEvents()
        self.assertFalse(self.hits)
        self.assertTrue(button.visibleRegion().contains(button.rect().center()))
        self.Test.mouseClick(window, left, pos=button.mapTo(self.w, button.rect().center()))
        self.assertEqual(self.hits, ["toggle_suspend"])

    def test_popup_cancellation_only_reaches_current_menu(self):
        from PyQt6.QtGui import QTouchEvent

        other, _ = self.make_browser()
        self.w.activateWindow()
        self.app.processEvents()
        previous = self.buttons()[2].defaultAction().menu()
        for use_handle in (False, True):
            self.c.refresh_all_states()
            owner = self.buttons()[3]
            menu = owner.defaultAction().menu()
            observed = []

            def cancel():
                self.app.sendEvent(other.windowHandle(), QTouchEvent(self.T.TouchCancel, self.finger))
                self.app.sendEvent(owner, self.event(self.T.UngrabMouse))
                self.app.sendEvent(previous, QTouchEvent(self.T.TouchCancel, self.finger))
                observed.append(menu.isVisible())
                target = menu.windowHandle() if use_handle else menu
                self.app.sendEvent(target, QTouchEvent(self.T.TouchCancel, self.finger))
                observed.append(menu.isVisible())
                menu.close()

            def shown():
                self.Timer.singleShot(0, cancel)

            menu.aboutToShow.connect(shown)
            self.press(owner)
            self.send(owner, self.T.MouseButtonRelease)
            menu.aboutToShow.disconnect(shown)
            self.assertEqual(observed, [True, False])
            self.assertEqual(self.hits, [])
            self.assertFalse(owner.isDown())

    def test_view_cycle_real_splitter_collapse_drag_keeps_handle_and_skips_search(self):
        from types import SimpleNamespace
        from PyQt6.QtWidgets import QComboBox, QLineEdit, QSplitter, QTableView, QVBoxLayout, QWidget
        from src.actions import ViewCycleController

        win = self.Window()
        win.resize(420, 520)
        root = QWidget()
        root_layout = QVBoxLayout(root)
        search = QComboBox()
        search.setEditable(True)
        splitter = QSplitter(self.Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        table_pane, editor_pane = QWidget(), QWidget()
        table_view, field = QTableView(), QLineEdit()
        QVBoxLayout(table_pane).addWidget(table_view)
        QVBoxLayout(editor_pane).addWidget(field)
        splitter.addWidget(table_pane)
        splitter.addWidget(editor_pane)
        root_layout.addWidget(search)
        root_layout.addWidget(splitter)
        win.setCentralWidget(root)
        card = object()
        win.form = SimpleNamespace(splitter=splitter, tableView=table_view, searchEdit=search)
        win.singleCard = True
        win.table = SimpleNamespace(get_current_card=lambda: card, get_single_selected_card=lambda: card)
        win.editor = SimpleNamespace(note=object())
        self.addCleanup(win.close)
        win.show()
        win.activateWindow()
        self.app.processEvents()
        splitter.setSizes([280, 180])
        field.setFocus()
        self.app.processEvents()
        focus_changes = []

        def track_focus(previous, current):
            focus_changes.append(current)

        self.app.focusChanged.connect(track_focus)
        self.addCleanup(self.app.focusChanged.disconnect, track_focus)

        def search_focused():
            line = search.lineEdit()
            focused = self.app.focusWidget()
            return search.hasFocus() or line.hasFocus() or focused in (search, line)

        vc = ViewCycleController()
        self.assertEqual(vc.cycle(win), "table_only")
        self.app.processEvents()
        handle = splitter.handle(1)
        self.assertTrue(handle.isVisible())
        self.assertGreater(handle.height(), 0)
        self.assertTrue(editor_pane.isVisible())
        self.assertEqual(splitter.sizes()[1], 0)
        self.assertEqual(editor_pane.height(), 0)
        self.assertFalse(search_focused())

        center = handle.rect().center()
        left, mods = self.Qt.MouseButton.LeftButton, self.Qt.KeyboardModifier.NoModifier
        self.Test.mousePress(handle, left, mods, center)
        self.Test.mouseMove(handle, center + self.Point(0, -90))
        self.Test.mouseRelease(handle, left, mods, center + self.Point(0, -90))
        self.app.processEvents()
        dragged = list(splitter.sizes())
        self.assertGreater(dragged[1], 0)
        self.assertGreater(editor_pane.height(), 0)
        self.assertEqual(vc.reconcile(win), "split")
        self.assertEqual(list(splitter.sizes()), dragged)
        self.assertFalse(search_focused())

        for _ in range(3):
            vc.cycle(win)
            self.app.processEvents()
            self.assertFalse(search_focused())
        self.assertEqual(vc.requested_mode, "split")
        self.assertNotIn(search, focus_changes)
        self.assertNotIn(search.lineEdit(), focus_changes)
        self.assertNotIn(field, focus_changes)
        self.assertTrue(table_pane.isVisible() and editor_pane.isVisible())
        self.assertGreater(splitter.sizes()[1], 0)
        self.assertGreater(editor_pane.height(), 0)

    def test_kioku_wheel_keeps_settings_actions_pinned_behind_overlay(self):
        import sys
        import tempfile
        import types
        from pathlib import Path
        from unittest.mock import patch
        from PyQt6.QtCore import QRect
        from PyQt6.QtWidgets import QComboBox, QDialog, QPushButton, QWidget
        from src.config import PACKAGE_ID, default_config
        from src.settings_dialog import open_settings_dialog
        from tests.test_settings_state import _FakeAddonManager, _write_meta

        labels = ("Apply", "Save", "Reload", "Cancel")
        overlap = {"px": 0}
        kioku, windows = types.ModuleType("kioku"), types.ModuleType("kioku.windows")
        windows.keyboard_overlap = lambda _w: overlap["px"]
        kioku.windows = windows

        def host(dlg, px):
            overlap["px"] = px
            bottom = 34 if px == 0 else px
            dlg.resize(390, 844)
            dlg.setContentsMargins(0, 92, 0, bottom)
            dlg.layout().activate()
            self.app.processEvents()
            m = dlg.contentsMargins()
            self.assertEqual((dlg.width(), dlg.height(), m.top(), m.bottom()), (390, 844, 92, bottom))

        def actions(dlg):
            found = {b.text(): b for b in dlg.findChildren(QPushButton) if b.text() in labels}
            self.assertEqual(set(found), set(labels))
            return found

        def box(btn):
            return QRect(btn.mapToGlobal(btn.rect().topLeft()), btn.size())

        def mode_combo(dlg):
            return next(c for c in dlg.findChildren(QComboBox)
                        if [c.itemData(i) for i in range(c.count())] == ["auto", "desktop", "mobile"])

        def assert_pinned(dlg, wheel, pinned, px):
            host(dlg, px)
            wheel.setGeometry(0, dlg.height() - px, dlg.width(), px)
            wheel.setVisible(bool(px))
            wheel.raise_()
            for name, btn in actions(dlg).items():
                self.assertTrue(btn.isVisible() and btn.isEnabled())
                self.assertEqual(box(btn), pinned[name])
                if px:
                    self.assertTrue(box(wheel).contains(box(btn)))
                self.assertIs(dlg.childAt(btn.mapTo(dlg, btn.rect().center())), wheel if px else btn)

        def exercise(dlg):
            try:
                dlg.show()
                self.app.processEvents()
                dlg.move(0, 0)
                host(dlg, 0)
                pinned = {name: box(btn) for name, btn in actions(dlg).items()}
                wheel = QWidget(dlg)
                # Change the selection, repeat a value, then dismiss without selecting.
                for value in ("desktop", "mobile", "mobile", None):
                    mode = mode_combo(dlg)
                    mode.showPopup()
                    assert_pinned(dlg, wheel, pinned, 264)
                    if value is not None:
                        mode.setCurrentIndex(mode.findData(value))
                        self.assertEqual(mode.currentData(), value)
                    for px in (310, 264, 0):
                        assert_pinned(dlg, wheel, pinned, px)
                    self.assertEqual(mgr.write_calls, [])
                actions(dlg)["Apply"].click()
                self.app.processEvents()
                self.assertEqual(len(mgr.write_calls), 1)
                self.assertEqual(mgr.write_calls[0][1]["profile_mode"], "mobile")
            finally:
                dlg.reject()

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _write_meta(root, PACKAGE_ID, {"config": default_config()})
            mgr = _FakeAddonManager(root)
            with patch.dict(sys.modules, {"kioku": kioku, "kioku.windows": windows}), \
                    patch.object(QComboBox, "showPopup", lambda _combo: None), \
                    patch.object(QDialog, "exec", lambda dialog: exercise(dialog) or 0):
                open_settings_dialog(None, mgr, PACKAGE_ID)
            self.assertEqual(len(mgr.write_calls), 1)


if __name__ == "__main__":
    unittest.main()
