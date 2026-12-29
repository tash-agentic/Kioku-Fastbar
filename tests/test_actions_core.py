# -*- coding: utf-8 -*-
"""Regression tests for src/actions.py (B2 Delete lifetime/ownership/focus, S3 dropdowns, S4 binding matrix)."""

from __future__ import annotations

from contextlib import contextmanager
import importlib
import sys
import types
import unittest
from typing import Any, Callable, Iterator, Optional
from unittest import mock

from src.actions import (
    DeleteCoordinator,
    ViewCycleController,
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
        self._sizes = [360, 240]
        self._children_collapsible = False
        self._collapsible = [False, False]

    def count(self) -> int:
        return len(self._panes)

    def widget(self, idx: int) -> FakeWidget:
        return self._panes[idx]

    def sizes(self) -> list[int]:
        return list(self._sizes)

    def setSizes(self, sizes: list[int]) -> None:
        values = [int(v) for v in sizes]
        if not self._collapsible[1] and len(values) >= 2 and values[1] <= 0:
            values[1] = max(self._sizes[1], 1)
            values[0] = max(sum(self._sizes) - values[1], 1)
        self._sizes = values

    def childrenCollapsible(self) -> bool:
        return self._children_collapsible

    def isCollapsible(self, index: int) -> bool:
        return True

    def setCollapsible(self, index: int, collapsible: bool) -> None:
        self._collapsible[index] = bool(collapsible)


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
        self.form.tableView = FakeWidget(visible=True, enabled=True, has_focus=True, parent_window=self)
        self.form.searchEdit = FakeWidget(visible=True, parent_window=self)
        self.table_view = self.form.tableView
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
        adapter.app_state_observed = True  # Tests deliver foreground changes explicitly.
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


class _ControllerSignal:
    def __init__(self, *, fail_connect: Optional[Exception] = None) -> None:
        self.slots: list[Callable[..., Any]] = []
        self.connect_calls: int = 0
        self.disconnect_calls: int = 0
        self._fail_connect = fail_connect

    def connect(self, fn: Callable[..., Any]) -> None:
        self.connect_calls += 1
        if self._fail_connect is not None:
            raise self._fail_connect
        self.slots.append(fn)

    def disconnect(self, fn: Callable[..., Any]) -> None:
        self.disconnect_calls += 1
        self.slots.remove(fn)

    def emit(self, *args: Any) -> None:
        for fn in list(self.slots):
            fn(*args)


class _UnboundPyQtSignalDescriptor:
    """Models PyQt6's unbound pyqtSignal descriptor on a class vs bound signal on an instance."""

    def __init__(self, attr_name: str) -> None:
        self._attr_name = attr_name

    def __get__(self, instance: Any, owner: Any = None) -> Any:
        if instance is None:
            return self
        return instance.__dict__[self._attr_name]


@contextmanager
def _controller_fastbar_env(
    *,
    app_instance_present: bool = True,
    fail_app_state_connect: Optional[Exception] = None,
) -> Iterator[dict[str, Any]]:
    """Import real production ``src.fastbar`` with PyQt6-faithful ``aqt.qt`` fakes."""
    ACTIVE = 4
    INACTIVE = 2
    TOP_AREA = 1
    BOTTOM_AREA = 2
    LEFT_AREA = 4

    created_actions: list[Any] = []
    created_menus: list[Any] = []
    created_toolbars: list[Any] = []
    single_shot_callbacks: list[Callable[[], None]] = []

    class _FakeQObject:
        def __init__(self, parent: Any = None) -> None:
            self._parent = parent
            self.delete_later_calls: int = 0

        def setParent(self, parent: Any) -> None:
            self._parent = parent

        def parent(self) -> Any:
            return self._parent

        def deleteLater(self) -> None:
            self.delete_later_calls += 1

    class _FakeQAction(_FakeQObject):
        def __init__(self, text: str = "", parent: Any = None) -> None:
            super().__init__(parent)
            self.text = text
            self.triggered = _ControllerSignal()
            self.changed = _ControllerSignal()
            self._menu: Any = None
            self.obj_name: str = ""
            self.tooltip: str = ""
            self.enabled: bool = True
            self.checkable: bool = False
            self.checked: bool = False
            self.icon: Any = None
            self.set_menu_calls: list[Any] = []
            created_actions.append(self)

        def setObjectName(self, name: str) -> None:
            self.obj_name = name

        def setToolTip(self, tip: str) -> None:
            self.tooltip = tip

        def setIcon(self, icon: Any) -> None:
            self.icon = icon

        def setMenu(self, menu: Any) -> None:
            self._menu = menu
            self.set_menu_calls.append(menu)

        def menu(self) -> Any:
            return self._menu

        def setText(self, text: str) -> None:
            self.text = text

        def setEnabled(self, value: bool) -> None:
            self.enabled = bool(value)

        def isEnabled(self) -> bool:
            return self.enabled

        def setCheckable(self, value: bool) -> None:
            self.checkable = bool(value)

        def setChecked(self, value: bool) -> None:
            self.checked = bool(value)

    class _FakeQMenu(_FakeQObject):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.actions: list[Any] = []
            self.aboutToShow = _ControllerSignal()
            self.obj_name: str = ""
            self.closed: bool = False
            self.cleared: bool = False
            created_menus.append(self)

        def setObjectName(self, name: str) -> None:
            self.obj_name = name

        def addAction(self, action: Any) -> None:
            self.actions.append(action)

        def close(self) -> None:
            self.closed = True

        def clear(self) -> None:
            self.cleared = True
            self.actions.clear()

    class _FakeToolButton:
        def __init__(self) -> None:
            self.popup_mode: Any = None
            self.focus_policy: Any = None

        def setPopupMode(self, mode: Any) -> None:
            self.popup_mode = mode

        def setFocusPolicy(self, policy: Any) -> None:
            self.focus_policy = policy

    class _FakeQToolBar(_FakeQObject):
        def __init__(self, title: str = "", parent: Any = None) -> None:
            super().__init__(parent)
            self.title = title
            self.obj_name: str = ""
            self.movable: bool = True
            self.floatable: bool = True
            self._floating: bool = False
            self._visible: bool = True
            self.actions: list[Any] = []
            self.removed_actions: list[Any] = []
            self._buttons: dict[int, _FakeToolButton] = {}
            self.clear_calls: int = 0
            created_toolbars.append(self)

        def setObjectName(self, name: str) -> None:
            self.obj_name = name

        def setMovable(self, value: bool) -> None:
            self.movable = bool(value)

        def setFloatable(self, value: bool) -> None:
            self.floatable = bool(value)

        def isFloating(self) -> bool:
            return self._floating

        def setToolButtonStyle(self, _style: Any) -> None:
            pass

        def setIconSize(self, _size: Any) -> None:
            pass

        def setStyleSheet(self, _qss: str) -> None:
            pass

        def setVisible(self, value: bool) -> None:
            self._visible = bool(value)

        def isVisible(self) -> bool:
            return self._visible

        def addAction(self, action: Any) -> None:
            self.actions.append(action)
            self._buttons[id(action)] = _FakeToolButton()

        def removeAction(self, action: Any) -> None:
            self.removed_actions.append(action)
            if action in self.actions:
                self.actions.remove(action)

        def clear(self) -> None:
            self.clear_calls += 1
            self.actions.clear()

        def widgetForAction(self, action: Any) -> Any:
            return self._buttons.get(id(action))

    class _FakeQTimer(_FakeQObject):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.timeout = _ControllerSignal()
            self.running = False

        def setSingleShot(self, _flag: bool) -> None:
            pass

        def setInterval(self, _ms: int) -> None:
            pass

        def start(self, _ms: int = 0) -> None:
            self.running = True

        def stop(self) -> None:
            self.running = False

        @staticmethod
        def singleShot(_ms: int, cb: Callable[[], None]) -> None:
            single_shot_callbacks.append(cb)

    app_state_box: dict[str, Any] = {
        "state": ACTIVE,
        "active_window": None,
        "active_modal": None,
        "active_popup": None,
        "focus_widget": None,
    }

    class _FakeQGuiApplication:
        applicationStateChanged = _UnboundPyQtSignalDescriptor("_app_state_changed")

        @staticmethod
        def applicationState() -> int:
            return app_state_box["state"]

    class _FakeQApplication(_FakeQGuiApplication):
        _inst: Any = None

        def __init__(self) -> None:
            self.__dict__["_app_state_changed"] = _ControllerSignal(fail_connect=fail_app_state_connect)
            self.focusChanged = _ControllerSignal()
            self.focusWindowChanged = _ControllerSignal()
            self.aboutToQuit = _ControllerSignal()

        @classmethod
        def instance(cls) -> Any:
            return cls._inst

        @staticmethod
        def activeWindow() -> Any:
            return app_state_box["active_window"]

        @staticmethod
        def activeModalWidget() -> Any:
            return app_state_box["active_modal"]

        @staticmethod
        def activePopupWidget() -> Any:
            return app_state_box["active_popup"]

        @staticmethod
        def focusWidget() -> Any:
            return app_state_box["focus_widget"]

    app_inst = _FakeQApplication() if app_instance_present else None
    _FakeQApplication._inst = app_inst

    aqt_mod = types.ModuleType("aqt")
    aqt_mod.mw = types.SimpleNamespace(addonManager=types.SimpleNamespace(addonFromModule=lambda _m: "kioku_fastbar"))  # type: ignore[attr-defined]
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
    aqt_qt_mod.QAction = _FakeQAction  # type: ignore[attr-defined]
    aqt_qt_mod.QApplication = _FakeQApplication  # type: ignore[attr-defined]
    aqt_qt_mod.QGuiApplication = _FakeQGuiApplication  # type: ignore[attr-defined]
    aqt_qt_mod.QDialog = _FakeQObject  # type: ignore[attr-defined]
    aqt_qt_mod.QDialogButtonBox = types.SimpleNamespace(ButtonRole=types.SimpleNamespace(ResetRole=1), StandardButton=types.SimpleNamespace(Save=2, Cancel=3))  # type: ignore[attr-defined]
    aqt_qt_mod.QEvent = types.SimpleNamespace(Type=types.SimpleNamespace(Close=1, Hide=2, WindowDeactivate=3, Show=4, Resize=5))  # type: ignore[attr-defined]
    aqt_qt_mod.QLabel = _FakeQObject  # type: ignore[attr-defined]
    aqt_qt_mod.QMenu = _FakeQMenu  # type: ignore[attr-defined]
    aqt_qt_mod.QObject = _FakeQObject  # type: ignore[attr-defined]
    aqt_qt_mod.QPlainTextEdit = _FakeQObject  # type: ignore[attr-defined]
    aqt_qt_mod.QSize = lambda w, h: (w, h)  # type: ignore[attr-defined]
    aqt_qt_mod.QTimer = _FakeQTimer  # type: ignore[attr-defined]
    aqt_qt_mod.QToolBar = _FakeQToolBar  # type: ignore[attr-defined]
    aqt_qt_mod.QToolButton = types.SimpleNamespace(ToolButtonPopupMode=types.SimpleNamespace(InstantPopup=2))  # type: ignore[attr-defined]
    aqt_qt_mod.QVBoxLayout = _FakeQObject  # type: ignore[attr-defined]
    aqt_qt_mod.Qt = types.SimpleNamespace(  # type: ignore[attr-defined]
        ToolBarArea=types.SimpleNamespace(TopToolBarArea=TOP_AREA, BottomToolBarArea=BOTTOM_AREA, LeftToolBarArea=LEFT_AREA),
        ToolButtonStyle=types.SimpleNamespace(ToolButtonIconOnly=0, ToolButtonTextUnderIcon=3),
        FocusPolicy=types.SimpleNamespace(NoFocus=0),
        FocusReason=types.SimpleNamespace(OtherFocusReason=7),
        ApplicationState=types.SimpleNamespace(ApplicationActive=ACTIVE, ApplicationInactive=INACTIVE),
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
            yield {
                "fastbar": fastbar_mod,
                "app": app_inst,
                "QGuiApplication": _FakeQGuiApplication,
                "app_state_box": app_state_box,
                "Qt": aqt_qt_mod.Qt,
                "created_actions": created_actions,
                "created_menus": created_menus,
                "created_toolbars": created_toolbars,
                "single_shot_callbacks": single_shot_callbacks,
            }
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


class _ControllerBrowser(FakeBrowser):
    def __init__(self, *, editor: Any = None, nids: tuple[int, ...] = (101,), width: int = 1000) -> None:
        super().__init__(editor=editor, nids=nids)
        self._width = width
        self.destroyed = _ControllerSignal()
        self.event_filters: list[Any] = []
        self.toolbar_areas: dict[Any, Any] = {}
        self.add_toolbar_calls: list[tuple[Any, Any]] = []

    def width(self) -> int:
        return self._width

    def installEventFilter(self, ef: Any) -> None:
        self.event_filters.append(ef)

    def removeEventFilter(self, ef: Any) -> None:
        if ef in self.event_filters:
            self.event_filters.remove(ef)

    def addToolBar(self, area: Any, tb: Any) -> None:
        self.add_toolbar_calls.append((area, tb))
        self.toolbar_areas[tb] = area
        if hasattr(tb, "_floating"):
            tb._floating = False

    def toolBarArea(self, tb: Any) -> Any:
        return self.toolbar_areas.get(tb)


class TestFastbarControllerFixes(unittest.TestCase):
    def test_failed_observer_refuses_confirmed_delete_before_save(self) -> None:
        with _controller_fastbar_env(fail_app_state_connect=RuntimeError("connect failed")) as env:
            fb = env["fastbar"]
            browser = _ControllerBrowser()
            env["app_state_box"].update(active_window=browser, focus_widget=browser.table_view)
            ctrl = fb.BrowserToolbarController(browser)
            with self.assertLogs("src.fastbar", level="ERROR"):
                ctrl.attach()
            dialog = mock.Mock(return_value=FakeDialog(accept=True))
            tips = []
            result = ctrl.delete_coordinator.trigger_delete(
                browser, confirm_delete=True, dialog_factory=dialog, show_tooltip=tips.append,
            )
            self.assertEqual(result, "aborted_unobserved")
            self.assertTrue(tips)
            self.assertEqual(browser.editor.pending, [])
            states = env["Qt"].ApplicationState
            for state in (states.ApplicationInactive, states.ApplicationActive):
                env["app_state_box"]["state"] = state
                env["app"].applicationStateChanged.emit(state)
            browser.editor.flush()
            dialog.assert_not_called()
            self.assertEqual(browser.form.actionDelete.trigger_count, 0)
            ctrl.cleanup()

    def test_operation_refresh_coalesces_per_browser_and_stops_on_close(self) -> None:
        with _controller_fastbar_env() as env:
            fb = env["fastbar"]
            queue = env["single_shot_callbacks"]
            first, second = _ControllerBrowser(), _ControllerBrowser()
            a, b = fb.BrowserToolbarController(first), fb.BrowserToolbarController(second)
            fb._CONTROLLERS.update({first: a, second: b})
            with mock.patch.object(a, "refresh_all_states") as refresh_a, \
                    mock.patch.object(b, "refresh_all_states") as refresh_b:
                fb._on_operation_did_execute()
                fb._on_operation_did_execute()
                self.assertEqual(len(queue), 2)
                a.delete_coordinator.begin_closing()
                while queue:
                    queue.pop(0)()
                refresh_a.assert_not_called()
                refresh_b.assert_called_once_with()
                fb._on_operation_did_execute()
                self.assertEqual(len(queue), 1)
                second._closeEventHasCleanedUp = True
                queue.pop()()
                refresh_b.assert_called_once_with()

    def test_live_instance_application_state_changed_cancels_delete_and_cleans_up(self) -> None:
        with _controller_fastbar_env() as env:
            fastbar = env["fastbar"]
            app = env["app"]
            Qt = env["Qt"]
            box = env["app_state_box"]

            # Prove unbound class signal has no .connect (faithful PyQt6 behavior).
            self.assertFalse(hasattr(env["QGuiApplication"].applicationStateChanged, "connect"))
            self.assertTrue(hasattr(app.applicationStateChanged, "connect"))

            editor = FakeClassicEditor()
            browser = _ControllerBrowser(editor=editor, nids=(701,))
            browser.table_view._has_focus = True
            browser._focus_widget = browser.table_view
            box["active_window"] = browser
            box["focus_widget"] = browser.table_view

            ctrl = fastbar.BrowserToolbarController(browser)
            ctrl.attach()
            self.assertEqual(len(app.applicationStateChanged.slots), 1)

            # Trigger confirmed delete; background app mid-save via live app.applicationStateChanged.
            gen_before = ctrl.delete_coordinator.generation
            dialog_opened = False

            def _dialog_factory(_b: Any, _n: int) -> FakeDialog:
                nonlocal dialog_opened
                dialog_opened = True
                return FakeDialog(accept=True)

            ctrl.delete_coordinator.trigger_delete(
                browser,
                confirm_delete=True,
                dialog_factory=_dialog_factory,
                show_tooltip=lambda _m: None,
            )
            self.assertEqual(ctrl.delete_coordinator.generation, gen_before + 1)

            # Emit inactive -> active via live app.applicationStateChanged while save is pending.
            box["state"] = Qt.ApplicationState.ApplicationInactive
            app.applicationStateChanged.emit(Qt.ApplicationState.ApplicationInactive)
            self.assertEqual(ctrl.delete_coordinator.generation, gen_before + 2)
            box["state"] = Qt.ApplicationState.ApplicationActive
            app.applicationStateChanged.emit(Qt.ApplicationState.ApplicationActive)
            editor.flush()
            self.assertFalse(dialog_opened)
            self.assertEqual(browser.form.actionDelete.trigger_count, 0)

            # Signal stays connected across rebuild and cancels during confirmation dialog.
            ctrl.rebuild(force=True)
            self.assertEqual(len(app.applicationStateChanged.slots), 1)

            def _background_during_dialog(_d: FakeDialog) -> None:
                box["state"] = Qt.ApplicationState.ApplicationInactive
                app.applicationStateChanged.emit(Qt.ApplicationState.ApplicationInactive)

            ctrl.delete_coordinator.trigger_delete(
                browser,
                confirm_delete=True,
                dialog_factory=lambda _b, _n: FakeDialog(accept=True, on_exec=_background_during_dialog),
                show_tooltip=lambda _m: None,
            )
            editor.flush()
            self.assertEqual(browser.form.actionDelete.trigger_count, 0)

            # Cleanup cleanly disconnects live app.applicationStateChanged.
            ctrl.cleanup()
            self.assertEqual(len(app.applicationStateChanged.slots), 0)
            self.assertEqual(app.applicationStateChanged.disconnect_calls, 1)

        # Failed connection on live instance logs clearly at ERROR level (never silently swallowed).
        with _controller_fastbar_env(fail_app_state_connect=RuntimeError("signal connect failed")) as env:
            fastbar = env["fastbar"]
            browser = _ControllerBrowser()
            ctrl = fastbar.BrowserToolbarController(browser)
            with self.assertLogs("src.fastbar", level="ERROR") as logs:
                ctrl.attach()
            self.assertTrue(any("applicationStateChanged" in msg for msg in logs.output))
            ctrl.cleanup()

        # Missing QApplication.instance() also logs clearly at ERROR level.
        with _controller_fastbar_env(app_instance_present=False) as env:
            fastbar = env["fastbar"]
            browser = _ControllerBrowser()
            ctrl = fastbar.BrowserToolbarController(browser)
            with self.assertLogs("src.fastbar", level="ERROR") as logs:
                ctrl.attach()
            self.assertTrue(any("applicationStateChanged" in msg for msg in logs.output))
            ctrl.cleanup()

    def test_rebuild_and_cleanup_detach_and_delete_later_obsolete_actions_and_menus(self) -> None:
        with _controller_fastbar_env() as env:
            fastbar = env["fastbar"]
            browser = _ControllerBrowser()
            ctrl = fastbar.BrowserToolbarController(browser)
            ctrl.attach()

            build1_proxies = list(ctrl._owned_items.proxy_actions)
            build1_groups = list(ctrl._owned_items.group_actions)
            build1_menus = list(ctrl._owned_items.menus)
            self.assertGreater(len(build1_proxies), 0)
            self.assertGreater(len(build1_groups), 0)
            self.assertGreater(len(build1_menus), 0)
            for obj in (*build1_proxies, *build1_groups, *build1_menus):
                self.assertEqual(obj.delete_later_calls, 0)

            # Rebuild must explicitly detach + deleteLater() all obsolete items from build #1.
            ctrl.rebuild(force=True)
            for act in build1_proxies:
                self.assertEqual(act.delete_later_calls, 1)
                self.assertIsNone(act.parent())
                self.assertEqual(act.triggered.slots, [])
            for gact in build1_groups:
                self.assertEqual(gact.delete_later_calls, 1)
                self.assertIsNone(gact.menu())
                self.assertIsNone(gact.parent())
                self.assertIn(gact, ctrl.toolbar.removed_actions)
            for menu in build1_menus:
                self.assertEqual(menu.delete_later_calls, 1)
                self.assertTrue(menu.cleared)
                self.assertTrue(menu.closed)
                self.assertEqual(menu.aboutToShow.slots, [])

            build2_proxies = list(ctrl._owned_items.proxy_actions)
            build2_groups = list(ctrl._owned_items.group_actions)
            build2_menus = list(ctrl._owned_items.menus)
            self.assertTrue(set(map(id, build2_proxies)).isdisjoint(set(map(id, build1_proxies))))
            self.assertTrue(set(map(id, build2_menus)).isdisjoint(set(map(id, build1_menus))))
            for obj in (*build2_proxies, *build2_groups, *build2_menus):
                self.assertEqual(obj.delete_later_calls, 0)

            # Cleanup must detach + deleteLater() all live items from build #2.
            ctrl.cleanup()
            for obj in (*build2_proxies, *build2_groups, *build2_menus):
                self.assertEqual(obj.delete_later_calls, 1)
            self.assertEqual(ctrl._owned_items.proxy_actions, [])
            self.assertEqual(ctrl._owned_items.group_actions, [])
            self.assertEqual(ctrl._owned_items.menus, [])

    def test_post_restore_reconcile_enforces_top_dock_even_when_rebuild_short_circuits(self) -> None:
        with _controller_fastbar_env() as env:
            fastbar = env["fastbar"]
            Qt = env["Qt"]
            browser = _ControllerBrowser()
            ctrl = fastbar.BrowserToolbarController(browser)
            ctrl.attach()

            tb = ctrl.toolbar
            self.assertEqual(browser.toolBarArea(tb), Qt.ToolBarArea.TopToolBarArea)
            initial_actions = list(ctrl._owned_items.proxy_actions)
            initial_add_calls = len(browser.add_toolbar_calls)

            # Simulate Anki restoreState() moving toolbar to Bottom, floating it, and unlocking flags
            # without changing anything in the render signature.
            browser.toolbar_areas[tb] = Qt.ToolBarArea.BottomToolBarArea
            tb._floating = True
            tb.movable = True
            tb.floatable = True
            tb.setVisible(False)

            ctrl.post_restore_reconcile()

            # rebuild(force=False) short-circuited (no widget rebuild / no deleteLater), yet Top dock reconciled!
            for act in initial_actions:
                self.assertEqual(act.delete_later_calls, 0)
            self.assertEqual(len(browser.add_toolbar_calls), initial_add_calls + 1)
            self.assertEqual(browser.add_toolbar_calls[-1], (Qt.ToolBarArea.TopToolBarArea, tb))
            self.assertEqual(browser.toolBarArea(tb), Qt.ToolBarArea.TopToolBarArea)
            self.assertFalse(tb.isFloating())
            self.assertFalse(tb.movable)
            self.assertFalse(tb.floatable)
            self.assertTrue(tb.isVisible())

            # User explicitly hides toolbar after show; subsequent reconcile still fixes dock area without unhiding.
            ctrl.toggle_visibility()
            self.assertFalse(tb.isVisible())
            browser.toolbar_areas[tb] = Qt.ToolBarArea.LeftToolBarArea
            ctrl.post_restore_reconcile()
            self.assertEqual(browser.toolBarArea(tb), Qt.ToolBarArea.TopToolBarArea)
            self.assertFalse(tb.isVisible())

            ctrl.cleanup()


class TestViewCycleCollapsedEditor(unittest.TestCase):
    def test_cycle_collapses_editor_without_focusing_search(self) -> None:
        browser = FakeBrowser()
        browser.singleCard = True
        browser.editor.note = object()
        browser.table._n_sel = 1
        browser.table._current_card = object()
        vc = ViewCycleController()

        self.assertFalse(browser.form.splitter.childrenCollapsible())
        self.assertTrue(browser.form.splitter.isCollapsible(1))
        self.assertEqual(vc.cycle(browser), "table_only")
        self.assertTrue(browser.editor_pane.isVisible())
        self.assertEqual(browser.form.splitter.sizes(), [600, 0])
        self.assertTrue(browser.form.splitter._collapsible[1])
        self.assertTrue(browser.form.tableView.hasFocus())
        self.assertFalse(browser.form.searchEdit.hasFocus())

        browser.form.splitter.setSizes([250, 350])
        self.assertEqual(vc.reconcile(browser), "split")
        self.assertEqual(browser.form.splitter.sizes(), [250, 350])

        self.assertEqual(vc.cycle(browser), "table_only")
        self.assertEqual(vc.cycle(browser), "editor_only")
        self.assertFalse(browser.table_pane.isVisible())
        self.assertGreater(browser.form.splitter.sizes()[1], 0)
        self.assertTrue(browser.editor_pane.hasFocus())
        self.assertFalse(browser.form.searchEdit.hasFocus())

        self.assertEqual(vc.cycle(browser), "split")
        self.assertEqual(browser.form.splitter.sizes(), [250, 350])
        self.assertFalse(browser.form.splitter.childrenCollapsible())
        self.assertFalse(browser.form.splitter._collapsible[1])

    def test_reconcile_does_not_move_focus_and_editor_only_gets_positive_size(self) -> None:
        browser = FakeBrowser()
        browser.singleCard = True
        browser.editor.note = object()
        browser.table._n_sel = 1
        vc = ViewCycleController()
        vc.cycle(browser)
        browser.form.tableView._has_focus = False
        browser.form.searchEdit._has_focus = True
        self.assertEqual(vc.reconcile(browser), "table_only")
        self.assertTrue(browser.form.searchEdit.hasFocus())
        self.assertFalse(browser.form.tableView.hasFocus())

        vc.requested_mode = "editor_only"
        browser.form.splitter.setCollapsible(1, True)
        browser.form.splitter.setSizes([600, 0])
        browser.table_pane.setVisible(False)
        browser.editor_pane.setVisible(True)
        self.assertEqual(vc.reconcile(browser), "editor_only")
        self.assertGreater(browser.form.splitter.sizes()[1], 0)
        self.assertTrue(browser.form.searchEdit.hasFocus())

        browser.form.splitter.setSizes([0, 600])
        self.assertEqual(vc.reconcile(browser), "editor_only")
        self.assertEqual(browser.form.splitter.sizes(), [0, 600])


if __name__ == "__main__":
    unittest.main()
