# -*- coding: utf-8 -*-
"""Canonical v2 configuration schema, direct meta.json inspection,
exhaustive protection classification, single revision-checked write gate,
non-destructive legacy v2.13 migration, and deterministic layout resolver.

Pure Python (stdlib only) — safe to import without aqt or PyQt6.
"""

from __future__ import annotations

import copy
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Optional, Sequence, Union

logger = logging.getLogger(__name__)

PACKAGE_ID = "kioku_fastbar"
LEGACY_PACKAGE_ID = "46611790"
SCHEMA_VERSION = 2

ProfileMode = Literal["auto", "desktop", "mobile"]
ProfileName = Literal["desktop", "mobile"]
Placement = Literal["top", "bottom"]
Density = Literal["short_labels", "compact", "full_labels"]
SizePreset = Literal["small", "medium", "large"]
GroupMode = Literal["dropdown", "individual"]
ItemState = Literal["pinned", "grouped", "more", "hidden"]
ProtectionTier = Literal["writable", "protected", "hard_protected"]
SaveMode = Literal["normal", "migration", "replace"]

VALID_PROFILE_MODES = ("auto", "desktop", "mobile")
VALID_PLACEMENTS = ("top", "bottom")
VALID_DENSITIES = ("short_labels", "compact", "full_labels")
VALID_SIZE_PRESETS = ("small", "medium", "large")
VALID_GROUP_MODES = ("dropdown", "individual")
VALID_ORDINARY_ITEM_STATES = ("pinned", "grouped", "more", "hidden")
VALID_MORE_ITEM_STATES = ("pinned", "more", "hidden")

LEGACY_KEYS = frozenset(
    {
        "sidebar_actions",
        "enable compact mode",
        "do not show by default",
        "switch to dark theme when add-on night mode is enabled",
    }
)

META_ABSENT = "ABSENT"
META_UNREADABLE = "UNREADABLE"
META_OK_DICT = "OK_DICT"

# Distinct sentinel for an absent meta.json file revision (never equal to b"" or None).
ABSENT_BYTES: object = object()

GROUP_IDS: tuple[str, ...] = (
    "group_flags",
    "group_tags",
    "group_schedule",
    "group_card",
    "group_more",
)


@dataclass(frozen=True)
class GroupSpec:
    group_id: str
    full_label: str
    short_label: str
    icon: str


@dataclass(frozen=True)
class ActionSpec:
    action_id: str
    home_group: str
    full_label: str
    short_label: str
    icon: str
    desktop_default: ItemState
    mobile_default: ItemState
    native_attr: Optional[str] = None
    sibling_attr: Optional[str] = None
    binding_kind: Literal["ordinary", "sibling", "computed"] = "ordinary"
    pr2_deferred: bool = False
    flag_index: Optional[int] = None


GROUP_SPECS: dict[str, GroupSpec] = {
    "group_flags": GroupSpec("group_flags", "Flags", "Flag", "fa.flag"),
    "group_tags": GroupSpec("group_tags", "Tags", "Tags", "fa.tags"),
    "group_schedule": GroupSpec("group_schedule", "Schedule", "Sched", "fa.calendar"),
    "group_card": GroupSpec("group_card", "Card", "Card", "fa.list"),
    "group_more": GroupSpec("group_more", "More", "More", "fa.ellipsis-h"),
}

_ACTION_SPEC_LIST: tuple[ActionSpec, ...] = (
    ActionSpec("undo", "group_more", "Undo", "Undo", "fa.undo", "pinned", "pinned", native_attr="actionUndo", binding_kind="ordinary"),
    ActionSpec("toggle_sidebar", "group_more", "Toggle Sidebar", "Side", "fa.exchange", "pinned", "hidden", native_attr="actionToggleSidebar", binding_kind="ordinary"),
    ActionSpec("toggle_suspend", "group_schedule", "Toggle Suspend", "Susp", "fa.pause-circle", "pinned", "pinned", native_attr="actionToggle_Suspend", binding_kind="ordinary"),
    ActionSpec("toggle_bury", "group_schedule", "Toggle Bury", "Bury", "fa.step-backward", "pinned", "grouped", native_attr="action_toggle_bury", binding_kind="ordinary"),
    ActionSpec("toggle_mark", "group_card", "Toggle Mark", "Mark", "fa.star", "more", "hidden", native_attr="actionToggle_Mark", binding_kind="ordinary"),
    ActionSpec("flag_1", "group_flags", "Red Flag", "Flag1", "fa.flag", "grouped", "grouped", native_attr="actionRed_Flag", binding_kind="computed", pr2_deferred=True, flag_index=1),
    ActionSpec("flag_2", "group_flags", "Orange Flag", "Flag2", "fa.flag", "grouped", "grouped", native_attr="actionOrange_Flag", binding_kind="computed", pr2_deferred=True, flag_index=2),
    ActionSpec("flag_3", "group_flags", "Green Flag", "Flag3", "fa.flag", "grouped", "grouped", native_attr="actionGreen_Flag", binding_kind="computed", pr2_deferred=True, flag_index=3),
    ActionSpec("flag_4", "group_flags", "Blue Flag", "Flag4", "fa.flag", "grouped", "grouped", native_attr="actionBlue_Flag", binding_kind="computed", pr2_deferred=True, flag_index=4),
    ActionSpec("flag_5", "group_flags", "Pink Flag", "Flag5", "fa.flag", "grouped", "grouped", native_attr="actionPink_Flag", binding_kind="computed", pr2_deferred=True, flag_index=5),
    ActionSpec("flag_6", "group_flags", "Turquoise Flag", "Flag6", "fa.flag", "grouped", "grouped", native_attr="actionTurquoise_Flag", binding_kind="computed", pr2_deferred=True, flag_index=6),
    ActionSpec("flag_7", "group_flags", "Purple Flag", "Flag7", "fa.flag", "grouped", "grouped", native_attr="actionPurple_Flag", binding_kind="computed", pr2_deferred=True, flag_index=7),
    ActionSpec("flag_clear", "group_flags", "Clear Flag", "Clear", "fa.ban", "grouped", "grouped", binding_kind="computed", pr2_deferred=True),
    ActionSpec("add_tags", "group_tags", "Add Tags", "+Tag", "fa.tag", "pinned", "grouped", native_attr="actionAdd_Tags", binding_kind="ordinary"),
    ActionSpec("remove_tags", "group_tags", "Remove Tags", "-Tag", "fa.eraser", "pinned", "grouped", native_attr="actionRemove_Tags", binding_kind="ordinary"),
    ActionSpec("clear_unused_tags", "group_tags", "Clear Unused Tags", "Clean", "fa.magic", "more", "grouped", native_attr="actionClear_Unused_Tags", binding_kind="ordinary"),
    ActionSpec("addon_extended_tag", "group_tags", "Extended Tag", "ExTag", "fa.tags", "more", "grouped", sibling_attr="ExTaDiAction", binding_kind="sibling"),
    ActionSpec("set_due_date", "group_schedule", "Set Due Date", "Due", "fa.history", "pinned", "grouped", native_attr="action_set_due_date", binding_kind="ordinary"),
    ActionSpec("reposition", "group_schedule", "Reposition", "Repos", "fa.sign-in", "pinned", "grouped", native_attr="actionReposition", binding_kind="ordinary"),
    ActionSpec("forget_reset", "group_schedule", "Forget / Reset", "Reset", "fa.refresh", "pinned", "grouped", native_attr="action_forget", binding_kind="ordinary"),
    ActionSpec("change_deck", "group_card", "Change Deck", "Deck", "fa.inbox", "pinned", "grouped", native_attr="actionChange_Deck", binding_kind="ordinary"),
    ActionSpec("change_note_type", "group_card", "Change Note Type", "Type", "fa.leanpub", "more", "grouped", native_attr="actionChangeModel", binding_kind="ordinary"),
    ActionSpec("preview", "group_card", "Preview", "Prev", "fa.eye", "pinned", "grouped", binding_kind="computed", pr2_deferred=True),
    ActionSpec("card_info", "group_card", "Card Info", "Info", "fa.info-circle", "pinned", "grouped", native_attr="action_Info", binding_kind="ordinary"),
    ActionSpec("add_note", "group_card", "Add Note", "Add", "fa.plus-square", "more", "grouped", native_attr="actionAdd", binding_kind="ordinary"),
    ActionSpec("delete_note", "group_card", "Delete Note", "Del", "fa.trash-o", "pinned", "grouped", native_attr="actionDelete", binding_kind="ordinary"),
    ActionSpec("view_cycle", "group_more", "View Cycle", "View", "fa.columns", "more", "pinned", binding_kind="computed", pr2_deferred=True),
    ActionSpec("find_and_replace", "group_more", "Find and Replace", "Repl", "fa.search", "more", "more", native_attr="actionFindReplace", binding_kind="ordinary"),
    ActionSpec("select_all", "group_more", "Select All", "All", "fa.check-square-o", "more", "more", native_attr="actionSelectAll", binding_kind="ordinary"),
    ActionSpec("clear_selection", "group_more", "Clear Selection", "None", "fa.square-o", "more", "more", binding_kind="computed", pr2_deferred=True),
    ActionSpec("addon_bettersearch", "group_more", "BetterSearch", "Srch", "fa.search-plus", "pinned", "more", sibling_attr="BeSeAction", binding_kind="sibling"),
    ActionSpec("toggle_fastbar", "group_more", "Toggle Fastbar", "Hide", "ei.remove-sign", "more", "more", binding_kind="computed"),
    ActionSpec("fastbar_settings", "group_more", "Fastbar Settings", "Prefs", "fa.cog", "more", "more", binding_kind="computed", pr2_deferred=True),
)

