# -*- coding: utf-8 -*-
"""PR 2 regression tests: full 33-action registry, PR 1->2 upgrade, mobile width budget,
Flags, Preview, Clear Selection, View Cycle (B4 host event order), and mixed dropdowns (S3).
"""

from __future__ import annotations

from contextlib import contextmanager
import importlib
import re
import sys
import types
import unittest
from typing import Any, Callable, Iterator, Optional
from unittest import mock

from src.actions import (
    ViewCycleController,
    compute_action_state,
    compute_dropdown_enabled,
    compute_presence_map,
    get_flag_labels,
    has_valid_editor_content,
    trigger_clear_flag,
    trigger_clear_selection,
    trigger_flag_action,
    trigger_preview,
)
from src.config import (
    ACTION_IDS,
    ACTION_SPECS,
    GROUP_IDS,
    ButtonSlot,
    GroupDropdownSlot,
    default_config,
    estimate_toolbar_width_pt,
    migrate_legacy_config,
    mobile_default_fits_widths,
    resolve_toolbar_slots,
)
from src.toolbar import build_toolbar_qss, effective_icon_size_pt, effective_toolbar_height_pt


class _FakeAct:
    def __init__(self, enabled: bool = True, checked: bool = False, checkable: bool = False, text: str = "") -> None:
        self._enabled = enabled
        self._checked = checked
        self._checkable = checkable
        self._text = text
        self.trigger_count = 0

    def isEnabled(self) -> bool:
        return self._enabled

    def isChecked(self) -> bool:
        return self._checked

    def isCheckable(self) -> bool:
        return self._checkable

    def text(self) -> str:
        return self._text

    def trigger(self) -> None:
        self.trigger_count += 1


class _FakePane:
    def __init__(self, visible: bool = True, *, refuse_show: bool = False) -> None:
        self._visible = visible
        self._refuse_show = refuse_show
        self.set_focus_count = 0

    def isVisible(self) -> bool:
        return self._visible

    def isHidden(self) -> bool:
        return not self._visible

    def setVisible(self, v: bool) -> None:
        if v and self._refuse_show:
            return
        self._visible = v

    def setFocus(self, *_args: Any) -> None:
        self.set_focus_count += 1


class _FakeSearchEdit:
    def __init__(self) -> None:
        self.set_focus_count = 0

    def setFocus(self, *_args: Any) -> None:
        self.set_focus_count += 1


class _FakeSplitter:
    def __init__(self, t: _FakePane, e: _FakePane) -> None:
        self._panes = [t, e]
        self._sizes = [400, 200]
        self._children_collapsible = False  # Anki 26.11 default
        self._collapsible = [False, False]

    def count(self) -> int:
        return len(self._panes)

    def widget(self, idx: int) -> _FakePane:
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
        # Qt 6.11.2 reports True even when Anki disabled child collapsing.
        return True

    def setCollapsible(self, index: int, collapsible: bool) -> None:
        self._collapsible[index] = bool(collapsible)


class _FakeTable:
    def __init__(self, *, n_rows: int = 3, n_sel: int = 1, cur: Any = None, single: Any = None) -> None:
        self._n_rows = n_rows
        self._n_sel = n_sel
        self._cur = cur
        self._single = single
        self.cleared = 0

    def len(self) -> int:
        return self._n_rows

    def len_selection(self) -> int:
        return self._n_sel

    def has_current(self) -> bool:
        return self._cur is not None

    def get_current_card(self) -> Any:
        return self._cur

    def get_single_selected_card(self) -> Any:
        return self._single if self._n_sel == 1 else None

    def clear_selection(self) -> None:
        self.cleared += 1
        self._n_sel = 0
        self._single = None


class _ClassicEditor:
    def __init__(self, has_note: bool = True) -> None:
        self.note = object() if has_note else None


class NewEditor:
    def __init__(self) -> None:
        self._saved_callbacks: list[Any] = []


class _FakeBrowser:
    def __init__(self, *, editor: Any = None, single_card: bool = True, n_sel: int = 1, refuse_editor_show: bool = False) -> None:
        self.form = type("Form", (), {})()
        self.form.actionUndo = _FakeAct(True)
        self.form.actionToggleSidebar = _FakeAct(True)
        self.form.actionToggle_Suspend = _FakeAct(n_sel > 0)
        self.form.action_toggle_bury = _FakeAct(n_sel > 0)
        self.form.actionToggle_Mark = _FakeAct(n_sel > 0)
        self.form.actionAdd_Tags = _FakeAct(n_sel > 0)
        self.form.actionRemove_Tags = _FakeAct(n_sel > 0)
        self.form.actionClear_Unused_Tags = _FakeAct(True)
        self.form.action_set_due_date = _FakeAct(n_sel > 0)
        self.form.actionReposition = _FakeAct(n_sel > 0)
        self.form.action_forget = _FakeAct(n_sel > 0)
        self.form.actionChange_Deck = _FakeAct(n_sel > 0)
        self.form.actionChangeModel = _FakeAct(n_sel > 0)
        self.form.action_Info = _FakeAct(n_sel > 0)
        self.form.actionAdd = _FakeAct(True)
        self.form.actionDelete = _FakeAct(n_sel > 0)
        self.form.actionFindReplace = _FakeAct(True)
        self.form.actionSelectAll = _FakeAct(True)
        self.form.menuFlag = _FakeAct(n_sel > 0)
        for idx, name in enumerate(("Red", "Orange", "Green", "Blue", "Pink", "Turquoise", "Purple"), 1):
            setattr(self.form, f"action{name}_Flag", _FakeAct(True, checked=(idx == 1), checkable=True, text=f"&{name}"))
        self.table_pane = _FakePane(True)
        self.editor_pane = _FakePane(single_card, refuse_show=refuse_editor_show)
        self.form.splitter = _FakeSplitter(self.table_pane, self.editor_pane)
        self.form.searchEdit = _FakeSearchEdit()
        self.form.tableView = _FakePane(True)
        card = object() if n_sel > 0 else None
        self.current_card = card
        self.singleCard = single_card
        self.table = _FakeTable(n_rows=5, n_sel=n_sel, cur=card, single=(card if n_sel == 1 else None))
        self.editor = editor if editor is not None else _ClassicEditor(True)
        self.flags_set: list[int] = []
        self.preview_toggles = 0
        self._previewer: Any = None

    def isVisible(self) -> bool:
        return True

    def set_flag_of_selected_cards(self, flag: int) -> None:
        self.flags_set.append(flag)

    def onTogglePreview(self) -> None:
        self.preview_toggles += 1


