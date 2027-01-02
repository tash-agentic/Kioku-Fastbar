# Kioku Fastbar v3.1.0-beta.4 — Configuration Guide

> **Modification Notice (2026-12-29):** Kioku Fastbar (`kioku_fastbar`) is a modified fork of upstream *Fastbar with nightmode support* (`46611790`, v2.13). Changes in this release introduce a Qt 6 unified core engine with proxy `QAction`s (zero mutation of shared native actions), `schema_version: 2` Desktop/Mobile profiles, direct `meta.json` protection with revision-checked writes, non-destructive legacy `46611790` migration, native `theme_manager.night_mode` theming, Delete Note lifecycle/focus hardening, full 33-action ribbon with 3-transition View Cycle, touch-friendly `FastbarSettingsDialog`, and bundled license notices. Last modified: **2026-12-29**. Licensed under the **GNU Affero General Public License, version 3 or later** — see bundled `LICENSE__AGPL.txt`.

## Upstream & Third-Party Attribution

- **Original Fastbar add-on authors**: Luminous Spice (2017), ijgnd (2020+), [The AnKing](https://www.ankingmed.com) (2020+).
- **Compact mode credit**: Thanks to [Glutanimate](https://www.glutanimate.com) for the compact mode concept.
- **QtAwesome 1.1.1 (MIT License)**: Copyright © 2015–2021 Spyder Project Contributors — see bundled `qtawesome/LICENSE__qtawesome.txt`.
- **Font Awesome 4.7.0 (SIL Open Font License 1.1)**: Copyright (c) 2016 Dave Gandy (`http://fontawesome.io`) — see bundled `qtawesome/fonts/LICENSE__OFL.txt`.
- **Elusive Icons (SIL Open Font License 1.1)**: Elusive Icons by Team Redux (`http://elusiveicons.com`) — see bundled `qtawesome/fonts/LICENSE__OFL.txt`.

## Settings Dialog (`FastbarSettingsDialog`)

Open the multi-tab, touch-friendly Settings dialog from any entry point:

- **Tools → Add-ons → Kioku Fastbar → Config** (when Fastbar is loaded, enabled, and its callback is registered and reached)
- **Browser → View → Fastbar Settings...** (always registered while Fastbar is loaded)
- **More → Fastbar Settings** (when exposed by the active layout)
- All-hidden toolbar fallback button (`fastbar_settings`)

The dialog starts on the **General** tab. Tabs are **General**, **Appearance**, **Groups**, and **Order**.

On Kioku, swipe up or down over the Settings options to scroll.

### Available controls

- **General**: `Global Profile Mode` (`Auto` on iOS/Android, Kioku, or width `< 600 pt`; `Force Desktop`; or `Force Mobile`), `Edited Profile` (switch between `Desktop` and `Mobile`; it starts with the automatically detected profile, falling back to `Mobile` before `Desktop`. When Settings is writable, it remembers your selection even if you close it with Cancel. In a read-only dialog, the selection lasts until you close it), `Update Channel` (`Stable` default, or `Nightly` for prereleases), `Check for Updates`, `Automatically update Fastbar`, `Copy Desktop to Mobile`, and `Reset Profile to Defaults`. Regular users should stay on **Stable**.
- **Appearance**: `Show toolbar by default`, `Density` (`Short Labels`, `Compact`, `Full Labels`), `Size Preset` (`Small`, `Medium`, `Large`), `Placement` (`Top` or `Bottom`), `Auto-hide when keyboard opens`, `Selection dimming`, `Confirm before deleting`.
- **Groups**: `Grouped Dropdown` or `Individual Buttons` for `Flags`, `Tags`, `Schedule`, `Card`, and `More`.
- **Order**: Use ↑ and ↓ to move groups and actions one step. Tap **…** to jump to a numbered position. Enter a number from 1 through the last row and press Enter or tap **Move**. Other rows shift to make room. Apply or Save to keep the change. The **More** dropdown always appears at the far right. Its saved position still applies when you choose **Individual Buttons**. Actions in ordinary groups offer 4 states (`Pinned`, `In <Home Group>`, `In More`, `Hidden`); `group_more` actions offer 3 states (`Pinned`, `In More`, `Hidden`).

On iPhone, the selection wheel covers the buttons at the bottom of Settings. Close the wheel to use them again. **Apply** saves your changes and keeps Settings open. **Save** saves and closes Settings. **Reload** discards unsaved edits and reads the saved settings again. **Cancel** closes Settings without saving any further edits.

Use **View** to cycle between the split view, the card list and the editor without selecting Search. With one card selected, drag the divider up from the bottom of the card list to reopen the editor.

The Mobile profile defaults to top placement, with `Auto-hide when keyboard opens` disabled by default. This beta is designed to keep the top toolbar visible when Kioku focuses search automatically during startup. Tapping or editing search restores normal keyboard auto-hide behavior when enabled.

## Protection Tiers, Replacement & Host Failure Boundaries

Every config write passes through `src/config.py:save_config(...)`, which reads `meta.json` directly (never `addonManager.getConfig()`), compares the exact immutable file-byte revision captured when the dialog opened, and aborts without writing if `meta.json` changed on disk (including metadata-only edits or changes from a second open Settings dialog).

- **Hard-protected** (`unreadable_meta`, `legacy_package_id` under folder `46611790`): Always strictly read-only with no overwrite button. Repair/remove unreadable `meta.json` externally, or install under `kioku_fastbar` to persist settings.
- **Protected** (`unrecognized_config` including explicit JSON `null`/lists/primitives/strings, `malformed_schema_version`, `future_schema`, `unsupported_older_schema`): Opens read-only (`Save` and `Apply` disabled). For readable protected metadata outside `46611790`, Browser Settings offers a separate **"Replace Protected Config with Clean v2 Defaults..."** button gated behind a default-Cancel confirmation modal bound to the exact inspected revision (single-use token).
- **Host boundaries before Fastbar runs**:
  - Before installation, while disabled, after a load failure, or in Anki safe mode, Fastbar's callback is not registered, so Anki may fall back to its built-in editor.
  - If `meta.json` has a non-dictionary JSON root (e.g., `[]` or `null`), Anki itself can fail while loading add-ons; repair or remove `meta.json` externally.
  - If `meta.json` has a dictionary root and a non-dictionary `"config"`, Anki's Tools → Config check may raise or accept unexpected values. Use **Browser → View → Fastbar Settings...**, which bypasses `AddonsDialog` and `getConfig()` completely.
- **Coexistence with `46611790`**: Fastbar v2.13 settings in `46611790/meta.json` are migrated once (read-only) into `kioku_fastbar`'s `desktop` profile when `kioku_fastbar`'s config is absent or empty. `46611790/meta.json` is never modified, and `profiles.mobile` always starts at clean v2 defaults.

## GitHub updates

Global settings `auto_update` (default true) and `update_channel` (default `"stable"`, optional `"nightly"`) apply to both profiles. **Stable** installs the latest numbered stable release. **Nightly** also accepts numbered nightly prereleases and newer stable releases. Regular users should stay on **Stable**. Tap **Check for Updates** in Settings → General (or **Tools → Check for Updates (Kioku Fastbar)**) to check manually at any time. Automatic update checks run on every app startup and respect the chosen Update Channel. Restart to load installed updates.