ACTION_SPECS: dict[str, ActionSpec] = {s.action_id: s for s in _ACTION_SPEC_LIST}
ACTION_IDS: tuple[str, ...] = tuple(s.action_id for s in _ACTION_SPEC_LIST)
ORDINARY_ACTION_IDS: tuple[str, ...] = tuple(s.action_id for s in _ACTION_SPEC_LIST if s.binding_kind == "ordinary")
SIBLING_ACTION_IDS: tuple[str, ...] = tuple(s.action_id for s in _ACTION_SPEC_LIST if s.binding_kind == "sibling")
PR1_BUILTIN_ACTION_IDS: tuple[str, ...] = tuple(
    s.action_id for s in _ACTION_SPEC_LIST if s.binding_kind != "sibling" and not s.pr2_deferred
)
PR2_DEFERRED_ACTION_IDS: tuple[str, ...] = tuple(s.action_id for s in _ACTION_SPEC_LIST if s.pr2_deferred)

DESKTOP_DEFAULT_ORDER: tuple[str, ...] = (
    "undo", "toggle_sidebar", "toggle_suspend", "toggle_bury",
    "group_flags", "change_deck", "add_tags", "remove_tags",
    "set_due_date", "reposition", "forget_reset", "preview",
    "card_info", "addon_bettersearch", "delete_note", "group_more",
    "group_tags", "group_schedule", "group_card",
    "flag_1", "flag_2", "flag_3", "flag_4", "flag_5", "flag_6", "flag_7", "flag_clear",
    "add_note", "change_note_type", "clear_unused_tags", "toggle_mark",
    "find_and_replace", "select_all", "clear_selection", "view_cycle",
    "addon_extended_tag", "toggle_fastbar", "fastbar_settings",
)

MOBILE_DEFAULT_ORDER: tuple[str, ...] = (
    "undo", "toggle_suspend", "group_flags", "group_tags",
    "group_schedule", "group_card", "view_cycle", "group_more",
    "flag_1", "flag_2", "flag_3", "flag_4", "flag_5", "flag_6", "flag_7", "flag_clear",
    "add_tags", "remove_tags", "clear_unused_tags", "addon_extended_tag",
    "set_due_date", "reposition", "forget_reset", "toggle_bury",
    "change_deck", "change_note_type", "preview", "card_info", "add_note", "delete_note",
    "find_and_replace", "select_all", "clear_selection", "addon_bettersearch",
    "toggle_fastbar", "fastbar_settings", "toggle_sidebar", "toggle_mark",
)

# 21 canonical migration targets accepting 25 legacy spellings (17 shipped v2.13 + 8 native/alias spellings).
LEGACY_ACTION_MAP: dict[str, str] = {
    "actionToggle_Fastbar": "toggle_fastbar",
    "actionToggle_Sidebar": "toggle_sidebar",
    "actionToggleSidebar": "toggle_sidebar",
    "actionAdd": "add_note",
    "action_Info": "card_info",
    "actionToggle_Mark": "toggle_mark",
    "actionToggle_Suspend": "toggle_suspend",
    "actionToggle_Bury": "toggle_bury",
    "action_toggle_bury": "toggle_bury",
    "actionChange_Deck": "change_deck",
    "actionChangeModel": "change_note_type",
    "actionAdd_Tags": "add_tags",
    "actionRemove_Tags": "remove_tags",
    "actionClear_Unused_Tags": "clear_unused_tags",
    "actionDelete": "delete_note",
    "addon_extended_tag": "addon_extended_tag",
    "addon_bettersearch": "addon_bettersearch",
    "action_reschedule_set_due_date": "set_due_date",
    "action_set_due_date": "set_due_date",
    "actionReschedule": "set_due_date",
    "actionReposition": "reposition",
    "actionUndo": "undo",
    "action_forget": "forget_reset",
    "actionSelectAll": "select_all",
    "actionFindReplace": "find_and_replace",
}


def is_exact_int(value: Any) -> bool:
    """Return True iff value is an int and not a bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def _strict_json_equal(a: Any, b: Any) -> bool:
    """Type-aware JSON equality so True != 1 and False != 0."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        return all(_strict_json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        if len(a) != len(b):
            return False
        return all(_strict_json_equal(x, y) for x, y in zip(a, b))
    return a == b


def default_profile(profile_name: ProfileName) -> dict[str, Any]:
    """Return a fresh copy of the canonical default profile dict."""
    is_mobile = profile_name == "mobile"
    order = list(MOBILE_DEFAULT_ORDER if is_mobile else DESKTOP_DEFAULT_ORDER)
    item_states = {
        spec.action_id: (spec.mobile_default if is_mobile else spec.desktop_default)
        for spec in _ACTION_SPEC_LIST
    }
    return {
        "visible_by_default": True,
        "placement": "top",
        "density": "short_labels" if is_mobile else "full_labels",
        "size_preset": "medium",
        "keyboard_auto_hide": False,
        "selection_dimming": True,
        "confirm_delete": True if is_mobile else False,
        "group_modes": {gid: "dropdown" for gid in GROUP_IDS},
        "order": order,
        "item_states": item_states,
    }