class TestRegistryAndMobileBudget(unittest.TestCase):
    def test_pr1_migrated_config_survives_pr2_activation(self) -> None:
        migrated = migrate_legacy_config({"sidebar_actions": [["actionUndo", "fa.undo"], ["actionDelete", "fa.trash-o"]]})
        b = _FakeBrowser()
        pm = compute_presence_map(b, include_pr2=True)
        self.assertEqual(sum(pm.values()), 31)  # 31 built-ins, 0 siblings
        b.BeSeAction = _FakeAct(True)
        b.ExTaDiAction = _FakeAct(True)
        pm_all = compute_presence_map(b, include_pr2=True)
        self.assertEqual(sum(pm_all.values()), 33)
        self.assertEqual(migrated["profiles"]["desktop"]["item_states"]["undo"], "pinned")
        self.assertEqual(migrated["profiles"]["desktop"]["item_states"]["delete_note"], "pinned")

    def test_mobile_default_8_slots_stable_across_0_1_5_selected_and_fits_widths(self) -> None:
        from src.config import GROUP_SPECS

        cfg = default_config()["profiles"]["mobile"]
        desktop_cfg = default_config()["profiles"]["desktop"]
        slots_by_sel: list[list[Any]] = []
        desktop_slots_by_sel: list[list[Any]] = []
        for n_sel in (0, 1, 5):
            b = _FakeBrowser(n_sel=n_sel, single_card=(n_sel == 1))
            pm = compute_presence_map(b, include_pr2=True)
            slots = resolve_toolbar_slots(cfg, pm, fallback_action_id="fastbar_settings")
            d_slots = resolve_toolbar_slots(desktop_cfg, pm, fallback_action_id="fastbar_settings")
            slots_by_sel.append(slots)
            desktop_slots_by_sel.append(d_slots)
            self.assertEqual(len(slots), 8)
        self.assertEqual(slots_by_sel[0], slots_by_sel[1])
        self.assertEqual(slots_by_sel[1], slots_by_sel[2])
        self.assertEqual(desktop_slots_by_sel[0], desktop_slots_by_sel[1])
        self.assertEqual(desktop_slots_by_sel[1], desktop_slots_by_sel[2])
        self.assertEqual(len(GROUP_IDS), 5)
        # Captions <= 5 chars on all 8 mobile default slots and each slot <= 46 pt at 375 pt
        from src.config import MOBILE_DEFAULT_MAX_SLOT_WIDTH_375_PT, estimate_slot_width_pt

        for slot in slots_by_sel[0]:
            lbl = ACTION_SPECS[slot.action_id].short_label if isinstance(slot, ButtonSlot) else GROUP_SPECS[slot.group_id].short_label
            self.assertLessEqual(len(lbl), 5, f"Slot label too long: {lbl!r}")
            self.assertLessEqual(estimate_slot_width_pt(slot, "short_labels"), MOBILE_DEFAULT_MAX_SLOT_WIDTH_375_PT)
        fits = mobile_default_fits_widths(slots_by_sel[0], density="short_labels")
        self.assertTrue(all(fits.values()), f"est={estimate_toolbar_width_pt(slots_by_sel[0], 'short_labels')} fits={fits}")
        self.assertEqual(effective_icon_size_pt("short_labels", "medium"), 20)
        self.assertLessEqual(effective_toolbar_height_pt("short_labels", "medium"), 48)
        self.assertEqual(effective_toolbar_height_pt("compact", "small"), 40)
        self.assertEqual(effective_toolbar_height_pt("compact", "medium"), 42)
        self.assertEqual(effective_toolbar_height_pt("compact", "large"), 44)
        self.assertIn("menu-indicator", build_toolbar_qss(night_mode=False, density="short_labels"))
        self.assertNotIn("!important", build_toolbar_qss(night_mode=True, density="short_labels"))

    def test_empty_group_duplicate_suppression_siblings_and_all_hidden_recovery(self) -> None:
        cfg = default_config()["profiles"]["desktop"]
        # Duplicate tokens in order emit only once
        cfg["order"] = ["undo", "undo", "group_flags", "group_flags"] + cfg["order"]
        # Empty group_flags disappears
        for i in range(1, 8):
            cfg["item_states"][f"flag_{i}"] = "hidden"
        cfg["item_states"]["flag_clear"] = "hidden"
        pm = {aid: True for aid in ACTION_IDS}
        pm["addon_bettersearch"] = False
        slots = resolve_toolbar_slots(cfg, pm, fallback_action_id="fastbar_settings")
        self.assertEqual(sum(1 for s in slots if isinstance(s, ButtonSlot) and s.action_id == "undo"), 1)
        self.assertFalse(any(isinstance(s, GroupDropdownSlot) and s.group_id == "group_flags" for s in slots))
        self.assertFalse(any(isinstance(s, ButtonSlot) and s.action_id == "addon_bettersearch" for s in slots))

        # All-hidden emits fallback fastbar_settings recovery button
        cfg["item_states"] = {aid: "hidden" for aid in ACTION_IDS}
        self.assertEqual(resolve_toolbar_slots(cfg, pm, fallback_action_id="fastbar_settings"), [ButtonSlot("fastbar_settings")])

    def test_individual_group_flags_and_group_more_expansion(self) -> None:
        cfg = default_config()["profiles"]["desktop"]
        cfg["group_modes"]["group_flags"] = "individual"
        cfg["group_modes"]["group_more"] = "individual"
        pm = {aid: True for aid in ACTION_IDS}
        slots = resolve_toolbar_slots(cfg, pm)
        self.assertFalse(any(isinstance(s, GroupDropdownSlot) and s.group_id in ("group_flags", "group_more") for s in slots))
        self.assertTrue(any(isinstance(s, ButtonSlot) and s.action_id == "flag_1" for s in slots))
        self.assertTrue(any(isinstance(s, ButtonSlot) and s.action_id == "fastbar_settings" for s in slots))


class TestToolbarPointerEvents(unittest.TestCase):
    def test_only_unsynthesized_mouse_and_touchpad_events_are_pointer_events(self) -> None:
        from src.toolbar import is_pointer_event

        devices = ("Mouse", "TouchPad", "TouchScreen", "Stylus", "Unknown", None)
        sources = (
            None,
            "MouseEventNotSynthesized",
            "MouseEventSynthesizedByQt",
            "MouseEventSynthesizedBySystem",
            "MouseEventSynthesizedByApplication",
            "Unknown",
        )
        expected_pointer_cases = {
            ("Mouse", None),
            ("Mouse", "MouseEventNotSynthesized"),
            ("TouchPad", None),
            ("TouchPad", "MouseEventNotSynthesized"),
        }
        for device in devices:
            for source in sources:
                with self.subTest(device=device, source=source):
                    event = types.SimpleNamespace()
                    if device is not None:
                        device_type = types.SimpleNamespace(name=device)
                        event.deviceType = lambda: device_type
                    if source is not None:
                        event_source = types.SimpleNamespace(name=source)
                        event.source = lambda: event_source
                    self.assertIs(is_pointer_event(event), (device, source) in expected_pointer_cases)


