---
updated: "2026-12-29"
branch: "fix/view-cycle-config-ui"
head: "adcce6d"
pending_questions: false
---

# Session Handoff

## Do-Not-Compact Anchors
- PR #17 against origin/master at c435ce7. The owner tested beta 5 in Kioku. Switching Global Profile Mode stranded Apply, Save, Reload and Cancel. This overrides the earlier simulated checks and review.
- Verified the beta 5 backup in dist/Previous/3.0.1-beta.5. Only deliver Kioku-Fastbar-v3.0.1-beta.6.ankiaddon. A native overlay may send neither a popup dismissal nor a dialog resize.
- Keep saved profiles intact. More moves at rendering time. No installation or migration on the user's device.
- Check live branch and PR state before further work. No merge was authorized.

## Pending Questions (Re-prompt on Next Turn)
- None.

## Immediate Next-Session To-Do
- [ ] Test beta 6 on physical iPhone. Switch Global Profile Mode across Auto, Force Desktop and Force Mobile. Cancel another picker, then verify the four footer buttons remain usable.
- [ ] Check rotation, switching the edited profile, and Apply with a disposable profile. Do not overwrite existing settings.

## Active Context & Last Verified State
- **Current focus**: Prevent silent native picker dismissal from locking the user out of Settings.
- **Build Launch Package**: Manual verification / physical iPhone / no model required / record results before merging / native picker, touch and keyboard behavior depend on the host.
- **Verified here**: Windows offscreen, Python 3.12 and Anki 26.11 with Qt 6.11.2. All 165 tests and six repository invariants passed. A simulated selection without a resize or dismissal hid all four buttons in beta 5. Beta 6 kept them available across Global Profile Mode changes. Apply, Reload and Save worked against temporary metadata. No user settings were touched.
- **Not verified here**: Beta 6 on physical iPhone, native picker behavior and a live Desktop Anki profile. Check whether the footer reappears while the picker remains open during rotation or selection.

## Exact Resume Command
```powershell
git status -sb; git log -5 --oneline; gh pr view fix/view-cycle-config-ui --json state,headRefOid,url,statusCheckRollup
```