def default_config() -> dict[str, Any]:
    """Return a fresh copy of the complete canonical schema_version: 2 config."""
    return {
        "schema_version": SCHEMA_VERSION,
        "auto_update": True,
        "update_channel": "stable",
        "profile_mode": "auto",
        "profiles": {
            "desktop": default_profile("desktop"),
            "mobile": default_profile("mobile"),
        },
    }


def normalize_item_state(action_id: str, value: Any, profile_name: ProfileName) -> ItemState:
    """Validate an action's item_state, enforcing 3-state rule on group_more actions."""
    spec = ACTION_SPECS[action_id]
    fallback: ItemState = spec.mobile_default if profile_name == "mobile" else spec.desktop_default
    if not isinstance(value, str):
        return fallback
    if spec.home_group == "group_more":
        if value == "grouped":
            return "more"
        return value if value in VALID_MORE_ITEM_STATES else fallback  # type: ignore[return-value]
    return value if value in VALID_ORDINARY_ITEM_STATES else fallback  # type: ignore[return-value]


def normalize_profile(raw_profile: Any, profile_name: ProfileName) -> dict[str, Any]:
    """Normalize a single profile dict against canonical defaults without raising."""
    defaults = default_profile(profile_name)
    if not isinstance(raw_profile, dict):
        return defaults

    out: dict[str, Any] = {}
    for bool_key in ("visible_by_default", "keyboard_auto_hide", "selection_dimming", "confirm_delete"):
        val = raw_profile.get(bool_key)
        out[bool_key] = val if isinstance(val, bool) else defaults[bool_key]

    placement = raw_profile.get("placement")
    out["placement"] = placement if isinstance(placement, str) and placement in VALID_PLACEMENTS else defaults["placement"]

    density = raw_profile.get("density")
    out["density"] = density if isinstance(density, str) and density in VALID_DENSITIES else defaults["density"]

    size_preset = raw_profile.get("size_preset")
    out["size_preset"] = size_preset if isinstance(size_preset, str) and size_preset in VALID_SIZE_PRESETS else defaults["size_preset"]

    raw_gmodes = raw_profile.get("group_modes")
    group_modes: dict[str, str] = {}
    for gid in GROUP_IDS:
        val = raw_gmodes.get(gid) if isinstance(raw_gmodes, dict) else None
        group_modes[gid] = val if isinstance(val, str) and val in VALID_GROUP_MODES else "dropdown"
    if isinstance(raw_gmodes, dict):
        for k, v in raw_gmodes.items():
            if isinstance(k, str) and k not in GROUP_SPECS and isinstance(v, str):
                group_modes[k] = v
    out["group_modes"] = group_modes

    # Order: deduplicate first-occurrence wins, preserve unknown strings, append missing canonical tokens.
    raw_order = raw_profile.get("order")
    seen: set[str] = set()
    order: list[str] = []
    if isinstance(raw_order, list):
        for token in raw_order:
            if isinstance(token, str) and token not in seen:
                seen.add(token)
                order.append(token)
    for token in defaults["order"]:
        if token not in seen:
            seen.add(token)
            order.append(token)
    out["order"] = order

    raw_states = raw_profile.get("item_states")
    item_states: dict[str, str] = {}
    for aid in ACTION_IDS:
        raw_val = raw_states.get(aid) if isinstance(raw_states, dict) else None
        item_states[aid] = normalize_item_state(aid, raw_val, profile_name)
    if isinstance(raw_states, dict):
        for k, v in raw_states.items():
            if isinstance(k, str) and k not in ACTION_SPECS and isinstance(v, str):
                item_states[k] = v
    out["item_states"] = item_states
    return out


def normalize_config(raw_config: Any) -> dict[str, Any]:
    """Normalize a schema_version: 2 config dict safely without raising."""
    if not isinstance(raw_config, dict):
        return default_config()
    raw_mode = raw_config.get("profile_mode")
    profile_mode = raw_mode if isinstance(raw_mode, str) and raw_mode in VALID_PROFILE_MODES else "auto"
    raw_profiles = raw_config.get("profiles")
    desktop_raw = raw_profiles.get("desktop") if isinstance(raw_profiles, dict) else None
    mobile_raw = raw_profiles.get("mobile") if isinstance(raw_profiles, dict) else None
    return {
        "schema_version": SCHEMA_VERSION,
        "auto_update": raw_config.get("auto_update", True) is True,
        "update_channel": "nightly" if raw_config.get("update_channel") in ("nightly", "dev") else "stable",
        "profile_mode": profile_mode,
        "profiles": {
            "desktop": normalize_profile(desktop_raw, "desktop"),
            "mobile": normalize_profile(mobile_raw, "mobile"),
        },
    }


@dataclass(frozen=True)
class MetaRevision:
    """Immutable snapshot of a package's meta.json bytes and existence state.

    Kept in memory only; ``__repr__`` deliberately omits raw file contents so
    metadata is never dumped to logs.
    """

    addon_id: str
    meta_path: str
    state: Literal["ABSENT", "UNREADABLE", "OK_DICT"]
    raw_bytes: Any  # bytes for OK_DICT, ABSENT_BYTES sentinel for ABSENT, None for UNREADABLE

    def __repr__(self) -> str:
        byte_len = len(self.raw_bytes) if isinstance(self.raw_bytes, (bytes, bytearray)) else self.state
        return f"MetaRevision(addon_id={self.addon_id!r}, state={self.state!r}, size={byte_len!r})"


@dataclass(frozen=True)
class MetaInspection:
    revision: MetaRevision
    meta_dict: Optional[dict[str, Any]] = None
    has_config_key: bool = False
    raw_config: Any = None
    error: Optional[str] = None

    @property
    def state(self) -> str:
        return self.revision.state


def meta_path_for(addon_manager: Any, addon_id: str) -> str:
    """Resolve ``<addonsFolder(addon_id)>/meta.json`` matching Anki's layout."""
    folder = addon_manager.addonsFolder(addon_id)
    return os.path.join(str(folder), "meta.json")


