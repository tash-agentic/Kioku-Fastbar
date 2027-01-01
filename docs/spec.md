# Kioku Fastbar 3.1.0

## Goal

Ship anonymous GitHub updates for Kioku and Desktop Anki. Default to automatic, throttled startup checks against the latest stable release. Opt-in Dev accepts newer numbered dev pre-releases and stable releases. Support manual Tools checks, even when automatic checks are off. Initialize recovery and the worker before loading the toolbar. Keep the repair path independent of toolbar failures.

Validate checksums, archive structure, package identity and versions before replacement. Preserve meta.json, saved profiles and user files. Recover interrupted swaps and Windows sharing violations. Publish flat tag-stamped archives and SHA-256 sidecars from GitHub Actions, with dev releases excluded from Latest.

## Non-Goals

No account credentials on clients, external update service, toolbar behavior changes, automatic downgrades, live release tags, merge or device installation. Leave existing phone probes intact.

## Files in Scope

- src/__init__.py, src/updater.py, src/version.txt and src/package_files.py for boot, delivery and recovery.
- src/config.py, src/config.json, src/settings_dialog.py, src/manifest.json, src/config.md and the version notice in src/fastbar.py.
- tools/package_addon.py, retirement of new_version.py, .github/workflows/release.yml and .github/workflows/governance-invariants.yml.
- tests/test_updater.py, tests/test_package_addon.py, tests/test_config.py and tests/test_settings_state.py.
- README.md and this specification.

## Verification Command

Run `python tests/test_repo_invariants.py` and `python -m unittest discover -s tests` from the repository root. Test both tag formats locally and verify Windows rollback. After merge, smoke-test the exact dev release and upgrade on a physical iPhone before stable publication.
