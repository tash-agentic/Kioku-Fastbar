# -*- coding: utf-8 -*-
"""PR 2 regression tests: full 33-action registry, PR 1->2 upgrade, mobile width budget,
Flags, Preview, Clear Selection, View Cycle (B4 host event order), and mixed dropdowns (S3).
"""

from __future__ import annotations

import unittest
from typing import Any

from src.actions import (
    ViewCycleController,
    compute_action_state,
    compute_dropdown_enabled,
    compute_presence_map,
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

    def isVisible(self) -> bool:
        return self._visible

    def isHidden(self) -> bool:
        return not self._visible

    def setVisible(self, v: bool) -> None:
        if v and self._refuse_show:
            return
        self._visible = v


class _FakeSplitter:
    def __init__(self, t: _FakePane, e: _FakePane) -> None:
        self._panes = [t, e]

    def count(self) -> int:
        return len(self._panes)

    def widget(self, idx: int) -> _FakePane:
        return self._panes[idx]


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

            # Split -> Table Only
            self.assertEqual(vc.cycle(b), "table_only")
            self.assertTrue(b.table_pane.isVisible())
            self.assertFalse(b.editor_pane.isVisible())

            # Selection change unhides editor_pane per browser.py:649 -> reconcile keeps Table Only!
            b.editor_pane.setVisible(True)
            self.assertEqual(vc.reconcile(b), "table_only")
            self.assertFalse(b.editor_pane.isVisible())

            # Table Only -> Editor Only works even while editor_pane is currently hidden!
            self.assertTrue(has_valid_editor_content(b))
            self.assertEqual(vc.cycle(b), "editor_only")
            self.assertTrue(b.editor_pane.isVisible())
            self.assertFalse(b.table_pane.isVisible())

            # Explicit Editor Only -> Split transition
            self.assertEqual(vc.cycle(b), "split")
            self.assertTrue(b.table_pane.isVisible())
            self.assertTrue(b.editor_pane.isVisible())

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


if __name__ == "__main__":
    unittest.main()