def inspect_meta_file(meta_path: str, *, addon_id: str = "") -> MetaInspection:
    """Read and inspect ``meta.json`` directly without Anki's getConfig/addonMeta.

    Distinguishes:
    - ``ABSENT``: ``FileNotFoundError``.
    - ``UNREADABLE``: OSError, UnicodeDecodeError, JSONDecodeError, or non-dict JSON root.
    - ``OK_DICT``: Parsed JSON object dict, retaining exact file bytes and raw ``config``.
    """
    try:
        with open(meta_path, "rb") as fh:
            raw_bytes = fh.read()
    except FileNotFoundError:
        rev = MetaRevision(addon_id=addon_id, meta_path=meta_path, state=META_ABSENT, raw_bytes=ABSENT_BYTES)
        return MetaInspection(revision=rev)
    except OSError as exc:
        rev = MetaRevision(addon_id=addon_id, meta_path=meta_path, state=META_UNREADABLE, raw_bytes=None)
        return MetaInspection(revision=rev, error=f"OSError: {exc}")

    try:
        text = raw_bytes.decode("utf-8")
        parsed = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        rev = MetaRevision(addon_id=addon_id, meta_path=meta_path, state=META_UNREADABLE, raw_bytes=None)
        return MetaInspection(revision=rev, error=f"{type(exc).__name__}: {exc}")

    if not isinstance(parsed, dict):
        rev = MetaRevision(addon_id=addon_id, meta_path=meta_path, state=META_UNREADABLE, raw_bytes=None)
        return MetaInspection(revision=rev, error="non_dict_root")

    has_config = "config" in parsed
    raw_config = parsed.get("config") if has_config else None
    rev = MetaRevision(addon_id=addon_id, meta_path=meta_path, state=META_OK_DICT, raw_bytes=raw_bytes)
    return MetaInspection(
        revision=rev,
        meta_dict=parsed,
        has_config_key=has_config,
        raw_config=raw_config,
    )


def _has_legacy_key(raw_config: dict[str, Any]) -> bool:
    return any(key in raw_config for key in LEGACY_KEYS)


def _is_eligible_legacy_config(raw_config: Any) -> bool:
    if not isinstance(raw_config, dict) or not _has_legacy_key(raw_config):
        return False
    if "schema_version" not in raw_config:
        return True
    sv = raw_config["schema_version"]
    return is_exact_int(sv) and sv < SCHEMA_VERSION


def migrate_legacy_config(raw_legacy: dict[str, Any]) -> dict[str, Any]:
    """Translate a legacy Fastbar v2.13 dict into a full v2 config.

    Applies legacy preferences strictly to ``profiles.desktop``;
    ``profiles.mobile`` always starts at clean v2 defaults.
    """
    result = default_config()
    desktop = result["profiles"]["desktop"]

    if "do not show by default" in raw_legacy and isinstance(raw_legacy["do not show by default"], bool):
        desktop["visible_by_default"] = not raw_legacy["do not show by default"]
    if "enable compact mode" in raw_legacy and isinstance(raw_legacy["enable compact mode"], bool):
        desktop["density"] = "compact" if raw_legacy["enable compact mode"] else "full_labels"
    # "switch to dark theme when add-on night mode is enabled" is deprecated & ignored.

    if "sidebar_actions" not in raw_legacy:
        # Absent sidebar_actions: retain clean fresh-install Desktop order & item_states.
        return result

    raw_actions = raw_legacy["sidebar_actions"]
    if not isinstance(raw_actions, list):
        logger.warning("Kioku Fastbar migration: malformed sidebar_actions (not a list); retaining Desktop defaults.")
        return result

    pinned_order: list[str] = []
    seen_pinned: set[str] = set()
    for entry in raw_actions:
        if not isinstance(entry, (list, tuple)) or len(entry) == 0:
            continue
        legacy_name = entry[0]
        if not isinstance(legacy_name, str):
            continue
        canonical = LEGACY_ACTION_MAP.get(legacy_name)
        if canonical is None:
            logger.warning("Kioku Fastbar migration: skipping unknown legacy action %r.", legacy_name)
            continue
        if canonical not in seen_pinned:
            seen_pinned.add(canonical)
            pinned_order.append(canonical)

    new_order: list[str] = list(pinned_order)
    order_seen = set(new_order)
    for token in DESKTOP_DEFAULT_ORDER:
        if token not in order_seen:
            order_seen.add(token)
            new_order.append(token)
    desktop["order"] = new_order

    new_states: dict[str, str] = {}
    for spec in _ACTION_SPEC_LIST:
        if spec.action_id in seen_pinned:
            new_states[spec.action_id] = "pinned"
        elif spec.home_group == "group_flags":
            new_states[spec.action_id] = "grouped"
        else:
            new_states[spec.action_id] = "more"
    desktop["item_states"] = new_states
    return result


@dataclass(frozen=True)
class ConfigClassification:
    tier: ProtectionTier
    reason: str
    config: dict[str, Any]
    revision: MetaRevision
    migration_pending: bool = False
    source_revision: Optional[MetaRevision] = None
    warning: Optional[str] = None


def classify_config_state(
    active_addon_id: str,
    inspection: MetaInspection,
    legacy_inspection: Optional[MetaInspection] = None,
) -> ConfigClassification:
    """Apply mutually exclusive Rules 0–5 strictly in order (read-only)."""
    rev = inspection.revision

    # Rule 0: Unreadable metadata
    if inspection.state == META_UNREADABLE:
        msg = f"Unreadable meta.json ({inspection.error or 'unreadable'}); running read-only with in-memory defaults."
        return ConfigClassification(
            tier="hard_protected",
            reason="unreadable_meta",
            config=default_config(),
            revision=rev,
            warning=msg,
        )

    # Rule 1: Legacy installation directory
    if active_addon_id == LEGACY_PACKAGE_ID:
        if inspection.state == META_OK_DICT and inspection.has_config_key:
            rc = inspection.raw_config
            if isinstance(rc, dict) and rc:
                if "schema_version" in rc and is_exact_int(rc["schema_version"]) and rc["schema_version"] == SCHEMA_VERSION:
                    cfg = normalize_config(rc)
                elif _is_eligible_legacy_config(rc):
                    cfg = migrate_legacy_config(rc)
                else:
                    cfg = normalize_config(rc) if (isinstance(rc.get("schema_version"), int) and not isinstance(rc.get("schema_version"), bool) and rc["schema_version"] > SCHEMA_VERSION) else default_config()
            else:
                cfg = default_config()
        else:
            cfg = default_config()
        return ConfigClassification(
            tier="hard_protected",
            reason="legacy_package_id",
            config=cfg,
            revision=rev,
            warning="Running under legacy package folder 46611790; persistent saves require installing under kioku_fastbar.",
        )

    # Rule 2: Genuinely absent or empty active config
    is_absent_or_empty = (
        inspection.state == META_ABSENT
        or not inspection.has_config_key
        or (isinstance(inspection.raw_config, dict) and len(inspection.raw_config) == 0)
    )
    if is_absent_or_empty:
        if (
            legacy_inspection is not None
            and legacy_inspection.state == META_OK_DICT
            and legacy_inspection.has_config_key
            and _is_eligible_legacy_config(legacy_inspection.raw_config)
        ):
            migrated = migrate_legacy_config(legacy_inspection.raw_config)
            return ConfigClassification(
                tier="writable",
                reason="migrated_from_46611790",
                config=migrated,
                revision=rev,
                migration_pending=True,
                source_revision=legacy_inspection.revision,
            )
        return ConfigClassification(
            tier="writable",
            reason="defaults",
            config=default_config(),
            revision=rev,
        )

    raw_config = inspection.raw_config

    # Rule 3: Non-dict active raw_config (including explicit JSON null, list, string, int, bool, float)
    if not isinstance(raw_config, dict):
        return ConfigClassification(
            tier="protected",
            reason="unrecognized_config",
            config=default_config(),
            revision=rev,
            warning="Active config is not a JSON object; running read-only with in-memory defaults.",
        )

    # Rule 4: Non-empty dict WITH "schema_version"
    if "schema_version" in raw_config:
        sv = raw_config["schema_version"]
        # 4a: Malformed schema_version
        if not is_exact_int(sv):
            return ConfigClassification(
                tier="protected",
                reason="malformed_schema_version",
                config=default_config(),
                revision=rev,
                warning="Malformed schema_version; running read-only with in-memory defaults.",
            )
        # 4b: Current schema
        if sv == SCHEMA_VERSION:
            return ConfigClassification(
                tier="writable",
                reason="v2",
                config=normalize_config(raw_config),
                revision=rev,
            )
        # 4c: Future schema
        if sv > SCHEMA_VERSION:
            return ConfigClassification(
                tier="protected",
                reason="future_schema",
                config=normalize_config(raw_config),
                revision=rev,
                warning=f"Future schema_version {sv}; running read-only with compatible fields.",
            )
        # 4d: Older integer schema WITH recognized legacy key
        if _has_legacy_key(raw_config):
            return ConfigClassification(
                tier="writable",
                reason="migrated_in_place",
                config=migrate_legacy_config(raw_config),
                revision=rev,
                migration_pending=True,
                source_revision=rev,
            )
        # 4e: Older integer schema WITHOUT recognized legacy key
        return ConfigClassification(
            tier="protected",
            reason="unsupported_older_schema",
            config=default_config(),
            revision=rev,
            warning=f"Unsupported older schema_version {sv}; running read-only with in-memory defaults.",
        )

    # Rule 5: Non-empty dict WITHOUT "schema_version"
    if _has_legacy_key(raw_config):
        # 5a: Contains at least one legacy key
        return ConfigClassification(
            tier="writable",
            reason="migrated_in_place",
            config=migrate_legacy_config(raw_config),
            revision=rev,
            migration_pending=True,
            source_revision=rev,
        )
    # 5b: Contains NO recognized legacy key
    return ConfigClassification(
        tier="protected",
        reason="unrecognized_config",
        config=default_config(),
        revision=rev,
        warning="Unrecognized configuration shape; running read-only with in-memory defaults.",
    )


