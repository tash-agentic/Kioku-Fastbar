# Architectural Decisions & Rejected Approaches (ADR Log)

Append-only record of settled decisions and rejected approaches for `tash-agentic/Kioku-Fastbar`.

## Active Architecture Decisions

### ADR-001: Governed via `control-center` 4-Tier Compaction-Proof Memory
- **Decision**: Maintain a single root `AGENTS.md` (`<=150` lines), bounded `.agents/HANDOFF.md` (`<=120` lines), Open Agent Skills under `.agents/skills/`, subagent role specs under `.agents/agents/`, and Tier-3 invariant tests in `tests/test_repo_invariants.py`.
- **Why**: Keeps always-on context lean while preventing critical rules and session state from being lost to compaction.

### ADR-002: Independent `kioku_fastbar` v3.0.0 Core Engine & Revision-Checked Persistence
- **Decision**: Fork Fastbar v2.13 (`46611790`) under independent package ID `kioku_fastbar` (no `"conflicts"` entry), use proxy `QAction`s attached via `QToolBar.addAction(...)`, inspect `meta.json` directly as immutable raw-byte revisions (`MetaRevision`), route every write through `src/config.py:save_config(...)`, and guard Delete Note across `Close`, reversible per-instance `closeWithCallback`, continuous `applicationStateChanged`, ownership, and actual table focus checks.
- **Why**: Allows non-destructive coexistence and one-time read-only migration from `46611790`, prevents silent overwrites of protected/corrupt/concurrently edited metadata (B1/S2), prevents unsafe asynchronous deletions (B2), and keeps core logic testable without `aqt`/`PyQt6`.
- **Rejected**: Using `addonManager.getConfig()`/`addonMeta()` (swallows errors and accepts non-dict configs), globally monkey-patching `Browser` or `AddonManager`, mutating native `QAction`s, declaring `"conflicts": ["46611790"]`, or using `platform.system()`.