class TestFlagsPreviewAndViewCycleB4(unittest.TestCase):
    def test_flag_precedence_and_stale_current_card_disablement(self) -> None:
        b = _FakeBrowser(n_sel=1)
        # Raw actionRed_Flag.isEnabled() is True, but menuFlag is disabled -> computed predicate MUST win!
        b.form.menuFlag._enabled = False
        b.form.actionRed_Flag._enabled = True
        st = compute_action_state("flag_1", b, native_action=b.form.actionRed_Flag)
        self.assertFalse(st.enabled)
        self.assertTrue(st.checked)
        self.assertEqual(st.text, "Red")
        self.assertFalse(trigger_flag_action(b, 1))

        # Stale cached current_card with live_current_card == None disables both flag_1 and flag_clear!
        b.form.menuFlag._enabled = True
        b.table._cur = None
        self.assertFalse(compute_action_state("flag_1", b).enabled)
        self.assertFalse(compute_action_state("flag_clear", b).enabled)
        self.assertFalse(trigger_clear_flag(b))

        # Restoring live card enables both; mw.flags.all() label takes precedence over native_action.text().
        b.table._cur = object()
        st_dyn = compute_action_state("flag_1", b, native_action=b.form.actionRed_Flag, flag_labels={1: "Urgent"})
        self.assertTrue(st_dyn.enabled)
        self.assertEqual(st_dyn.text, "Urgent")
        self.assertEqual(st_dyn.tooltip, "Urgent")
        self.assertTrue(trigger_flag_action(b, 1))
        self.assertEqual(b.form.actionRed_Flag.trigger_count, 1)
        self.assertTrue(compute_action_state("flag_clear", b).enabled)
        self.assertTrue(trigger_clear_flag(b))
        self.assertEqual(b.flags_set, [0])

    def test_preview_across_both_editors_and_missing_single_card(self) -> None:
        for editor in (_ClassicEditor(True), NewEditor()):
            b = _FakeBrowser(editor=editor, single_card=True, n_sel=1)
            self.assertTrue(compute_action_state("preview", b).enabled)
            self.assertTrue(trigger_preview(b))
            # Silent deletion -> disabled
            b.table._single = None
            self.assertFalse(compute_action_state("preview", b).enabled)
            # Missing singleCard attribute -> disabled unless previewer open
            delattr(b, "singleCard")
            self.assertFalse(compute_action_state("preview", b).enabled)
            b._previewer = object()
            self.assertTrue(compute_action_state("preview", b).enabled)

    def test_complete_3_transition_view_cycle_and_b4_host_event_order(self) -> None:
        for editor in (_ClassicEditor(True), NewEditor()):
            b = _FakeBrowser(editor=editor, single_card=True, n_sel=1)
            vc = ViewCycleController()

            # Split -> collapsed editor: pane stays visible at size 0 so the handle can be dragged.
            self.assertFalse(b.form.splitter.childrenCollapsible())
            self.assertTrue(b.form.splitter.isCollapsible(1))
            self.assertEqual(vc.cycle(b), "table_only")
            self.assertTrue(b.table_pane.isVisible())
            self.assertTrue(b.editor_pane.isVisible())
            self.assertEqual(b.form.splitter.sizes()[1], 0)
            self.assertTrue(b.form.splitter._collapsible[1])
            self.assertGreater(b.form.tableView.set_focus_count, 0)
            self.assertEqual(b.form.searchEdit.set_focus_count, 0)
            self.assertEqual(b.editor_pane.set_focus_count, 0)

            # Host unhide keeps collapsed editor; reconcile does not steal focus.
            table_focus = b.form.tableView.set_focus_count
            b.editor_pane.setVisible(True)
            self.assertEqual(vc.reconcile(b), "table_only")
            self.assertTrue(b.editor_pane.isVisible())
            self.assertEqual(b.form.splitter.sizes()[1], 0)
            self.assertEqual(b.form.tableView.set_focus_count, table_focus)
            self.assertEqual(b.form.searchEdit.set_focus_count, 0)

            # Manual drag after refresh reopens the editor; later reconcile keeps those sizes.
            b.form.splitter.setSizes([280, 320])
            self.assertEqual(vc.reconcile(b), "split")
            self.assertEqual(b.form.splitter.sizes(), [280, 320])
            self.assertFalse(b.form.splitter.childrenCollapsible())
            self.assertFalse(b.form.splitter._collapsible[1])

            # Re-enter collapsed mode, then open Editor Only with a usable editor size.
            self.assertEqual(vc.cycle(b), "table_only")
            self.assertTrue(has_valid_editor_content(b))
            self.assertEqual(vc.cycle(b), "editor_only")
            self.assertTrue(b.editor_pane.isVisible())
            self.assertFalse(b.table_pane.isVisible())
            self.assertGreater(b.form.splitter.sizes()[1], 0)
            self.assertGreater(b.editor_pane.set_focus_count, 0)
            self.assertEqual(b.form.searchEdit.set_focus_count, 0)

            # Explicit Editor Only -> Split restores the last usable split sizes.
            self.assertEqual(vc.cycle(b), "split")
            self.assertTrue(b.table_pane.isVisible())
            self.assertTrue(b.editor_pane.isVisible())
            self.assertEqual(b.form.splitter.sizes(), [280, 320])

            # Return to Editor Only to verify B4 host event order
            vc.requested_mode = "editor_only"
            b.editor_pane.setVisible(True)
            b.table_pane.setVisible(False)

            # Hidden parent Browser uses isHidden() check cleanly
            b.isVisible = lambda: False  # type: ignore[method-assign]
            self.assertEqual(vc.reconcile(b), "editor_only")
            b.isVisible = lambda: True  # type: ignore[method-assign]

            # B4 host event order: for 0 and 2 selected rows, Anki hides editor at line 649 before row hook 664.
            for n_sel in (0, 2):
                b.table._n_sel = n_sel
                b.table._single = None
                b.singleCard = False
                b.editor_pane.setVisible(False)  # transient both-hidden state!
                # Synchronous hook return (NO timer flush) MUST restore table & Split immediately.
                self.assertEqual(vc.reconcile(b), "split")
                self.assertTrue(b.table_pane.isVisible())
                # Reset back to Editor Only for next case
                b.table._n_sel = 1
                b.table._single = object()
                b.singleCard = True
                vc.requested_mode = "editor_only"
                b.editor_pane.setVisible(True)
                b.table_pane.setVisible(False)

            # Silent deletion in Editor Only without selection signal downgrades on reconcile.
            b.table._single = None
            self.assertEqual(vc.reconcile(b), "split")
            self.assertTrue(b.table_pane.isVisible())
            self.assertFalse(b.editor_pane.isVisible())

            # Table Only skips Editor Only cleanly when invalid selection.
            vc.requested_mode = "table_only"
            b.table_pane.setVisible(True)
            b.editor_pane.setVisible(False)
            tips: list[str] = []
            self.assertEqual(vc.cycle(b, show_tooltip=tips.append), "split")
            self.assertTrue(tips)
            self.assertTrue(b.table_pane.isVisible())

            # Failed editor_pane.setVisible(True) keeps table visible and reverts to Split.
            b_fail = _FakeBrowser(editor=editor, single_card=True, n_sel=1, refuse_editor_show=True)
            vc_fail = ViewCycleController()
            vc_fail.requested_mode = "table_only"
            b_fail.editor_pane._visible = False
            self.assertEqual(vc_fail.cycle(b_fail), "split")
            self.assertTrue(b_fail.table_pane.isVisible())

            # Clear selection works cleanly.
            self.assertTrue(trigger_clear_selection(b))
            self.assertEqual(b.table.cleared, 1)

    def test_mixed_dropdown_enablement_s3(self) -> None:
        b = _FakeBrowser(n_sel=0, single_card=False)
        # No selection: Tags still has Clean (clear_unused_tags), Card still has Add (add_note).
        tags_state = {aid: compute_action_state(aid, b).enabled for aid in ("add_tags", "remove_tags", "clear_unused_tags")}
        card_state = {aid: compute_action_state(aid, b).enabled for aid in ("change_deck", "add_note", "delete_note")}
        self.assertTrue(compute_dropdown_enabled(tuple(tags_state), tags_state))
        self.assertTrue(compute_dropdown_enabled(tuple(card_state), card_state))
        # Disable every emitted child -> parent disabled.
        b.form.actionClear_Unused_Tags._enabled = False
        tags_state2 = {aid: compute_action_state(aid, b).enabled for aid in ("add_tags", "remove_tags", "clear_unused_tags")}
        self.assertFalse(compute_dropdown_enabled(tuple(tags_state2), tags_state2))
        # Re-enable one child via native change -> parent re-enabled.
        b.form.actionClear_Unused_Tags._enabled = True
        tags_state3 = {aid: compute_action_state(aid, b).enabled for aid in ("add_tags", "remove_tags", "clear_unused_tags")}
        self.assertTrue(compute_dropdown_enabled(tuple(tags_state3), tags_state3))


