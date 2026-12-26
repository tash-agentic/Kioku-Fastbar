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

    def test_wrapper_backed_dialog_identity_and_dialog_deactivate(self) -> None:
        class WrapperDialog:
            def __init__(self, inner_box: FakeWidget, *, on_exec: Optional[Callable[["WrapperDialog"], None]] = None) -> None:
                self._box = inner_box
                self._on_exec = on_exec
                self.rejected = False
                self.user_dismissed = False

            @property
            def window_widget(self) -> FakeWidget:
                return self._box

            def exec(self) -> bool:
                if self._on_exec is not None:
                    self._on_exec(self)
                return not self.rejected

            def reject(self) -> None:
                self.rejected = True

        # 1. Normal Qt acceptance: user_dismissed=True, Hide + WindowDeactivate returning to browser -> dispatches once!
        b = FakeBrowser(editor=FakeClassicEditor(True))
        s = self._make_env(b)
        coord = DeleteCoordinator(b, app_env=s["env"])
        box = FakeWidget(visible=True, parent_window=None)

        def _qt_accept_sequence(w: WrapperDialog) -> None:
            s["active_win"] = box
            s["modal"] = box
            s["focus"] = FakeWidget(parent_window=box)
            coord.on_active_window_changed(box, b)
            coord.on_focus_changed(b.table_view, s["focus"], b)
            self.assertFalse(w.rejected)
            self.assertTrue(coord.has_interaction_ownership(b, allow_own_dialog=True))
            # User clicks Delete -> Qt emits Hide and WindowDeactivate before exec() returns.
            w.user_dismissed = True
            coord.on_dialog_hidden(box)
            s["modal"] = None
            s["active_win"] = b
            s["focus"] = b.table_view
            coord.on_dialog_deactivate(box)
            self.assertFalse(w.rejected)

        coord.trigger_delete(b, confirm_delete=True, dialog_factory=lambda _b, _n: WrapperDialog(box, on_exec=_qt_accept_sequence))
        b.editor.flush()
        self.assertEqual(b.form.actionDelete.trigger_count, 1)

        # 2. Normal Qt acceptance with transient None/None during dialog deactivate -> recovers cleanly on return to browser.
        b_null = FakeBrowser(editor=FakeClassicEditor(True))
        s_null = self._make_env(b_null)
        coord_null = DeleteCoordinator(b_null, app_env=s_null["env"])
        box_null = FakeWidget(visible=True, parent_window=None)

        def _qt_accept_transient_null(w: WrapperDialog) -> None:
            s_null["active_win"] = box_null
            s_null["modal"] = box_null
            w.user_dismissed = True
            coord_null.on_dialog_hidden(box_null)
            s_null["modal"] = None
            s_null["active_win"] = None
            s_null["focus"] = None
            coord_null.on_dialog_deactivate(box_null)
            # Ownership returns cleanly to Browser before exec() finishes.
            s_null["active_win"] = b_null
            s_null["focus"] = b_null.table_view

        coord_null.trigger_delete(b_null, confirm_delete=True, dialog_factory=lambda _b, _n: WrapperDialog(box_null, on_exec=_qt_accept_transient_null))
        b_null.editor.flush()
        self.assertEqual(b_null.form.actionDelete.trigger_count, 1)

        # 3. Unexpected Hide without user dismissal rejects & aborts.
        b_hide = FakeBrowser(editor=FakeClassicEditor(True))
        s_hide = self._make_env(b_hide)
        coord_hide = DeleteCoordinator(b_hide, app_env=s_hide["env"])
        box_hide = FakeWidget(visible=True, parent_window=None)
        hide_seen: list[WrapperDialog] = []
        coord_hide.trigger_delete(
            b_hide,
            confirm_delete=True,
            dialog_factory=lambda _b, _n: (d := WrapperDialog(box_hide, on_exec=lambda _w: coord_hide.on_dialog_hidden(box_hide)), hide_seen.append(d))[0],
        )
        b_hide.editor.flush()
        self.assertTrue(hide_seen[0].rejected)
        self.assertEqual(b_hide.form.actionDelete.trigger_count, 0)

        # 4. Inconclusive None/None dialog deactivate WITHOUT user dismissal fails closed.
        b_unc = FakeBrowser(editor=FakeClassicEditor(True))
        s_unc = self._make_env(b_unc)
        coord_unc = DeleteCoordinator(b_unc, app_env=s_unc["env"])
        box_unc = FakeWidget(visible=True, parent_window=None)

        def _inconclusive_dialog_deact(_w: WrapperDialog) -> None:
            s_unc["active_win"] = None
            s_unc["modal"] = None
            s_unc["focus"] = None
            coord_unc.on_dialog_deactivate(box_unc)
            s_unc["active_win"] = b_unc
            s_unc["focus"] = b_unc.table_view

        coord_unc.trigger_delete(b_unc, confirm_delete=True, dialog_factory=lambda _b, _n: WrapperDialog(box_unc, on_exec=_inconclusive_dialog_deact))
        b_unc.editor.flush()
        self.assertEqual(b_unc.form.actionDelete.trigger_count, 0)

        # 5. External window taking over during dialog deactivate rejects & aborts.
        b2 = FakeBrowser(editor=FakeClassicEditor(True))
        s2 = self._make_env(b2)
        coord2 = DeleteCoordinator(b2, app_env=s2["env"])
        box2 = FakeWidget(visible=True, parent_window=None)
        other = FakeWidget(visible=True, parent_window=None)
        wrapped_seen: list[WrapperDialog] = []

        def _deact_during_exec(w: WrapperDialog) -> None:
            s2["active_win"] = other
            coord2.on_dialog_deactivate(box2)

        coord2.trigger_delete(
            b2,
            confirm_delete=True,
            dialog_factory=lambda _b, _n: (d := WrapperDialog(box2, on_exec=_deact_during_exec), wrapped_seen.append(d))[0],
        )
        b2.editor.flush()
        self.assertTrue(wrapped_seen[0].rejected)
        self.assertEqual(b2.form.actionDelete.trigger_count, 0)

    def test_native_focus_loss_during_confirmation_and_post_confirmation(self) -> None:
        # 1. During confirmation modal
        b1 = FakeBrowser(editor=FakeClassicEditor(True))
        s1 = self._make_env(b1)
        coord1 = DeleteCoordinator(b1, app_env=s1["env"])

        def _loss_during_modal(_dlg: FakeDialog) -> None:
            s1["active_win"] = None
            s1["focus"] = None
            s1["app_state"] = "ApplicationInactive"
            coord1.on_app_state_changed("ApplicationInactive")
            s1["app_state"] = "ApplicationActive"
            coord1.on_app_state_changed("ApplicationActive")
            s1["active_win"] = b1
            s1["focus"] = b1.table_view

        coord1.trigger_delete(b1, confirm_delete=True, dialog_factory=lambda _b, _n: FakeDialog(accept=True, on_exec=_loss_during_modal))
        b1.editor.flush()
        self.assertEqual(b1.form.actionDelete.trigger_count, 0)

        # 2. Between confirmation and dispatch (during layout reveal / before final check)
        b2 = FakeBrowser(editor=FakeClassicEditor(True))
        s2 = self._make_env(b2)
        coord2 = DeleteCoordinator(b2, app_env=s2["env"])

        def _loss_before_dispatch(_br: FakeBrowser) -> None:
            s2["active_win"] = None
            s2["focus"] = None
            s2["app_state"] = "ApplicationInactive"
            coord2.on_app_state_changed("ApplicationInactive")
            s2["app_state"] = "ApplicationActive"
            coord2.on_app_state_changed("ApplicationActive")
            s2["active_win"] = b2
            s2["focus"] = b2.table_view

        coord2.trigger_delete(
            b2,
            confirm_delete=True,
            dialog_factory=lambda _b, _n: FakeDialog(accept=True),
            layout_revealer=_loss_before_dispatch,
        )
        b2.editor.flush()
        self.assertEqual(b2.form.actionDelete.trigger_count, 0)

    def test_confirmed_delete_refuses_remembered_focus_modal_popup_and_other_window_focus(self) -> None:
        # Inactive Browser remembering tableView even after setFocus()
        b = FakeBrowser(editor=FakeClassicEditor(True))
        s = self._make_env(b)
        coord = DeleteCoordinator(b, app_env=s["env"])

        def _reveal_inactive(br: FakeBrowser) -> None:
            br.table_view.setFocus()
            br._remembered_focus = br.table_view
            s["active_win"] = None
            s["focus"] = None

        coord.trigger_delete(
            b,
            confirm_delete=True,
            dialog_factory=lambda _b, _n: FakeDialog(accept=True),
            layout_revealer=_reveal_inactive,
        )
        b.editor.flush()
        self.assertEqual(b.form.actionDelete.trigger_count, 0)

        # Unrelated active modal, popup, and focus in another window all fail ownership.
        other = FakeWidget(visible=True)
        for key, val in (("modal", other), ("popup", other), ("focus", FakeWidget(parent_window=other))):
            s["active_win"] = b
            s["modal"] = None
            s["popup"] = None
            s["focus"] = b.table_view
            s[key] = val
            self.assertFalse(coord.has_interaction_ownership(b), f"Expected failure for {key}")


