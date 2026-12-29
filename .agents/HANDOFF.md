---
updated: "2026-12-29"
branch: "fix/view-cycle-config-ui"
head: "1a33e95"
pending_questions: false
---

# Session Handoff

## Do-Not-Compact Anchors
- PR #17 against origin/master at c435ce7. In physical Kioku, beta 5 stranded the buttons after dismissal. Beta 6 moved them above the wheel. The four actions must remain at the bottom behind the wheel until the wheel closes.
- Kioku's shared/python/kioku/windows.py adjusts the window contents margins at fixed window height. Neither popup dismissal signals nor resize events reliably represent the wheel.
- Verified the beta 6 backup in dist/Previous/3.0.1-beta.6. Preserve earlier backups. Deliver only Kioku-Fastbar-v3.0.1-beta.7.ankiaddon.
- Keep saved profiles intact. More moves at rendering time. No installation or migration on the user's device.
- Check live branch and PR state before further work. No merge was authorized.

## Pending Questions (Re-prompt on Next Turn)
- None.

## Immediate Next-Session To-Do
- [ ] Test beta 7 on physical iPhone. Open Global Profile Mode, spin the wheel, change a value, repeat without changing it, then cancel another picker. Confirm the wheel covers all four actions throughout and they are usable immediately after each dismissal.
- [ ] Check rotation, switching the edited profile, and Apply with a disposable profile. Do not overwrite existing settings.

## Active Context & Last Verified State
- **Current focus**: Keep Apply, Save, Reload and Cancel at their resting coordinates through native picker changes.
- **Build Launch Package**: Manual verification / physical iPhone / no model required / record results before merging / native picker, touch and keyboard behavior depend on the host.
- **Verified here**: Windows offscreen, Python 3.12 and Anki 26.11 with Qt 6.11.2. A 390 x 844 dialog with a simulated 264-point panel reproduced both failures. Beta 5 left zero actions available on close. Beta 6 moved Apply from y=708 to y=478 while open.
- Beta 7 passed 164 tests and six governance checks. Its 21 archive entries match source. With 264- and 310-point overlays Apply stayed at y=708, no buttons received taps through the overlay and all four were accessible after each silent dismissal. Tested Apply, Reload, Cancel and Save using temporary profiles. Rotation with a simulated safe area passed. No user settings were touched.
- **Not verified here**: Beta 7 on a physical iPhone or a live Desktop Anki profile.

## Exact Resume Command
```powershell
git status -sb; git log -5 --oneline; gh pr view fix/view-cycle-config-ui --json state,headRefOid,url,statusCheckRollup
```