class _HookSignal:
    def __init__(self) -> None:
        self.slots: list[Callable[..., Any]] = []

    def connect(self, fn: Callable[..., Any]) -> None:
        self.slots.append(fn)

    def disconnect(self, fn: Callable[..., Any]) -> None:
        self.slots.remove(fn)

    def emit(self, *args: Any) -> None:
        for fn in list(self.slots):
            fn(*args)


class _HookFakeAct(_FakeAct):
    def __init__(self, enabled: bool = True, checked: bool = False, checkable: bool = False, text: str = "") -> None:
        super().__init__(enabled=enabled, checked=checked, checkable=checkable, text=text)
        self.changed = _HookSignal()


class _HookFakeMenuFlag:
    def __init__(self, enabled: bool = True) -> None:
        self._enabled = enabled
        self._menu_action = _HookFakeAct(enabled=enabled)

    def isEnabled(self) -> bool:
        return self._enabled

    def menuAction(self) -> _HookFakeAct:
        return self._menu_action


class _HookBrowser(_FakeBrowser):
    def __init__(
        self,
        *,
        editor: Any = None,
        single_card: bool = True,
        n_sel: int = 1,
        width: int = 1000,
    ) -> None:
        super().__init__(editor=editor, single_card=single_card, n_sel=n_sel)
        self._width = width
        self.destroyed = _HookSignal()
        self.event_filters: list[Any] = []
        self.toolbar_areas: dict[Any, Any] = {}
        self.form.menuFlag = _HookFakeMenuFlag(n_sel > 0)
        for idx, name in enumerate(("Red", "Orange", "Green", "Blue", "Pink", "Turquoise", "Purple"), 1):
            setattr(self.form, f"action{name}_Flag", _HookFakeAct(True, checked=(idx == 1), checkable=True, text=f"&{name}"))
        self.form.actionUndo = _HookFakeAct(True)
        self.form.actionClear_Unused_Tags = _HookFakeAct(True)
        self.form.actionAdd = _HookFakeAct(True)

    def width(self) -> int:
        return self._width

    def installEventFilter(self, ef: Any) -> None:
        self.event_filters.append(ef)

    def removeEventFilter(self, ef: Any) -> None:
        if ef in self.event_filters:
            self.event_filters.remove(ef)

    def addToolBar(self, area: Any, tb: Any) -> None:
        self.toolbar_areas[tb] = area

    def toolBarArea(self, tb: Any) -> Any:
        return self.toolbar_areas.get(tb)


