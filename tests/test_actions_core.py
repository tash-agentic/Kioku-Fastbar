# -*- coding: utf-8 -*-
"""Regression tests for src/actions.py (B2 Delete lifetime/ownership/focus, S3 dropdowns, S4 binding matrix)."""

from __future__ import annotations

import unittest
from typing import Any, Callable, Optional

from src.actions import (
    DeleteCoordinator,
    _AppEnvAdapter,
    compute_action_state,
    compute_dropdown_enabled,
    compute_presence_map,
    live_current_card,
    live_single_selected_card,
    trigger_toggle_bury,
)
from src.config import (
    PR1_BUILTIN_ACTION_IDS,
    PR2_DEFERRED_ACTION_IDS,
    SIBLING_ACTION_IDS,
)


class FakeAction:
    def __init__(self, enabled: bool = True, checked: bool = False, checkable: bool = False, tooltip: str = "") -> None:
        self._enabled = enabled
        self._checked = checked
        self._checkable = checkable
        self._tooltip = tooltip
        self.trigger_count = 0

    def isEnabled(self) -> bool:
        return self._enabled

    def isChecked(self) -> bool:
        return self._checked

    def isCheckable(self) -> bool:
        return self._checkable

    def toolTip(self) -> str:
        return self._tooltip

    def trigger(self) -> None:
        self.trigger_count += 1


class FakeWidget:
    def __init__(self, *, visible: bool = True, enabled: bool = True, has_focus: bool = False, parent_window: Any = None) -> None:
        self._visible = visible
        self._enabled = enabled
        self._has_focus = has_focus
        self._window = parent_window if parent_window is not None else self

    def isVisible(self) -> bool:
        return self._visible

    def setVisible(self, v: bool) -> None:
        self._visible = v

    def isEnabled(self) -> bool:
        return self._enabled

    def hasFocus(self) -> bool:
        return self._has_focus

    def window(self) -> Any:
        return self._window

    def setFocus(self, *_args: Any) -> None:
        self._has_focus = True


class FakeSplitter:
    def __init__(self, table_pane: FakeWidget, editor_pane: FakeWidget) -> None:
        self._panes = [table_pane, editor_pane]

    def count(self) -> int:
        return len(self._panes)

    def widget(self, idx: int) -> FakeWidget:
        return self._panes[idx]


class FakeTable:
    def __init__(self, view: FakeWidget, *, n_rows: int = 2, n_sel: int = 1, current_card: Any = None) -> None:
        self._view = view
        self._n_rows = n_rows
        self._n_sel = n_sel
        self._current_card = current_card

    def len(self) -> int:
        return self._n_rows

    def len_selection(self) -> int:
        return self._n_sel

    def has_current(self) -> bool:
        return self._current_card is not None

    def get_current_card(self) -> Any:
        return self._current_card

    def get_single_selected_card(self) -> Any:
        return self._current_card if self._n_sel == 1 else None


class FakeClassicEditor:
    def __init__(self, has_note: bool = True) -> None:
        self.note = object() if has_note else None
        self.pending: list[Callable[[], None]] = []

    def call_after_note_saved(self, cb: Callable[[], None]) -> None:
        # Classic web-save when note exists; timer-queued when not note.
        self.pending.append(cb)

    def flush(self) -> None:
        while self.pending:
            cb = self.pending.pop(0)
            cb()


class FakeNewEditor:
    def __init__(self, has_nid: bool = True) -> None:
        self.nid = 1 if has_nid else None
        self._saved_callbacks: list[Callable[[], None]] = []

    def call_after_note_saved(self, cb: Callable[[], None]) -> None:
        # NewEditor FIFO queue or timer when not nid.
        self._saved_callbacks.append(cb)

    def flush(self) -> None:
        while self._saved_callbacks:
            cb = self._saved_callbacks.pop(0)
            cb()


class FakeForm:
    def __init__(self, *, include_bury: bool = True) -> None:
        self.actionUndo = FakeAction(True, tooltip="Undo Review")
        self.actionToggleSidebar = FakeAction(False)  # Always computed enabled!
        self.actionToggle_Suspend = FakeAction(True)
        if include_bury:
            self.action_toggle_bury = FakeAction(True, checked=False, checkable=True)
        self.actionToggle_Mark = FakeAction(True)
        self.actionAdd_Tags = FakeAction(True)
        self.actionRemove_Tags = FakeAction(True)
        self.actionClear_Unused_Tags = FakeAction(True)
        self.action_set_due_date = FakeAction(True)
        self.actionReposition = FakeAction(True)
        self.action_forget = FakeAction(True)
        self.actionChange_Deck = FakeAction(True)
        self.actionChangeModel = FakeAction(True)
        self.action_Info = FakeAction(True)
        self.actionAdd = FakeAction(True)
        self.actionDelete = FakeAction(True)
        self.actionFindReplace = FakeAction(True)
        self.actionSelectAll = FakeAction(True)


