# Kioku Fastbar

Install **kioku-fastbar.ankiaddon** from the [latest public release](https://github.com/tash-agentic/Kioku-Fastbar/releases/latest) in Kioku or Desktop Anki, then restart. Older builds need this one manual install. No GitHub account or token is required.

## Updates

Fastbar checks GitHub in the background on every startup. GitHub receives an ordinary download request, without collection or profile data. Offline checks fail silently. Restart after an update to load the new code. Tap **Check for Updates** in **Fastbar Settings → General** (or use **Tools → Check for Updates (Kioku Fastbar)**) to check immediately, even with automatic checks off.

In **Fastbar Settings → General**, choose **Stable** (default) or **Nightly** and save. Regular users should stay on **Stable**. **Nightly** accepts numbered nightly pre-releases and newer stable versions. Switching back to **Stable** waits for a newer stable release and never downgrades. Tapping **Check for Updates** in Settings checks the currently selected channel right away without needing to save first. To stop automatic installation, turn off **Automatically update Fastbar**. Both choices apply across profiles.

Updates trust this repository's release publishers. SHA-256 detects corruption, not compromise of the publishing account. Only the fixed package file list is replaced. Settings and user files stay in place. After a file lock, close other instances and restart to retry recovery. If the host cannot run the updater, reinstall the latest stable asset manually.

## Publishing

Pushes to `master` automatically build and publish a numbered nightly pre-release (such as `v3.1.0-nightly.1`) with its archive and SHA-256 checksum. Install the nightly pre-release (or select **Nightly** in Fastbar Settings and tap **Check for Updates**) on the test iPhone, and verify cold startup, toolbar visibility after Browser layout restoration, touch actions, Settings persistence, and manual checks. Test an upgrade with the next numbered nightly pre-release. Check Desktop Anki too. Tag the tested commit `v3.1.0` only after those checks pass. The release workflow stamps the package from the tag and publishes the archive and its checksum. Use increasing stable versions because each stable tag becomes Latest.

## Upstream credits

**Please consider supporting us via:**

* **[Patreon](https://www.patreon.com/ankingmed)**- _Get individualized Anki, Premed or Med school help_
* **[YouTube](https://www.youtube.com/theanking)**- _Anki tutorials_
* **[Website](https://www.ankingmed.com)**- _USMLE Step 1 deck, discount codes, recommended add-ons, etc_
* **[Instagram](https://www.instagram.com/ankingmed)**/**[Facebook](https://www.facebook.com/ankingmed)**

<center><div style="vertical-align:middle;"><a href="https://www.theanking.com"><img src="https://raw.githubusercontent.com/AnKingMed/My-images/master/AnKing/TheAnKing-New.png?raw=true"></a></div></center>

<center>&nbsp;<a href="https://www.facebook.com/ankingmed"><img src="https://raw.githubusercontent.com/AnKingMed/My-images/master/Social/FB.png?raw=true"></a>
<a href="https://www.instagram.com/ankingmed"><img src="https://raw.githubusercontent.com/AnKingMed/My-images/master/Social/Instagram.png?raw=true"></a>
<a href="https://www.youtube.com/theanking"><img src="https://raw.githubusercontent.com/AnKingMed/My-images/master/Social/YT.png?raw=true"></a>
<a href="https://www.tiktok.com/@ankingmed"><img src="https://raw.githubusercontent.com/AnKingMed/My-images/master/Social/TikTok.png?raw=true"></a>
<a href="https://www.twitter.com/ankingmed"><img src="https://raw.githubusercontent.com/AnKingMed/My-images/master/Social/Twitter.png?raw=true"></a></center>

<div><center><a href="https://www.theanking.com/vip"><img src="https://raw.githubusercontent.com/AnKingMed/My-images/master/AnKing/Patreon.jpg?raw=true"></a></center></div>



<div><center><a href="https://courses.theanking.com"><img src="https://raw.githubusercontent.com/AnKingMed/My-images/master/AnKing/MasteryCourse.png?raw=true"></a></center></div>