@contextmanager
def _pr2_fastbar_env(initial_flags: list[Any]) -> Iterator[dict[str, Any]]:
    """Import real production ``src.fastbar`` with lightweight Qt fakes tracking toolbar layout calls."""
    flag_box: dict[str, list[Any]] = {"items": list(initial_flags)}
    single_shot_callbacks: list[Callable[[], None]] = []
    created_toolbars: list[Any] = []

    class _Obj:
        def __init__(self, parent: Any = None) -> None:
            self._parent = parent
            self.delete_later_calls = 0

        def setParent(self, parent: Any) -> None:
            self._parent = parent

        def parent(self) -> Any:
            return self._parent

        def deleteLater(self) -> None:
            self.delete_later_calls += 1

    class _QAction(_Obj):
        def __init__(self, text: str = "", parent: Any = None) -> None:
            super().__init__(parent)
            self._text = text
            self.triggered = _HookSignal()
            self.changed = _HookSignal()
            self._menu: Any = None
            self.obj_name = ""
            self.tooltip = ""
            self._enabled = True
            self.checkable = False
            self.checked = False
            self.icon: Any = None

        def setObjectName(self, name: str) -> None:
            self.obj_name = name

        def setToolTip(self, tip: str) -> None:
            self.tooltip = tip

        def toolTip(self) -> str:
            return self.tooltip

        def setIcon(self, icon: Any) -> None:
            self.icon = icon

        def setMenu(self, menu: Any) -> None:
            self._menu = menu

        def menu(self) -> Any:
            return self._menu

        def setText(self, text: str) -> None:
            self._text = text

        def text(self) -> str:
            return self._text

        def setEnabled(self, value: bool) -> None:
            self._enabled = bool(value)

        def isEnabled(self) -> bool:
            return self._enabled

        def setCheckable(self, value: bool) -> None:
            self.checkable = bool(value)

        def setChecked(self, value: bool) -> None:
            self.checked = bool(value)

    class _QMenu(_Obj):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.actions: list[Any] = []
            self.aboutToShow = _HookSignal()
            self.obj_name = ""

        def setObjectName(self, name: str) -> None:
            self.obj_name = name

        def addAction(self, act: Any) -> None:
            self.actions.append(act)

        def close(self) -> None:
            pass

        def clear(self) -> None:
            self.actions.clear()

    class _ToolButton:
        def __init__(self) -> None:
            self.popup_mode: Any = None
            self.focus_policy: Any = None

        def setPopupMode(self, mode: Any) -> None:
            self.popup_mode = mode

        def setFocusPolicy(self, policy: Any) -> None:
            self.focus_policy = policy

    class _QToolBar(_Obj):
        def __init__(self, title: str = "", parent: Any = None) -> None:
            super().__init__(parent)
            self.title = title
            self.obj_name = ""
            self.actions: list[Any] = []
            self.add_widget_calls: list[Any] = []
            self.max_height_calls: list[int] = []
            self.icon_sizes: list[tuple[int, int]] = []
            self.style_sheets: list[str] = []
            self.tool_button_styles: list[Any] = []
            self._buttons: dict[int, _ToolButton] = {}
            self._visible = True
            created_toolbars.append(self)

        def setObjectName(self, name: str) -> None:
            self.obj_name = name

        def setMovable(self, _val: bool) -> None:
            pass

        def setFloatable(self, _val: bool) -> None:
            pass

        def isFloating(self) -> bool:
            return False

        def setIconSize(self, size: Any) -> None:
            self.icon_sizes.append(size)

        def setMaximumHeight(self, height: int) -> None:
            self.max_height_calls.append(height)

        def setToolButtonStyle(self, style: Any) -> None:
            self.tool_button_styles.append(style)

        def setStyleSheet(self, qss: str) -> None:
            self.style_sheets.append(qss)

        def setVisible(self, val: bool) -> None:
            self._visible = bool(val)

        def isVisible(self) -> bool:
            return self._visible

        def addAction(self, act: Any) -> None:
            self.actions.append(act)
            self._buttons[id(act)] = _ToolButton()

        def addWidget(self, widget: Any) -> None:
            self.add_widget_calls.append(widget)

        def removeAction(self, act: Any) -> None:
            if act in self.actions:
                self.actions.remove(act)

        def clear(self) -> None:
            self.actions.clear()

        def widgetForAction(self, act: Any) -> Optional[_ToolButton]:
            return self._buttons.get(id(act))

    class _QTimer(_Obj):
        @staticmethod
        def singleShot(_ms: int, cb: Callable[[], None]) -> None:
            single_shot_callbacks.append(cb)

        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.timeout = _HookSignal()

        def setSingleShot(self, _flag: bool) -> None:
            pass

        def setInterval(self, _ms: int) -> None:
            pass

        def start(self, _ms: int = 0) -> None:
            pass

        def stop(self) -> None:
            pass

    class _QApplication:
        _inst: Any = None

        def __init__(self) -> None:
            self.applicationStateChanged = _HookSignal()
            self.focusChanged = _HookSignal()
            self.focusWindowChanged = _HookSignal()
            self.aboutToQuit = _HookSignal()

        @classmethod
        def instance(cls) -> Any:
            return cls._inst

        @staticmethod
        def applicationState() -> int:
            return 4

        @staticmethod
        def activeWindow() -> Any:
            return None

        @staticmethod
        def activeModalWidget() -> Any:
            return None

        @staticmethod
        def activePopupWidget() -> Any:
            return None

        @staticmethod
        def focusWidget() -> Any:
            return None

    _QApplication._inst = _QApplication()

    aqt_mod = types.ModuleType("aqt")
    aqt_mod.mw = types.SimpleNamespace(  # type: ignore[attr-defined]
        addonManager=types.SimpleNamespace(addonFromModule=lambda _m: "kioku_fastbar"),
        flags=types.SimpleNamespace(all=lambda: list(flag_box["items"])),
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
    aqt_qt_mod.QAction = _QAction  # type: ignore[attr-defined]
    aqt_qt_mod.QApplication = _QApplication  # type: ignore[attr-defined]
    aqt_qt_mod.QGuiApplication = _QApplication  # type: ignore[attr-defined]
    aqt_qt_mod.QDialog = _Obj  # type: ignore[attr-defined]
    aqt_qt_mod.QDialogButtonBox = types.SimpleNamespace(  # type: ignore[attr-defined]
        ButtonRole=types.SimpleNamespace(ResetRole=1),
        StandardButton=types.SimpleNamespace(Save=2, Cancel=3),
    )
    aqt_qt_mod.QEvent = types.SimpleNamespace(  # type: ignore[attr-defined]
        Type=types.SimpleNamespace(Close=1, Hide=2, WindowDeactivate=3, Show=4, Resize=5)
    )
    aqt_qt_mod.QLabel = _Obj  # type: ignore[attr-defined]
    aqt_qt_mod.QMenu = _QMenu  # type: ignore[attr-defined]
    aqt_qt_mod.QObject = _Obj  # type: ignore[attr-defined]
    aqt_qt_mod.QPlainTextEdit = _Obj  # type: ignore[attr-defined]
    aqt_qt_mod.QSize = lambda w, h: (w, h)  # type: ignore[attr-defined]
    aqt_qt_mod.QTimer = _QTimer  # type: ignore[attr-defined]
    aqt_qt_mod.QToolBar = _QToolBar  # type: ignore[attr-defined]
    aqt_qt_mod.QToolButton = types.SimpleNamespace(  # type: ignore[attr-defined]
        ToolButtonPopupMode=types.SimpleNamespace(InstantPopup=2)
    )
    aqt_qt_mod.QVBoxLayout = _Obj  # type: ignore[attr-defined]
    aqt_qt_mod.Qt = types.SimpleNamespace(  # type: ignore[attr-defined]
        ToolBarArea=types.SimpleNamespace(TopToolBarArea=1, BottomToolBarArea=2, LeftToolBarArea=4),
        ToolButtonStyle=types.SimpleNamespace(ToolButtonIconOnly=0, ToolButtonTextUnderIcon=3),
        FocusPolicy=types.SimpleNamespace(NoFocus=0),
        FocusReason=types.SimpleNamespace(OtherFocusReason=7),
        ApplicationState=types.SimpleNamespace(ApplicationActive=4, ApplicationInactive=2),
    )

    aqt_theme_mod = types.ModuleType("aqt.theme")
    aqt_theme_mod.theme_manager = types.SimpleNamespace(night_mode=False)  # type: ignore[attr-defined]

    aqt_utils_mod = types.ModuleType("aqt.utils")
    aqt_utils_mod.tooltip = lambda *_a, **_kw: None  # type: ignore[attr-defined]

    qta_mod = types.ModuleType("src.qtawesome")
    qta_mod.icon = lambda *args, **kwargs: ("icon", args, kwargs)  # type: ignore[attr-defined]
    qta_mod.reset_cache = lambda: None  # type: ignore[attr-defined]

    import src as src_pkg

    had_fastbar = hasattr(src_pkg, "fastbar")
    orig_fastbar = getattr(src_pkg, "fastbar", None)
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
            fastbar_mod = importlib.import_module("src.fastbar")
            yield {
                "fastbar": fastbar_mod,
                "flag_box": flag_box,
                "single_shot_callbacks": single_shot_callbacks,
                "created_toolbars": created_toolbars,
                "Qt": aqt_qt_mod.Qt,
                "QToolButton": aqt_qt_mod.QToolButton,
            }
        finally:
            sys.modules.pop("src.fastbar", None)
            if had_fastbar:
                setattr(src_pkg, "fastbar", orig_fastbar)
            elif hasattr(src_pkg, "fastbar"):
                delattr(src_pkg, "fastbar")
            if had_qta:
                setattr(src_pkg, "qtawesome", orig_qta)
            elif hasattr(src_pkg, "qtawesome"):
                delattr(src_pkg, "qtawesome")


class TestQueuedOperationLayout(unittest.TestCase):
    def test_queued_operation_preserves_editor_only_after_cleanup(self) -> None:
        with _pr2_fastbar_env([]) as env:
            fb = env["fastbar"]
            queue = env["single_shot_callbacks"]
            closing_browser, active_browser = _HookBrowser(), _HookBrowser()
            closing = fb.BrowserToolbarController(closing_browser)
            active = fb.BrowserToolbarController(active_browser)
            fb._CONTROLLERS.update({closing_browser: closing, active_browser: active})

            for browser, ctrl in ((closing_browser, closing), (active_browser, active)):
                browser.singleCard = True
                ctrl.trigger_action("view_cycle")
                ctrl.trigger_action("view_cycle")
                self.assertEqual(ctrl.view_cycle.requested_mode, "editor_only")
                self.assertFalse(browser.table_pane.isVisible())
                self.assertTrue(browser.editor_pane.isVisible())
                browser.table._n_sel = 0

            fb._on_operation_did_execute()
            self.assertEqual(len(queue), 2)
            closing.cleanup()
            while queue:
                queue.pop(0)()

            self.assertEqual(closing.view_cycle.requested_mode, "editor_only")
            self.assertFalse(closing_browser.table_pane.isVisible())
            self.assertTrue(closing_browser.editor_pane.isVisible())
            self.assertEqual(active.view_cycle.requested_mode, "split")
            self.assertTrue(active_browser.table_pane.isVisible())
            self.assertFalse(active_browser.editor_pane.isVisible())
            active.cleanup()


class TestConfirmedDeleteLayout(unittest.TestCase):
    def _confirmed_delete(
        self, env: dict[str, Any], mode: str, *, grant_focus: bool = True
    ) -> tuple[Any, Any, list[tuple[str, bool]]]:
        fb = env["fastbar"]
        queue = env["single_shot_callbacks"]
        browser = _HookBrowser()
        browser.selected_notes = lambda: [1]
        browser.editor.call_after_note_saved = queue.append
        fb._on_browser_will_show(browser)
        ctrl = fb._CONTROLLERS[browser]
        self.addCleanup(ctrl.cleanup)
        while queue:
            queue.pop(0)()
        fb._CURRENT_CONFIG["profiles"][ctrl._active_profile]["confirm_delete"] = True
        for _ in range(("split", "table_only", "editor_only").index(mode)):
            ctrl.trigger_action("view_cycle")
        self.assertEqual(ctrl.view_cycle.requested_mode, mode)
        self.assertEqual(browser.table_pane.isVisible(), mode != "editor_only")

        if mode == "editor_only":
            browser.form.splitter.sizes = lambda: [0, 600]
            browser.form.splitter.setSizes = mock.Mock()

        focus_requests: list[tuple[str, bool]] = []
        focused = None

        def request_focus(_reason: Any) -> None:
            nonlocal focused
            focus_requests.append((ctrl.view_cycle.requested_mode, browser.table_pane.isVisible()))
            if grant_focus:
                focused = browser.form.tableView

        browser.form.tableView = types.SimpleNamespace(
            window=lambda: browser,
            isVisible=browser.table_pane.isVisible,
            isEnabled=lambda: True,
            setFocus=request_focus,
            hasFocus=lambda: focused is browser.form.tableView,
        )
        browser.focusWidget = lambda: focused
        dialog = types.SimpleNamespace(exec=lambda: True)
        with (
            mock.patch.object(fb.QApplication, "activeWindow", return_value=browser),
            mock.patch.object(fb.QApplication, "focusWidget", side_effect=browser.focusWidget),
            mock.patch("src.actions._default_delete_dialog_factory", return_value=dialog),
        ):
            ctrl.trigger_action("delete_note")
            self.assertEqual(len(queue), 1)
            self.assertEqual(focus_requests, [])
            queue.pop(0)()
        return browser, ctrl, focus_requests

    def test_confirmed_delete_from_editor_only_stays_split_after_row_change(self) -> None:
        with _pr2_fastbar_env([]) as env:
            browser, ctrl, requests = self._confirmed_delete(env, "editor_only")
            self.assertEqual(browser.form.actionDelete.trigger_count, 1)
            self.assertEqual(ctrl.view_cycle.requested_mode, "split")
            self.assertEqual(requests, [("split", True)])
            self.assertTrue(browser.table_pane.isVisible())
            self.assertTrue(browser.editor_pane.isVisible())

            browser.current_card = browser.table._cur = browser.table._single = object()
            browser.selected_notes = lambda: [2]
            env["fastbar"]._on_browser_did_change_row(browser)
            self.assertEqual(ctrl.view_cycle.requested_mode, "split")
            self.assertTrue(browser.table_pane.isVisible())
            self.assertTrue(browser.editor_pane.isVisible())

    def test_confirmed_delete_restores_editor_only_when_focus_fails(self) -> None:
        with _pr2_fastbar_env([]) as env:
            browser, ctrl, requests = self._confirmed_delete(env, "editor_only", grant_focus=False)
            self.assertEqual(browser.form.actionDelete.trigger_count, 0)
            browser.form.splitter.setSizes.assert_called_once_with([0, 600])
            self.assertEqual(ctrl.view_cycle.requested_mode, "editor_only")
            self.assertFalse(browser.table_pane.isVisible())
            self.assertTrue(browser.editor_pane.isVisible())
            self.assertEqual(requests, [("split", True)])

    def test_confirmed_delete_preserves_mode_when_table_is_visible(self) -> None:
        for mode in ("table_only", "split"):
            with self.subTest(mode=mode), _pr2_fastbar_env([]) as env:
                browser, ctrl, requests = self._confirmed_delete(env, mode)
                self.assertEqual(browser.form.actionDelete.trigger_count, 1)
                self.assertEqual(requests, [(mode, True)])
                self.assertEqual(ctrl.view_cycle.requested_mode, mode)
                self.assertTrue(browser.table_pane.isVisible())
                self.assertTrue(browser.editor_pane.isVisible())
                if mode == "table_only":
                    self.assertEqual(browser.form.splitter.sizes()[1], 0)


class TestFlagLabelsRealHooksAndOverflowQSS(unittest.TestCase):
    def test_native_flag_rename_without_override_updates_proxy_and_tooltip(self) -> None:
        with _pr2_fastbar_env([]) as env:
            fb = env["fastbar"]
            browser = _HookBrowser()
            fb._on_browser_will_show(browser)
            ctrl = fb._CONTROLLERS[browser]
            native = browser.form.actionRed_Flag
            native._text = "&Review"
            native.changed.emit()
            proxy = ctrl._proxies["flag_1"]
            self.assertEqual((proxy.text(), proxy.toolTip()), ("Review", "Review"))
            native._text = ""
            native.changed.emit()
            self.assertEqual(proxy.text(), ACTION_SPECS["flag_1"].full_label)
            env["flag_box"]["items"] = [types.SimpleNamespace(index=1, label="Exam")]
            fb._on_flag_label_did_change()
            native._text = "&Review"
            native.changed.emit()
            self.assertEqual(ctrl._proxies["flag_1"].text(), "Exam")
            ctrl.cleanup()

    def test_preview_external_close_and_card_menu_recompute_live_state(self) -> None:
        with _pr2_fastbar_env([]) as env:
            fb = env["fastbar"]
            browser = _HookBrowser(width=390, n_sel=0, single_card=False)
            dialog = types.SimpleNamespace(finished=_HookSignal())
            browser._previewer = dialog
            fb._on_browser_will_show(browser)
            ctrl = fb._CONTROLLERS[browser]
            proxy = ctrl._proxies["preview"]
            self.assertTrue(proxy.checked)
            self.assertTrue(proxy.isEnabled())
            queue = env["single_shot_callbacks"]
            queue.clear()
            dialog.finished.emit(0)
            browser._previewer = None
            while queue:
                queue.pop(0)()
            self.assertFalse(proxy.checked)
            self.assertFalse(proxy.isEnabled())
            self.assertEqual(dialog.finished.slots, [])
            menu = ctrl._dropdowns["group_card"][0].menu()
            browser._previewer = dialog
            menu.aboutToShow.emit()
            self.assertTrue(proxy.checked)
            self.assertTrue(proxy.isEnabled())
            browser._previewer = None
            menu.aboutToShow.emit()
            self.assertFalse(proxy.checked)
            self.assertFalse(proxy.isEnabled())
            ctrl.cleanup()

    def test_get_flag_labels_reads_index_falls_back_to_number_rejects_bool_and_logs(self) -> None:
        # Anki 26.x Flag shape uses .index (no .number attribute)
        anki26_flags = [
            types.SimpleNamespace(index=1, label="  Urgent  "),
            types.SimpleNamespace(index=3, label="Vocab"),
            types.SimpleNamespace(index=True, label="BoolTrue"),
            types.SimpleNamespace(index=False, label="BoolFalse"),
            types.SimpleNamespace(index=0, label="OutLow"),
            types.SimpleNamespace(index=8, label="OutHigh"),
            types.SimpleNamespace(index=2, label="   "),
            types.SimpleNamespace(index=4, label=123),
            # Fallback to .number when .index is absent or None
            types.SimpleNamespace(number=5, label="LegacyFive"),
            types.SimpleNamespace(index=None, number=6, label="FallbackSix"),
            types.SimpleNamespace(index=None, number=True, label="BoolNum"),
        ]
        mw_fake = types.SimpleNamespace(flags=types.SimpleNamespace(all=lambda: anki26_flags))
        labels = get_flag_labels(mw_fake)
        self.assertEqual(labels[1], "Urgent")
        self.assertEqual(labels[2], ACTION_SPECS["flag_2"].full_label)
        self.assertEqual(labels[3], "Vocab")
        self.assertEqual(labels[4], ACTION_SPECS["flag_4"].full_label)
        self.assertEqual(labels[5], "LegacyFive")
        self.assertEqual(labels[6], "FallbackSix")
        self.assertEqual(labels[7], ACTION_SPECS["flag_7"].full_label)

        # Raising mw.flags.all() logs a WARNING and returns clean defaults
        def _boom() -> list[Any]:
            raise RuntimeError("flags unavailable")

        mw_err = types.SimpleNamespace(flags=types.SimpleNamespace(all=_boom))
        with self.assertLogs("src.actions", level="WARNING") as logs:
            err_labels = get_flag_labels(mw_err)
        self.assertTrue(any("flag" in msg.lower() for msg in logs.output))
        self.assertEqual(err_labels[1], ACTION_SPECS["flag_1"].full_label)
        self.assertEqual(err_labels[7], ACTION_SPECS["flag_7"].full_label)

    def test_real_hook_browser_did_change_row_reconciles_synchronously_b4(self) -> None:
        with _pr2_fastbar_env([]) as env:
            fastbar = env["fastbar"]
            timers = env["single_shot_callbacks"]

            for editor in (_ClassicEditor(True), NewEditor()):
                browser = _HookBrowser(editor=editor, single_card=True, n_sel=1)
                fastbar._on_browser_will_show(browser)
                ctrl = fastbar._CONTROLLERS[browser]

                for n_sel in (0, 2):
                    # Enter Editor Only with table hidden and editor visible.
                    browser.table._n_sel = 1
                    browser.table._single = object()
                    browser.singleCard = True
                    ctrl.view_cycle.requested_mode = "editor_only"
                    browser.table_pane.setVisible(False)
                    browser.editor_pane.setVisible(True)
                    timers.clear()

                    # Simulate Anki hiding editor_pane at browser.py:649 before row hook 664.
                    browser.table._n_sel = n_sel
                    browser.table._single = None
                    browser.singleCard = False
                    browser.editor_pane.setVisible(False)

                    fastbar._on_browser_did_change_row(browser)

                    # Synchronous return (zero timer callbacks scheduled or flushed) MUST restore Split + table.
                    self.assertEqual(timers, [])
                    self.assertEqual(ctrl.view_cycle.requested_mode, "split")
                    self.assertTrue(browser.table_pane.isVisible())

                ctrl.cleanup()

    def test_real_hook_flag_label_did_change_rebuilds_with_anki26_index_labels(self) -> None:
        initial = [
            types.SimpleNamespace(index=1, label="Exam"),
            types.SimpleNamespace(index=3, label="Grammar"),
        ]
        with _pr2_fastbar_env(initial) as env:
            fastbar = env["fastbar"]
            flag_box = env["flag_box"]

            browser = _HookBrowser(n_sel=1, single_card=True)
            fastbar._on_browser_will_show(browser)
            ctrl = fastbar._CONTROLLERS[browser]

            self.assertEqual(ctrl._proxies["flag_1"].text(), "Exam")
            self.assertEqual(ctrl._proxies["flag_1"].toolTip(), "Exam")
            self.assertEqual(ctrl._proxies["flag_3"].text(), "Grammar")
            sig_before = ctrl._last_signature
            self.assertIn((1, "Exam"), sig_before[-1])
            self.assertIn((3, "Grammar"), sig_before[-1])

            old_proxies = list(ctrl._owned_items.proxy_actions)
            flag_box["items"] = [
                types.SimpleNamespace(index=1, label="Final Exam"),
                types.SimpleNamespace(index=3, label="Kanji"),
            ]
            fastbar._on_flag_label_did_change()

            for old_act in old_proxies:
                self.assertEqual(old_act.delete_later_calls, 1)
            self.assertEqual(ctrl._proxies["flag_1"].text(), "Final Exam")
            self.assertEqual(ctrl._proxies["flag_1"].toolTip(), "Final Exam")
            self.assertEqual(ctrl._proxies["flag_3"].text(), "Kanji")
            self.assertEqual(ctrl._proxies["flag_3"].toolTip(), "Kanji")
            self.assertNotEqual(ctrl._last_signature, sig_before)
            self.assertIn((1, "Final Exam"), ctrl._last_signature[-1])
            self.assertIn((3, "Kanji"), ctrl._last_signature[-1])
            ctrl.cleanup()

    def test_real_menu_flag_changed_preserves_computed_precedence_and_updates_dropdown(self) -> None:
        with _pr2_fastbar_env([]) as env:
            fastbar = env["fastbar"]
            browser = _HookBrowser(n_sel=1, single_card=True)
            fastbar._on_browser_will_show(browser)
            ctrl = fastbar._CONTROLLERS[browser]

            menu_flag_sig = browser.form.menuFlag.menuAction().changed
            self.assertIn(ctrl._on_flag_menu_changed, menu_flag_sig.slots)

            # menuFlag disabled while raw actionRed_Flag is enabled -> computed predicate wins!
            browser.form.menuFlag._enabled = False
            browser.form.actionRed_Flag._enabled = True
            menu_flag_sig.emit()
            browser.form.actionRed_Flag.changed.emit()
            self.assertFalse(ctrl._proxies["flag_1"].isEnabled())
            # flag_clear still enabled (selection > 0 and live current_card), so group_flags stays enabled.
            self.assertTrue(ctrl._proxies["flag_clear"].isEnabled())
            self.assertTrue(ctrl._dropdowns["group_flags"][0].isEnabled())

            # Enable menuFlag with live current_card -> flag_1 re-enables.
            browser.form.menuFlag._enabled = True
            menu_flag_sig.emit()
            self.assertTrue(ctrl._proxies["flag_1"].isEnabled())
            self.assertTrue(ctrl._proxies["flag_clear"].isEnabled())
            self.assertTrue(ctrl._dropdowns["group_flags"][0].isEnabled())

            # Stale cached current_card with live_current_card == None -> both disable and group disables.
            browser.table._cur = None
            menu_flag_sig.emit()
            self.assertFalse(ctrl._proxies["flag_1"].isEnabled())
            self.assertFalse(ctrl._proxies["flag_clear"].isEnabled())
            self.assertFalse(ctrl._dropdowns["group_flags"][0].isEnabled())
            ctrl.cleanup()

    def test_toolbar_no_max_height_add_action_only_and_compact_qss_height_range(self) -> None:
        with _pr2_fastbar_env([]) as env:
            fastbar = env["fastbar"]
            QToolButton = env["QToolButton"]
            Qt = env["Qt"]

            browser = _HookBrowser(n_sel=1, single_card=True)
            fastbar._on_browser_will_show(browser)
            ctrl = fastbar._CONTROLLERS[browser]
            tb = ctrl.toolbar

            for density in ("full_labels", "short_labels", "compact"):
                fastbar._CURRENT_CONFIG["profiles"]["desktop"]["density"] = density
                ctrl.rebuild(force=True)
                self.assertEqual(tb.max_height_calls, [], f"setMaximumHeight called for density={density}")
                self.assertEqual(tb.add_widget_calls, [], f"addWidget called for density={density}")
                self.assertGreater(len(tb.actions), 0)
                for act in tb.actions:
                    btn = tb.widgetForAction(act)
                    self.assertIsNotNone(btn)
                    self.assertEqual(btn.focus_policy, Qt.FocusPolicy.NoFocus)
                    if act.menu() is not None:
                        self.assertEqual(btn.popup_mode, QToolButton.ToolButtonPopupMode.InstantPopup)

            ctrl.cleanup()

        # Verify QSS invariants across all densities, presets, and themes.
        for night_mode in (False, True):
            for density in ("full_labels", "short_labels", "compact"):
                for preset in ("small", "medium", "large"):
                    qss = build_toolbar_qss(night_mode=night_mode, density=density, size_preset=preset)
                    self.assertNotIn("!important", qss)
                    tb_block = re.search(r"QToolBar#KiokuFastbar\s*\{([^}]*)\}", qss)
                    self.assertIsNotNone(tb_block)
                    self.assertNotIn("max-height", tb_block.group(1))
                    self.assertNotRegex(tb_block.group(1), r"(^|[;\s])height\s*:")
                    mi_block = re.search(r"QToolBar#KiokuFastbar\s+QToolButton::menu-indicator\s*\{([^}]*)\}", qss)
                    self.assertIsNotNone(mi_block)
                    self.assertIn("image: none;", mi_block.group(1))
                    self.assertIn("width: 0px;", mi_block.group(1))
                    if density == "compact":
                        btn_block = re.search(r"QToolBar#KiokuFastbar\s+QToolButton\s*\{([^}]*)\}", qss)
                        self.assertIsNotNone(btn_block)
                        min_h_match = re.search(r"min-height:\s*(\d+)px;", btn_block.group(1))
                        pad_match = re.search(r"padding:\s*(\d+)px\s+\d+px;", btn_block.group(1))
                        self.assertIsNotNone(min_h_match)
                        self.assertIsNotNone(pad_match)
                        min_h = int(min_h_match.group(1))
                        pad_y = int(pad_match.group(1))
                        icon_pt = effective_icon_size_pt("compact", preset)
                        self.assertGreaterEqual(min_h, icon_pt)
                        # Account for 1px bottom border (+0px to +2px Qt style margin)
                        self.assertGreaterEqual(min_h + 2 * pad_y + 1, 40)
                        self.assertLessEqual(min_h + 2 * pad_y + 1, 44)
                        self.assertGreaterEqual(min_h + 2 * pad_y + 3, 40)
                        self.assertLessEqual(min_h + 2 * pad_y + 3, 44)
                        self.assertGreaterEqual(effective_toolbar_height_pt("compact", preset), 40)
                        self.assertLessEqual(effective_toolbar_height_pt("compact", preset), 44)


if __name__ == "__main__":
    unittest.main()
