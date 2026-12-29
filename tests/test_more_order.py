# -*- coding: utf-8 -*-
"""More dropdown is always the last toolbar slot when present."""

from __future__ import annotations

import copy
import unittest
from typing import Any

from src.config import (
    ACTION_IDS,
    DESKTOP_DEFAULT_ORDER,
    MOBILE_DEFAULT_ORDER,
    ButtonSlot,
    GroupDropdownSlot,
    default_config,
    normalize_config,
    resolve_toolbar_slots,
)


def _presence() -> dict[str, bool]:
    return {aid: True for aid in ACTION_IDS}


def _slot_ids(slots: list[Any]) -> list[str]:
    return [s.action_id if isinstance(s, ButtonSlot) else s.group_id for s in slots]


def _more_slots(slots: list[Any]) -> list[GroupDropdownSlot]:
    return [s for s in slots if isinstance(s, GroupDropdownSlot) and s.group_id == "group_more"]


def _order_with_more_then(tokens_after_more: list[str], *, base: tuple[str, ...]) -> list[str]:
    order = [tok for tok in base if tok != "group_more" and tok not in tokens_after_more]
    # Keep remaining canonical tokens, then More, then the requested trailing tokens.
    return order + ["group_more"] + list(tokens_after_more)


class TestMoreButtonAlwaysLast(unittest.TestCase):
    def test_defaults_keep_more_last_on_both_profiles(self) -> None:
        presence = _presence()
        for profile_name in ("desktop", "mobile"):
            with self.subTest(profile=profile_name):
                cfg = default_config()["profiles"][profile_name]
                original_order = list(cfg["order"])
                slots = resolve_toolbar_slots(cfg, presence, fallback_action_id="fastbar_settings")
                more = _more_slots(slots)
                self.assertEqual(len(more), 1)
                self.assertIs(slots[-1], more[0])
                self.assertEqual(cfg["order"], original_order)

    def test_custom_order_with_pinned_actions_after_more_desktop_and_mobile(self) -> None:
        presence = _presence()
        trailing = ["view_cycle", "toggle_mark", "add_note"]
        for profile_name, base in (("desktop", DESKTOP_DEFAULT_ORDER), ("mobile", MOBILE_DEFAULT_ORDER)):
            with self.subTest(profile=profile_name):
                cfg = default_config()["profiles"][profile_name]
                cfg["order"] = _order_with_more_then(trailing, base=base)
                for aid in trailing:
                    cfg["item_states"][aid] = "pinned"
                stored_order = list(cfg["order"])
                slots = resolve_toolbar_slots(cfg, presence, fallback_action_id="fastbar_settings")
                ids = _slot_ids(slots)
                more = _more_slots(slots)
                self.assertEqual(len(more), 1)
                self.assertEqual(ids[-1], "group_more")
                for aid in trailing:
                    self.assertIn(aid, ids)
                    self.assertLess(ids.index(aid), ids.index("group_more"))
                # Trailing pinned actions keep their relative order.
                self.assertEqual([aid for aid in ids if aid in trailing], trailing)
                self.assertEqual(cfg["order"], stored_order)

    def test_other_groups_after_more_stay_before_more_and_keep_relative_order(self) -> None:
        presence = _presence()
        cfg = default_config()["profiles"]["mobile"]
        cfg["order"] = [
            "undo",
            "toggle_suspend",
            "group_more",
            "group_flags",
            "group_tags",
            "view_cycle",
            "group_schedule",
            "group_card",
        ]
        stored_order = list(cfg["order"])
        slots = resolve_toolbar_slots(cfg, presence, fallback_action_id="fastbar_settings")
        ids = _slot_ids(slots)
        self.assertEqual(ids[-1], "group_more")
        self.assertEqual(
            [tok for tok in ids if tok != "group_more"],
            ["undo", "toggle_suspend", "group_flags", "group_tags", "view_cycle", "group_schedule", "group_card"],
        )
        self.assertEqual(cfg["order"], stored_order)

    def test_duplicate_more_tokens_emit_one_more_button_at_end(self) -> None:
        presence = _presence()
        for profile_name in ("desktop", "mobile"):
            with self.subTest(profile=profile_name):
                cfg = default_config()["profiles"][profile_name]
                cfg["order"] = ["group_more", "undo", "group_more", "toggle_suspend", "group_more"]
                slots = resolve_toolbar_slots(cfg, presence, fallback_action_id="fastbar_settings")
                more = _more_slots(slots)
                self.assertEqual(len(more), 1)
                self.assertEqual(_slot_ids(slots).count("group_more"), 1)
                self.assertEqual(_slot_ids(slots)[-1], "group_more")
                self.assertIn("undo", _slot_ids(slots))
                self.assertLess(_slot_ids(slots).index("undo"), _slot_ids(slots).index("group_more"))

    def test_menu_contents_unchanged_when_more_moves_to_end(self) -> None:
        presence = _presence()
        cfg = default_config()["profiles"]["desktop"]
        baseline = resolve_toolbar_slots(copy.deepcopy(cfg), presence)
        baseline_more = _more_slots(baseline)[0]

        cfg["order"] = _order_with_more_then(["preview", "card_info"], base=DESKTOP_DEFAULT_ORDER)
        cfg["item_states"]["preview"] = "pinned"
        cfg["item_states"]["card_info"] = "pinned"
        moved = resolve_toolbar_slots(cfg, presence)
        moved_more = _more_slots(moved)[0]
        self.assertEqual(moved_more.member_ids, baseline_more.member_ids)
        self.assertEqual(_slot_ids(moved)[-1], "group_more")

    def test_individual_more_mode_keeps_expanded_actions_and_does_not_invent_more_button(self) -> None:
        presence = _presence()
        cfg = default_config()["profiles"]["desktop"]
        cfg["group_modes"]["group_more"] = "individual"
        cfg["group_modes"]["group_flags"] = "individual"
        cfg["order"] = _order_with_more_then(["view_cycle"], base=DESKTOP_DEFAULT_ORDER)
        cfg["item_states"]["view_cycle"] = "pinned"
        slots = resolve_toolbar_slots(cfg, presence)
        ids = _slot_ids(slots)
        self.assertFalse(any(isinstance(s, GroupDropdownSlot) and s.group_id == "group_more" for s in slots))
        self.assertIn("fastbar_settings", ids)
        self.assertIn("flag_1", ids)
        self.assertIn("view_cycle", ids)
        # Individual More actions stay at the stored More position, so a later pinned
        # action remains after them.
        self.assertGreater(ids.index("view_cycle"), ids.index("fastbar_settings"))

    def test_absent_more_leaves_remaining_slot_order_unchanged(self) -> None:
        presence = _presence()
        cfg = default_config()["profiles"]["desktop"]
        for aid, state in list(cfg["item_states"].items()):
            if state == "more":
                cfg["item_states"][aid] = "hidden"
        cfg["order"] = _order_with_more_then(["undo"], base=DESKTOP_DEFAULT_ORDER)
        slots = resolve_toolbar_slots(cfg, presence)
        ids = _slot_ids(slots)
        self.assertNotIn("group_more", ids)
        self.assertEqual(ids[-1], "undo")

    def test_normalize_and_defaults_do_not_rewrite_user_order_or_save_shape(self) -> None:
        raw = default_config()
        desktop = raw["profiles"]["desktop"]
        desktop["order"] = _order_with_more_then(["delete_note", "undo"], base=DESKTOP_DEFAULT_ORDER)
        mobile = raw["profiles"]["mobile"]
        mobile["order"] = _order_with_more_then(["view_cycle"], base=MOBILE_DEFAULT_ORDER)
        stored_desktop = list(desktop["order"])
        stored_mobile = list(mobile["order"])

        normalized = normalize_config(raw)
        self.assertEqual(normalized["profiles"]["desktop"]["order"][: len(stored_desktop)], stored_desktop)
        self.assertEqual(normalized["profiles"]["mobile"]["order"][: len(stored_mobile)], stored_mobile)
        self.assertGreater(
            normalized["profiles"]["desktop"]["order"].index("delete_note"),
            normalized["profiles"]["desktop"]["order"].index("group_more"),
        )
        self.assertGreater(
            normalized["profiles"]["mobile"]["order"].index("view_cycle"),
            normalized["profiles"]["mobile"]["order"].index("group_more"),
        )

        # Defaults themselves stay unchanged.
        self.assertEqual(default_config()["profiles"]["desktop"]["order"], list(DESKTOP_DEFAULT_ORDER))
        self.assertEqual(default_config()["profiles"]["mobile"]["order"], list(MOBILE_DEFAULT_ORDER))

        # Resolver still pins More last for the preserved custom order.
        presence = _presence()
        d_slots = resolve_toolbar_slots(normalized["profiles"]["desktop"], presence)
        m_slots = resolve_toolbar_slots(normalized["profiles"]["mobile"], presence)
        self.assertEqual(_slot_ids(d_slots)[-1], "group_more")
        self.assertEqual(_slot_ids(m_slots)[-1], "group_more")

    def test_resolver_does_not_mutate_input_profile(self) -> None:
        cfg = default_config()["profiles"]["desktop"]
        cfg["order"] = ["group_more", "undo", "toggle_sidebar"]
        snapshot = copy.deepcopy(cfg)
        resolve_toolbar_slots(cfg, _presence())
        self.assertEqual(cfg, snapshot)


if __name__ == "__main__":
    unittest.main()
