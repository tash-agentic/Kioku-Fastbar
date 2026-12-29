---
updated: "2026-12-29"
branch: "fix/view-cycle-config-ui"
head: "a605bac"
pending_questions: false
---

# Session Handoff

## Do-Not-Compact Anchors
- PR #17 against origin/master at c435ce7. First review of a605bac found missing Settings buttons after native picker dismissal during rotation or a profile rebuild.
- Beta 4 is archived outside Testing. Only deliver Kioku-Fastbar-v3.0.1-beta.5.ankiaddon. The fix treats a width change as picker dismissal. Check rotation with the picker still open on iPhone.
- Keep saved profiles intact. More moves at rendering time. No installation or migration on the user's device.
- Check live branch and PR state before further work. No merge was authorized.

## Pending Questions (Re-prompt on Next Turn)
- None.

## Immediate Next-Session To-Do
- [ ] On a physical iPhone with one card selected, cycle View, drag the bottom handle and confirm Search and the keyboard stay inactive.
- [ ] Verify More with pinned actions, arrow controls and footer behavior when selecting or canceling a picker, including after rotation or changing the edited profile. Confirm prior settings remain intact.

## Active Context & Last Verified State
- **Current focus**: Test the exact packaged beta in Kioku and check Desktop Anki compatibility.
- **Build Launch Package**: Manual verification / physical iPhone / no model required / record results before merging / native picker, touch and keyboard behavior depend on the host.
- **Verified here**: Windows offscreen, Python 3.12 and Anki 26.11 with Qt 6.11.2. All 162 tests and six repository invariants passed. Packaged beta 5 recovered from both simulated rotations, a partial height rebound and a profile rebuild without config writes. The same four probes failed on beta 4. An unrelated menu dismissal test also fails on the base with Qt 6.12.1.
- **Not verified here**: Physical iPhone, native picker, live Desktop Anki profile.

## Exact Resume Command
```powershell
git status -sb; git log -5 --oneline; gh pr view fix/view-cycle-config-ui --json state,headRefOid,url,statusCheckRollup
```