class ReplaceConfirmation:
    """Single-use confirmation token authorizing replacement of one protected revision.

    A bare bool cannot authorize ``mode="replace"``. The token is bound to the
    exact ``(addon_id, expected_revision)`` shown to the user and consumed on
    the first attempt regardless of outcome.
    """

    def __init__(self, *, addon_id: str, expected: MetaRevision, approved: bool) -> None:
        self._addon_id = addon_id
        self._expected = expected
        self._approved = approved is True
        self._consumed = False

    @property
    def consumed(self) -> bool:
        return self._consumed

    @property
    def addon_id(self) -> str:
        return self._addon_id

    @property
    def expected(self) -> MetaRevision:
        return self._expected

    def consume(self) -> bool:
        if self._consumed:
            return False
        self._consumed = True
        return self._approved


@dataclass(frozen=True)
class SaveResult:
    saved: bool
    blocked: bool
    conflict: bool = False
    reason: str = ""
    message: str = ""
    new_revision: Optional[MetaRevision] = None
    saved_config: Optional[dict[str, Any]] = None


def _revisions_equal(a: MetaRevision, b: MetaRevision) -> bool:
    if a.addon_id != b.addon_id or a.meta_path != b.meta_path or a.state != b.state:
        return False
    if a.state == META_ABSENT:
        return a.raw_bytes is ABSENT_BYTES and b.raw_bytes is ABSENT_BYTES
    if a.state == META_UNREADABLE:
        return True
    return a.raw_bytes == b.raw_bytes


def _needs_legacy_probe(inspection: MetaInspection, active_addon_id: str) -> bool:
    if active_addon_id == LEGACY_PACKAGE_ID or inspection.state == META_UNREADABLE:
        return False
    return (
        inspection.state == META_ABSENT
        or not inspection.has_config_key
        or (isinstance(inspection.raw_config, dict) and len(inspection.raw_config) == 0)
    )


def _is_external_legacy_source(source: MetaRevision, dest: MetaRevision) -> bool:
    return source.addon_id == LEGACY_PACKAGE_ID and source.meta_path != dest.meta_path


