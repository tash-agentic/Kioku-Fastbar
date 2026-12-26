# -*- coding: utf-8 -*-
"""PR 4 regression tests: safe-area zero-inset preservation vs Qt fallback,
ForegroundWindowTracker (B3), 5-condition native iOS web-editor keyboard auto-hide,
multi-Browser / modal / non-Browser isolation, ignored Close, dead refs, and conditional scroll.
"""

from __future__ import annotations

import gc
import unittest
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

        # Hide + re-show before queued check supersedes stale check!
        tracker.on_close_request(b)
        tracker.promote(b)
        b.setVisible(True)
        while queue:
            queue.pop(0)()
        self.assertIs(tracker.front(), b)

        # Actual Hide transfers ownership to A!
        b.setVisible(False)
        tracker.on_hide(b)
        self.assertIs(tracker.front(), a)
        self.assertFalse(kb.is_keyboard_hidden(id(b)))
        self.assertTrue(kb.is_keyboard_hidden(id(a)))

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

        # Dead weakref lazy-pruning inside front() triggers recompute.
        temp = _FakeWindow("TempDialog", wtype="Dialog")
        tracker.promote(temp)
        self.assertFalse(kb.is_keyboard_hidden(id(a)))
        del temp
        gc.collect()
        self.assertIs(tracker.front(), a)
        self.assertTrue(kb.is_keyboard_hidden(id(a)))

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


if __name__ == "__main__":
    unittest.main()