class BaseBrowser:
    def closeWithCallback(self, onsuccess: Callable[[], None]) -> None:
        onsuccess()


class FakeBrowser(BaseBrowser):
    def __init__(self, *, include_bury: bool = True, editor: Any = None, nids: tuple[int, ...] = (101,)) -> None:
        self.form = FakeForm(include_bury=include_bury)
        self.table_pane = FakeWidget(visible=True, parent_window=self)
        self.editor_pane = FakeWidget(visible=True, parent_window=self)
        self.form.splitter = FakeSplitter(self.table_pane, self.editor_pane)
        self.table_view = FakeWidget(visible=True, enabled=True, has_focus=True, parent_window=self)
        self.table = FakeTable(self.table_view, n_rows=len(nids), n_sel=len(nids), current_card=type("C", (), {"queue": 0})())
        self.editor = editor if editor is not None else FakeClassicEditor(True)
        self._visible = True
        self._closeEventHasCleanedUp = False
        self._nids = list(nids)
        self.buried_calls: list[bool] = []
        self._remembered_focus: Any = self.table_view

    def isVisible(self) -> bool:
        return self._visible

    def focusWidget(self) -> Any:
        return self._remembered_focus

    def selected_notes(self) -> list[int]:
        return list(self._nids)

    def bury_selected_cards(self, bury: bool) -> None:
        self.buried_calls.append(bury)


class FakeDialog:
    def __init__(self, *, accept: bool = True, on_exec: Optional[Callable[["FakeDialog"], None]] = None) -> None:
        self._accept = accept
        self._on_exec = on_exec
        self.rejected = False
        self.exec_count = 0

    def exec(self) -> bool:
        self.exec_count += 1
        if self._on_exec is not None:
            self._on_exec(self)
        return False if self.rejected else self._accept

    def reject(self) -> None:
        self.rejected = True


class TestPresenceAndDropdownsS3S4(unittest.TestCase):
    def test_presence_matrix_0_1_2_siblings(self) -> None:
        for siblings in ((), ("BeSeAction",), ("ExTaDiAction",), ("BeSeAction", "ExTaDiAction")):
            b = FakeBrowser()
            for s in siblings:
                setattr(b, s, FakeAction(True))
            pm = compute_presence_map(b, include_pr2=False)
            self.assertEqual(sum(pm.values()), 19 + len(siblings))
            for aid in PR1_BUILTIN_ACTION_IDS:
                self.assertTrue(pm[aid])
            for aid in PR2_DEFERRED_ACTION_IDS:
                self.assertFalse(pm[aid])
            self.assertEqual(sum(pm[s] for s in SIBLING_ACTION_IDS), len(siblings))

    def test_bury_native_and_fallback_and_sidebar_always_enabled(self) -> None:
        b_native = FakeBrowser(include_bury=True)
        self.assertTrue(compute_action_state("toggle_sidebar", b_native).enabled)
        self.assertTrue(compute_action_state("toggle_bury", b_native).enabled)
        self.assertTrue(trigger_toggle_bury(b_native))
        self.assertEqual(b_native.form.action_toggle_bury.trigger_count, 1)

        b_fallback = FakeBrowser(include_bury=False)
        self.assertTrue(compute_action_state("toggle_bury", b_fallback).enabled)
        self.assertTrue(trigger_toggle_bury(b_fallback))
        self.assertEqual(b_fallback.buried_calls, [True])

        b_fallback.table._n_sel = 0
        self.assertFalse(compute_action_state("toggle_bury", b_fallback).enabled)
        self.assertFalse(trigger_toggle_bury(b_fallback))

    def test_live_current_card_rejects_stale_cached_card(self) -> None:
        b = FakeBrowser()
        b.current_card = object()
        b.table._current_card = None
        self.assertIsNone(live_current_card(b))
        self.assertIsNone(live_single_selected_card(b))

    def test_dropdown_enabled_iff_any_emitted_member_enabled(self) -> None:
        self.assertFalse(compute_dropdown_enabled(("a", "b"), {"a": False, "b": False}))
        self.assertTrue(compute_dropdown_enabled(("a", "b"), {"a": False, "b": True}))
        self.assertFalse(compute_dropdown_enabled((), {}))