def save_config(
    addon_manager: Any,
    active_addon_id: str,
    new_config: Any,
    *,
    expected: MetaRevision,
    mode: SaveMode = "normal",
    source: Optional[MetaRevision] = None,
    confirmation: Optional[ReplaceConfirmation] = None,
    resolve_addon_id: Optional[Callable[[], str]] = None,
) -> SaveResult:
    """Single centralized gate owning the sole ``addon_manager.writeConfig`` call."""
    # Consume any supplied ReplaceConfirmation immediately so it can never be reused.
    replace_approved = False
    replace_matches_target = False
    if isinstance(confirmation, ReplaceConfirmation):
        replace_matches_target = (
            confirmation.addon_id == active_addon_id
            and isinstance(expected, MetaRevision)
            and _revisions_equal(confirmation.expected, expected)
        )
        replace_approved = confirmation.consume()

    if mode not in ("normal", "migration", "replace"):
        return SaveResult(saved=False, blocked=True, reason="invalid_mode", message=f"Unknown save mode: {mode!r}")

    if not isinstance(expected, MetaRevision):
        return SaveResult(saved=False, blocked=True, reason="missing_expected_revision", message="Missing expected meta.json revision.")

    if active_addon_id == LEGACY_PACKAGE_ID or expected.addon_id == LEGACY_PACKAGE_ID:
        return SaveResult(
            saved=False,
            blocked=True,
            reason="legacy_package_id",
            message="Writing to legacy package folder 46611790 is strictly forbidden.",
        )

    if expected.state == META_UNREADABLE:
        return SaveResult(
            saved=False,
            blocked=True,
            reason="unreadable_meta",
            message="Unreadable meta.json never authorizes a write.",
        )

    if mode == "replace":
        if not isinstance(confirmation, ReplaceConfirmation):
            return SaveResult(
                saved=False,
                blocked=True,
                reason="missing_confirmation",
                message="Protected replacement requires a single-use ReplaceConfirmation.",
            )
        if not replace_approved:
            return SaveResult(
                saved=False,
                blocked=True,
                reason="confirmation_denied_or_consumed",
                message="Replacement confirmation was canceled or already used.",
            )
        if not replace_matches_target:
            return SaveResult(
                saved=False,
                blocked=True,
                conflict=True,
                reason="confirmation_mismatch",
                message="Replacement confirmation does not match the inspected package or revision.",
            )

    if mode == "migration" and not isinstance(source, MetaRevision):
        return SaveResult(
            saved=False,
            blocked=True,
            reason="missing_source_revision",
            message="Migration writes require the originating source MetaRevision.",
        )

    # Normalize candidate before final checks.
    normalized = normalize_config(new_config)
    if mode == "replace" and not _strict_json_equal(normalized, default_config()):
        return SaveResult(
            saved=False,
            blocked=True,
            reason="replace_requires_clean_defaults",
            message="Protected replacement only accepts clean v2 defaults.",
        )

    # Re-resolve active package identity immediately before final checks.
    try:
        live_addon_id = resolve_addon_id() if resolve_addon_id is not None else active_addon_id
    except Exception as exc:
        return SaveResult(
            saved=False,
            blocked=True,
            conflict=True,
            reason="package_resolution_failed",
            message=f"Failed to re-resolve active package identity: {exc}",
        )

    if live_addon_id != active_addon_id or live_addon_id != expected.addon_id:
        return SaveResult(
            saved=False,
            blocked=True,
            conflict=True,
            reason="package_switched",
            message="Active package identity changed since config was inspected.",
        )

    if live_addon_id == LEGACY_PACKAGE_ID:
        return SaveResult(
            saved=False,
            blocked=True,
            reason="legacy_package_id",
            message="Writing to legacy package folder 46611790 is strictly forbidden.",
        )

    # Re-read contributing legacy source FIRST.
    live_source_inspection: Optional[MetaInspection] = None
    if source is not None:
        if not isinstance(source, MetaRevision):
            return SaveResult(
                saved=False,
                blocked=True,
                reason="invalid_source_revision",
                message="Invalid legacy source revision.",
            )
        live_source_inspection = inspect_meta_file(source.meta_path, addon_id=source.addon_id)
        if not _revisions_equal(live_source_inspection.revision, source):
            return SaveResult(
                saved=False,
                blocked=True,
                conflict=True,
                reason="source_revision_conflict",
                message="Legacy source meta.json changed since the draft was loaded. Reload before saving.",
            )

    # Re-read destination LAST.
    live_dest_path = meta_path_for(addon_manager, live_addon_id)
    if live_dest_path != expected.meta_path:
        return SaveResult(
            saved=False,
            blocked=True,
            conflict=True,
            reason="destination_path_changed",
            message="Active meta.json path changed since inspection.",
        )
    live_dest_inspection = inspect_meta_file(live_dest_path, addon_id=live_addon_id)

    if not _revisions_equal(live_dest_inspection.revision, expected):
        live_cls = classify_config_state(
            live_addon_id,
            live_dest_inspection,
            live_source_inspection if (source is not None and _is_external_legacy_source(source, expected)) else None,
        )
        return SaveResult(
            saved=False,
            blocked=True,
            conflict=True,
            reason=live_cls.reason,
            message=f"meta.json changed on disk before write (live state: {live_cls.reason}). Reload and review.",
        )

    live_external_source = (
        live_source_inspection
        if (source is not None and live_source_inspection is not None and _is_external_legacy_source(source, expected))
        else None
    )
    live_cls = classify_config_state(live_addon_id, live_dest_inspection, live_external_source)

    # Mode-specific authorization immediately before single writeConfig call.
    if mode == "normal":
        if live_cls.tier != "writable":
            return SaveResult(
                saved=False,
                blocked=True,
                reason=live_cls.reason,
                message=f"Cannot save to {live_cls.tier} config ({live_cls.reason}).",
            )
        if live_cls.migration_pending:
            if source is None:
                return SaveResult(
                    saved=False,
                    blocked=True,
                    conflict=True,
                    reason="unconfirmed_migration_source",
                    message="Draft lacks original source revision for pending migration. Reload before saving.",
                )
            if live_cls.source_revision is None or not _revisions_equal(live_cls.source_revision, source):
                return SaveResult(
                    saved=False,
                    blocked=True,
                    conflict=True,
                    reason="source_revision_conflict",
                    message="Migration source no longer matches original snapshot.",
                )
        elif source is not None and not _is_external_legacy_source(source, expected):
            # In-place source was supplied but live state is no longer that migration.
            if not _revisions_equal(source, expected):
                return SaveResult(
                    saved=False,
                    blocked=True,
                    conflict=True,
                    reason="source_revision_conflict",
                    message="Source revision does not match destination.",
                )

    elif mode == "migration":
        if not live_cls.migration_pending:
            return SaveResult(
                saved=False,
                blocked=True,
                conflict=True,
                reason=live_cls.reason,
                message=f"Destination is no longer eligible for migration ({live_cls.reason}).",
            )
        if live_cls.source_revision is None or source is None or not _revisions_equal(live_cls.source_revision, source):
            return SaveResult(
                saved=False,
                blocked=True,
                conflict=True,
                reason="source_revision_conflict",
                message="Migration source no longer matches original snapshot.",
            )

    elif mode == "replace":
        if live_cls.tier != "protected" or live_dest_inspection.state != META_OK_DICT:
            return SaveResult(
                saved=False,
                blocked=True,
                conflict=True,
                reason=live_cls.reason,
                message=f"Protected replacement denied for live state ({live_cls.reason}).",
            )

    # Single authorized writeConfig call (no yields, prompts, or callbacks between check and call).
    try:
        addon_manager.writeConfig(live_addon_id, copy.deepcopy(normalized))
    except OSError as exc:
        logger.warning("Kioku Fastbar: writeConfig failed with OSError: %s", exc)
        return SaveResult(
            saved=False,
            blocked=False,
            reason="write_oserror",
            message=f"Failed to write configuration: {exc}",
        )

    # Re-inspect after write to verify persisted payload and capture next expected revision.
    after = inspect_meta_file(live_dest_path, addon_id=live_addon_id)
    if (
        after.state != META_OK_DICT
        or not after.has_config_key
        or not _strict_json_equal(after.raw_config, normalized)
    ):
        return SaveResult(
            saved=False,
            blocked=True,
            conflict=True,
            reason="post_write_verification_failed",
            message="Written meta.json could not be verified against the saved payload. Reload and review.",
        )

    return SaveResult(
        saved=True,
        blocked=False,
        reason="saved",
        message="Configuration saved.",
        new_revision=after.revision,
        saved_config=copy.deepcopy(normalized),
    )


def inspect_current_state(addon_manager: Any, active_addon_id: str) -> ConfigClassification:
    """Read-only inspection and classification (never triggers migration writes)."""
    dest_path = meta_path_for(addon_manager, active_addon_id)
    dest_inspection = inspect_meta_file(dest_path, addon_id=active_addon_id)
    legacy_inspection: Optional[MetaInspection] = None
    if _needs_legacy_probe(dest_inspection, active_addon_id):
        legacy_path = meta_path_for(addon_manager, LEGACY_PACKAGE_ID)
        legacy_inspection = inspect_meta_file(legacy_path, addon_id=LEGACY_PACKAGE_ID)
    return classify_config_state(active_addon_id, dest_inspection, legacy_inspection)


@dataclass(frozen=True)
class StartupConfigResult:
    classification: ConfigClassification
    migration_result: Optional[SaveResult] = None

    @property
    def config(self) -> dict[str, Any]:
        return self.classification.config

    @property
    def tier(self) -> ProtectionTier:
        return self.classification.tier

    @property
    def reason(self) -> str:
        return self.classification.reason