class TestCorePredicatesAndToolbar(unittest.TestCase):
    def test_single_card_flag_select_all_card_info_and_dimming_off(self) -> None:
        from src.actions import is_single_card_flag

        b = FakeBrowser()
        self.assertFalse(is_single_card_flag(b))
        b.singleCard = True
        self.assertTrue(is_single_card_flag(b))

        # Select All independent of len_selection()
        b.table._n_rows = 5
        b.table._n_sel = 0
        b.form.actionSelectAll._enabled = True
        self.assertTrue(compute_action_state("select_all", b).enabled)

        # Card Info mirrors action_Info (table.has_current())
        b.form.action_Info._enabled = False
        self.assertFalse(compute_action_state("card_info", b).enabled)
        b.form.action_Info._enabled = True
        self.assertTrue(compute_action_state("card_info", b).enabled)

        # Dimming off never enables disabled authoritative proxy
        from src.toolbar import build_toolbar_qss

        qss_dim_off = build_toolbar_qss(night_mode=True, selection_dimming=False)
        self.assertNotIn("!important", qss_dim_off)
        b.form.actionToggle_Suspend._enabled = False
        self.assertFalse(compute_action_state("toggle_suspend", b).enabled)

    def test_render_signature_and_toolbar_populate_addaction_only(self) -> None:
        from src.config import ButtonSlot, GroupDropdownSlot, default_config
        from src.toolbar import build_toolbar_qss, compute_render_signature, populate_toolbar_slots

        cfg = default_config()["profiles"]["desktop"]
        sig1 = compute_render_signature(active_profile="desktop", profile_config=cfg, night_mode=False, presence_map={"undo": True})
        sig2 = compute_render_signature(active_profile="desktop", profile_config=cfg, night_mode=False, presence_map={"undo": True})
        sig3 = compute_render_signature(active_profile="desktop", profile_config=cfg, night_mode=True, presence_map={"undo": True})
        self.assertEqual(sig1, sig2)
        self.assertNotEqual(sig1, sig3)

        for nm in (False, True):
            self.assertNotIn("!important", build_toolbar_qss(night_mode=nm))

        class _Sig:
            def __init__(self) -> None:
                self.slots: list[Callable[..., Any]] = []
            def connect(self, fn: Callable[..., Any]) -> None:
                self.slots.append(fn)

        class _Act:
            def __init__(self, text: str) -> None:
                self.text = text
                self.triggered = _Sig()
                self.menu: Any = None
                self.obj_name = ""
                self.tooltip = ""
            def setObjectName(self, n: str) -> None:
                self.obj_name = n
            def setToolTip(self, t: str) -> None:
                self.tooltip = t
            def setIcon(self, _i: Any) -> None:
                pass
            def setMenu(self, m: Any) -> None:
                self.menu = m
            def setText(self, t: str) -> None:
                self.text = t

        class _Menu:
            def __init__(self) -> None:
                self.actions: list[_Act] = []
                self.aboutToShow = _Sig()
            def setObjectName(self, _n: str) -> None:
                pass
            def addAction(self, a: _Act) -> None:
                self.actions.append(a)

        class _Btn:
            pass

        class _Toolbar:
            def __init__(self) -> None:
                self.actions: list[_Act] = []
                self.add_widget_called = False
                self._btns: dict[int, _Btn] = {}
            def addAction(self, a: _Act) -> None:
                self.actions.append(a)
                self._btns[id(a)] = _Btn()
            def addWidget(self, _w: Any) -> None:
                self.add_widget_called = True
            def widgetForAction(self, a: _Act) -> Any:
                return self._btns.get(id(a))

        tb = _Toolbar()
        popup_btns: list[_Btn] = []
        nofocus_btns: list[_Btn] = []
        proxies, dropdowns = populate_toolbar_slots(
            tb,
            [ButtonSlot("undo"), GroupDropdownSlot("group_more", ("select_all",))],
            browser=FakeBrowser(),
            density="compact",
            size_preset="medium",
            night_mode=False,
            icon_factory=lambda n, fg, dis: (n, fg, dis),
            action_factory=lambda _p, t: _Act(t),
            menu_factory=lambda _p: _Menu(),
            on_trigger_action=lambda _aid: None,
            instant_popup_setter=popup_btns.append,
            no_focus_setter=nofocus_btns.append,
        )
        self.assertFalse(tb.add_widget_called)
        self.assertEqual(len(tb.actions), 2)
        self.assertEqual(len(popup_btns), 1)
        self.assertEqual(len(nofocus_btns), 2)
        self.assertIn("group_more", dropdowns)
        self.assertEqual(proxies["select_all"].text, "Select All")


if __name__ == "__main__":
    unittest.main()
