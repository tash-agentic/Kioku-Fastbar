# Architecture & Subsystem Invariants (`Kioku-Fastbar`)

Deep technical reference for `tash-agentic/Kioku-Fastbar`. Loaded on demand via `AGENTS.md`.

## 1. Repository Boundaries
- Document domain-specific architectural constraints, invariants, and subsystem file maps here instead of bloating `AGENTS.md` beyond `150` lines.
- **No `aqt`/`PyQt6` on headless import**: `src/__init__.py`, `src/config.py`, and `src/platform.py` must import cleanly in a fresh Python 3.12+ interpreter without `aqt`/`PyQt6`.
- **Zero native `QAction` mutation**: Never mutate `browser.form.action*`, `BeSeAction`, or `ExTaDiAction`.
- **Single revision-checked write gate**: `src/config.py:save_config(...)` owns the sole call to `addon_manager.writeConfig(...)`. Never rely on `getConfig()` or `addonMeta()`.
- **No `platform.system()`**: Use `sys.platform`, `sys.modules["kioku"]`, and available logical width (`< 600 pt`).
- **Valid Qt 6 QSS**: Zero `!important` declarations; attach all toolbar slots via `QToolBar.addAction(...)`.
- **Bundled licensing**: Keep `src/LICENSE__AGPL.txt` (complete GNU AGPL v3), `src/qtawesome/LICENSE__qtawesome.txt` (unchanged MIT), and `src/qtawesome/fonts/LICENSE__OFL.txt` (Font Awesome 4.7.0 + Elusive Icons + complete SIL OFL 1.1).

## 2. Key File Map

| Path | Responsibility |
|---|---|
| `AGENTS.md` | Tier-1 operating rules, commands, and Routing Index (`<=150` lines) |
| `.agents/HANDOFF.md` | Tier-4 ephemeral session state and write-ahead `[?]` queue (`<=120` lines) |
| `tests/test_repo_invariants.py` | Tier-3 deterministic governance guardrails |
| `src/__init__.py` | Headless-safe Anki add-on bootstrap guard |
| `src/manifest.json` | Package identity (`kioku_fastbar`, `Kioku Fastbar`, matching `version` and `human_version` reflected in Settings and the filename to identify the installed beta, no `conflicts`) |
| `src/config.json` | Complete 33-action / 5-group `schema_version: 2` Desktop & Mobile defaults |
| `src/config.md` | User-facing configuration docs, modification notice, and license/host-boundary notes |
| `src/config.py` | Schema, direct `meta.json` inspection, Rules 0–5 classification, `save_config(...)`, legacy migration, layout resolver |
| `src/platform.py` | Pure-Python mobile detection (`sys.platform`, `kioku`, `< 600 pt`) and profile resolution |
| `src/actions.py` | Proxy action state evaluator, live table-backed card helpers, Bury fallback, `DeleteCoordinator` |
| `src/toolbar.py` | Theme palette, Qt 6 QSS builder, render signature, `addAction` slot populator |
| `src/fastbar.py` | Thin Anki hook wiring, `WeakKeyDictionary` controller, Guarded JSON Config Dialog |
| `src/LICENSE__AGPL.txt` | Verbatim GNU AGPL v3 license text |
| `src/qtawesome/fonts/LICENSE__OFL.txt` | Font Awesome 4.7.0 + Elusive Icons notices and verbatim SIL OFL 1.1 text |