def load_startup_config(
    addon_manager: Any,
    active_addon_id: str,
    *,
    resolve_addon_id: Optional[Callable[[], str]] = None,
) -> StartupConfigResult:
    """Load config on add-on startup.

    This is the ONLY path that initiates automatic migration writes.
    """
    cls = inspect_current_state(addon_manager, active_addon_id)
    if cls.warning:
        logger.warning("Kioku Fastbar: %s", cls.warning)
    if not cls.migration_pending:
        return StartupConfigResult(classification=cls)

    res = save_config(
        addon_manager,
        active_addon_id,
        cls.config,
        expected=cls.revision,
        mode="migration",
        source=cls.source_revision,
        resolve_addon_id=resolve_addon_id,
    )
    if res.saved and res.new_revision is not None:
        updated = ConfigClassification(
            tier="writable",
            reason=cls.reason,
            config=res.saved_config if res.saved_config is not None else cls.config,
            revision=res.new_revision,
            migration_pending=False,
            source_revision=None,
        )
        return StartupConfigResult(classification=updated, migration_result=res)

    if res.conflict:
        # Discard stale candidate; derive safe in-memory state from current disk inspection with ZERO writes.
        logger.warning("Kioku Fastbar: startup migration aborted due to conflict (%s).", res.reason)
        fresh = inspect_current_state(addon_manager, active_addon_id)
        safe_cfg = default_config() if fresh.migration_pending else fresh.config
        safe_cls = ConfigClassification(
            tier=fresh.tier,
            reason=res.reason,
            config=safe_cfg,
            revision=fresh.revision,
            migration_pending=False,
            warning=res.message,
        )
        return StartupConfigResult(classification=safe_cls, migration_result=res)

    # Writer OSError: keep migrated result in memory only; reinspect before future persistence.
    logger.warning("Kioku Fastbar: startup migration write failed (%s); keeping in memory.", res.reason)
    return StartupConfigResult(classification=cls, migration_result=res)


def parse_and_save_json_config(
    addon_manager: Any,
    active_addon_id: str,
    raw_text: str,
    *,
    expected: MetaRevision,
    source: Optional[MetaRevision] = None,
    resolve_addon_id: Optional[Callable[[], str]] = None,
) -> SaveResult:
    """Validate raw JSON text from PR 1–2 Guarded JSON Config Dialog and save."""
    try:
        parsed = json.loads(raw_text)
    except (TypeError, json.JSONDecodeError) as exc:
        return SaveResult(
            saved=False,
            blocked=True,
            reason="invalid_json",
            message=f"Invalid JSON syntax: {exc}",
        )
    if not isinstance(parsed, dict):
        return SaveResult(
            saved=False,
            blocked=True,
            reason="non_dict_json",
            message="Configuration JSON must be an object ({ ... }).",
        )
    return save_config(
        addon_manager,
        active_addon_id,
        parsed,
        expected=expected,
        mode="normal",
        source=source,
        resolve_addon_id=resolve_addon_id,
    )


@dataclass(frozen=True)
class ButtonSlot:
    action_id: str


@dataclass(frozen=True)
class GroupDropdownSlot:
    group_id: str
    member_ids: tuple[str, ...]


ToolbarSlot = Union[ButtonSlot, GroupDropdownSlot]


def resolve_toolbar_slots(
    profile_config: dict[str, Any],
    presence_map: dict[str, bool],
    *,
    fallback_action_id: str = "toggle_fastbar",
) -> list[ToolbarSlot]:
    """Deterministic single-pass presence-only toolbar slot resolver.

    Disabled runtime state NEVER suppresses slot emission.
    Empty groups disappear. All-hidden layouts emit a fallback recovery button.
    When the More dropdown is present, it is always the last/rightmost slot,
    even if stored order places pinned actions or other groups after it.
    Stored profile order is never rewritten.
    """
    raw_order = profile_config.get("order")
    seen_tokens: set[str] = set()
    order: list[str] = []
    if isinstance(raw_order, list):
        for tok in raw_order:
            if isinstance(tok, str) and tok not in seen_tokens:
                seen_tokens.add(tok)
                order.append(tok)
    for tok in DESKTOP_DEFAULT_ORDER:
        if tok not in seen_tokens:
            seen_tokens.add(tok)
            order.append(tok)

    raw_states = profile_config.get("item_states") if isinstance(profile_config.get("item_states"), dict) else {}
    item_states: dict[str, str] = {}
    for aid, spec in ACTION_SPECS.items():
        val = raw_states.get(aid)
        if not isinstance(val, str):
            val = spec.desktop_default
        if spec.home_group == "group_more" and val == "grouped":
            val = "more"
        item_states[aid] = val

    raw_gmodes = profile_config.get("group_modes") if isinstance(profile_config.get("group_modes"), dict) else {}
    order_index = {tok: idx for idx, tok in enumerate(order)}
    registry_index = {aid: idx for idx, aid in enumerate(ACTION_IDS)}

    slots: list[ToolbarSlot] = []
    more_dropdown = None
    emitted_actions: set[str] = set()
    emitted_groups: set[str] = set()

    for token in order:
        if token in ACTION_SPECS:
            if (
                presence_map.get(token, False) is True
                and item_states.get(token) == "pinned"
                and token not in emitted_actions
            ):
                slots.append(ButtonSlot(action_id=token))
                emitted_actions.add(token)
        elif token in GROUP_SPECS:
            if token in emitted_groups:
                continue
            emitted_groups.add(token)
            collected: list[str] = []
            for aid, spec in ACTION_SPECS.items():
                if aid in emitted_actions or presence_map.get(aid, False) is not True:
                    continue
                st = item_states.get(aid)
                if token == "group_more":
                    if st == "more" or (spec.home_group == "group_more" and st == "grouped"):
                        collected.append(aid)
                else:
                    if spec.home_group == token and st == "grouped":
                        collected.append(aid)
            if not collected:
                continue
            collected.sort(key=lambda aid: (order_index.get(aid, len(order)), registry_index[aid]))
            mode = raw_gmodes.get(token, "dropdown")
            if mode == "individual":
                for aid in collected:
                    slots.append(ButtonSlot(action_id=aid))
                    emitted_actions.add(aid)
            else:
                dropdown = GroupDropdownSlot(group_id=token, member_ids=tuple(collected))
                if token == "group_more":
                    more_dropdown = dropdown
                else:
                    slots.append(dropdown)
                emitted_actions.update(collected)

    if more_dropdown is not None:
        slots.append(more_dropdown)
    if not slots and presence_map.get(fallback_action_id, False) is True:
        slots.append(ButtonSlot(action_id=fallback_action_id))
    return slots


# PR 2 Mobile 8-slot density & width-budget constants (baseline 1.0x font scale).
SHORT_LABELS_ICON_PT = 20
SHORT_LABELS_MAX_HEIGHT_PT = 48
SHORT_LABELS_MAX_PAD_X_PT = 2
SHORT_LABELS_MAX_TOOLBAR_MARGINS_H_PT = 4
SHORT_LABELS_SPACING_PT = 0
MOBILE_TARGET_WIDTHS_PT: tuple[int, ...] = (375, 390, 430)
MOBILE_DEFAULT_MAX_SLOT_WIDTH_375_PT = 46


def estimate_slot_width_pt(slot: ToolbarSlot, density: str) -> int:
    """Conservative pure-Python logical width estimate for a toolbar slot."""
    if density == "compact":
        return 34
    if density == "short_labels":
        if isinstance(slot, ButtonSlot):
            label = ACTION_SPECS[slot.action_id].short_label
        else:
            label = GROUP_SPECS[slot.group_id].short_label
        # 20pt icon + ~6.2pt/char baseline caption + 4pt total padding (<= 2pt/side)
        text_w = int(round(len(label) * 6.2))
        return max(SHORT_LABELS_ICON_PT + 4, text_w + 2 * SHORT_LABELS_MAX_PAD_X_PT + 10)
    # full_labels
    if isinstance(slot, ButtonSlot):
        label = ACTION_SPECS[slot.action_id].full_label
    else:
        label = GROUP_SPECS[slot.group_id].full_label
    return max(48, len(label) * 7 + 20)


