# Kioku Fastbar v3.0.0 — Configuration Guide

> **Modification Notice (2026-12-26):** Kioku Fastbar (`kioku_fastbar`) is a modified fork of upstream *Fastbar with nightmode support* (`46611790`, v2.13). Changes in this release introduce a Qt 6 unified core engine with proxy `QAction`s (zero mutation of shared native actions), `schema_version: 2` Desktop/Mobile profiles, direct `meta.json` protection with revision-checked writes, non-destructive legacy `46611790` migration, native `theme_manager.night_mode` theming, Delete Note lifecycle/focus hardening, and bundled license notices. Last modified: **2026-12-26**. Licensed under the **GNU Affero General Public License, version 3 or later** — see bundled `LICENSE__AGPL.txt`.

## Upstream & Third-Party Attribution

- **Original Fastbar add-on authors**: Luminous Spice (2017), ijgnd (2020+), [The AnKing](https://www.ankingmed.com) (2020+).
- **Compact mode credit**: Thanks to [Glutanimate](https://www.glutanimate.com) for the compact mode concept.
- **QtAwesome 1.1.1 (MIT License)**: Copyright © 2015–2021 Spyder Project Contributors — see bundled `qtawesome/LICENSE__qtawesome.txt`.
- **Font Awesome 4.7.0 (SIL Open Font License 1.1)**: Copyright (c) 2016 Dave Gandy (`http://fontawesome.io`) — see bundled `qtawesome/fonts/LICENSE__OFL.txt`.
- **Elusive Icons (SIL Open Font License 1.1)**: Elusive Icons by Team Redux (`http://elusiveicons.com`) — see bundled `qtawesome/fonts/LICENSE__OFL.txt`.

## Configuration Schema (`schema_version: 2`)

Kioku Fastbar stores separate `desktop` and `mobile` profiles under `profiles`:

- `profile_mode`: `"auto"` (default; selects Mobile on iOS/Android, Kioku, or width `< 600 pt`), `"desktop"`, or `"mobile"`.
- Per-profile fields:
  - `visible_by_default` (`bool`): Whether the toolbar is shown when a Browser opens.
  - `placement`: `"top"` or `"bottom"` (PRs 1–3 enforce top placement; PR 4 enables bottom docking).
  - `density`: `"short_labels"`, `"compact"`, or `"full_labels"`.
  - `size_preset`: `"small"`, `"medium"`, or `"large"`.
  - `keyboard_auto_hide` (`bool`): Auto-hide on mobile virtual keyboard (enabled in PR 4).
  - `selection_dimming` (`bool`): Visual dimming cue for disabled actions; never enables a disabled action.
  - `confirm_delete` (`bool`): Prompt for confirmation before deleting notes.
  - `group_modes`: `"dropdown"` or `"individual"` for each of `group_flags`, `group_tags`, `group_schedule`, `group_card`, and `group_more`.
  - `order`: Ordered list of all 33 canonical action IDs and 5 group anchor IDs.
  - `item_states`: Per-action state (`"pinned"`, `"grouped"`, `"more"`, or `"hidden"`; actions whose home group is `group_more` normalize `"grouped"` to `"more"`).

## Editing & Guarded JSON Config Dialog

In this release, configuration opens in the **Fastbar Guarded JSON Config Dialog** from:

- **Tools → Add-ons → Kioku Fastbar → Config** (when Fastbar is loaded, enabled, and its callback is registered and reached)
- **Browser → View → Fastbar Config...** (always registered while Fastbar is loaded)

Every write passes through `save_config(...)`, which reads `meta.json` directly (never `addonManager.getConfig()`), compares the exact immutable file-byte revision captured when the dialog opened, and aborts without writing if `meta.json` changed on disk in the meantime. If a save is blocked as stale, reload the dialog to review the live disk state before editing again.

## Protection Tiers & Host Failure Boundaries

- **Hard-protected** (`unreadable_meta`, `legacy_package_id` when running under folder `46611790`): Always strictly read-only. No automatic or interactive writes are permitted. Fix/remove unreadable `meta.json` externally, or install under `kioku_fastbar` to persist settings.
- **Protected** (`unrecognized_config` including explicit JSON `null`/lists/primitives/strings, `malformed_schema_version`, `future_schema`, `unsupported_older_schema`): Opens read-only in PRs 1–2 with zero automatic overwrites. In PRs 3–4, Browser Settings offers a separate, default-Cancel confirmation to replace readable protected metadata with clean v2 defaults.
- **Host boundaries before Fastbar runs**:
  - Before installation, while disabled, after a load failure, or in Anki safe mode, Fastbar's callback is not registered, so Anki may fall back to its built-in editor; those host writes are outside Fastbar's policy.
  - If `meta.json` is valid JSON with a non-dictionary root (e.g., `[]` or `null`), Anki itself can fail while loading add-ons; repair or remove `meta.json` externally.
  - If `meta.json` has a dictionary root and a non-dictionary `"config"`, Anki's Tools → Config check may raise or accept unexpected values. Use **Browser → View → Fastbar Config...**, which bypasses `AddonsDialog` and `getConfig()` completely.
- **Coexistence with `46611790`**: Fastbar v2.13 settings in `46611790/meta.json` are migrated once (read-only) into `kioku_fastbar`'s `desktop` profile when `kioku_fastbar`'s config is absent or empty. `46611790/meta.json` is never modified, and `profiles.mobile` always starts at clean v2 defaults.