class TestDeleteCoordinatorB2(unittest.TestCase):
    def _make_env(self, browser: FakeBrowser) -> dict[str, Any]:
        state: dict[str, Any] = {
            "app_state": "ApplicationActive",
            "active_win": browser,
            "modal": None,
            "popup": None,
            "focus": browser.table_view,
        }
        adapter = _AppEnvAdapter(
            app_state_fn=lambda: state["app_state"],
            active_state_value="ApplicationActive",
            active_window_fn=lambda: state["active_win"],
            active_modal_fn=lambda: state["modal"],
            active_popup_fn=lambda: state["popup"],
            focus_widget_fn=lambda: state["focus"],
        )
        state["env"] = adapter
        return state

    def test_close_and_close_with_callback_cancel_all_editor_paths(self) -> None:
        for editor_cls, flag in (
            (FakeClassicEditor, True),
            (FakeClassicEditor, False),
            (FakeNewEditor, True),
            (FakeNewEditor, False),
        ):
            # 1. Ordinary Close before cleanup
            b = FakeBrowser(editor=editor_cls(flag))
            s = self._make_env(b)
            coord = DeleteCoordinator(b, app_env=s["env"])
            coord.install_close_with_callback_wrapper(b)
            dialogs: list[FakeDialog] = []
            res = coord.trigger_delete(b, confirm_delete=True, dialog_factory=lambda _b, _n: (d := FakeDialog(accept=True), dialogs.append(d))[0])
            self.assertEqual(res, "pending")
            coord.begin_closing()
            b.editor.flush()
            self.assertEqual(dialogs, [])
            self.assertEqual(b.form.actionDelete.trigger_count, 0)
            coord.restore_close_with_callback_wrapper(b)
            self.assertNotIn("closeWithCallback", b.__dict__)

            # 2. closeWithCallback() without Close or profile shutdown
            b2 = FakeBrowser(editor=editor_cls(flag))
            s2 = self._make_env(b2)
            coord2 = DeleteCoordinator(b2, app_env=s2["env"])
            coord2.install_close_with_callback_wrapper(b2)
            dialogs2: list[FakeDialog] = []
            coord2.trigger_delete(b2, confirm_delete=True, dialog_factory=lambda _b, _n: (d := FakeDialog(accept=True), dialogs2.append(d))[0])
            b2.closeWithCallback(lambda: None)
            b2.editor.flush()
            self.assertEqual(dialogs2, [])
            self.assertEqual(b2.form.actionDelete.trigger_count, 0)
            coord2.restore_close_with_callback_wrapper(b2)
            self.assertNotIn("closeWithCallback", b2.__dict__)

    def test_native_focus_loss_and_app_inactive_never_restore_token(self) -> None:
        b = FakeBrowser(editor=FakeClassicEditor(True))
        s = self._make_env(b)
        coord = DeleteCoordinator(b, app_env=s["env"])
        dialogs: list[FakeDialog] = []
        coord.trigger_delete(b, confirm_delete=True, dialog_factory=lambda _b, _n: (d := FakeDialog(accept=True), dialogs.append(d))[0])
        # Drop Qt activation and focus while app stays active (native WKWebView handoff).
        s["active_win"] = None
        s["focus"] = None
        coord.on_window_deactivate(b)
        self.assertTrue(coord.ownership_uncertain)
        # Background app -> return to active without another Browser deactivate.
        s["app_state"] = "ApplicationInactive"
        coord.on_app_state_changed("ApplicationInactive")
        s["app_state"] = "ApplicationActive"
        coord.on_app_state_changed("ApplicationActive")
        s["active_win"] = b
        s["focus"] = b.table_view
        b.editor.flush()
        self.assertEqual(dialogs, [])
        self.assertEqual(b.form.actionDelete.trigger_count, 0)

    def test_same_count_changed_ids_aborts_delete(self) -> None:
        b = FakeBrowser(editor=FakeClassicEditor(True), nids=(1,))
        s = self._make_env(b)
        coord = DeleteCoordinator(b, app_env=s["env"])
        coord.trigger_delete(b, confirm_delete=True, dialog_factory=lambda _b, _n: FakeDialog(accept=True))
        b._nids = [2]
        b.editor.flush()
        self.assertEqual(b.form.actionDelete.trigger_count, 0)

    def test_inactive_browser_remembered_focus_refused_and_true_focus_dispatches_once(self) -> None:
        b = FakeBrowser(editor=FakeClassicEditor(True))
        s = self._make_env(b)
        coord = DeleteCoordinator(b, app_env=s["env"])
        # Inactive Browser still remembers tableView via browser.focusWidget()
        s["active_win"] = None
        s["focus"] = None
        b._remembered_focus = b.table_view
        self.assertEqual(coord.trigger_delete(b, confirm_delete=False), "aborted_ownership")
        self.assertEqual(b.form.actionDelete.trigger_count, 0)

        # Confirmation off with missing focus does not steal focus.
        s["active_win"] = b
        s["focus"] = FakeWidget(parent_window=b)
        b.table_view._has_focus = False
        tips: list[str] = []
        self.assertEqual(coord.trigger_delete(b, confirm_delete=False, show_tooltip=tips.append), "aborted_focus")
        self.assertTrue(tips)
        self.assertFalse(b.table_view._has_focus)

        # Confirmation off with actual table focus dispatches exactly once.
        s["focus"] = b.table_view
        b.table_view._has_focus = True
        self.assertEqual(coord.trigger_delete(b, confirm_delete=False), "dispatched")
        self.assertEqual(b.form.actionDelete.trigger_count, 1)

    def test_hidden_table_rollback_when_focus_fails_and_success_when_focus_succeeds(self) -> None:
        b = FakeBrowser(editor=FakeClassicEditor(False))
        b.table_pane._visible = False
        b.table_view._visible = False
        b.table_view._has_focus = False
        s = self._make_env(b)
        s["focus"] = None
        coord = DeleteCoordinator(b, app_env=s["env"])
        restored: list[bool] = []
        # Reveal makes table visible, but focus fails to land on tableView -> rollback!
        res = coord.trigger_delete(
            b,
            confirm_delete=True,
            dialog_factory=lambda _b, _n: FakeDialog(accept=True),
            layout_snapshotter=lambda _b: False,
            layout_revealer=lambda br: (br.table_pane.setVisible(True), br.table_view.setVisible(True)),
            layout_restorer=lambda br, snap: (br.table_pane.setVisible(snap), br.table_view.setVisible(snap), restored.append(True)),
        )
        b.editor.flush()
        self.assertEqual(res, "pending")
        self.assertEqual(restored, [True])
        self.assertFalse(b.table_pane.isVisible())
        self.assertEqual(b.form.actionDelete.trigger_count, 0)

        # Now focus succeeds -> single dispatch!
        def _reveal_and_focus(br: FakeBrowser) -> None:
            br.table_pane.setVisible(True)
            br.table_view.setVisible(True)
            br.table_view._has_focus = True
            br._remembered_focus = br.table_view
            s["focus"] = br.table_view

        coord.trigger_delete(
            b,
            confirm_delete=True,
            dialog_factory=lambda _b, _n: FakeDialog(accept=True),
            layout_revealer=_reveal_and_focus,
        )
        b.editor.flush()
        self.assertEqual(b.form.actionDelete.trigger_count, 1)

    def test_modal_cancel_own_dialog_return_and_external_deactivation(self) -> None:
        # 1. User clicks Cancel -> zero dispatch
        b = FakeBrowser(editor=FakeClassicEditor(True))
        s = self._make_env(b)
        coord = DeleteCoordinator(b, app_env=s["env"])
        coord.trigger_delete(b, confirm_delete=True, dialog_factory=lambda _b, _n: FakeDialog(accept=False))
        b.editor.flush()
        self.assertEqual(b.form.actionDelete.trigger_count, 0)

        # 2. Transient null activation during own-dialog handoff is exempted and returns cleanly
        def _own_handoff(dlg: FakeDialog) -> None:
            s["active_win"] = None
            coord.on_active_window_changed(None, b)
            s["active_win"] = dlg
            coord.on_active_window_changed(dlg, b)
            s["active_win"] = b
            coord.on_active_window_changed(b, b)

        coord.trigger_delete(b, confirm_delete=True, dialog_factory=lambda _b, _n: FakeDialog(accept=True, on_exec=_own_handoff))
        b.editor.flush()
        self.assertEqual(b.form.actionDelete.trigger_count, 1)

        # 3. External window taking over during confirmation rejects dialog & blocks dispatch
        other = FakeWidget()
        seen: list[FakeDialog] = []

        def _other_takes_over(dlg: FakeDialog) -> None:
            s["active_win"] = other
            coord.on_active_window_changed(other, b)

        coord.trigger_delete(
            b,
            confirm_delete=True,
            dialog_factory=lambda _b, _n: (d := FakeDialog(accept=True, on_exec=_other_takes_over), seen.append(d))[0],
        )
        b.editor.flush()
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0].rejected)
        self.assertEqual(b.form.actionDelete.trigger_count, 1)

        # 4. Rapid second click supersedes first request
        b2 = FakeBrowser(editor=FakeClassicEditor(True))
        s2 = self._make_env(b2)
        coord2 = DeleteCoordinator(b2, app_env=s2["env"])
        shown: list[FakeDialog] = []
        coord2.trigger_delete(b2, confirm_delete=True, dialog_factory=lambda _b, _n: (d := FakeDialog(accept=True), shown.append(d))[0])
        coord2.trigger_delete(b2, confirm_delete=True, dialog_factory=lambda _b, _n: (d := FakeDialog(accept=True), shown.append(d))[0])
        b2.editor.flush()
        self.assertEqual(len(shown), 1)
        self.assertEqual(b2.form.actionDelete.trigger_count, 1)


if __name__ == "__main__":
    unittest.main()