def estimate_toolbar_width_pt(slots: Sequence[ToolbarSlot], density: str) -> int:
    """Estimate total horizontal toolbar width including margins and spacing."""
    margins = SHORT_LABELS_MAX_TOOLBAR_MARGINS_H_PT if density == "short_labels" else 8
    spacing = SHORT_LABELS_SPACING_PT if density == "short_labels" else 0
    if not slots:
        return margins
    return margins + sum(estimate_slot_width_pt(s, density) for s in slots) + spacing * (len(slots) - 1)


def mobile_default_fits_widths(
    slots: Sequence[ToolbarSlot],
    *,
    density: str = "short_labels",
    widths: Sequence[int] = MOBILE_TARGET_WIDTHS_PT,
) -> dict[int, bool]:
    """Return mapping of logical viewport width -> whether slots fit without overflow."""
    est = estimate_toolbar_width_pt(slots, density)
    return {w: est <= w for w in widths}


# PR 3 pure-Python settings state mutation helpers (100% headless-testable).


def _require_profile_name(profile_name: str) -> ProfileName:
    if profile_name not in ("desktop", "mobile"):
        raise ValueError(f"Unknown profile name: {profile_name!r}")
    return profile_name  # type: ignore[return-value]


def set_profile_mode(config: dict[str, Any], profile_mode: str) -> dict[str, Any]:
    """Return updated config copy with validated global profile_mode."""
    if profile_mode not in VALID_PROFILE_MODES:
        raise ValueError(f"Invalid profile_mode: {profile_mode!r}")
    out = normalize_config(config)
    out["profile_mode"] = profile_mode
    return out


def set_profile_option(
    config: dict[str, Any],
    profile_name: str,
    key: str,
    value: Any,
) -> dict[str, Any]:
    """Return updated config copy with a single validated profile scalar option."""
    pname = _require_profile_name(profile_name)
    out = normalize_config(config)
    prof = out["profiles"][pname]
    if key in ("visible_by_default", "keyboard_auto_hide", "selection_dimming", "confirm_delete"):
        if not isinstance(value, bool):
            raise ValueError(f"Option {key!r} requires bool, got {type(value).__name__}")
        prof[key] = value
    elif key == "placement":
        if value not in VALID_PLACEMENTS:
            raise ValueError(f"Invalid placement: {value!r}")
        prof[key] = value
    elif key == "density":
        if value not in VALID_DENSITIES:
            raise ValueError(f"Invalid density: {value!r}")
        prof[key] = value
    elif key == "size_preset":
        if value not in VALID_SIZE_PRESETS:
            raise ValueError(f"Invalid size_preset: {value!r}")
        prof[key] = value
    else:
        raise ValueError(f"Unknown profile option: {key!r}")
    return out


def allowed_item_states(action_id: str) -> tuple[str, ...]:
    """Return 4 states for ordinary home groups and 3 states for group_more."""
    spec = ACTION_SPECS[action_id]
    if spec.home_group == "group_more":
        return VALID_MORE_ITEM_STATES
    return VALID_ORDINARY_ITEM_STATES


def set_item_state(
    config: dict[str, Any],
    profile_name: str,
    action_id: str,
    new_state: str,
) -> dict[str, Any]:
    """Return updated config copy setting an action's item_state with 3/4-state enforcement."""
    pname = _require_profile_name(profile_name)
    if action_id not in ACTION_SPECS:
        raise ValueError(f"Unknown action_id: {action_id!r}")
    allowed = allowed_item_states(action_id)
    if new_state == "grouped" and ACTION_SPECS[action_id].home_group == "group_more":
        normalized_state = "more"
    elif new_state in allowed:
        normalized_state = new_state
    else:
        raise ValueError(f"Invalid state {new_state!r} for action {action_id!r} (allowed: {allowed})")
    out = normalize_config(config)
    out["profiles"][pname]["item_states"][action_id] = normalized_state
    return out


def move_order_item(
    config: dict[str, Any],
    profile_name: str,
    token: str,
    direction: Literal["up", "down"],
) -> dict[str, Any]:
    """Move a group anchor or action token one step up/down in order (safe at bounds)."""
    pname = _require_profile_name(profile_name)
    if direction not in ("up", "down"):
        raise ValueError(f"Invalid direction: {direction!r}")
    out = normalize_config(config)
    order: list[str] = out["profiles"][pname]["order"]
    if token not in order:
        return out
    idx = order.index(token)
    target = idx - 1 if direction == "up" else idx + 1
    if 0 <= target < len(order):
        order[idx], order[target] = order[target], order[idx]
    return out


def set_group_mode(
    config: dict[str, Any],
    profile_name: str,
    group_id: str,
    mode: str,
) -> dict[str, Any]:
    """Return updated config copy setting a group's dropdown/individual mode."""
    pname = _require_profile_name(profile_name)
    if group_id not in GROUP_SPECS:
        raise ValueError(f"Unknown group_id: {group_id!r}")
    if mode not in VALID_GROUP_MODES:
        raise ValueError(f"Invalid group mode: {mode!r}")
    out = normalize_config(config)
    out["profiles"][pname]["group_modes"][group_id] = mode
    return out


def copy_desktop_to_mobile(config: dict[str, Any]) -> dict[str, Any]:
    """Return updated config copy with Desktop profile copied onto Mobile."""
    out = normalize_config(config)
    out["profiles"]["mobile"] = copy.deepcopy(out["profiles"]["desktop"])
    return out


def reset_profile_to_defaults(config: dict[str, Any], profile_name: str) -> dict[str, Any]:
    """Return updated config copy resetting only the specified profile to defaults."""
    pname = _require_profile_name(profile_name)
    out = normalize_config(config)
    out["profiles"][pname] = default_profile(pname)
    return out


def estimate_mobile_layout_width(
    config: dict[str, Any],
    presence_map: Optional[dict[str, bool]] = None,
) -> int:
    """Estimate mobile toolbar logical width from current draft config."""
    norm = normalize_config(config)
    mobile_cfg = norm["profiles"]["mobile"]
    pm = presence_map if presence_map is not None else {aid: (ACTION_SPECS[aid].binding_kind != "sibling") for aid in ACTION_IDS}
    slots = resolve_toolbar_slots(mobile_cfg, pm, fallback_action_id="fastbar_settings")
    return estimate_toolbar_width_pt(slots, str(mobile_cfg.get("density", "short_labels")))


def mobile_width_warning(
    config: dict[str, Any],
    presence_map: Optional[dict[str, bool]] = None,
    *,
    target_width_pt: int = 375,
) -> Optional[str]:
    """Return concise non-blocking warning when estimated Mobile width exceeds target_width_pt."""
    est = estimate_mobile_layout_width(config, presence_map)
    if est > target_width_pt:
        return f"Estimated mobile width ({est} pt) exceeds {target_width_pt} pt — items may overflow on narrow phones."
    return None
